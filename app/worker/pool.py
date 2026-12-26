"""A billing worker of the pool: `python -m app.worker --role pool` (#782, #783).

It takes no ownership lock and does nothing but drain two queues: first the running daily
run's (billing_run_queue): claim an account, process it in one transaction, as the
coordinator does (process.DateRun), next; then, while no billing account is claimable,
the full prepaid review's (review_queue, app/worker/review.py), lifecycle before
entitlements. When nothing is claimable it looks again every IDLE_SECONDS. The
coordinator (the worker) plans, starts, takes over and closes the runs, enqueues the
review, and drains both queues itself as well, so a run and a review finish with no pool
at all (Compose). docs/decisions/worker.md "Parallel billing run and prepaid review".

- A crash (SIGKILL, a lost pod, a dropped connection) rolls back the account in hand:
  its queue row comes back and another drainer bills it. Nothing is marked.
- Any other error but BillingError (a row lock held past lock_timeout, a bug) is a
  whole-run failure, as in the coordinator: the run is marked failed ('run'), every other
  drainer stops claiming from it, and the scheduled retry comes after its backoff.
- An error in a review account on a working connection rolls that account back into the
  queue and is logged; the worker looks again after IDLE_SECONDS. The coordinator meets
  the same account and the same error, which fails its wake-up as before #783.
- SIGTERM finishes the account in hand, stops claiming, closes the connection, exit 0.
"""

import logging
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg

from app import schema_version
from app.clock import Clock
from app.repository import billing, review_queue
from app.worker import db, memory
from app.worker.lifecycle import PASS as LIFECYCLE
from app.worker.prepaid import ENTITLEMENTS
from app.worker.process import DateRun, Heartbeat, RunAborted, mark_failed
from app.worker.review import ReviewDrain

log = logging.getLogger("app.worker")

IDLE_SECONDS = 2.0  # between looks for work while nothing is claimable
REVIEW_PASSES = {p.name: p for p in (LIFECYCLE, ENTITLEMENTS)}


class Pool:
    """One billing worker's drainer: follows the earliest running run with queued
    accounts, one DateRun per run (its blockers and prices read once per run and
    attempt); with no billing account claimable, the first review pass with queued
    accounts, one ReviewDrain per pass (its settings read once per generation)."""

    def __init__(
        self,
        conn: psycopg.Connection,
        *,
        clock: Clock,
        tz: ZoneInfo,
        on_account: Heartbeat | None = None,
    ) -> None:
        self.conn, self.clock, self.tz, self.on_account = conn, clock, tz, on_account
        self.drainer: DateRun | None = None
        self.reviewer: ReviewDrain | None = None

    def step(self) -> bool:
        """Claim and process one account, billing first; False when nothing is
        claimable. A whole-run failure marks the run and raises RunAborted; on a lost
        connection the error is raised as it is and nothing is marked."""
        if self.drainer is not None and not self.drainer.ended and self._step(self.drainer):
            return True
        run = billing.run_with_queue(self.conn)
        if run is None:
            self.finish()
            return self._review()
        if self.drainer is None or self.drainer.run["id"] != run["id"]:
            self.finish()
            self.drainer = DateRun(
                self.conn, run, clock=self.clock, tz=self.tz, on_account=self.on_account
            )
        return self._step(self.drainer) or self._review()

    def _review(self) -> bool:
        """One account of the full review's queue; False when none is claimable."""
        if self.reviewer is not None:
            worked = self._review_step(self.reviewer)
            if worked or self.reviewer is None:  # None: the account failed, look again later
                return worked
        name = review_queue.pass_with_queue(self.conn)
        if name is None:
            self.finish_review()
            return False
        if self.reviewer is None or self.reviewer.review_pass.name != name:
            self.finish_review()
            self.reviewer = ReviewDrain(
                self.conn,
                REVIEW_PASSES[name],
                clock=self.clock,
                tz=self.tz,
                on_account=self.on_account,
            )
        return self._review_step(self.reviewer)

    def _review_step(self, reviewer: ReviewDrain) -> bool:
        try:
            return reviewer.step()
        except Exception:
            if self.conn.closed or self.conn.broken:
                raise  # its account rolled back into the queue
            log.exception(
                "the %s review of an account failed; it stays queued", reviewer.review_pass.name
            )
            self.finish_review()
            return False

    def _step(self, drainer: DateRun) -> bool:
        try:
            return drainer.step()
        except Exception as error:
            if self.conn.closed or self.conn.broken:
                raise  # its account rolled back into the queue: the run goes on
            marked = mark_failed(self.conn, drainer.run, error, self.clock)
            self.finish()
            raise RunAborted(drainer.run, error, marked) from error

    def finish(self) -> None:
        """Log this worker's share of the run it was draining, and forget the run."""
        if self.drainer is not None:
            self.drainer.report("this billing worker")
            self.drainer = None

    def finish_review(self) -> None:
        """Log this worker's share of the review pass it was draining, and forget it."""
        if self.reviewer is not None:
            self.reviewer.report("this billing worker")
            self.reviewer = None


def run(
    *,
    clock: Clock,
    tz: ZoneInfo,
    stop: threading.Event,
    liveness: Path,
    once: bool = False,
    connect: Callable[[], psycopg.Connection] | None = None,
    trim: bool = False,
) -> int:
    """The pool worker's loop until `stop` (SIGTERM); with `once`, until nothing is
    claimable. 2 when the database schema is older than the code, else 0. With `trim`, the
    C heap is trimmed once a burst of work ends (#683, app/worker/memory.py)."""
    connect = connect or (
        lambda: db.connect(
            application_name=db.POOL_APPLICATION, idle_in_transaction=db.POOL_IDLE_IN_TRANSACTION
        )
    )
    conn: psycopg.Connection | None = None
    pool: Pool | None = None
    busy = False  # the previous step worked: trim when the burst ends
    try:
        while not stop.is_set():
            worked = False
            try:
                if conn is None or conn.closed:
                    conn, pool = connect(), None
                if pool is None:  # also after a check that failed on an open connection
                    schema = schema_version.check(conn)
                    if schema.status == "behind":
                        print(f"worker: {schema.describe()}: run the migration", file=sys.stderr)
                        return 2
                    pool = Pool(conn, clock=clock, tz=tz, on_account=liveness.touch)
                worked = pool.step()
                liveness.touch()
            except RunAborted as aborted:
                log.warning("%s", aborted)
            except Exception:
                if conn is None or conn.closed or conn.broken:
                    # the server ended the session (unreachable, terminated, idle in its
                    # transaction too long): the account in hand went back to the queue
                    log.exception("database connection lost; connecting again")
                    if conn is not None:
                        conn.close()
                    conn = None
                else:
                    log.exception("billing worker step failed")
            if busy and not worked:
                memory.trim(trim)
            busy = worked
            if not worked and (once or stop.wait(IDLE_SECONDS)):
                break
    finally:
        if pool is not None:
            pool.finish()
            pool.finish_review()
        if conn is not None:
            conn.close()
    return 0

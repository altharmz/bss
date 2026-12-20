"""A billing worker of the pool: `python -m app.worker --role pool` (#782).

It takes no ownership lock and does nothing but drain the queue of the running daily run
(billing_run_queue): claim an account, process it in one transaction, as the coordinator
does (process.DateRun), next. When nothing is claimable it looks again every
IDLE_SECONDS. The coordinator (the worker) plans, starts, takes over and closes the runs
and drains the queue itself as well, so a run finishes with no pool at all (Compose).
docs/decisions/worker.md "Parallel billing run and prepaid review".

- A crash (SIGKILL, a lost pod, a dropped connection) rolls back the account in hand:
  its queue row comes back and another drainer bills it. Nothing is marked.
- Any other error but BillingError (a row lock held past lock_timeout, a bug) is a
  whole-run failure, as in the coordinator: the run is marked failed ('run'), every other
  drainer stops claiming from it, and the scheduled retry comes after its backoff.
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
from app.repository import billing
from app.worker import db
from app.worker.process import DateRun, Heartbeat, RunAborted, mark_failed

log = logging.getLogger("app.worker")

IDLE_SECONDS = 2.0  # between looks for work while nothing is claimable


class Pool:
    """One billing worker's drainer: follows the earliest running run with queued
    accounts, one DateRun per run (its blockers and prices read once per run and
    attempt)."""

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

    def step(self) -> bool:
        """Claim and process one account; False when nothing is claimable. A whole-run
        failure marks the run and raises RunAborted; on a lost connection the error
        is raised as it is and nothing is marked."""
        if self.drainer is not None and not self.drainer.ended and self._step(self.drainer):
            return True
        run = billing.run_with_queue(self.conn)
        if run is None:
            self.finish()
            return False
        if self.drainer is None or self.drainer.run["id"] != run["id"]:
            self.finish()
            self.drainer = DateRun(
                self.conn, run, clock=self.clock, tz=self.tz, on_account=self.on_account
            )
        return self._step(self.drainer)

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


def run(
    *,
    clock: Clock,
    tz: ZoneInfo,
    stop: threading.Event,
    liveness: Path,
    once: bool = False,
    connect: Callable[[], psycopg.Connection] | None = None,
) -> int:
    """The pool worker's loop until `stop` (SIGTERM); with `once`, until nothing is
    claimable. 2 when the database schema is older than the code, else 0."""
    connect = connect or (
        lambda: db.connect(
            application_name=db.POOL_APPLICATION, idle_in_transaction=db.POOL_IDLE_IN_TRANSACTION
        )
    )
    conn: psycopg.Connection | None = None
    pool: Pool | None = None
    try:
        while not stop.is_set():
            worked = False
            try:
                if conn is None or conn.closed:
                    conn = connect()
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
            if not worked and (once or stop.wait(IDLE_SECONDS)):
                break
    finally:
        if pool is not None:
            pool.finish()
        if conn is not None:
            conn.close()
    return 0

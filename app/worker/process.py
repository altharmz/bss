"""Billing one date, account by account, and retrying what failed
(docs/archive/stage4-design.md, section 3; the stage 4 planning decisions in
docs/decisions/worker.md).

Per account, one transaction (the account's charges and its outcome row commit together
or not at all - bill_account's own transaction is a savepoint inside it):

    an unresolved earlier failure     -> blocked, waiting for that run; nothing billed
    bill_account succeeds             -> ok
    bill_account raises BillingError  -> failed, with the error; nothing billed

Anything else - the database gone, LockNotAvailable (a row lock held past lock_timeout:
transient contention, not the account's data), a bug - leaves the account without an
outcome and ends the run: a whole-run failure. bill_date marks the run failed with
failure_kind 'run' if the connection still works (a dead one cannot: the run stays
running, its lock is gone with the connection, and the next owner takes it over). No
later date is billed while a run failed as a whole (HeldBack), and the scheduled retry of
that date waits for its backoff (NotYet, app/worker/plan.py).

A run is completed only when every member account is ok (billing.finish_run checks it);
otherwise it is failed with failure_kind 'accounts' and the worker moves on to later
dates. A failed account is not billed for later dates (blocked) until a retry fixes it;
then it is billed for its dates in order, each in its own run, reopening one run at a
time (Q2), so it ends with exactly the rows a run without the failure would have written.

The accounts of a run are claimed from its queue (billing_run_queue, filled by start_run;
docs/decisions/worker.md "Parallel billing run and prepaid review", #782). The worker -
the coordinator - always drains the queue itself, so alone (Compose) it bills the accounts
in id order on one connection, as before. A pool of billing workers (app/worker/pool.py)
may drain the same queue at the same time: each claim is a DELETE inside the account's own
transaction, so a crash puts the account back and nobody bills it twice. The coordinator
waits for the queue to empty (the pool's accounts in flight), recounting the run's stored
counts every COUNTS_SECONDS, and closes the run.
"""

import logging
import time
from collections.abc import Callable
from datetime import date, datetime
from uuid import UUID
from zoneinfo import ZoneInfo

import psycopg

from app import tracing
from app.billing.adapter import RunPrices, bill_account, visible_before
from app.billing.model import BillingError
from app.clock import Clock
from app.events import emit
from app.repository import billing, products
from app.repository._sql import Row, present
from app.worker.plan import retry_time
from app.worker.runs import AlreadyCompleted, Started, start_run

log = logging.getLogger("app.worker")

# The coordinator's recount of a running run's stored counts and heartbeat (#782).
COUNTS_SECONDS = 5.0
# How long the coordinator waits between looks at a queue whose accounts are all claimed
# by the pool (an account of a crashed billing worker comes back to the queue).
IDLE_SECONDS = 1.0


class HeldBack(Exception):
    """A later date while an earlier run failed as a whole: that run comes first."""

    def __init__(self, run: Row) -> None:
        super().__init__(f"billing run {run['run_date']} failed as a whole; it comes first")
        self.run = run


class NotYet(Exception):
    """The scheduled retry of a run that failed as a whole, before its backoff."""

    def __init__(self, run: Row, due: datetime) -> None:
        super().__init__(f"billing run {run['run_date']} may be retried from {due.isoformat()}")
        self.run, self.due = run, due


class RunAborted(Exception):
    """A whole-run failure. `marked`: the run was set failed ('run'); False when the
    connection was gone (the run stays running for a takeover)."""

    def __init__(self, run: Row, cause: BaseException, marked: bool) -> None:
        super().__init__(f"billing run {run['run_date']} aborted: {type(cause).__name__}: {cause}")
        self.run, self.cause, self.marked = run, cause, marked


class RunEnded(Exception):
    """The run stopped running under a drainer: another drainer failed it as a whole."""

    def __init__(self, run: Row) -> None:
        super().__init__(f"billing run {run['run_date']} is no longer running")
        self.run = run


class Stopped(Exception):
    """The worker was told to stop (SIGTERM) and stopped between two accounts: the
    account in hand was finished, the run is left running - not failed - for the next
    worker to take over (D-W11)."""

    def __init__(self, run: Row) -> None:
        super().__init__(f"stopped during the billing run of {run['run_date']}")
        self.run = run


# Called after every account of a run; True means stop now. The worker's loop uses it to
# honour SIGTERM between accounts (and to show it is alive).
Checkpoint = Callable[[], bool]

# Called after every account of every path that bills one (scheduled, catch-up, retries),
# next to the run's heartbeat_at; never stops anything. The worker touches its liveness
# file with it, so a long run - a retry included - keeps the container healthy.
Heartbeat = Callable[[], None]

# Called by the coordinator between two accounts of a run, with no transaction open: the
# loop's pause (app/worker/loop.py), which now and then does the other steps of a wake-up,
# so a long run does not hold up the usage feed and prepaid work (#911). True: it did.
Pause = Callable[[], bool]


class DateRun:
    """A drainer of one billing run: each step() claims the next queued account of the
    run (start_run queued them) and processes it in one transaction. The caller (a test,
    the SIGTERM handling of slice d) may stop between accounts. `on_account` is the
    heartbeat, called after each account. `ended`: the run was no longer running at the
    last step (another drainer failed it as a whole)."""

    def __init__(
        self,
        conn: psycopg.Connection,
        run: Row,
        *,
        clock: Clock,
        tz: ZoneInfo,
        on_account: Heartbeat | None = None,
    ) -> None:
        self.conn, self.run, self.clock, self.tz = conn, run, clock, tz
        self.on_account = on_account
        self.run_date: date = run["run_date"]
        self.attempt: int = run["attempt"]
        self.last: UUID | None = None  # the previous claim: the keyset of the next one
        self.ended = False
        self.processed = 0
        self.longest = 0.0  # seconds, the slowest account (sizes the grace period, #784)
        self._read_run_state()

    def _read_run_state(self) -> None:
        """What a drainer reads once per run and attempt: each account's unresolved
        earlier failure (#283) and each offering's recurring prices (#305). Both hold for
        the attempt: one run runs at a time, and a reopen (a retry, after an earlier date
        changed) increments the attempt."""
        self.blockers = billing.earliest_failures_before(self.conn, self.run_date)
        self.prices = RunPrices()

    @property
    def todo(self) -> list[UUID]:
        """The run's queued accounts, in id order (claimed ones included until commit)."""
        return billing.queued_accounts(self.conn, self.run["id"])

    def step(self) -> bool:
        """Claim and process the next account; False when none is claimable (the queue is
        empty, its rows are all claimed by open transactions, or the run ended)."""
        started = time.monotonic()
        if not self.process():
            return False
        self.processed += 1
        self.longest = max(self.longest, time.monotonic() - started)
        if self.on_account is not None:
            self.on_account()
        return True

    def run_all(self) -> None:
        while self.step():
            pass

    def process(self) -> bool:
        """One account in one transaction: the run's FOR KEY SHARE, the claim, the
        account's lock and its outcome. False when nothing was claimed."""
        conn, run_id = self.conn, self.run["id"]
        with conn.transaction():
            current = billing.guard_running(conn, run_id)
            if current is None:
                self.ended = True
                return False
            if current["attempt"] != self.attempt:  # reopened or taken over since
                self.attempt = current["attempt"]
                self._read_run_state()
            account_id = billing.claim_queued(conn, run_id, self.last)
            if account_id is None:
                return False
            self.last = account_id
            # a trace of its own: a run of 100,000 accounts is not one (#936)
            with tracing.root("bill account", {"bss.run_date": self.run_date.isoformat()}):
                self._account(account_id)
        return True

    def _account(self, account_id: UUID) -> None:
        conn, run_id, now = self.conn, self.run["id"], self.clock.now()
        blocker = self.blockers.get(account_id)
        # Deleted since the run queued it (DELETE billingAccount, only one without
        # history): nothing to bill or record, its queue row goes with the claim, and
        # close_run no longer counts it (the delete took it out of member_count). This is
        # the lock bill_account would take (it gets the locked account), so a delete in
        # flight finishes first.
        account = billing.lock_account(conn, account_id)
        if account is None:
            return
        if blocker is not None:
            billing.record_outcome(
                conn, run_id, account_id, "blocked", now=now, waits_for=blocker["run_id"]
            )
            return
        try:
            bill_account(
                conn,
                account_id,
                self.run,
                tz=self.tz,
                account=account,
                prices=self.prices,
            )
        except BillingError as error:
            tracing.note("bss.outcome", "failed", error=True)
            tracing.note("error.type", type(error).__name__)
            billing.record_outcome(
                conn,
                run_id,
                account_id,
                "failed",
                now=now,
                error=f"{type(error).__name__}: {error}",
            )
        else:
            billing.record_outcome(conn, run_id, account_id, "ok", now=now)
            tracing.note("bss.outcome", "ok")

    def report(self, who: str) -> None:
        """The drainer's share of the run, for the log: its accounts and its slowest."""
        if self.processed:
            log.info(
                "%s billed %d accounts of the run of %s (attempt %d), the slowest in %.3f s",
                who,
                self.processed,
                self.run_date,
                self.attempt,
                self.longest,
            )

    def close(self) -> Row:
        return close_run(self.conn, self.run, clock=self.clock, tz=self.tz)


def drain(
    date_run: DateRun,
    *,
    checkpoint: Checkpoint | None = None,
    heartbeat: Heartbeat | None = None,
    pause: Pause | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> Row:
    """The coordinator's part of a started run: claim and process accounts until the
    run's queue is empty, then close the run. While the pool holds the last accounts it
    looks again every IDLE_SECONDS (a crashed billing worker's account comes back), and
    every COUNTS_SECONDS it recounts the run's stored counts. `pause` is called after each
    account and each look; the pool goes on billing meanwhile. A checkpoint that says stop
    raises Stopped (the run stays running); a run failed by another drainer, RunEnded."""
    conn, run = date_run.conn, date_run.run
    counted = time.monotonic()
    while True:
        if date_run.step():
            if checkpoint is not None and checkpoint():
                raise Stopped(run)
        elif date_run.ended:
            raise RunEnded(run)
        elif not billing.queue_left(conn, run["id"]):
            break
        else:
            if heartbeat is not None:
                heartbeat()
            if checkpoint is not None and checkpoint():
                raise Stopped(run)
            sleep(IDLE_SECONDS)
        if pause is not None and pause() and checkpoint is not None and checkpoint():
            raise Stopped(run)  # told to stop meanwhile: no further account
        if time.monotonic() - counted >= COUNTS_SECONDS:
            billing.refresh_counts(conn, run["id"], now=date_run.clock.now())
            counted = time.monotonic()
    date_run.report("the coordinator")
    return date_run.close()


def close_run(conn: psycopg.Connection, run: Row, *, clock: Clock, tz: ZoneInfo) -> Row:
    """Completed when every member is ok, else failed because of accounts. finish_run
    reads the gaps once, under the run's lock; it used to be read here first as well, a
    second scan of every member (#333)."""
    with conn.transaction():
        try:
            return billing.finish_run(conn, run["id"], now=clock.now(), tz=tz.key)
        except billing.RunNotComplete as incomplete:
            gaps = incomplete.gaps
        total = billing.run_member_total(conn, run["run_date"], tz.key)
        detail = ", ".join(f"{n} {status}" for status, n in sorted(gaps.items()))
        return billing.fail_run(
            conn,
            run["id"],
            now=clock.now(),
            error=f"{sum(gaps.values())} of {total} accounts not billed ({detail})",
            failure_kind="accounts",
        )


def bill_date(
    conn: psycopg.Connection,
    run_date: date,
    *,
    clock: Clock,
    tz: ZoneInfo,
    trigger: str,
    checkpoint: Checkpoint | None = None,
    heartbeat: Heartbeat | None = None,
    pause: Pause | None = None,
) -> Row:
    """The billing run of one date, start to end (a completed run is left alone).

    Refuses a date after a run that failed as a whole (HeldBack), and - for the scheduled
    trigger - the retry of such a run before its backoff (NotYet); an operator's catch-up
    or retry is not held to the backoff. A whole-run failure raises RunAborted; a
    `checkpoint` that says stop after an account raises Stopped (the run stays running)."""
    held = billing.held_back_by(conn)
    if held is not None and held["run_date"] < run_date:
        raise HeldBack(held)
    if held is not None and held["run_date"] == run_date and trigger == "scheduled":
        due = retry_time(held)
        if clock.now() < due:
            raise NotYet(held, due)
    started = start_run(conn, run_date, now=clock.now(), trigger=trigger, tz=tz.key)
    if isinstance(started, AlreadyCompleted):
        return started.run
    date_run = DateRun(conn, started.run, clock=clock, tz=tz, on_account=heartbeat)
    try:
        flip_statuses(conn, run_date, tz, now=clock.now())
        return drain(date_run, checkpoint=checkpoint, heartbeat=heartbeat, pause=pause)
    except Stopped:
        raise
    except RunEnded as ended:  # a billing worker marked it failed ('run')
        raise RunAborted(started.run, ended, True) from ended
    except Exception as error:
        raise RunAborted(
            started.run, error, mark_failed(conn, started.run, error, clock)
        ) from error


def flip_statuses(
    conn: psycopg.Connection, run_date: date, tz: ZoneInfo, *, now: datetime | None = None
) -> dict[str, int]:
    """The status flips at the start of the run of `run_date`, in one transaction, before
    billing (section 5): by dates, for what the run sees, blocked accounts included.
    Cosmetic for money - billing is driven by dates - but visible in TMF637 and the UI,
    and a ProductStateChangeEvent each (at `now`, the run's clock; default: its date).
    Offering changes in effect on the date get their ProductAttributeValueChangeEvent
    here too, once (docs/decisions/tmf-api.md#modify-items-2026-10-18), and status
    changes (suspension, resumption) in effect take effect, after the flips: a product
    suspended from its start day is activated first (#suspension-2026-10-19)."""
    flipped: list[UUID] = []
    with conn.transaction():
        before = visible_before(run_date, tz)
        counts = products.flip_statuses(conn, run_date, visible_before=before, flipped=flipped)
        at = now or before
        changed = products.apply_status_changes(conn, run_date, visible_before=before, at=at)
        for product_id in sorted({*flipped, *changed}):
            emit.product(conn, product_id, "StateChange", at=at, today=run_date)
        for product_id in products.announce_changes(conn, run_date, visible_before=before, at=at):
            emit.product(conn, product_id, "AttributeValueChange", at=at, today=run_date)
    return counts


def mark_failed(conn: psycopg.Connection, run: Row, error: Exception, clock: Clock) -> bool:
    """Set the run failed as a whole; False if the connection cannot do it any more. A
    run another drainer ended meanwhile counts as marked: it is not running any more."""
    try:
        with conn.transaction():
            billing.fail_run(
                conn,
                run["id"],
                now=clock.now(),
                error=f"{type(error).__name__}: {error}",
                failure_kind="run",
            )
    except psycopg.Error:
        return False
    except LookupError:
        return True
    return True


def _redo(
    conn: psycopg.Connection,
    run_date: date,
    accounts: list[UUID],
    *,
    clock: Clock,
    tz: ZoneInfo,
    heartbeat: Heartbeat | None = None,
    pause: Pause | None = None,
) -> dict[UUID, str]:
    """Reopen the failed run of `run_date`, process `accounts` only, close it again; the
    accounts' outcomes."""
    started = start_run(conn, run_date, now=clock.now(), trigger="retry", tz=tz.key, only=accounts)
    if not isinstance(started, Started):
        raise LookupError(f"billing run {run_date} is not failed")
    date_run = DateRun(conn, started.run, clock=clock, tz=tz, on_account=heartbeat)
    drain(date_run, heartbeat=heartbeat, pause=pause)
    done = billing.outcomes(conn, started.run["id"])
    return {a: done[a]["status"] for a in accounts}


def retry_run(
    conn: psycopg.Connection,
    run_id: UUID,
    *,
    clock: Clock,
    tz: ZoneInfo,
    heartbeat: Heartbeat | None = None,
    pause: Pause | None = None,
) -> None:
    """Retry a failed run: only its failed accounts (accounts blocked on an earlier date
    stay blocked until that date is fixed). An account that succeeds is then billed for
    its blocked later dates, in order, one run at a time; it stops at the first date that
    fails again, and its later blocked rows wait for that one instead."""
    run = billing.get_daily_run_by_id(conn, run_id)
    if run is None or run["status"] != "failed":
        raise LookupError(f"billing run {run_id} is not failed")
    accounts = billing.failed_accounts(conn, run_id)
    if not accounts:
        return  # failed because of blocked accounts only: their earlier dates come first
    first = _redo(
        conn, run["run_date"], accounts, clock=clock, tz=tz, heartbeat=heartbeat, pause=pause
    )
    active = {a for a, status in first.items() if status == "ok"}
    blocked = {a: billing.blocked_dates_after(conn, a, run["run_date"]) for a in active}
    for run_date in sorted({d for dates in blocked.values() for d in dates}):
        todo = sorted(a for a in active if run_date in blocked[a])
        if not todo:
            continue
        results = _redo(conn, run_date, todo, clock=clock, tz=tz, heartbeat=heartbeat, pause=pause)
        stopped = present(billing.get_run(conn, run_date), "bill run")
        for account_id, status in results.items():
            if status != "ok":
                billing.retarget_blocked(conn, account_id, run_date, stopped["id"])
                active.discard(account_id)

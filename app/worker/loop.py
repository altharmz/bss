"""One wake-up of the billing worker (docs/archive/stage4-design.md sections 4 and 6).

The worker wakes at least every minute, re-reads the clock and does whatever is due -
the same decision whether the date just turned, the machine was suspended, or the worker
was down (the 03:00 reboot, a deploy):

1. ownership: if another live worker owns billing, back off;
2. the dates due on their own (plan.scheduled: today from BILLING_RUN_AT, yesterday, a
   run that failed as a whole; an older gap is reported and left to an operator);
3. before a new scheduled date, the runs that failed because of accounts are retried
   once (D-W17) - the operator's retry is for immediacy;
4. those dates, in order, with the scheduled trigger;
5. the UI's queued requests, then prepaid work: due renewals are produced, retained
   commands dispatched and entitlement transitions observed (app/worker/prepaid.py);
6. postpaid dunning (app/worker/dunning.py): the steps on the full sweep of a business date,
   the restorations on every tick;
7. the customer notifications (app/worker/notify.py): events found, messages sent;
8. the due event deliveries to hub callbacks (app/events/deliver.py);
9. from 04:00 to 05:30, the housekeeping (app/worker/housekeeping.py): usage_record
   partitions and the deletion of rows past their retention, never while a run is running.

Each step's time goes into `Tick.durations` (the wake-up log line); a step over
SLOW_STEP_SECONDS also logs a WARNING (#704).

A `checkpoint` (SIGTERM, liveness) is honoured between accounts and between requests;
Stopped leaves the run in hand running for the next worker. The `heartbeat` (liveness
only, never a stop) is called after every account of every path, retries included.
"""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, time
from time import monotonic
from uuid import UUID
from zoneinfo import ZoneInfo

import psycopg

from app.clock import Clock
from app.events import deliver
from app.repository import account_review, billing
from app.worker.dunning import process_dunning
from app.worker.housekeeping import Housekeeping, housekeep
from app.worker.lifecycle import process_lifecycle
from app.worker.notify import process_notifications
from app.worker.plan import scheduled
from app.worker.prepaid import observe_entitlements, process_commands, produce_renewals
from app.worker.process import (
    Checkpoint,
    Heartbeat,
    HeldBack,
    NotYet,
    RunAborted,
    Stopped,
    bill_date,
    retry_run,
)
from app.worker.queue import process_requests
from app.worker.runs import RunInProgress, ensure_ownership

log = logging.getLogger("app.worker")

# a step slower than this is logged as a WARNING: it holds up every later step (#704)
SLOW_STEP_SECONDS = 60.0


@dataclass
class Tick:
    """What one wake-up did."""

    backed_off: bool = False
    gap: tuple[date, date] | None = None
    retried: list[date] = field(default_factory=list)
    billed: list[date] = field(default_factory=list)
    requests: list[UUID] = field(default_factory=list)
    prepaid_renewals: list[UUID] = field(default_factory=list)
    prepaid_commands: list[UUID] = field(default_factory=list)
    dunning: list[tuple[UUID, str]] = field(default_factory=list)  # (account, step) taken (#385)
    deliveries: int = 0  # event POSTs tried (step 8)
    reviewed: int | None = None  # accounts the per-account passes looked at; None: all
    housekeeping: Housekeeping | None = None  # step 9; None when a stop came before it
    stopped: bool = False
    # step name to seconds (monotonic clock), in the order run; a stopped step is included
    durations: dict[str, float] = field(default_factory=dict)


@contextmanager
def _step(result: Tick, name: str) -> Iterator[None]:
    """Times one step into `result.durations`, warning when it is slow (#704)."""
    start = monotonic()
    try:
        yield
    finally:
        seconds = round(monotonic() - start, 3)
        result.durations[name] = seconds
        if seconds > SLOW_STEP_SECONDS:
            log.warning("slow worker step %s: %s s", name, seconds)


def tick(
    conn: psycopg.Connection,
    *,
    clock: Clock,
    tz: ZoneInfo,
    run_at: time,
    checkpoint: Checkpoint | None = None,
    heartbeat: Heartbeat | None = None,
) -> Tick:
    result = Tick()
    try:
        ensure_ownership(conn)
    except RunInProgress:
        log.info("another worker owns billing; backing off")
        result.backed_off = True
        return result
    held = billing.held_back_by(conn)
    unfinished = billing.unfinished_run(conn)  # we own billing: its worker is gone
    plan = scheduled(
        billing.latest_run_date(conn),
        held["run_date"] if held else None,
        clock.now().astimezone(tz),
        run_at,
        unfinished["run_date"] if unfinished else None,
    )
    result.gap = plan.gap
    if plan.gap is not None:
        log.warning(
            "billing dates %s to %s were missed: not billed automatically, catch up from the"
            " admin UI",
            *plan.gap,
        )
    try:
        with _step(result, "billing"):
            if plan.dates and held is None:  # a new scheduled date: retry failed accounts first
                for run in billing.failed_account_runs(conn):
                    # re-read: retrying an earlier run catches its accounts up on this one too
                    current = billing.get_daily_run_by_id(conn, run["id"])
                    if current is None or current["status"] != "failed":
                        continue
                    retry_run(conn, run["id"], clock=clock, tz=tz, heartbeat=heartbeat)
                    result.retried.append(run["run_date"])
            for run_date in plan.dates:
                try:
                    bill_date(
                        conn,
                        run_date,
                        clock=clock,
                        tz=tz,
                        trigger="scheduled",
                        checkpoint=checkpoint,
                        heartbeat=heartbeat,
                    )
                except (RunAborted, HeldBack, NotYet) as stop:
                    log.warning("billing %s: %s", run_date, stop)
                    break
                result.billed.append(run_date)
        with _step(result, "requests"):
            result.requests = process_requests(
                conn, clock=clock, tz=tz, checkpoint=checkpoint, heartbeat=heartbeat
            )
        with _step(result, "prepaid_renewals"):
            result.prepaid_renewals = produce_renewals(
                conn, clock=clock, tz=tz, checkpoint=checkpoint, heartbeat=heartbeat
            )
        # the per-account passes look at every prepaid account once per business date and
        # otherwise only at the accounts whose money or products changed (#292)
        review = account_review.begin(conn, clock.now().astimezone(tz).date())
        result.reviewed = None if review.full else len(review.marks)
        with _step(result, "lifecycle"):
            process_lifecycle(
                conn,
                clock=clock,
                tz=tz,
                checkpoint=checkpoint,
                heartbeat=heartbeat,
                accounts=review.accounts,
            )
        with _step(result, "prepaid_commands"):
            result.prepaid_commands = process_commands(
                conn, clock=clock, tz=tz, checkpoint=checkpoint, heartbeat=heartbeat
            )
        with _step(result, "entitlements"):
            observe_entitlements(
                conn,
                clock=clock,
                tz=tz,
                checkpoint=checkpoint,
                heartbeat=heartbeat,
                accounts=review.accounts,
            )
        # after billing and payments, before the notifications that tell the steps
        with _step(result, "dunning"):
            result.dunning = process_dunning(
                conn,
                clock=clock,
                tz=tz,
                full=review.full,
                checkpoint=checkpoint,
                heartbeat=heartbeat,
            )
        with _step(result, "notifications"):
            process_notifications(
                conn,
                clock=clock,
                tz=tz,
                checkpoint=checkpoint,
                heartbeat=heartbeat,
                accounts=review.accounts,
            )
        if checkpoint is None or not checkpoint():  # a stopped pass is evaluated again
            account_review.finish(conn, review)
        with _step(result, "deliveries"):
            sent = deliver.process(conn, clock=clock, checkpoint=checkpoint, heartbeat=heartbeat)
            result.deliveries = len(sent.delivered) + len(sent.retrying) + len(sent.failed)
        with _step(result, "housekeeping"):
            result.housekeeping = housekeep(
                conn, clock=clock, tz=tz, checkpoint=checkpoint, heartbeat=heartbeat
            )
    except Stopped as stopped:
        log.info("%s", stopped)
        result.stopped = True
    return result

"""The full prepaid review across the drainers (#783).

On the full sweep of a business date (app/repository/account_review.py) the lifecycle and
entitlement passes find the accounts where they can change something in a few set-based
statements (#404). The coordinator then puts those accounts in review_queue and drains
the queue itself, as it drains a billing run (#782); the billing workers of the pool
(app/worker/pool.py) claim from the same queue once no billing account is claimable. Each
account is one transaction: the claim (a DELETE whose row stays locked until commit), the
account's lock and the pass's per-account code. A crashed drainer's account rolls back
into the queue, so no account is evaluated twice and none is skipped. The coordinator
waits for the pass's queue to empty before the wake-up goes on, so lifecycle is complete
before the prepaid commands and entitlements before dunning, as before.

A tick that evaluates only the marked accounts keeps the in-process loop: a few accounts.
docs/decisions/worker.md "Parallel billing run and prepaid review".
"""

import logging
import time
from collections.abc import Callable
from typing import Any, NamedTuple
from uuid import UUID
from zoneinfo import ZoneInfo

import psycopg

from app import tracing
from app.clock import Clock
from app.repository import review_queue
from app.worker.process import Checkpoint, Heartbeat

log = logging.getLogger("app.worker")

# How long the coordinator waits between looks at a pass whose queued accounts are all
# claimed by the pool (a crashed billing worker's account comes back to the queue).
IDLE_SECONDS = 1.0


class Pass(NamedTuple):
    """A per-account pass of the full review: its name (the enum review_pass), the code
    for one account in the caller's transaction (it locks the account; returns the
    products it acted on) and the read of its settings, once per generation."""

    name: str
    account: Callable[[psycopg.Connection, UUID, Any, Clock, ZoneInfo], list[UUID]]
    settings: Callable[[psycopg.Connection], Any]


class ReviewDrain:
    """A drainer of one pass's queue: each step() claims the next queued account and runs
    the pass on it in one transaction. `known`: the generation the caller enqueued and the
    settings it read for it, so the coordinator reads them once per pass (#305)."""

    def __init__(
        self,
        conn: psycopg.Connection,
        review_pass: Pass,
        *,
        clock: Clock,
        tz: ZoneInfo,
        on_account: Heartbeat | None = None,
        known: tuple[int, Any] | None = None,
    ) -> None:
        self.conn, self.review_pass, self.clock, self.tz = conn, review_pass, clock, tz
        self.on_account = on_account
        self.generation: int | None = known[0] if known is not None else None
        self.settings: Any = known[1] if known is not None else None
        self.last: UUID | None = None  # the previous claim: the keyset of the next one
        self.acted: list[UUID] = []
        self.processed = 0
        self.longest = 0.0  # seconds, the slowest account

    def step(self) -> bool:
        """Claim and evaluate the next account; False when none is claimable (the queue
        is empty or its rows are all claimed by open transactions)."""
        started = time.monotonic()
        conn, name = self.conn, self.review_pass.name
        with conn.transaction():
            claimed = review_queue.claim(conn, name, self.last)
            if claimed is None:
                return False
            account_id, generation = claimed
            self.last = account_id
            if generation != self.generation:  # once per generation (#305's once per pass)
                self.generation, self.settings = generation, self.review_pass.settings(conn)
            with tracing.root("review account", {"bss.pass": name}):
                self.acted += self.review_pass.account(
                    conn, account_id, self.settings, self.clock, self.tz
                )
        self.processed += 1
        self.longest = max(self.longest, time.monotonic() - started)
        if self.on_account is not None:
            self.on_account()
        return True

    def report(self, who: str) -> None:
        """The drainer's share of the pass, for the log: its accounts and its slowest."""
        if self.processed:
            log.info(
                "%s reviewed %d accounts of the %s pass (generation %s), the slowest in %.3f s",
                who,
                self.processed,
                self.review_pass.name,
                self.generation,
                self.longest,
            )


def full_pass(
    conn: psycopg.Connection,
    review_pass: Pass,
    accounts: list[UUID],
    *,
    settings: Any,
    clock: Clock,
    tz: ZoneInfo,
    checkpoint: Checkpoint | None = None,
    heartbeat: Heartbeat | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> list[UUID]:
    """The coordinator's full pass: queue the found `accounts` (read with `settings`),
    drain the queue with the pool and wait until it is empty; the products this process
    acted on (all of them when no billing worker helped). A checkpoint that says stop
    ends the pass between accounts and leaves the rest queued: the review records no
    sweep, so the next tick reviews again, and a billing worker may evaluate them
    meanwhile, which changes nothing a second evaluation would not."""
    with conn.transaction():
        generation = review_queue.enqueue(conn, review_pass.name, accounts)
    drain = ReviewDrain(
        conn, review_pass, clock=clock, tz=tz, on_account=heartbeat, known=(generation, settings)
    )
    while not (checkpoint is not None and checkpoint()):
        if drain.step():
            continue
        if not review_queue.left(conn, review_pass.name):
            break
        if heartbeat is not None:  # the pool holds the last accounts
            heartbeat()
        sleep(IDLE_SECONDS)
    drain.report("the coordinator")
    return drain.acted

"""What starting the billing run of a date does (docs/archive/stage4-design.md, section 2).

The caller is the worker, on its own connection (db.py). Ownership comes first: if another
live worker holds the lock, RunInProgress - before anything is read. With the lock held,
the run's row decides:

    none        insert a running run                      -> Started("new")
    completed   nothing to do                             -> AlreadyCompleted
    failed      reopen it: attempt + 1, failure cleared   -> Started("reopened")
    running     its owner is gone (we hold the lock):     -> Started("takenOver")
                take it over, attempt + 1, trigger kept,
                started_at = now (the attempt's start)

Every start counts the run's members into member_count in the same transaction (#284),
and puts the accounts to process into billing_run_queue (#782): the members without an ok
outcome, or for a retry's reopen the accounts it retries (`only`) besides any still
queued. A takeover always queues every member not ok, even for a retry (#782). The run's FOR
UPDATE lock means no account transaction is in flight while the queue is filled, so an
account just committed ok is never queued again. Every drainer (the coordinator itself,
and the pool's billing workers) then claims from the queue (app/worker/process.py).

A takeover is safe because bill_account is idempotent and writes one account per
transaction; the per-account outcome rows (slice b2) keep ok accounts untouched.
"""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal
from uuid import UUID

import psycopg

from app.repository import billing
from app.repository._sql import Row
from app.worker import db


class RunInProgress(Exception):
    """Another live worker owns billing; back off."""


@dataclass(frozen=True)
class Started:
    run: Row
    how: Literal["new", "reopened", "takenOver"]


@dataclass(frozen=True)
class AlreadyCompleted:
    run: Row


def ensure_ownership(conn: psycopg.Connection) -> None:
    if not db.holds_ownership(conn) and not db.acquire_ownership(conn):
        raise RunInProgress("another worker owns billing")


def start_run(
    conn: psycopg.Connection,
    run_date: date,
    *,
    now: datetime,
    trigger: str,
    tz: str | None = None,
    only: list[UUID] | None = None,
) -> Started | AlreadyCompleted:
    ensure_ownership(conn)  # before anything is read
    how: Literal["new", "reopened", "takenOver"]
    with conn.transaction():
        run = billing.lock_run(conn, run_date)
        if run is None:
            run = billing.insert_run(conn, run_date, now=now, trigger=trigger)
            how = "new"
        elif run["status"] == "completed":
            return AlreadyCompleted(run)
        elif run["status"] == "failed":
            billing.reopen_run(conn, run["id"], now=now, trigger=trigger)
            how = "reopened"
        else:
            # running, and we hold the lock: whoever started it is gone
            billing.take_over_run(conn, run["id"], now=now)
            how = "takenOver"
        if only is not None and how == "reopened":
            billing.enqueue_accounts(conn, run["id"], only)
        else:  # a takeover processes every account not ok, whatever the caller retries
            billing.enqueue_members(conn, run["id"], run_date, tz)
        return Started(billing.count_members(conn, run["id"], tz), how)

"""Billing runs, applied customer billing rates and customer bills (TMF678).

Only the billing run writes ABRs. The `load_*` / `write_*` functions at the end map rows
to and from the billing core's dataclasses (app/billing/model.py); the core never sees a
row.
"""

import weakref
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid5
from zoneinfo import ZoneInfo

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb
from psycopg.types.range import Range

from app.billing import settlement
from app.billing.model import (
    Account,
    AppliedTax,
    Commitment,
    DateRange,
    Discount,
    Exemption,
    NewAbr,
    NewBill,
    OfferingChange,
    Price,
    Product,
    StoredAbr,
    StoredBill,
    Tax,
)
from app.config import settings
from app.repository._sql import Row, fetch_all, fetch_one, money, returning, select_page


class RunNotComplete(Exception):
    """A run cannot be completed: some member account has no ok outcome. `gaps` counts
    them by 'failed', 'blocked' and 'missing' (outcome_gaps)."""

    def __init__(self, message: str, gaps: dict[str, int]) -> None:
        super().__init__(message)
        self.gaps = gaps


# --- billing runs: the rows only. Whether a run is started, reopened, taken over or left
# alone is decided by the worker (app/worker/runs.py), which holds the ownership lock. ---


def insert_run(conn: psycopg.Connection, run_date: date, *, now: datetime, trigger: str) -> Row:
    """A new running run for `run_date` (UNIQUE: UniqueViolation if one exists)."""
    return returning(
        conn,
        """
        INSERT INTO billing_run (run_date, status, started_at, trigger)
        VALUES (%s, 'running', %s, %s) RETURNING *
        """,
        (run_date, now, trigger),
    )


def lock_run(conn: psycopg.Connection, run_date: date) -> Row | None:
    """The run of `run_date`, locked until the transaction ends, or None."""
    return fetch_one(
        conn,
        "SELECT * FROM billing_run WHERE kind = 'daily' AND run_date = %s FOR UPDATE",
        (run_date,),
    )


def reopen_run(conn: psycopg.Connection, run_id: UUID, *, now: datetime, trigger: str) -> Row:
    """A failed run running again: attempt + 1, the failure cleared."""
    run = fetch_one(
        conn,
        """
        UPDATE billing_run
           SET status = 'running', attempt = attempt + 1, trigger = %s, started_at = %s,
               finished_at = NULL, error = NULL, failure_kind = NULL, updated_at = now()
         WHERE kind = 'daily' AND id = %s AND status = 'failed'
        RETURNING *
        """,
        (trigger, now, run_id),
    )
    if run is None:
        raise LookupError(f"no failed billing run {run_id}")
    return run


def take_over_run(conn: psycopg.Connection, run_id: UUID, *, now: datetime) -> Row:
    """A running run whose owner is gone, continued by a new one: attempt + 1, its trigger
    kept, started_at = now - the start of this attempt, as on a reopen, so /billing-status
    counts the 2 h grace from the takeover (doc-findings #7)."""
    run = fetch_one(
        conn,
        """
        UPDATE billing_run SET attempt = attempt + 1, started_at = %s, heartbeat_at = %s,
               updated_at = now()
         WHERE kind = 'daily' AND id = %s AND status = 'running'
        RETURNING *
        """,
        (now, now, run_id),
    )
    if run is None:
        raise LookupError(f"no running billing run {run_id}")
    return run


def count_members(conn: psycopg.Connection, run_id: UUID, tz: str | None = None) -> Row:
    """Store a daily run's member count: the accounts opened before 00:00 of its date in
    BILLING_TZ (opened_at is the injected clock's, migration 0004). start_run calls it in
    the transaction that creates, reopens or takes over the run (#284)."""
    return returning(
        conn,
        """
        UPDATE billing_run SET member_count =
               (SELECT count(*) FROM billing_account a
                 WHERE a.opened_at < (billing_run.run_date::timestamp AT TIME ZONE %(tz)s))
         WHERE kind = 'daily' AND id = %(id)s
        RETURNING *
        """,
        {"id": run_id, "tz": tz or settings.billing_tz},
    )


def _end_run(
    conn: psycopg.Connection,
    run_id: UUID,
    status: str,
    now: datetime,
    error: str | None,
    failure_kind: str | None,
) -> Row:
    run = fetch_one(
        conn,
        """
        UPDATE billing_run SET status = %s, finished_at = %s, error = %s, failure_kind = %s
        WHERE kind = 'daily' AND id = %s AND status = 'running' RETURNING *
        """,
        (status, now, error, failure_kind, run_id),
    )
    if run is None:
        raise LookupError(f"no running billing run {run_id}")
    return run


def finish_run(
    conn: psycopg.Connection, run_id: UUID, *, now: datetime, tz: str | None = None
) -> Row:
    """Mark a running run completed - only when every member account has an ok outcome.
    The check reads the outcome rows, not the stored counts (#284): it is the "completed
    means every member is ok" rule, and RunNotComplete says what is missing."""
    run = fetch_one(conn, "SELECT * FROM billing_run WHERE id = %s FOR UPDATE", (run_id,))
    if run is None or run["kind"] != "daily" or run["status"] != "running":
        raise LookupError(f"no running billing run {run_id}")
    gaps = outcome_gaps(conn, run_id, run["run_date"], tz)
    if gaps:
        detail = ", ".join(f"{n} {status}" for status, n in sorted(gaps.items()))
        raise RunNotComplete(f"billing run {run['run_date']} has accounts not ok: {detail}", gaps)
    return _end_run(conn, run_id, "completed", now, None, None)


def fail_run(
    conn: psycopg.Connection,
    run_id: UUID,
    *,
    now: datetime,
    error: str,
    failure_kind: str = "run",
) -> Row:
    """'run': the run itself failed, the worker does not move past its date; 'accounts':
    some account failed or is blocked, later dates go ahead (migration 0004)."""
    return _end_run(conn, run_id, "failed", now, error, failure_kind)


def get_run(conn: psycopg.Connection, run_date: date) -> Row | None:
    return fetch_one(
        conn, "SELECT * FROM billing_run WHERE kind = 'daily' AND run_date = %s", (run_date,)
    )


def get_run_by_id(conn: psycopg.Connection, run_id: UUID) -> Row | None:
    return fetch_one(conn, "SELECT * FROM billing_run WHERE id = %s", (run_id,))


def get_daily_run_by_id(conn: psycopg.Connection, run_id: UUID) -> Row | None:
    return fetch_one(conn, "SELECT * FROM billing_run WHERE kind = 'daily' AND id = %s", (run_id,))


def run_payment_due_dates(conn: psycopg.Connection, run_ids: list[UUID]) -> dict[UUID, date]:
    """Stored terms of the bills issued on each run's own date, for a page of cycles. The
    runs are named on both sides of the join: with the bills' side alone the planner hashed
    every billing_run row, prepaid command runs included (#333, 145 -> 43 ms for 20 runs
    of 100k accounts; what is left is reading their bills)."""
    if not run_ids:
        return {}
    rows = fetch_all(
        conn,
        "SELECT b.billing_run_id, max(b.payment_due_date) AS due FROM customer_bill b"
        " JOIN billing_run r ON r.id = b.billing_run_id"
        " WHERE b.billing_run_id = ANY(%(ids)s) AND r.id = ANY(%(ids)s)"
        " AND b.bill_date = r.run_date"
        " GROUP BY b.billing_run_id",
        {"ids": run_ids},
    )
    return {row["billing_run_id"]: row["due"] for row in rows}


def held_back_by(conn: psycopg.Connection) -> Row | None:
    """The earliest run that failed as a whole (failure_kind 'run'), or None. No later
    date is billed until it succeeds."""
    return fetch_one(
        conn,
        "SELECT * FROM billing_run WHERE kind = 'daily' AND status = 'failed'"
        " AND failure_kind = 'run'"
        " ORDER BY run_date LIMIT 1",
    )


def unfinished_run(conn: psycopg.Connection) -> Row | None:
    """The earliest run still running - left by a worker that was killed or stopped; its
    new owner takes it over."""
    return fetch_one(
        conn,
        "SELECT * FROM billing_run WHERE kind = 'daily' AND status = 'running'"
        " ORDER BY run_date LIMIT 1",
    )


def failed_account_runs(conn: psycopg.Connection) -> list[Row]:
    """Runs that failed because of accounts (failure_kind 'accounts'), oldest first."""
    return fetch_all(
        conn,
        "SELECT * FROM billing_run WHERE kind = 'daily' AND status = 'failed'"
        " AND failure_kind = 'accounts'"
        " ORDER BY run_date",
    )


def latest_run_date(conn: psycopg.Connection) -> date | None:
    row = fetch_one(conn, "SELECT max(run_date) AS latest FROM billing_run WHERE kind = 'daily'")
    return row["latest"] if row else None


# The stored counts only (#284): reading the runs costs the same at 1k or 100k accounts.
_RUN_VIEW = """
    SELECT r.*, r.member_count AS total, r.ok_count AS ok, r.failed_count AS failed,
           r.blocked_count AS blocked, r.run_date = l.latest AS is_latest
      FROM billing_run r
     CROSS JOIN (SELECT max(run_date) AS latest FROM billing_run WHERE kind = 'daily') l
"""


def page_runs(conn: psycopg.Connection, *, offset: int, limit: int) -> tuple[list[Row], bool]:
    """Runs newest first, each with its stored member and outcome counts and whether it is
    the latest."""
    rows = fetch_all(
        conn,
        _RUN_VIEW
        + " WHERE r.kind = 'daily' ORDER BY r.run_date DESC OFFSET %(offset)s LIMIT %(limit)s",
        {"offset": offset, "limit": limit + 1},
    )
    return rows[:limit], len(rows) > limit


def run_view(conn: psycopg.Connection, run_id: UUID) -> Row | None:
    return fetch_one(conn, _RUN_VIEW + " WHERE r.kind = 'daily' AND r.id = %(id)s", {"id": run_id})


def forget_member(conn: psycopg.Connection, account_id: UUID, tz: str | None = None) -> None:
    """A billing account is being deleted (only one without history, so no completed run
    covers it): one member less in every daily run it is a member of. In the deleting
    transaction, which holds the account FOR UPDATE - the same order (account, then run)
    as the worker's outcome writes; a start_run counting concurrently either sees the
    delete committed or is followed by this decrement (#284)."""
    conn.execute(
        """
        UPDATE billing_run r SET member_count = member_count - 1
          FROM billing_account a
         WHERE a.id = %(account)s AND r.kind = 'daily'
           AND a.opened_at < (r.run_date::timestamp AT TIME ZONE %(tz)s)
        """,
        {"account": account_id, "tz": tz or settings.billing_tz},
    )


def run_charges(conn: psycopg.Connection, run_ids: list[UUID]) -> dict[UUID, list[Row]]:
    """The ABRs each run wrote: count and sum with taxes per currency (refunds are
    negative)."""
    rows = fetch_all(
        conn,
        """
        SELECT billing_run_id, currency, count(*) AS n, sum(amount + tax_amount) AS amount
          FROM applied_customer_billing_rate WHERE billing_run_id = ANY(%s)
         GROUP BY 1, 2 ORDER BY 1, 2
        """,
        (run_ids,),
    )
    result: dict[UUID, list[Row]] = {run_id: [] for run_id in run_ids}
    for row in rows:
        result[row["billing_run_id"]].append(row)
    return result


_OUTCOMES = """
    SELECT o.*, a.name AS account_name, w.run_date AS waits_for_date
      FROM billing_run_account o
      JOIN billing_account a ON a.id = o.billing_account_id
      LEFT JOIN billing_run w ON w.id = o.waits_for_run_id
     WHERE o.run_id = %(run)s
     ORDER BY o.billing_account_id OFFSET %(offset)s LIMIT %(limit)s
"""
# The status compared as the enum, in its own statement: a failed/blocked page then reads
# the partial index billing_run_account_unresolved, not every outcome of the run through
# the primary key (#333: a failed page 31-75 -> 1-2 ms on a 100k-account run, an ok page
# at offset 5000 684 -> 31 ms).
_OUTCOMES_OF_STATUS = """
    SELECT o.*, a.name AS account_name, w.run_date AS waits_for_date
      FROM billing_run_account o
      JOIN billing_account a ON a.id = o.billing_account_id
      LEFT JOIN billing_run w ON w.id = o.waits_for_run_id
     WHERE o.run_id = %(run)s AND o.status = %(status)s::billing_run_account_status
     ORDER BY o.billing_account_id OFFSET %(offset)s LIMIT %(limit)s
"""


def page_run_outcomes(
    conn: psycopg.Connection, run_id: UUID, *, status: str | None, offset: int, limit: int
) -> tuple[list[Row], bool]:
    """A run's per-account outcomes (optionally of one status), with the account's name
    and the date a blocked row waits for; in account id order."""
    params = {"run": run_id, "status": status, "offset": offset, "limit": limit + 1}
    rows = fetch_all(conn, _OUTCOMES_OF_STATUS if status else _OUTCOMES, params)
    return rows[:limit], len(rows) > limit


# --- per-(run, account) outcomes (billing_run_account, migration 0004) ---


def run_members(conn: psycopg.Connection, run_date: date, tz: str | None = None) -> list[UUID]:
    """The accounts a run covers: opened before 00:00 of its date in BILLING_TZ (opened_at
    is the injected clock's, migration 0004), any state, in id order."""
    rows = fetch_all(
        conn,
        """
        SELECT id FROM billing_account
         WHERE opened_at < (%(day)s::date::timestamp AT TIME ZONE %(tz)s)
         ORDER BY id
        """,
        {"day": run_date, "tz": tz or settings.billing_tz},
    )
    return [row["id"] for row in rows]


def run_member_total(conn: psycopg.Connection, run_date: date, tz: str | None = None) -> int:
    """How many accounts run_members lists, counted in the database (#333)."""
    row = fetch_one(
        conn,
        """
        SELECT count(*) AS n FROM billing_account
         WHERE opened_at < (%(day)s::date::timestamp AT TIME ZONE %(tz)s)
        """,
        {"day": run_date, "tz": tz or settings.billing_tz},
    )
    return row["n"] if row else 0


def outcome_gaps(
    conn: psycopg.Connection, run_id: UUID, run_date: date, tz: str | None = None
) -> dict[str, int]:
    """Member accounts of the run without an ok outcome, counted by 'failed', 'blocked' and
    'missing' (no row). Empty: every member is ok."""
    rows = fetch_all(
        conn,
        """
        SELECT coalesce(o.status::text, 'missing') AS status, count(*) AS n
          FROM billing_account a
          LEFT JOIN billing_run_account o
                 ON o.run_id = %(run)s AND o.billing_account_id = a.id
         WHERE a.opened_at < (%(day)s::date::timestamp AT TIME ZONE %(tz)s)
           AND (o.status IS NULL OR o.status <> 'ok')
         GROUP BY 1
        """,
        {"run": run_id, "day": run_date, "tz": tz or settings.billing_tz},
    )
    return {row["status"]: row["n"] for row in rows}


def outcomes(conn: psycopg.Connection, run_id: UUID) -> dict[UUID, Row]:
    rows = fetch_all(conn, "SELECT * FROM billing_run_account WHERE run_id = %s", (run_id,))
    return {row["billing_account_id"]: row for row in rows}


def record_outcome(
    conn: psycopg.Connection,
    run_id: UUID,
    account_id: UUID,
    status: str,
    *,
    now: datetime,
    error: str | None = None,
    waits_for: UUID | None = None,
) -> Row:
    """The account's outcome in this run; a second outcome replaces the first and counts an
    attempt. One statement also moves the run's stored counts (the old status down, the
    new one up) and its heartbeat: one billing_run write per account (#284). The caller
    holds the account's lock, so the old status cannot change underneath."""
    return returning(
        conn,
        """
        WITH old AS (
            SELECT status FROM billing_run_account
             WHERE run_id = %(run)s AND billing_account_id = %(account)s
        ), outcome AS (
            INSERT INTO billing_run_account
                (run_id, billing_account_id, status, error, waits_for_run_id, finished_at)
            VALUES (%(run)s, %(account)s, %(status)s, %(error)s, %(waits)s, %(now)s)
            ON CONFLICT (run_id, billing_account_id) DO UPDATE
                SET status = EXCLUDED.status, error = EXCLUDED.error,
                    waits_for_run_id = EXCLUDED.waits_for_run_id,
                    attempts = billing_run_account.attempts + 1,
                    finished_at = EXCLUDED.finished_at, updated_at = now()
            RETURNING *
        ), run AS (
            UPDATE billing_run SET
                   heartbeat_at = %(now)s,
                   ok_count = ok_count + (%(status)s = 'ok')::int
                       - coalesce((SELECT status = 'ok' FROM old), false)::int,
                   failed_count = failed_count + (%(status)s = 'failed')::int
                       - coalesce((SELECT status = 'failed' FROM old), false)::int,
                   blocked_count = blocked_count + (%(status)s = 'blocked')::int
                       - coalesce((SELECT status = 'blocked' FROM old), false)::int
             WHERE id = %(run)s
        )
        SELECT * FROM outcome
        """,
        {
            "run": run_id,
            "account": account_id,
            "status": status,
            "error": error,
            "waits": waits_for,
            "now": now,
        },
    )


def earliest_failures_before(conn: psycopg.Connection, run_date: date) -> dict[UUID, Row]:
    """Each account's earliest failed run before `run_date` (its unresolved failure), for
    every account that has one: one query per run, not one per account (#283). A blocked
    row always waits for it. Only the worker writes outcomes, one run at a time, so the
    answer holds for the whole run (its own outcomes are on `run_date`, never before)."""
    rows = fetch_all(
        conn,
        """
        SELECT DISTINCT ON (o.billing_account_id) o.billing_account_id, o.run_id, r.run_date
          FROM billing_run_account o JOIN billing_run r ON r.id = o.run_id
         WHERE r.kind = 'daily' AND o.status = 'failed' AND r.run_date < %s
         ORDER BY o.billing_account_id, r.run_date
        """,
        (run_date,),
    )
    return {row["billing_account_id"]: row for row in rows}


def failed_accounts(conn: psycopg.Connection, run_id: UUID) -> list[UUID]:
    rows = fetch_all(
        conn,
        "SELECT billing_account_id FROM billing_run_account"
        " WHERE run_id = %s AND status = 'failed' ORDER BY billing_account_id",
        (run_id,),
    )
    return [row["billing_account_id"] for row in rows]


def blocked_dates_after(conn: psycopg.Connection, account_id: UUID, run_date: date) -> list[date]:
    """The later run dates on which the account is blocked, in order."""
    rows = fetch_all(
        conn,
        """
        SELECT r.run_date FROM billing_run_account o JOIN billing_run r ON r.id = o.run_id
         WHERE r.kind = 'daily' AND o.billing_account_id = %s
           AND o.status = 'blocked' AND r.run_date > %s
         ORDER BY r.run_date
        """,
        (account_id, run_date),
    )
    return [row["run_date"] for row in rows]


def retarget_blocked(
    conn: psycopg.Connection, account_id: UUID, after: date, waits_for: UUID
) -> None:
    """The account's blocked rows after `after` now wait for `waits_for` (a catch-up that
    stopped at a later failure)."""
    conn.execute(
        """
        UPDATE billing_run_account o SET waits_for_run_id = %s, updated_at = now()
          FROM billing_run r
         WHERE r.kind = 'daily' AND r.id = o.run_id AND o.billing_account_id = %s
           AND o.status = 'blocked' AND r.run_date > %s
        """,
        (waits_for, account_id, after),
    )


# The name a oneTime rate (a transfer fee) bills under: it has no product or offering.
FEE_NAME = "Transfer fee"


def insert_abr(
    conn: psycopg.Connection,
    *,
    product_id: UUID | None,
    billing_account_id: UUID,
    charge_type: str,
    amount: Decimal,
    currency: str,
    period: Range,
    billing_run_id: UUID,
    applied_at: datetime,
    refunds_rate_id: UUID | None = None,
    customer_bill_id: UUID | None = None,
    taxes: tuple[AppliedTax, ...] = (),
    product_offering_id: UUID | None = None,
    balance_action_id: UUID | None = None,
    one_time_price_id: UUID | None = None,
    charge_name: str | None = None,
    usage_command_id: UUID | None = None,
    discount_price_id: UUID | None = None,
    discount_amount: Decimal = Decimal(0),
    percent_discount_price_id: UUID | None = None,
    percent_discount_amount: Decimal = Decimal(0),
) -> Row:
    """Insert an applied customer billing rate; `applied_at` (TMF678 date) is the injected
    clock of the run's attempt. Overlaps are rejected by the database (EXCLUDE
    constraint) - note that ON CONFLICT with a target cannot catch those. Tax lines are
    written only when there are some (tests insert ABRs into schemas before 0025), the
    offering only when given (else, from 0027, a trigger takes the product's on the
    period's first day), the balance action only when given (a oneTime transfer fee, from
    0047, which has no product)."""
    columns = {
        "product_id": product_id,
        "billing_account_id": billing_account_id,
        "charge_type": charge_type,
        "amount": money(amount),
        "currency": currency,
        "period": period,
        "billing_run_id": billing_run_id,
        "applied_at": applied_at,
        "refunds_rate_id": refunds_rate_id,
        "customer_bill_id": customer_bill_id,
    }
    if product_offering_id is not None:
        columns["product_offering_id"] = product_offering_id
    if balance_action_id is not None:
        columns["balance_action_id"] = balance_action_id
    if one_time_price_id is not None:  # a product fee, from 0055
        columns["one_time_price_id"] = one_time_price_id
        columns["charge_name"] = charge_name
    if usage_command_id is not None:  # rated pay-as-you-go usage, from 0059
        columns["usage_command_id"] = usage_command_id
    if discount_price_id is not None:  # a multi-line discount, from 0082
        columns["discount_price_id"] = discount_price_id
        columns["discount_amount"] = money(discount_amount)
    if percent_discount_price_id is not None:  # a percentage discount, from 0105
        columns["percent_discount_price_id"] = percent_discount_price_id
        columns["percent_discount_amount"] = money(percent_discount_amount)
    row = returning(
        conn,
        sql.SQL("INSERT INTO applied_customer_billing_rate ({}) VALUES ({}) RETURNING *").format(
            sql.SQL(", ").join(map(sql.Identifier, columns)),
            sql.SQL(", ").join([sql.Placeholder()] * len(columns)),
        ),
        tuple(columns.values()),
    )
    if not taxes:
        return row
    return returning(
        conn,
        "UPDATE applied_customer_billing_rate SET applied_tax = %s, tax_amount = %s"
        " WHERE id = %s RETURNING *",
        (
            _jsonb(
                [
                    {"taxCategory": t.category, "taxRate": t.rate, "taxAmount": t.amount}
                    | ({"jurisdiction": t.jurisdiction} if t.jurisdiction else {})
                    for t in taxes
                ]
            ),
            money(sum((t.amount for t in taxes), Decimal("0.00"))),
            row["id"],
        ),
    )


def _jsonb(value: Any) -> Jsonb:
    from app.api import tmfjson  # lazily: importing app.api loads every API module

    return Jsonb(value, dumps=tmfjson.dumps)


def applied_taxes(row: Row) -> tuple[AppliedTax, ...]:
    """An ABR row's tax lines (none before 0025)."""
    return tuple(
        AppliedTax(
            t["taxCategory"], Decimal(t["taxRate"]), Decimal(t["taxAmount"]), t.get("jurisdiction")
        )
        for t in row.get("applied_tax") or ()
    )


APPLIED_TAX_NAMESPACE = UUID("3b7e2c91-6d4f-5a08-b1e5-7c9a2f4d8e63")


def applied_tax_id(rate_id: UUID, position: int) -> str:
    """A tax line's TMF678 id: derived from its rate and its 0-based position in the rate's
    applied_tax array, which is written once with the rate and never changes, so the id is
    the same on every read and for rates booked before ids were shown (#554)."""
    return str(uuid5(APPLIED_TAX_NAMESPACE, f"{rate_id}:{position}"))


def abr_total(row: Row) -> Decimal:
    """What an ABR row adds to the account's debt: its amount with its taxes."""
    return row["amount"] + row.get("tax_amount", Decimal("0.00"))


def list_abrs(
    conn: psycopg.Connection, *, product_id: UUID, period: Range | None = None
) -> list[Row]:
    """ABRs of a product, optionally only those whose period overlaps `period`."""
    if period is None:
        return fetch_all(
            conn,
            """
            SELECT * FROM applied_customer_billing_rate
            WHERE product_id = %s ORDER BY lower(period), charge_type
            """,
            (product_id,),
        )
    return fetch_all(
        conn,
        """
        SELECT * FROM applied_customer_billing_rate
        WHERE product_id = %s AND period && %s::daterange
        ORDER BY lower(period), charge_type
        """,
        (product_id, period),
    )


def insert_bill(
    conn: psycopg.Connection,
    *,
    billing_account_id: UUID,
    currency: str,
    bill_period: Range,
    bill_date: date,
    amount_due: Decimal,
    billing_run_id: UUID,
    payment_due_date: date,
    state: str = "new",
    run_type: str = "onCycle",
) -> Row:
    """The category follows from the amount: a negative bill is a credit note."""
    return returning(
        conn,
        """
        INSERT INTO customer_bill
            (billing_account_id, currency, bill_period, bill_date, state, amount_due,
             billing_run_id, payment_due_date, category, run_type)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *
        """,
        (
            billing_account_id,
            currency,
            bill_period,
            bill_date,
            state,
            money(amount_due),
            billing_run_id,
            payment_due_date,
            "creditNote" if amount_due < 0 else "normal",
            run_type,
        ),
    )


def account_balance(conn: psycopg.Connection, billing_account_id: UUID) -> Decimal:
    """Payments received minus everything charged, taxes included. Refund ABRs (and their
    taxes) are stored negative, so subtracting the sum of all ABRs already credits them.
    Positive = customer in credit.

    There is deliberately no balance column: it is always computed.
    """
    row = fetch_one(conn, f"SELECT {PAYMENTS_LESS_CHARGES} AS balance", {"id": billing_account_id})
    assert row is not None
    if not has_balance_ledger(conn):
        return row["balance"]
    return (
        row["balance"]
        + conn.execute(BALANCE_ACTION_LEDGER, {"id": billing_account_id}).fetchone()[0]
    )


def account_balances(conn: psycopg.Connection, ids: list[UUID]) -> dict[UUID, Decimal]:
    """account_balance for a page of accounts in one statement (#285): the same sums,
    evaluated per account."""
    if not ids:
        return {}
    ledger = (
        " + (" + BALANCE_ACTION_LEDGER.replace("%(id)s", "a.id") + ")"
        if has_balance_ledger(conn)
        else ""
    )
    # the module's own fixed SQL fragments, no input
    payments = PAYMENTS_LESS_CHARGES.replace("%(id)s", "a.id")
    query = f"SELECT a.id, ({payments}){ledger} FROM unnest(%s::uuid[]) AS a(id)"  # noqa: S608 - fixed SQL
    return {uid: balance for uid, balance in conn.execute(query, (list(set(ids)),))}


# Ledger L before balance actions: done payments less tax-inclusive ABRs and payouts.
PAYMENTS_LESS_CHARGES = """
    (SELECT coalesce(sum(amount), 0) FROM payment
     WHERE billing_account_id = %(id)s AND status = 'done')
  - (SELECT coalesce(sum(amount + tax_amount), 0) FROM applied_customer_billing_rate
     WHERE billing_account_id = %(id)s)
  - (SELECT coalesce(sum(amount), 0) FROM refund
     WHERE billing_account_id = %(id)s)
"""
# Ledger L entries of balance actions (0045): signed adjustments (also once cancelled, with
# their compensating reversal), reversals, and completed transfers in and out. A top-up's
# ledger entry is its payment; reservations hold funds without changing L.
BALANCE_ACTION_LEDGER = """
    SELECT
        (SELECT coalesce(sum(amount), 0) FROM balance_action WHERE billing_account_id = %(id)s
         AND kind = 'adjustment' AND status IN ('completed', 'cancelled'))
      + (SELECT coalesce(sum(amount), 0) FROM balance_action_reversal
         WHERE billing_account_id = %(id)s)
      + (SELECT coalesce(sum(amount), 0) FROM balance_action
         WHERE receiver_billing_account_id = %(id)s AND kind = 'transfer' AND status = 'completed')
      - (SELECT coalesce(sum(amount), 0) FROM balance_action
         WHERE billing_account_id = %(id)s AND kind = 'transfer' AND status = 'completed')
"""


def has_balance_ledger(conn: psycopg.Connection) -> bool:
    """Whether the schema has balance actions and their sources (0045); older-schema
    migration tests run these repositories before it. A yes is remembered per connection
    (#305: it was a query per balance read). The tables never go away under a live
    connection. An older schema is asked again each time, so a connection sees a migration
    that adds them at once."""
    if conn in _LEDGER_SEEN:
        return True
    present = conn.execute("SELECT to_regclass('funding_consumption') IS NOT NULL").fetchone()[0]
    if present:
        _LEDGER_SEEN.add(conn)
    return present


# connections that have seen the balance ledger tables (has_balance_ledger)
_LEDGER_SEEN: "weakref.WeakSet[psycopg.Connection]" = weakref.WeakSet()


def get_abr(conn: psycopg.Connection, abr_id: UUID) -> Row | None:
    return fetch_one(conn, "SELECT * FROM applied_customer_billing_rate WHERE id = %s", (abr_id,))


def page_abrs(
    conn: psycopg.Connection, *, where: dict[str, Any], offset: int, limit: int
) -> tuple[list[Row], bool]:
    return select_page(
        conn, "applied_customer_billing_rate", where=where, offset=offset, limit=limit
    )


# The bill's PDF metadata, read with a page of bills: the TMF678 body lists it, and
# the page keeps its statement count (tests/perf/test_list_queries.py). get_bill stays `*`: the
# billing paths call it, also on schemas before 0086 in the migration tests.
PDF_METADATA = (
    "(SELECT octet_length(d.pdf) FROM customer_bill_document d"
    " WHERE d.customer_bill_id = customer_bill.id) AS pdf_size,"
    " (SELECT d.rendered_at FROM customer_bill_document d"
    " WHERE d.customer_bill_id = customer_bill.id) AS pdf_rendered_at"
)


def get_bill(conn: psycopg.Connection, bill_id: UUID) -> Row | None:
    return fetch_one(conn, "SELECT * FROM customer_bill WHERE id = %s", (bill_id,))


def page_bills(
    conn: psycopg.Connection, *, where: dict[str, Any], offset: int, limit: int
) -> tuple[list[Row], bool]:
    """Newest first (#314, decided by the human 2026-11-11)."""
    return select_page(
        conn,
        "customer_bill",
        where=where,
        offset=offset,
        limit=limit,
        newest_first=True,
        extra=sql.SQL(PDF_METADATA),
    )


# --- the billing core's view of one account (rows <-> app/billing/model.py) ---

# A product whose termination order is not visible yet is passed with the status it had
# before that order: a cancellation only ever happens to a product that has not started.
STATUS_BEFORE_TERMINATION = {
    "cancelled": "created",
    "terminated": "active",
    "pendingTerminate": "active",
}


def _date_range(value: Range) -> DateRange:
    return DateRange(value.lower, value.upper)


def _daterange(value: DateRange) -> Range:
    return Range(value.start, value.end, "[)")


def running_run(conn: psycopg.Connection, run_id: UUID) -> Row:
    """A run that is still `running` (run date, the attempt's start), locked against a
    concurrent finish."""
    row = fetch_one(
        conn,
        "SELECT run_date, started_at, status FROM billing_run WHERE kind = 'daily'"
        " AND id = %s FOR SHARE",
        (run_id,),
    )
    if row is None or row["status"] != "running":
        raise LookupError(f"billing run {run_id} is not running")
    return row


def lock_account(conn: psycopg.Connection, account_id: UUID) -> Account | None:
    """The account, locked until the transaction ends (two runs billing the same account
    concurrently would both see it unbilled); None if it does not exist."""
    row = fetch_one(
        conn,
        "SELECT id, currency, bill_cycle_day, details, rating_type FROM billing_account"
        " WHERE id = %s FOR UPDATE",
        (account_id,),
    )
    return None if row is None else core_account(row)


def load_account_row(conn: psycopg.Connection, account_id: UUID) -> Row:
    """The whole billing_account row, locked until the transaction ends: for the worker's
    per-account passes, which need more than the core's Account and used to read the row a
    second time after the lock (#305). LookupError if it does not exist."""
    row = fetch_one(conn, "SELECT * FROM billing_account WHERE id = %s FOR UPDATE", (account_id,))
    if row is None:
        raise LookupError(f"billing account {account_id} does not exist")
    return row


def load_account(conn: psycopg.Connection, account_id: UUID) -> Account:
    """The account, locked until the transaction ends; LookupError if it does not exist."""
    account = lock_account(conn, account_id)
    if account is None:
        raise LookupError(f"billing account {account_id} does not exist")
    return account


def core_account(row: Row) -> Account:
    """A billing_account row as the billing core sees it."""
    return Account(
        id=row["id"],
        currency=row["currency"],
        bill_cycle_day=row["bill_cycle_day"],
        exemptions=exemptions(row["details"]),
        rating_type=row["rating_type"],
    )


def price_taxes(details: dict[str, Any]) -> tuple[Tax, ...]:
    """A price's tax items (TMF620 TaxItem, checked on every write: a category and a rate
    in percent)."""
    return tuple(Tax(t["taxCategory"], Decimal(t["taxRate"])) for t in details.get("tax") or ())


def _instant(period: dict[str, Any] | None, end: str) -> datetime | None:
    value = (period or {}).get(end)
    return None if value is None else datetime.fromisoformat(value)


def exemptions(details: dict[str, Any]) -> tuple[Exemption, ...]:
    """The full exemptions of an account's taxExemption certificates: one per
    taxDefinition with a taxType, valid where the certificate and the definition both
    are. A certificate without a typed definition exempts from nothing."""
    out = []
    for certificate in details.get("taxExemption") or ():
        for definition in certificate.get("taxDefinition") or ():
            if not definition.get("taxType"):
                continue
            starts = [
                s
                for s in (
                    _instant(certificate.get("validFor"), "startDateTime"),
                    _instant(definition.get("validFor"), "startDateTime"),
                )
                if s is not None
            ]
            ends = [
                e
                for e in (
                    _instant(certificate.get("validFor"), "endDateTime"),
                    _instant(definition.get("validFor"), "endDateTime"),
                )
                if e is not None
            ]
            out.append(
                Exemption(
                    definition["taxType"],
                    max(starts) if starts else None,
                    min(ends) if ends else None,
                )
            )
    return tuple(out)


def load_products(
    conn: psycopg.Connection, account_id: UUID, *, visible_before: datetime
) -> tuple[Product, ...]:
    """The account's products as known at `visible_before`: a product exists once the
    order that created it completed before that instant, and its termination (or
    cancellation) counts once the order that set it did. Later orders are invisible.
    Bundle members are never billed: their bundle's prices are (app/ordering/bundles.py)."""
    rows = fetch_all(
        conn,
        """
        SELECT p.id, p.product_offering_id, p.status, p.start_date, p.termination_date,
               p.terminated_by_item_id IS NULL
                   OR coalesce(t.completion_date < %(before)s, false) AS termination_known
        FROM product p
        JOIN product_order_item ci ON ci.id = p.created_by_item_id
        JOIN product_order c ON c.id = ci.product_order_id
        LEFT JOIN product_order_item ti ON ti.id = p.terminated_by_item_id
        LEFT JOIN product_order t ON t.id = ti.product_order_id
        WHERE p.billing_account_id = %(account)s AND c.completion_date < %(before)s
          AND p.bundle_product_id IS NULL
        ORDER BY p.id
        """,
        {"account": account_id, "before": visible_before},
    )
    changes = offering_changes(conn, [row["id"] for row in rows], visible_before=visible_before)
    commitments = load_commitments(conn, [row["id"] for row in rows])
    return tuple(
        Product(
            id=row["id"],
            offering_id=row["product_offering_id"],
            status=row["status"]
            if row["termination_known"]
            else STATUS_BEFORE_TERMINATION.get(row["status"], row["status"]),
            start_date=row["start_date"],
            termination_date=row["termination_date"] if row["termination_known"] else None,
            changes=changes.get(row["id"], ()),
            commitment=commitments.get(row["id"]),
        )
        for row in rows
    )


def load_commitments(conn: psycopg.Connection, product_ids: list[UUID]) -> dict[UUID, Commitment]:
    """The products' commitment terms with their penalty prices (product_term), by product."""
    rows = fetch_all(
        conn,
        """
        SELECT t.product_id, t.commitment, p.id AS price_id, p.product_offering_id, p.amount,
               p.currency, p.valid_for, p.details
        FROM product_term t
        LEFT JOIN product_offering_price p ON p.id = t.penalty_price_id
        WHERE t.product_id = ANY(%s)
        """,
        (list(product_ids),),
    )
    return {
        row["product_id"]: Commitment(
            period=_date_range(row["commitment"]),
            penalty=None
            if row["price_id"] is None
            else Price(
                id=row["price_id"],
                offering_id=row["product_offering_id"],
                amount=row["amount"],
                currency=row["currency"],
                valid_from=row["valid_for"].lower,
                valid_to=row["valid_for"].upper,
                taxes=price_taxes(row["details"]),
            ),
        )
        for row in rows
    }


def offering_changes(
    conn: psycopg.Connection, product_ids: list[UUID], *, visible_before: datetime | None = None
) -> dict[UUID, tuple[OfferingChange, ...]]:
    """The products' offering changes by day; with `visible_before`, only those whose
    order completed before that instant (what a billing run sees)."""
    rows = fetch_all(
        conn,
        """
        SELECT c.product_id, c.change_date, c.product_offering_id
        FROM product_offering_change c
        JOIN product_order_item i ON i.id = c.changed_by_item_id
        JOIN product_order o ON o.id = i.product_order_id
        WHERE c.product_id = ANY(%(ids)s)
          AND (%(before)s::timestamptz IS NULL OR o.completion_date < %(before)s)
        ORDER BY c.product_id, c.change_date
        """,
        {"ids": product_ids, "before": visible_before},
    )
    out: dict[UUID, tuple[OfferingChange, ...]] = {}
    for row in rows:
        change = OfferingChange(row["change_date"], row["product_offering_id"])
        out[row["product_id"]] = (*out.get(row["product_id"], ()), change)
    return out


def core_product(
    row: Row, changes: tuple[OfferingChange, ...] = (), commitment: Commitment | None = None
) -> Product:
    """A product row as the core sees it, termination included (not for billing runs:
    they see only what was known before their date, load_products)."""
    return Product(
        id=row["id"],
        offering_id=row["product_offering_id"],
        status=row["status"],
        start_date=row["start_date"],
        termination_date=row["termination_date"],
        changes=changes,
        commitment=commitment,
    )


def load_fee_prices(
    conn: psycopg.Connection, offering_id: UUID, currency: str, at: datetime
) -> list[tuple[Price, str]]:
    """The oneTime prices of an offering in `currency` valid at `at`, with their names: the
    fees charged with a purchase (docs/decisions/prepaid.md). Zero amounts are not fees."""
    rows = fetch_all(
        conn,
        """
        SELECT id, product_offering_id, coalesce(nullif(name, ''), 'One-time fee') AS name, amount,
               currency, valid_for, details
        FROM product_offering_price
        WHERE product_offering_id = %s AND price_type = 'oneTime' AND currency = %s
          AND amount > 0 AND valid_for @> %s::timestamptz
        ORDER BY created_at, id
        """,
        (offering_id, currency, at),
    )
    return [
        (
            Price(
                id=row["id"],
                offering_id=row["product_offering_id"],
                amount=row["amount"],
                currency=row["currency"],
                valid_from=row["valid_for"].lower,
                valid_to=row["valid_for"].upper,
                taxes=price_taxes(row["details"]),
            ),
            row["name"],
        )
        for row in rows
    ]


def load_usage_prices(
    conn: psycopg.Connection, offering_id: UUID, currency: str, at: datetime
) -> dict[tuple[str, str], tuple[Price, str, int]]:
    """The usage prices of an offering in `currency` valid at `at`, per (kind, zone): the
    price, its name and its block in the record unit (docs/decisions/usage.md)."""
    rows = fetch_all(
        conn,
        """
        SELECT id, product_offering_id, coalesce(nullif(name, ''), 'Usage') AS name, amount,
               currency, valid_for, details, usage_kind, usage_block, usage_zone
        FROM product_offering_price
        WHERE product_offering_id = %s AND price_type = 'usage' AND currency = %s
          AND valid_for @> %s::timestamptz
        """,
        (offering_id, currency, at),
    )
    return {
        (row["usage_kind"], row["usage_zone"]): (
            Price(
                id=row["id"],
                offering_id=row["product_offering_id"],
                amount=row["amount"],
                currency=row["currency"],
                valid_from=row["valid_for"].lower,
                valid_to=row["valid_for"].upper,
                taxes=price_taxes(row["details"]),
            ),
            row["name"],
            row["usage_block"],
        )
        for row in rows
    }


# the percentage discounts linked to each recurring price read (price_discount), attached ones,
# as JSON: read with the price, in the same query
DISCOUNTS = sql.SQL("""
    COALESCE((
        SELECT json_agg(json_build_object(
            'id', d.id, 'name', d.name, 'percentage', d.alteration_percentage::text,
            'from', lower(d.valid_for), 'to', upper(d.valid_for)) ORDER BY d.id)
        FROM price_discount l JOIN product_offering_price d ON d.id = l.discount_price_id
        WHERE l.price_id = product_offering_price.id AND d.alteration_percentage IS NOT NULL
          AND d.product_offering_id IS NOT NULL
    ), '[]') AS discounts
""")


def _discounts(items: list[dict[str, Any]]) -> tuple[Discount, ...]:
    return tuple(
        Discount(
            id=UUID(item["id"]),
            name=item["name"],
            percentage=Decimal(item["percentage"]),
            valid_from=datetime.fromisoformat(item["from"]),
            valid_to=None if item["to"] is None else datetime.fromisoformat(item["to"]),
        )
        for item in items
    )


def price_of(row: Row) -> Price:
    """A recurring price row read with DISCOUNTS, as the core's Price."""
    return Price(
        id=row["id"],
        offering_id=row["product_offering_id"],
        amount=row["amount"],
        currency=row["currency"],
        valid_from=row["valid_for"].lower,
        valid_to=row["valid_for"].upper,
        taxes=price_taxes(row["details"]),
        recurring_period=row["recurring_period"],
        recurring_period_length=row["recurring_period_length"],
        discounts=_discounts(row["discounts"]),
    )


def load_recurring_prices(conn: psycopg.Connection, offering_ids: list[UUID]) -> tuple[Price, ...]:
    """Every recurring price attached to these offerings, in any currency, with the
    percentage discounts linked to it. Not filtered by time: a price change only takes
    effect at or after the moment it was made, and the core looks prices up at midnights
    <= as_of."""
    rows = fetch_all(
        conn,
        """
        SELECT id, product_offering_id, amount, currency, valid_for, details,
               recurring_period, recurring_period_length,
               COALESCE((
                   SELECT json_agg(json_build_object(
                       'id', d.id, 'name', d.name, 'percentage', d.alteration_percentage::text,
                       'from', lower(d.valid_for), 'to', upper(d.valid_for)) ORDER BY d.id)
                   FROM price_discount l JOIN product_offering_price d
                     ON d.id = l.discount_price_id
                   WHERE l.price_id = product_offering_price.id
                     AND d.alteration_percentage IS NOT NULL
                     AND d.product_offering_id IS NOT NULL
               ), '[]') AS discounts
        FROM product_offering_price
        WHERE product_offering_id = ANY(%s)
          AND price_type = 'recurring'
        ORDER BY id
        """,  # one plain statement, DISCOUNTS written out (the run's price read, #305)
        (sorted(set(offering_ids)),),
    )
    return tuple(price_of(row) for row in rows)


def prices_by_id(conn: psycopg.Connection, price_ids: list[UUID]) -> dict[UUID, Row]:
    """These prices' rows by id, each with its `discounts` (DISCOUNTS): one query."""
    if not price_ids:
        return {}
    rows = fetch_all(
        conn,
        sql.SQL("SELECT *, {} FROM product_offering_price WHERE id = ANY(%s)").format(DISCOUNTS),
        (sorted(set(price_ids)),),
    )
    return {row["id"]: row for row in rows}


def product_period(conn: psycopg.Connection, row: Row, day: date, cycle_day: int) -> DateRange:
    """The true product charge period for ordering and read views."""
    from app.billing.core import product_charge_period
    from app.config import settings

    changes = offering_changes(conn, [row["id"]]).get(row["id"], ())
    product = core_product(row, changes)
    return product_charge_period(
        product,
        max(day, product.start_date),
        load_recurring_prices(conn, list(product.offering_ids)),
        row["currency"],
        cycle_day,
        ZoneInfo(settings.billing_tz),
    )


def load_abrs(conn: psycopg.Connection, account_id: UUID) -> tuple[StoredAbr, ...]:
    rows = fetch_all(
        conn,
        """
        SELECT a.*, r.run_date
        FROM applied_customer_billing_rate a JOIN billing_run r ON r.id = a.billing_run_id
        WHERE a.billing_account_id = %s
        ORDER BY lower(a.period), a.charge_type, a.id
        """,
        (account_id,),
    )
    return tuple(
        StoredAbr(
            id=row["id"],
            product_id=row["product_id"],
            kind=row["charge_type"],
            amount=row["amount"],
            currency=row["currency"],
            period=_date_range(row["period"]),
            refunds_id=row["refunds_rate_id"],
            bill_id=row["customer_bill_id"],
            run_date=row["run_date"],
            taxes=applied_taxes(row),
            offering_id=row["product_offering_id"],
            discount_id=row.get("percent_discount_price_id"),
            discount_amount=row.get("percent_discount_amount", Decimal("0.00")),
        )
        for row in rows
    )


def load_bills(conn: psycopg.Connection, account_id: UUID) -> tuple[StoredBill, ...]:
    rows = fetch_all(
        conn,
        "SELECT id, bill_period, bill_date FROM customer_bill WHERE billing_account_id = %s"
        " AND run_type = 'onCycle' ORDER BY bill_date",
        (account_id,),
    )
    return tuple(
        StoredBill(id=row["id"], period=_date_range(row["bill_period"]), bill_date=row["bill_date"])
        for row in rows
    )


def write_abr(
    conn: psycopg.Connection, account: Account, run_id: UUID, abr: NewAbr, *, applied_at: datetime
) -> UUID:
    return insert_abr(
        conn,
        product_id=abr.product_id,
        billing_account_id=account.id,
        charge_type=abr.kind,
        amount=abr.amount,
        currency=abr.currency,
        period=_daterange(abr.period),
        billing_run_id=run_id,
        applied_at=applied_at,
        refunds_rate_id=abr.refunds_id,
        taxes=abr.taxes,
        product_offering_id=abr.offering_id,
        percent_discount_price_id=abr.discount_id,
        percent_discount_amount=abr.discount_amount,
    )["id"]


def write_bill(
    conn: psycopg.Connection, account: Account, run_id: UUID, bill: NewBill, payment_term_days: int
) -> UUID:
    """Written as `new`, due `payment_term_days` after its bill date (the term in force now;
    a later change of the term never moves it)."""
    return insert_bill(
        conn,
        billing_account_id=account.id,
        currency=bill.currency,
        bill_period=_daterange(bill.period),
        bill_date=bill.bill_date,
        amount_due=bill.amount_due,
        billing_run_id=run_id,
        payment_due_date=bill.bill_date + timedelta(days=payment_term_days),
    )["id"]


def attach_abrs_to_bill(
    conn: psycopg.Connection, bill_id: UUID, account_id: UUID, abr_ids: list[UUID]
) -> None:
    """Put these unbilled ABRs of the account on the bill. All of them, or it raises."""
    rows = fetch_all(
        conn,
        """
        UPDATE applied_customer_billing_rate SET customer_bill_id = %s
        WHERE id = ANY(%s) AND billing_account_id = %s AND customer_bill_id IS NULL
        RETURNING id
        """,
        (bill_id, abr_ids, account_id),
    )
    if len(rows) != len(set(abr_ids)):
        raise LookupError(f"bill {bill_id}: {len(abr_ids) - len(rows)} ABRs not attachable")


# --- settlement (app/billing/settlement.py): read and written under the account lock ---


def load_settlement(
    conn: psycopg.Connection, account_id: UUID
) -> tuple[tuple[settlement.Bill, ...], tuple[settlement.Payment, ...]]:
    """Every bill of the account with what was applied to it (or, for a credit note, from
    it), and every received payment with what was applied from it. The caller holds the
    billing account's row lock (`load_account`), so nothing moves under it. Debits,
    outgoing transfers and reversals (funding_consumption) count as used too."""
    consumed = (
        ""
        if not has_balance_ledger(conn)
        else (" + coalesce((SELECT sum(amount) FROM funding_consumption WHERE {} = {}.id), 0)")
    )
    bills = fetch_all(
        conn,
        """
        SELECT b.id, b.bill_date, b.amount_due, b.state,
               coalesce((SELECT sum(amount) FROM bill_allocation
                         WHERE customer_bill_id = b.id), 0) AS allocated,
               coalesce((SELECT sum(amount) FROM bill_allocation
                         WHERE credit_bill_id = b.id), 0)
               + coalesce((SELECT sum(amount) FROM refund_source
                           WHERE credit_bill_id = b.id), 0){credit_consumed} AS credit_used,
               coalesce((SELECT sum(s.amount) FROM funding_hold_source s
                         JOIN funding_hold h ON h.id = s.hold_id
                         WHERE s.credit_bill_id = b.id AND h.released_at IS NULL), 0) AS held
        FROM customer_bill b WHERE b.billing_account_id = %s ORDER BY b.bill_date
        """.replace("{credit_consumed}", consumed.format("credit_bill_id", "b")),
        (account_id,),
    )
    payments = fetch_all(
        conn,
        """
        SELECT p.id, p.received_at, p.amount,
               coalesce((SELECT sum(amount) FROM bill_allocation
                         WHERE payment_id = p.id), 0)
               + coalesce((SELECT sum(amount) FROM refund_source
                           WHERE payment_id = p.id), 0){payment_consumed} AS used,
               coalesce((SELECT sum(s.amount) FROM funding_hold_source s
                         JOIN funding_hold h ON h.id = s.hold_id
                         WHERE s.payment_id = p.id AND h.released_at IS NULL), 0) AS held
        FROM payment p WHERE p.billing_account_id = %s AND p.status = 'done'
        ORDER BY p.received_at, p.id
        """.replace("{payment_consumed}", consumed.format("payment_id", "p")),
        (account_id,),
    )
    return (
        tuple(
            settlement.Bill(
                id=r["id"],
                bill_date=r["bill_date"],
                amount_due=r["amount_due"],
                state=r["state"],
                allocated=r["allocated"],
                credit_used=r["credit_used"],
                held=r["held"],
            )
            for r in bills
        ),
        tuple(
            settlement.Payment(
                id=r["id"],
                received_at=r["received_at"],
                amount=r["amount"],
                used=r["used"],
                held=r["held"],
            )
            for r in payments
        ),
    )


def write_settlement(
    conn: psycopg.Connection,
    account: Account,
    result: settlement.Settlement,
    *,
    now: datetime,
    cause: str,
    operator: str | None = None,
) -> None:
    """Insert the allocations, move the bills to their new states with one history row
    each, and touch every bill that was paid (lastUpdate moves even when its state does
    not). The amount bounds are checked by the database at commit."""
    for a in result.allocations:
        conn.execute(
            """
            INSERT INTO bill_allocation
                (billing_account_id, currency, customer_bill_id, payment_id, credit_bill_id,
                 amount, kind, allocated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                account.id,
                account.currency,
                a.bill_id,
                a.payment_id,
                a.credit_bill_id,
                money(a.amount),
                a.kind,
                now,
            ),
        )
    for change in result.changes:
        record_bill_state(conn, change, now=now, cause=cause, operator=operator)
    touched = {a.bill_id for a in result.allocations} - {c.bill_id for c in result.changes}
    if touched:
        conn.execute(
            "UPDATE customer_bill SET updated_at = now() WHERE id = ANY(%s)", (list(touched),)
        )
    if result.allocations:
        # check the amount bounds here, inside the caller's savepoint, not at the far
        # commit: a breach is a bug and should fail where it happens
        conn.execute("SET CONSTRAINTS bill_allocation_bounds IMMEDIATE")


def record_bill_state(
    conn: psycopg.Connection,
    change: settlement.StateChange,
    *,
    now: datetime,
    cause: str,
    operator: str | None = None,
    notify: bool = True,
) -> None:
    """Move one bill from `change.from_state` to `change.to_state` and record it. Raises
    LookupError if the bill is no longer in `from_state`. `notify`: emit the TMF678
    StateChange event (issuing emits one Create for its steps instead)."""
    row = fetch_one(
        conn,
        "UPDATE customer_bill SET state = %s WHERE id = %s AND state = %s RETURNING id",
        (change.to_state, change.bill_id, change.from_state),
    )
    if row is None:
        raise LookupError(f"bill {change.bill_id} is not {change.from_state}")
    conn.execute(
        """
        INSERT INTO customer_bill_state_change
            (customer_bill_id, from_state, to_state, changed_at, cause, operator)
        VALUES (%s, %s, %s, %s, %s, %s)
        """,
        (change.bill_id, change.from_state, change.to_state, now, cause, operator),
    )
    if notify:
        from app.events import emit  # the API bodies import this module

        emit.bill(conn, change.bill_id, "StateChange", at=now)


def record_bill_issue(conn: psycopg.Connection, bill_id: UUID, *, now: datetime) -> None:
    """The first history row of a bill: issued as `new` by a billing run."""
    conn.execute(
        """
        INSERT INTO customer_bill_state_change
            (customer_bill_id, from_state, to_state, changed_at, cause)
        VALUES (%s, NULL, 'new', %s, 'run')
        """,
        (bill_id, now),
    )


def load_issue_candidates(
    conn: psycopg.Connection, account_id: UUID
) -> tuple[settlement.IssueCandidate, ...]:
    """The account's bills not issued yet (`new`, or `validated` if a run ever stopped
    between the two), oldest first, with the sum and number of the ABRs they collect."""
    rows = fetch_all(
        conn,
        """
        SELECT b.id, b.bill_date, b.bill_period, b.amount_due, b.state, b.run_type,
               coalesce(sum(a.amount + a.tax_amount), 0) AS abr_total, count(a.id) AS abr_count
        FROM customer_bill b
        LEFT JOIN applied_customer_billing_rate a ON a.customer_bill_id = b.id
        WHERE b.billing_account_id = %s AND b.state IN ('new', 'validated')
        GROUP BY b.id ORDER BY b.bill_date
        """,
        (account_id,),
    )
    return tuple(
        settlement.IssueCandidate(
            id=r["id"],
            bill_date=r["bill_date"],
            period_start=r["bill_period"].lower,
            period_end=r["bill_period"].upper,
            amount_due=r["amount_due"],
            state=r["state"],
            abr_total=r["abr_total"],
            abr_count=r["abr_count"],
            on_demand=r["run_type"] == "offCycle",
        )
        for r in rows
    )


def lock_bill(conn: psycopg.Connection, bill_id: UUID) -> Row | None:
    """The bill, locked. Take the billing account's lock first (`load_account`), as every
    writer of allocations does, so nobody waits in the other order."""
    return fetch_one(conn, "SELECT * FROM customer_bill WHERE id = %s FOR UPDATE", (bill_id,))


def bill_allocated(conn: psycopg.Connection, bill_id: UUID) -> Decimal:
    row = fetch_one(
        conn,
        "SELECT coalesce(sum(amount), 0) AS total FROM bill_allocation WHERE customer_bill_id = %s",
        (bill_id,),
    )
    assert row is not None
    return row["total"]


def remaining_amount(bill: Row, allocated: Decimal) -> Decimal:
    """TMF678 remainingAmount: what is still owed on a bill; nothing on a credit note."""
    return max(bill["amount_due"] - allocated, Decimal("0.00"))


def bill_allocations_by_bill(
    conn: psycopg.Connection, bill_ids: list[UUID]
) -> tuple[dict[UUID, Decimal], dict[UUID, list[Row]]]:
    """Allocation totals and applied payments for a page, including credit-note amounts
    in the totals. Payment groups keep the single-bill query's ordering."""
    totals = {key: Decimal(0) for key in bill_ids}
    payments: dict[UUID, list[Row]] = {key: [] for key in bill_ids}
    if not bill_ids:
        return totals, payments
    rows = fetch_all(
        conn,
        "SELECT customer_bill_id, payment_id, sum(amount) AS amount FROM bill_allocation"
        " WHERE customer_bill_id = ANY(%s) GROUP BY customer_bill_id, payment_id"
        " ORDER BY min(allocated_at), payment_id",
        (bill_ids,),
    )
    for row in rows:
        key = row["customer_bill_id"]
        totals[key] += row["amount"]
        if row["payment_id"] is not None:
            payments[key].append(row)
    return totals, payments


def payment_items_by_payment(
    conn: psycopg.Connection, payment_ids: list[UUID]
) -> dict[UUID, list[Row]]:
    """Allocations summed per payment and bill for a whole response page."""
    groups: dict[UUID, list[Row]] = {key: [] for key in payment_ids}
    if not payment_ids:
        return groups
    rows = fetch_all(
        conn,
        """
        SELECT a.payment_id, a.customer_bill_id, sum(a.amount) AS amount
        FROM bill_allocation a JOIN customer_bill b ON b.id = a.customer_bill_id
        WHERE a.payment_id = ANY(%s)
        GROUP BY a.payment_id, a.customer_bill_id, b.bill_date ORDER BY b.bill_date
        """,
        (payment_ids,),
    )
    for row in rows:
        groups[row["payment_id"]].append(row)
    return groups


def bill_sources(conn: psycopg.Connection, bill_id: UUID) -> list[Row]:
    """Every allocation to this bill with its source (payment or credit note), in the
    order they were made."""
    return fetch_all(
        conn,
        """
        SELECT a.amount, a.kind, a.allocated_at, a.payment_id, a.credit_bill_id,
               p.payment_method, p.received_at, c.bill_date AS credit_bill_date
        FROM bill_allocation a
        LEFT JOIN payment p ON p.id = a.payment_id
        LEFT JOIN customer_bill c ON c.id = a.credit_bill_id
        WHERE a.customer_bill_id = %s
        ORDER BY a.allocated_at, a.created_at, a.id
        """,
        (bill_id,),
    )


def bill_charges(conn: psycopg.Connection, bill_id: UUID) -> list[Row]:
    """The ABRs a bill collected, with their offering, oldest period first."""
    return fetch_all(
        conn,
        """
        SELECT a.*, o.id AS offering_id, coalesce(a.charge_name, o.name) AS offering_name,
               d.alteration_percentage AS percent_discount_percentage
        FROM applied_customer_billing_rate a
        LEFT JOIN product_offering o ON o.id = a.product_offering_id
        LEFT JOIN product_offering_price d ON d.id = a.percent_discount_price_id
        WHERE a.customer_bill_id = %s
        ORDER BY lower(a.period), a.charge_type, a.id
        """,
        (bill_id,),
    )


def bill_taxes(conn: psycopg.Connection, bill_id: UUID) -> tuple[Decimal, list[Row]]:
    """A bill's amount before tax (the sum of its ABRs' amounts) and its tax items: the
    ABRs' tax lines summed per category and rate (TMF678 taxItem), not rounded again."""
    net = fetch_one(
        conn,
        "SELECT coalesce(sum(amount), 0) AS net FROM applied_customer_billing_rate"
        " WHERE customer_bill_id = %s",
        (bill_id,),
    )
    assert net is not None
    lines = fetch_all(
        conn,
        """
        SELECT t->>'taxCategory' AS category, (t->>'taxRate')::numeric AS rate,
               sum((t->>'taxAmount')::numeric) AS amount
        FROM applied_customer_billing_rate a, jsonb_array_elements(a.applied_tax) t
        WHERE a.customer_bill_id = %s
        GROUP BY 1, 2 ORDER BY 1, 2
        """,
        (bill_id,),
    )
    return net["net"], lines


def bill_taxes_by_bill(
    conn: psycopg.Connection, bill_ids: list[UUID]
) -> dict[UUID, tuple[Decimal, list[Row]]]:
    """Net amounts and tax lines from the page's ABRs in one read. Aggregate the two
    separately so expanding a rate's tax lines never multiplies its net amount."""
    result: dict[UUID, tuple[Decimal, list[Row]]] = {key: (Decimal(0), []) for key in bill_ids}
    if not bill_ids:
        return result
    rows = fetch_all(
        conn,
        """
        WITH rates AS MATERIALIZED (
            SELECT customer_bill_id, amount, applied_tax FROM applied_customer_billing_rate
            WHERE customer_bill_id = ANY(%s)
        ), net AS (
            SELECT customer_bill_id, sum(amount) AS net FROM rates GROUP BY customer_bill_id
        ), taxes AS (
            SELECT customer_bill_id, t->>'taxCategory' AS category,
                   (t->>'taxRate')::numeric AS rate, sum((t->>'taxAmount')::numeric) AS amount,
                   true AS has_tax
            FROM rates, jsonb_array_elements(applied_tax) t
            GROUP BY customer_bill_id, category, rate
        )
        SELECT n.customer_bill_id, n.net, t.category, t.rate, t.amount, t.has_tax
        FROM net n LEFT JOIN taxes t USING (customer_bill_id)
        ORDER BY t.category, t.rate
        """,
        (bill_ids,),
    )
    for row in rows:
        key = row["customer_bill_id"]
        lines = result[key][1]
        result[key] = (row["net"], lines)
        if row["has_tax"]:
            lines.append(row)
    return result


def settlement_summary(conn: psycopg.Connection, account_id: UUID, today: date) -> Row:
    """What the account owes on its bills and the credit it has not used yet. Overdue:
    due before `today` with something remaining (on hold included - shown apart)."""
    row = fetch_one(
        conn,
        """
        WITH bills AS (
            SELECT b.state, b.payment_due_date,
                   CASE WHEN b.amount_due > 0 THEN b.amount_due - coalesce(
                       (SELECT sum(amount) FROM bill_allocation
                        WHERE customer_bill_id = b.id), 0) ELSE 0 END AS remaining,
                   CASE WHEN b.amount_due < 0 AND b.state = 'settled' THEN -b.amount_due
                       - coalesce((SELECT sum(amount) FROM bill_allocation
                                   WHERE credit_bill_id = b.id), 0)
                       - coalesce((SELECT sum(amount) FROM refund_source
                                   WHERE credit_bill_id = b.id), 0) ELSE 0 END AS credit_left
            FROM customer_bill b WHERE b.billing_account_id = %(account)s
        )
        SELECT
            coalesce(sum(remaining), 0) AS outstanding,
            count(*) FILTER (WHERE remaining > 0 AND payment_due_date < %(today)s)
                AS overdue_count,
            coalesce(sum(remaining) FILTER (WHERE payment_due_date < %(today)s), 0)
                AS overdue_amount,
            count(*) FILTER (WHERE state = 'onHold') AS on_hold_count,
            coalesce(sum(remaining) FILTER (WHERE state = 'onHold'), 0) AS on_hold_amount,
            coalesce(sum(credit_left), 0)
              + (SELECT coalesce(sum(p.amount - coalesce((SELECT sum(amount)
                         FROM bill_allocation WHERE payment_id = p.id), 0)
                         - coalesce((SELECT sum(amount) FROM refund_source
                                     WHERE payment_id = p.id), 0)), 0)
                 FROM payment p
                 WHERE p.billing_account_id = %(account)s AND p.status = 'done')
                AS unallocated_credit
        FROM bills
        """,
        {"account": account_id, "today": today},
    )
    assert row is not None
    return row


def bill_state_history(conn: psycopg.Connection, bill_id: UUID) -> list[Row]:
    return fetch_all(
        conn,
        "SELECT * FROM customer_bill_state_change WHERE customer_bill_id = %s ORDER BY seq",
        (bill_id,),
    )


# --- the account's history, as the admin UI shows it ---


def page_account_charges(
    conn: psycopg.Connection, account_id: UUID, *, offset: int, limit: int
) -> tuple[list[Row], bool]:
    """The account's ABRs, newest run first, with the run date and the offering."""
    rows = fetch_all(
        conn,
        """
        SELECT a.*, r.run_date, o.id AS offering_id,
               coalesce(a.charge_name, o.name) AS offering_name,
               lower(coalesce(c.period, a.period)) AS charge_start
        FROM applied_customer_billing_rate a
        LEFT JOIN applied_customer_billing_rate c ON c.id = a.refunds_rate_id
        JOIN billing_run r ON r.id = a.billing_run_id
        LEFT JOIN product_offering o ON o.id = a.product_offering_id
        WHERE a.billing_account_id = %s
        ORDER BY r.run_date DESC, lower(a.period) DESC, a.charge_type, a.id DESC
        OFFSET %s LIMIT %s
        """,
        (account_id, offset, limit + 1),
    )
    return rows[:limit], len(rows) > limit


# The balance-action arms of the transaction ledger (the four entries of
# BALANCE_ACTION_LEDGER): signed adjustments, reversals, completed transfers in and out.
BALANCE_ACTION_ARMS = """
            UNION ALL
            SELECT id, 'adjustment', amount, (confirmed_at AT TIME ZONE %(tz)s)::date, 1,
                   confirmed_at, coalesce(reason, 'Adjustment'), NULL
            FROM balance_action WHERE billing_account_id = %(account)s
              AND kind = 'adjustment' AND status IN ('completed', 'cancelled')
            UNION ALL
            SELECT r.action_id, 'reversal', r.amount, (r.reversed_at AT TIME ZONE %(tz)s)::date, 1,
                   r.reversed_at, CASE a.kind WHEN 'topup' THEN 'Cancelled top-up'
                                   ELSE 'Cancelled adjustment' END, NULL
            FROM balance_action_reversal r JOIN balance_action a ON a.id = r.action_id
            WHERE r.billing_account_id = %(account)s
            UNION ALL
            SELECT a.id, 'transferIn', a.amount, (a.confirmed_at AT TIME ZONE %(tz)s)::date, 1,
                   a.confirmed_at, 'From ' || s.name, NULL
            FROM balance_action a JOIN billing_account s ON s.id = a.billing_account_id
            WHERE a.receiver_billing_account_id = %(account)s
              AND a.kind = 'transfer' AND a.status = 'completed'
            UNION ALL
            SELECT a.id, 'transferOut', -a.amount, (a.confirmed_at AT TIME ZONE %(tz)s)::date, 1,
                   a.confirmed_at, 'To ' || t.name, NULL
            FROM balance_action a JOIN billing_account t ON t.id = a.receiver_billing_account_id
            WHERE a.billing_account_id = %(account)s
              AND a.kind = 'transfer' AND a.status = 'completed'
"""


def page_account_transactions(
    conn: psycopg.Connection, account_id: UUID, *, tz: str, offset: int, limit: int
) -> tuple[list[Row], bool]:
    """Charges, refunds and payments as one ledger with the running balance after each
    entry, newest first. Signs as in accountBalance: positive = credit to the customer
    (a charge is -amount, a refund - stored negative - is +|amount|, a payment +amount;
    an ABR's amount here includes its taxes).

    Order: by day (an ABR's run date, a payment's date in `tz`), then ABRs before
    payments on the same day - the run of D happens at the start of D - then by the
    entry's own timestamp and id. The balance after the newest entry is the account
    balance.
    """
    arms = BALANCE_ACTION_ARMS if has_balance_ledger(conn) else ""
    rows = fetch_all(
        conn,
        """
        WITH ledger AS (
            SELECT a.id, CASE a.charge_type WHEN 'refund' THEN 'refund' ELSE 'charge' END
                       AS kind,
                   -(a.amount + a.tax_amount) AS amount, r.run_date AS day, 0 AS rank,
                   a.applied_at AS at,
                   coalesce(a.charge_name, o.name, %(fee)s) AS note, a.period
            FROM applied_customer_billing_rate a
            JOIN billing_run r ON r.id = a.billing_run_id
            LEFT JOIN product_offering o ON o.id = a.product_offering_id
            WHERE a.billing_account_id = %(account)s
            UNION ALL
            SELECT id, 'payment', amount, (received_at AT TIME ZONE %(tz)s)::date, 1,
                   received_at, payment_method, NULL
            FROM payment
            WHERE billing_account_id = %(account)s AND status = 'done'
            UNION ALL
            SELECT id, 'payout', -amount, (refunded_at AT TIME ZONE %(tz)s)::date, 1,
                   refunded_at, coalesce(method_name, method_type), NULL
            FROM refund WHERE billing_account_id = %(account)s
            --ARMS--
        ),
        running AS (
            SELECT *, sum(amount) OVER (
                ORDER BY day, rank, at, (kind = 'payout'), id
            ) AS balance_after
            FROM ledger
        )
        SELECT * FROM running
        ORDER BY day DESC, rank DESC, at DESC, (kind = 'payout') DESC, id DESC
        OFFSET %(offset)s LIMIT %(limit)s
        """.replace("--ARMS--", arms),
        {"account": account_id, "tz": tz, "fee": FEE_NAME, "offset": offset, "limit": limit + 1},
    )
    return rows[:limit], len(rows) > limit

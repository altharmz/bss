"""Legacy funding snapshot, serialized with settlement by the account row lock.

Refunds use the reconciled spendable cap. Call within a transaction; the lock is retained
until it ends. Unissued credits cannot fund purchases and fail reconciliation closed.
"""

from dataclasses import dataclass, replace
from datetime import UTC, datetime, time
from decimal import Decimal
from uuid import UUID

import psycopg
from psycopg import sql

from app.billing.funding import InsufficientFunds, Source, SourceAmount, reconcile, select_sources
from app.billing.settlement import StateChange
from app.repository import billing
from app.repository._sql import Row, present


@dataclass(frozen=True)
class Snapshot:
    account_id: UUID
    currency: str
    sources: tuple[Source, ...]
    ledger: Decimal
    unpaid_obligations: Decimal
    spendable: Decimal

    @property
    def reserved(self) -> Decimal:
        """Outstanding holds H (TMF654 reservedValue); spendable is then L - H."""
        return sum((s.held for s in self.sources), Decimal(0))


@dataclass(frozen=True)
class Plan:
    snapshot: Snapshot
    amount: Decimal
    sources: tuple[SourceAmount, ...]


def plan(conn: psycopg.Connection, account_id: UUID, amount: Decimal) -> Plan:
    """Quote exact sources under the account lock, respecting unpaid obligations.

    This does not reserve money. A future writer must persist the hold/consumption
    in this same transaction before releasing the account lock. Repeated calls do
    not accumulate reservations. Zero is allowed even on an indebted account.
    """
    if not isinstance(amount, Decimal) or not amount.is_finite() or amount < 0:
        raise ValueError("funding amount must be a finite nonnegative Decimal")
    snapshot = load(conn, account_id)
    available = max(Decimal(0), snapshot.spendable)
    if amount > available:
        raise InsufficientFunds(amount, available)
    return Plan(snapshot, amount, select_sources(snapshot.sources, amount))


def load(conn: psycopg.Connection, account_id: UUID, *, locked: Row | None = None) -> Snapshot:
    """Load and reconcile payment, credit-note, adjustment, transfer and reversal
    funding without changing it. Debits, outgoing transfers and reversals consume
    sources like payouts and allocations (funding_consumption).

    Obligations include held and unissued positive bills as well as unbilled ABRs.
    Allocations reduce obligations and sources together; payouts reduce sources and
    the ledger together. Neither is subtracted twice.

    `locked` is the account's row when the caller already holds its lock
    (billing.load_account_row, the worker's per-account passes): it is not locked and
    read a second time (#305). Otherwise the account is locked here.
    """
    if locked is not None and locked["id"] == account_id:
        currency = locked["currency"]
    else:
        currency = billing.load_account(conn, account_id).currency
    bills, payments = billing.load_settlement(conn, account_id)
    sources = tuple(
        Source("payment", p.id, p.received_at, p.amount, p.used) for p in payments
    ) + tuple(
        Source(
            "creditNote",
            b.id,
            datetime.combine(b.bill_date, time.min, UTC),
            -b.amount_due,
            b.credit_used,
        )
        for b in bills
        if b.is_credit_note and b.state == "settled"
    )
    if billing.has_balance_ledger(conn):
        sources += tuple(
            Source(kind, source_id, available_at, amount, consumed)
            for kind, source_id, available_at, amount, consumed in conn.execute(
                "SELECT f.kind, f.id, f.available_at, f.amount,"
                " (SELECT coalesce(sum(amount), 0) FROM bill_allocation"
                "  WHERE funding_source_id = f.id)"
                " + (SELECT coalesce(sum(amount), 0) FROM refund_source"
                "    WHERE funding_source_id = f.id)"
                " + (SELECT coalesce(sum(amount), 0) FROM funding_consumption"
                "    WHERE funding_source_id = f.id)"
                " FROM funding_source f WHERE f.billing_account_id = %s",
                (account_id,),
            )
        )
    kinds = {s.id: s.kind for s in sources if s.kind not in ("payment", "creditNote")}
    held = {}
    for payment_id, credit_id, source_id, amount in conn.execute(
        "SELECT s.payment_id, s.credit_bill_id, (to_jsonb(s)->>'funding_source_id')::uuid AS f,"
        " sum(s.amount) FROM funding_hold_source s JOIN funding_hold h ON h.id = s.hold_id"
        " WHERE h.billing_account_id = %s AND h.released_at IS NULL"
        " GROUP BY s.payment_id, s.credit_bill_id, f",
        (account_id,),
    ):
        if payment_id:
            held["payment", payment_id] = amount
        elif credit_id:
            held["creditNote", credit_id] = amount
        else:
            held[kinds[source_id], source_id] = amount
    sources = tuple(replace(s, held=held.get((s.kind, s.id), Decimal(0))) for s in sources)
    unbilled = present(
        conn.execute(
            "SELECT coalesce(sum(amount + tax_amount), 0)"
            " FROM applied_customer_billing_rate"
            " WHERE billing_account_id = %s AND customer_bill_id IS NULL",
            (account_id,),
        ).fetchone()
    )[0]
    obligations = unbilled + sum(
        (b.amount_due - b.allocated for b in bills if b.amount_due > 0), Decimal(0)
    )
    ledger = billing.account_balance(conn, account_id)
    spendable = reconcile(sources, ledger, obligations)
    return Snapshot(account_id, currency, sources, ledger, obligations, spendable)


def spendable_many(conn: psycopg.Connection, account_ids: list[UUID]) -> dict[UUID, Decimal]:
    """`load(...).spendable` of many accounts in one statement, without their locks (#340):
    the ledger L less the outstanding holds H. It does not reconcile the sources with the
    ledger: a caller that acts on the money goes through `load` under the account lock."""
    if not account_ids:
        return {}
    ledger = billing.PAYMENTS_LESS_CHARGES.replace("%(id)s", "a.id")
    if billing.has_balance_ledger(conn):
        ledger += " + (" + billing.BALANCE_ACTION_LEDGER.replace("%(id)s", "a.id") + ")"
    query = (
        f"SELECT a.id, ({ledger}) - (SELECT coalesce(sum(s.amount), 0)"  # noqa: S608 - fixed SQL
        " FROM funding_hold_source s JOIN funding_hold h ON h.id = s.hold_id"
        " WHERE h.billing_account_id = a.id AND h.released_at IS NULL)"
        " FROM unnest(%s::uuid[]) AS a(id)"
    )
    return dict(conn.execute(query, (sorted(set(account_ids)),)).fetchall())


def reserve(
    conn: psycopg.Connection, account_id: UUID, amount: Decimal, *, held_at: datetime
) -> UUID:
    """Pin a fresh hold atomically with its quote; caller owns the transaction.

    This internal foundation has no API caller or retry identity yet. Do not use it
    for worker commands until their durable ownership/idempotency journal exists.
    """
    if (
        not isinstance(amount, Decimal)
        or not amount.is_finite()
        or amount < 0
        or amount > Decimal("9999999999.99")
        or amount != amount.quantize(Decimal("0.01"))
    ):
        raise ValueError("hold amount must be nonnegative exact cents within numeric(12,2)")
    result = plan(conn, account_id, amount)
    hold_id = present(
        conn.execute(
            "INSERT INTO funding_hold (billing_account_id, currency, amount, held_at)"
            " VALUES (%s, %s, %s, %s) RETURNING id",
            (account_id, result.snapshot.currency, amount, held_at),
        ).fetchone()
    )[0]
    for source in result.sources:
        conn.execute(
            sql.SQL(
                "INSERT INTO funding_hold_source (hold_id, billing_account_id, {}, amount)"
                " VALUES (%s, %s, %s, %s)"
            ).format(sql.Identifier(_SOURCE_COLUMN[source.kind])),
            (hold_id, account_id, source.id, source.amount),
        )
    conn.execute("SET CONSTRAINTS funding_hold_bounds IMMEDIATE")
    conn.execute("SET CONSTRAINTS funding_hold_bounds DEFERRED")
    return hold_id


# The column naming a source of each kind; the last three exist from 0045.
_SOURCE_COLUMN = {
    "payment": "payment_id",
    "creditNote": "credit_bill_id",
    "adjustment": "funding_source_id",
    "transfer": "funding_source_id",
    "reversal": "funding_source_id",
}
# Held sources with their column, readable on schemas before and after 0045.
_HELD_SOURCES = (
    "SELECT id, payment_id, credit_bill_id, amount, (to_jsonb(s)->>'funding_source_id')::uuid"
    " FROM funding_hold_source s WHERE hold_id = %s ORDER BY id"
)


def allocate(
    conn: psycopg.Connection,
    account_id: UUID,
    currency: str,
    bill_id: UUID,
    payment_id: UUID | None,
    credit_id: UUID | None,
    source_id: UUID | None,
    amount: Decimal,
    at: datetime,
) -> UUID:
    """Allocate exactly from a held source; names funding_source_id only when set (0045)."""
    column, source = (
        ("funding_source_id", source_id)
        if source_id
        else ("payment_id", payment_id)
        if payment_id
        else ("credit_bill_id", credit_id)
    )
    row = conn.execute(
        sql.SQL(
            "INSERT INTO bill_allocation"
            " (billing_account_id, currency, customer_bill_id, {}, amount, kind, allocated_at)"
            " VALUES (%s, %s, %s, %s, %s, 'automatic', %s) RETURNING id"
        ).format(sql.Identifier(column)),
        (account_id, currency, bill_id, source, amount, at),
    ).fetchone()
    allocation_id: UUID = present(row, "allocation")[0]
    return allocation_id


def convert_for_command(
    conn: psycopg.Connection,
    account_id: UUID,
    bill_id: UUID,
    *,
    command_id: UUID,
    converted_at: datetime,
) -> UUID:
    """Consume the command's exact held sources into one fully paid bill once.

    Caller owns the transaction and creates the charge/bill in it. Acquire this
    command identity before account/child locks, as with reserve_for_command.
    A committed retry returns the original hold; changing the target is refused.
    Released holds cannot be consumed. No worker or public API calls this yet.
    """
    if not isinstance(command_id, UUID):
        raise ValueError("command identity must be a UUID")
    conn.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"funding-command:{command_id}",),
    )
    account = billing.load_account(conn, account_id)
    row = conn.execute(
        "SELECT h.id, h.amount, h.held_at, h.released_at, c.customer_bill_id"
        " FROM funding_command_hold o JOIN funding_hold h ON h.id = o.hold_id"
        " LEFT JOIN funding_hold_conversion c ON c.hold_id = h.id"
        " WHERE o.command_id = %s AND o.billing_account_id = %s",
        (command_id, account_id),
    ).fetchone()
    if row is None:
        raise ValueError("unknown funding command for account")
    hold_id, amount, held_at, released_at, target = row
    if target is not None:
        if target != bill_id:
            raise ValueError("funding conversion target mismatch")
        return hold_id
    if released_at is not None:
        raise ValueError("released funding hold cannot be converted")
    if converted_at < held_at:
        raise ValueError("conversion precedes funding hold")
    bill = conn.execute(
        "SELECT amount_due, state FROM customer_bill"
        " WHERE id = %s AND billing_account_id = %s FOR UPDATE",
        (bill_id, account_id),
    ).fetchone()
    if bill is None or bill[0] != amount or bill[1] not in ("sent", "settled"):
        raise ValueError("conversion requires a matching issued bill")
    if conn.execute(
        "SELECT 1 FROM bill_allocation WHERE customer_bill_id = %s", (bill_id,)
    ).fetchone():
        raise ValueError("conversion bill already has allocations")
    # Release first so even an already-immediate combined bound sees each source
    # only once. The savepoint rolls back all writes if any later step fails.
    with conn.transaction():
        conn.execute("SET CONSTRAINTS funding_conversion_bounds DEFERRED")
        release(conn, account_id, hold_id, released_at=converted_at, command_id=command_id)
        conn.execute(
            "INSERT INTO funding_hold_conversion"
            " (hold_id, billing_account_id, customer_bill_id, converted_at)"
            " VALUES (%s, %s, %s, %s)",
            (hold_id, account_id, bill_id, converted_at),
        )
        for source_id, payment_id, credit_id, source_amount, funding_id in conn.execute(
            _HELD_SOURCES, (hold_id,)
        ).fetchall():
            allocation_id = allocate(
                conn,
                account_id,
                account.currency,
                bill_id,
                payment_id,
                credit_id,
                funding_id,
                source_amount,
                converted_at,
            )
            conn.execute(
                "INSERT INTO funding_conversion_source"
                " (hold_source_id, hold_id, allocation_id, billing_account_id)"
                " VALUES (%s, %s, %s, %s)",
                (source_id, hold_id, allocation_id, account_id),
            )
        if bill[1] != "settled":
            billing.record_bill_state(
                conn, StateChange(bill_id, bill[1], "settled"), now=converted_at, cause="run"
            )
        conn.execute(
            "SET CONSTRAINTS funding_conversion_bounds, funding_hold_bounds,"
            " bill_allocation_bounds IMMEDIATE"
        )
        conn.execute(
            "SET CONSTRAINTS funding_conversion_bounds, funding_hold_bounds,"
            " bill_allocation_bounds DEFERRED"
        )
        load(conn, account_id)
    return hold_id


def convert_bills_for_command(
    conn: psycopg.Connection,
    account_id: UUID,
    bill_ids: list[UUID],
    *,
    command_id: UUID,
    converted_at: datetime,
) -> UUID:
    """Convert a complete bill set from pinned sources in one savepoint.

    Bills and sources are visited in UUID order. A held source may split across
    bills, but every cent must be consumed exactly once. Replay compares the
    entire retained bill set; partial conversion and target replacement fail.
    """
    if not isinstance(command_id, UUID):
        raise ValueError("command identity must be a UUID")
    if not bill_ids or any(not isinstance(b, UUID) for b in bill_ids):
        raise ValueError("conversion requires a nonempty UUID bill set")
    targets = sorted(set(bill_ids))
    if len(targets) != len(bill_ids):
        raise ValueError("duplicate conversion bill")
    conn.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"funding-command:{command_id}",),
    )
    account = billing.load_account(conn, account_id)
    row = conn.execute(
        "SELECT h.id, h.amount, h.held_at, h.released_at, c.hold_id, c.customer_bill_id"
        " FROM funding_command_hold o JOIN funding_hold h ON h.id = o.hold_id"
        " LEFT JOIN funding_hold_conversion c ON c.hold_id = h.id"
        " WHERE o.command_id = %s AND o.billing_account_id = %s",
        (command_id, account_id),
    ).fetchone()
    if row is None:
        raise ValueError("unknown funding command for account")
    hold_id, amount, held_at, released_at, converted, legacy_target = row
    if converted is not None:
        retained = [
            r[0]
            for r in conn.execute(
                "SELECT customer_bill_id FROM funding_conversion_bill"
                " WHERE hold_id = %s ORDER BY customer_bill_id",
                (hold_id,),
            )
        ]
        if legacy_target is not None or retained != targets:
            raise ValueError("funding conversion target mismatch")
        return hold_id
    if released_at is not None:
        raise ValueError("released funding hold cannot be converted")
    if converted_at < held_at:
        raise ValueError("conversion precedes funding hold")
    bills = conn.execute(
        "SELECT id, amount_due, state FROM customer_bill"
        " WHERE id = ANY(%s) AND billing_account_id = %s ORDER BY id FOR UPDATE",
        (targets, account_id),
    ).fetchall()
    if (
        len(bills) != len(targets)
        or any(b[1] < 0 or b[2] not in ("sent", "settled") for b in bills)
        or sum((b[1] for b in bills), Decimal(0)) != amount
    ):
        raise ValueError("conversion requires matching issued bills for the entire hold")
    if conn.execute(
        "SELECT 1 FROM bill_allocation WHERE customer_bill_id = ANY(%s)", (targets,)
    ).fetchone():
        raise ValueError("conversion bill already has allocations")
    sources = conn.execute(_HELD_SOURCES, (hold_id,)).fetchall()
    with conn.transaction():
        conn.execute("SET CONSTRAINTS funding_batch_conversion_bounds DEFERRED")
        release(conn, account_id, hold_id, released_at=converted_at, command_id=command_id)
        conn.execute(
            "INSERT INTO funding_hold_conversion"
            " (hold_id, billing_account_id, converted_at) VALUES (%s, %s, %s)",
            (hold_id, account_id, converted_at),
        )
        source_index = 0
        source_left = sources[0][3] if sources else Decimal(0)
        for bill_id, bill_amount, state in bills:
            conn.execute(
                "INSERT INTO funding_conversion_bill"
                " (customer_bill_id, hold_id, billing_account_id) VALUES (%s, %s, %s)",
                (bill_id, hold_id, account_id),
            )
            remaining = bill_amount
            while remaining:
                source_id, payment_id, credit_id, _, funding_id = sources[source_index]
                take = min(remaining, source_left)
                allocation_id = allocate(
                    conn,
                    account_id,
                    account.currency,
                    bill_id,
                    payment_id,
                    credit_id,
                    funding_id,
                    take,
                    converted_at,
                )
                conn.execute(
                    "INSERT INTO funding_conversion_source"
                    " (hold_source_id, hold_id, allocation_id, billing_account_id)"
                    " VALUES (%s,%s,%s,%s)",
                    (source_id, hold_id, allocation_id, account_id),
                )
                remaining -= take
                source_left -= take
                if not source_left:
                    source_index += 1
                    source_left = (
                        sources[source_index][3] if source_index < len(sources) else Decimal(0)
                    )
            if state != "settled":
                billing.record_bill_state(
                    conn, StateChange(bill_id, state, "settled"), now=converted_at, cause="run"
                )
        conn.execute(
            "SET CONSTRAINTS funding_batch_conversion_bounds, funding_conversion_bounds,"
            " funding_hold_bounds, bill_allocation_bounds IMMEDIATE"
        )
        conn.execute(
            "SET CONSTRAINTS funding_batch_conversion_bounds, funding_conversion_bounds,"
            " funding_hold_bounds, bill_allocation_bounds DEFERRED"
        )
        load(conn, account_id)
    return hold_id


def release(
    conn: psycopg.Connection,
    account_id: UUID,
    hold_id: UUID,
    *,
    released_at: datetime,
    command_id: UUID | None = None,
) -> None:
    """Release once under the owner lock; repeated release retains the first instant."""
    billing.load_account(conn, account_id)
    row = conn.execute(
        "SELECT released_at FROM funding_hold WHERE id = %s AND billing_account_id = %s",
        (hold_id, account_id),
    ).fetchone()
    if row is None:
        raise ValueError("unknown funding hold for account")
    owner = conn.execute(
        "SELECT command_id FROM funding_command_hold WHERE hold_id = %s", (hold_id,)
    ).fetchone()
    if (owner[0] if owner else None) != command_id:
        raise ValueError("funding hold command owner mismatch")
    if row[0] is None:
        conn.execute(
            "UPDATE funding_hold SET released_at = %s WHERE id = %s", (released_at, hold_id)
        )


def reserve_for_command(
    conn: psycopg.Connection,
    account_id: UUID,
    amount: Decimal,
    *,
    command_id: UUID,
    held_at: datetime,
) -> UUID:
    """Reserve once for an internal command, atomically with its retained identity.

    Acquire identity before account locks. Callers must not already hold account or
    child locks. Same account/amount replays the original hold even after release;
    a changed quote instant does not change the request. A rollback consumes no key.
    This is not the HTTP idempotency journal or the worker command/result journal.
    """
    if not isinstance(command_id, UUID):
        raise ValueError("command identity must be a UUID")
    if not isinstance(amount, Decimal) or not amount.is_finite() or amount < 0:
        raise ValueError("funding amount must be a finite nonnegative Decimal")
    conn.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"funding-command:{command_id}",),
    )
    existing = conn.execute(
        "SELECT h.id, h.billing_account_id, h.amount FROM funding_command_hold c"
        " JOIN funding_hold h ON h.id = c.hold_id WHERE c.command_id = %s",
        (command_id,),
    ).fetchone()
    if existing is not None:
        if existing[1] != account_id or existing[2] != amount:
            raise ValueError("funding command request mismatch")
        return existing[0]
    hold_id = reserve(conn, account_id, amount, held_at=held_at)
    conn.execute(
        "INSERT INTO funding_command_hold (command_id, hold_id, billing_account_id)"
        " VALUES (%s, %s, %s)",
        (command_id, hold_id, account_id),
    )
    return hold_id

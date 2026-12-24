"""Settlement (app/billing/settlement.py), read and written under the account lock, and
the account's balance and ledger computed from payments, ABRs, refunds and balance
actions."""

import weakref
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

import psycopg

from app.billing import settlement
from app.billing.model import (
    Account,
)
from app.repository._sql import Row, fetch_all, fetch_one, money, present
from app.repository.billing.bills import record_bill_state
from app.repository.billing.rates import FEE_NAME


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
        + present(conn.execute(BALANCE_ACTION_LEDGER, {"id": billing_account_id}).fetchone())[0]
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
    exists = present(
        conn.execute("SELECT to_regclass('funding_consumption') IS NOT NULL").fetchone()
    )[0]
    if exists:
        _LEDGER_SEEN.add(conn)
    return exists


# connections that have seen the balance ledger tables (has_balance_ledger)
_LEDGER_SEEN: "weakref.WeakSet[psycopg.Connection]" = weakref.WeakSet()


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

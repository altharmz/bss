"""Customer bills (TMF678): written by the billing run, their state history, and what a
bill collected (its ABRs, allocations and taxes)."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.types.range import Range

from app.billing import settlement
from app.billing.model import (
    Account,
    NewBill,
    StoredBill,
)
from app.repository._sql import Row, fetch_all, fetch_one, money, returning, select_page
from app.repository.billing.inputs import _date_range, _daterange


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


def bill_state_history(conn: psycopg.Connection, bill_id: UUID) -> list[Row]:
    return fetch_all(
        conn,
        "SELECT * FROM customer_bill_state_change WHERE customer_bill_id = %s ORDER BY seq",
        (bill_id,),
    )

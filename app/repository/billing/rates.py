"""Applied customer billing rates (ABRs, TMF678). Only the billing run writes them."""

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid5

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb
from psycopg.types.range import Range

from app.billing.model import (
    Account,
    AppliedTax,
    NewAbr,
    StoredAbr,
)
from app.repository._sql import Row, fetch_all, fetch_one, money, returning, select_page
from app.repository.billing.inputs import _date_range, _daterange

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


def get_abr(conn: psycopg.Connection, abr_id: UUID) -> Row | None:
    return fetch_one(conn, "SELECT * FROM applied_customer_billing_rate WHERE id = %s", (abr_id,))


def page_abrs(
    conn: psycopg.Connection, *, where: dict[str, Any], offset: int, limit: int
) -> tuple[list[Row], bool]:
    return select_page(
        conn, "applied_customer_billing_rate", where=where, offset=offset, limit=limit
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

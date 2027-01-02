"""The billing core's view of one account: the account, its products, their prices
(rows -> app/billing/model.py; the core never sees a row)."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import psycopg
from psycopg import sql
from psycopg.types.range import Range

from app.billing.model import (
    Account,
    Commitment,
    DateRange,
    Discount,
    Exemption,
    OfferingChange,
    Price,
    Product,
    Tax,
)
from app.config import settings
from app.repository._sql import Row, fetch_all, fetch_one, present

# A product whose termination order is not visible yet is passed with the status it had
# before that order: a cancellation only ever happens to a product that has not started.
STATUS_BEFORE_TERMINATION = {
    "cancelled": "created",
    "terminated": "active",
    "pendingTerminate": "active",
}


def _status_before_termination(status: str) -> str:
    return STATUS_BEFORE_TERMINATION.get(status, status)


def _date_range(value: Range) -> DateRange:
    """The stored period; both of its bounds are always set."""
    return DateRange(present(value.lower, "period start"), present(value.upper, "period end"))


def _daterange(value: DateRange) -> Range:
    return Range(value.start, value.end, "[)")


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
            else _status_before_termination(row["status"]),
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
    """`recurring_price_rows` as the core's prices."""
    return tuple(price_of(row) for row in recurring_price_rows(conn, offering_ids))


def recurring_price_rows(conn: psycopg.Connection, offering_ids: list[UUID]) -> list[Row]:
    """Every recurring price attached to these offerings, in any currency, with the
    percentage discounts linked to it. Not filtered by time: a price change only takes
    effect at or after the moment it was made, and the core looks prices up at midnights
    <= as_of."""
    return fetch_all(
        conn,
        """
        SELECT id, product_offering_id, name, amount, currency, valid_for, details,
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

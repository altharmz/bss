"""TMF620 catalog: the price rules that specifications, prices and offerings share."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import psycopg

from app.api.common import (
    Money,
    billing_tz,
)
from app.api.errors import (
    Problem,
    conflict,
    unprocessable,
)
from app.billing.core import tax_of
from app.network import kind
from app.ordering import network as network_orders
from app.repository import catalog
from app.repository._sql import (
    Row,
    is_referenced,
)

RELY_ON = "relyOn"  # a discount's popRelationship to the recurring price it alters
DISCOUNTED_BY = "discountedBy"  # a recurring price's popRelationship to its discount


def _percentage_of(
    price_type: str, details: dict[str, Any], price: Money | None, lines: int | None
) -> Decimal | None:
    """The percentage of a percentage discount (docs/decisions/catalog.md, "Percentage
    discounts"): a discount's TMF620 `percentage`, 0 < p <= 100 with at most 2 decimals; it
    has no price of its own and is no multi-line tier (ValueError otherwise). None for any
    other price, where a percentage stays a record."""
    raw = details.get("percentage")
    if price_type != "discount" or raw is None:
        return None
    if lines is not None:
        raise ValueError("a multi-line discount takes an amount off, not a percentage")
    if price is not None:
        raise ValueError(
            "a percentage discount has no price of its own: it takes its percentage off the"
            " recurring price it relies on"
        )
    value = Decimal(str(raw))
    if not 0 < value <= 100 or value != value.quantize(Decimal("0.01")):
        raise ValueError("percentage must be more than 0 and at most 100, with at most 2 decimals")
    return value


def _sync_discounts(conn: psycopg.Connection, offering_id: UUID) -> None:
    """The links of the offering's percentage discounts, from popRelationship: a discount's
    `relyOn` entry names a recurring price of the offering (422 otherwise), a recurring
    price's `discountedBy` entry may name one of its percentage discounts; every percentage
    discount alters at least one price. A link a charge was priced with stays (409)."""
    prices = catalog.prices_of_offering(conn, offering_id)
    by_id = {str(p["id"]): p for p in prices}
    links: set[tuple[UUID, UUID]] = set()
    for price in prices:
        relationships = price["details"].get("popRelationship") or []
        for n, relationship in enumerate(relationships):
            target = by_id.get(str(relationship.get("id", "")).lower())
            kind = relationship.get("relationshipType")
            if price["alteration_percentage"] is not None and kind == RELY_ON:
                if target is None or target["price_type"] != "recurring":
                    raise unprocessable(
                        f"productOfferingPrice {price['id']}: popRelationship.{n}.id must name"
                        " a recurring price of the same offering (relationshipType relyOn)"
                    )
                links.add((price["id"], target["id"]))
            if (
                price["price_type"] == "recurring"
                and kind == DISCOUNTED_BY
                and target is not None
                and target["alteration_percentage"] is not None
            ):
                links.add((target["id"], price["id"]))
    stored = catalog.discount_links(conn, offering_id)
    used = catalog.discounts_that_priced(conn, sorted({d for d, _ in stored - links}))
    if used:
        raise conflict(
            f"productOfferingPrice {sorted(used)[0]}: a percentage discount that priced charges"
            " keeps the prices it alters: end its validFor and attach a new price"
        )
    for price in prices:
        if price["alteration_percentage"] is not None and all(d != price["id"] for d, _ in links):
            raise unprocessable(
                f"productOfferingPrice {price['id']}: a percentage discount alters a recurring"
                " price of its offering: popRelationship [{id, relationshipType: relyOn}]"
            )
    if links != stored:
        catalog.replace_discount_links(conn, offering_id, links)


def tax_problems(tax: list[dict[str, Any]] | None, price: Money | None) -> list[Problem]:
    """A price's tax items, as billing applies them (docs/decisions/billing-core.md#taxes-
    2026-10-18): each names a taxCategory (once) and a taxRate in percent, 0..100; a
    taxAmount, if sent, is the tax of a full month, price x rate / 100, in its currency.
    Shape and types are the spec's (checked before)."""
    problems: list[Problem] = []
    seen: set[str] = set()
    for n, item in enumerate(tax or ()):
        path = f"tax.{n}"
        category, rate = item.get("taxCategory"), item.get("taxRate")
        if not category:
            problems.append((f"{path}.taxCategory", "required (billing groups taxes by it)", False))
        elif category in seen:
            problems.append((f"{path}.taxCategory", f"{category} twice on one price", False))
        else:
            seen.add(category)
        if rate is None:
            problems.append((f"{path}.taxRate", "required (a rate in percent)", False))
            continue
        if not 0 <= rate <= 100:
            problems.append((f"{path}.taxRate", "must be a percent from 0 to 100", False))
            continue
        sent = item.get("taxAmount")
        if sent is None:
            continue
        if price is None:
            problems.append((f"{path}.taxAmount", "needs the price it is the tax of", False))
        elif sent.get("unit") != price.unit or sent.get("value") != tax_of(price.value, rate):
            problems.append(
                (
                    f"{path}.taxAmount",
                    f"must be {tax_of(price.value, rate)} {price.unit} (price x taxRate / 100)",
                    False,
                )
            )
    return problems


# The D-W18 refusal names how many products a price end would leave unpriced up to this
# many; beyond it, "more than N" (#331: counting a whole large offering broke the budget).
GAP_COUNT_CAP = 1000


def _first_uncovered_day(end: datetime) -> date:
    """A price valid until `end` (exclusive) prices every midnight before it: the first
    business date whose midnight it no longer covers."""
    local = end.astimezone(billing_tz())
    return local.date() if local.time() == time.min else local.date() + timedelta(days=1)


def _no_gap(conn: psycopg.Connection, price: Row, new_end: datetime) -> None:
    """Ending (or moving the end of) a recurring price must not leave a product of its
    offering without a price: billing prices every period at its first billable day's
    midnight, and a price can never be created in the past to fill a gap later
    (stage 4 design, D-W18). Allowed if a successor of the same type and currency starts
    exactly at the new end, or if every such product is terminated by then."""
    offering_id = price["product_offering_id"]
    if offering_id is None or price["price_type"] != "recurring":
        return  # an unattached price prices nothing; one-time prices are not billed
    if catalog.successor_price(
        conn,
        offering_id=offering_id,
        price_type=price["price_type"],
        currency=price["currency"],
        starts_at=new_end,
        exclude_id=price["id"],
    ):
        return
    day = _first_uncovered_day(new_end)
    uncovered = catalog.count_products_billable_from(
        conn, offering_id=offering_id, currency=price["currency"], day=day, cap=GAP_COUNT_CAP
    )
    if uncovered:
        count = f"more than {GAP_COUNT_CAP}" if uncovered > GAP_COUNT_CAP else str(uncovered)
        raise conflict(
            f"validFor.endDateTime would leave {count} product(s) of this offering"
            f" in {price['currency']} without a price from {day}: terminate them by then,"
            " or attach a price that starts exactly at the new end"
        )


def _check_pool(
    conn: psycopg.Connection, offering_id: UUID, prices: list[Row], *, pooled: bool | None = None
) -> None:
    """A pooled offering (network profile dataPool 1) renews monthly: its pool period is the
    account's billing month (docs/decisions/usage.md, "Pooled data"). `pooled`: the profile
    being written, else the stored offering's."""
    recurring = [p for p in prices if p["price_type"] == "recurring"]
    if not recurring:
        return
    if pooled is None:
        pooled = bool((network_orders.offering_profile(conn, offering_id) or {}).get("dataPool"))
    if not pooled:
        return
    for price in recurring:
        if (price["recurring_period"], price["recurring_period_length"]) != ("monthly", 1):
            raise unprocessable(
                "a dataPool offering takes a monthly recurring price: its pool period is the"
                " account's billing month"
            )


def _check_cadence(conn: psycopg.Connection, offering_id: UUID, price: Row) -> None:
    if price["price_type"] != "recurring":
        return
    for other in catalog.prices_of_offering(conn, offering_id):
        if (
            other["id"] != price["id"]
            and other["price_type"] == "recurring"
            and other["currency"] == price["currency"]
            and (other["recurring_period"], other["recurring_period_length"])
            != (price["recurring_period"], price["recurring_period_length"])
        ):
            raise conflict(
                "successor prices must keep the offering's charge interval; "
                "use another offering to change the subscription interval"
            )


# --- deletes ---
# Only what nothing references is deleted (409 otherwise, naming the references). An
# offering that was ever ordered keeps itself and all its prices, so billing history and
# future bills never change; such an entry is retired instead.

ORDERED = {
    "product": ("product", "product_offering_id"),
    "productOrderItem": ("product_order_item", "product_offering_id"),
}


def _ever_ordered(conn: psycopg.Connection, offering_id: UUID) -> bool:
    return is_referenced(conn, offering_id, ORDERED)


def _check_kind(conn: psycopg.Connection, offering_id: UUID, price_type: str) -> None:
    """Only a plan has a recurring price (an add-on pack and a pay-as-you-go offering do
    not), and only a pay-as-you-go offering has a usage price (a plan's usage is included)."""
    offering = catalog.get_product_offering(conn, offering_id)
    assert offering is not None  # the caller is creating or changing it
    offering_kind = kind.kind_of(offering["details"])
    if price_type == "recurring" and offering_kind != kind.PLAN:
        raise unprocessable(f"a {offering_kind} offering has no recurring price")
    if price_type == "usage" and offering_kind != kind.PAY_AS_YOU_GO:
        raise unprocessable(f"a {offering_kind} offering has no usage price")


def _check_discount(conn: psycopg.Connection, offering_id: UUID, price: Row) -> None:
    """A multi-line discount (unit `lines`) prices only a plan, for the plan's period; on a
    plan, a discount with a unit of measure must be one (docs/decisions/prepaid.md). A
    discount without a unit stays a record, on any offering."""
    if price["price_type"] != "discount":
        return
    offering = catalog.get_product_offering(conn, offering_id)
    assert offering is not None  # the caller is creating or changing it
    offering_kind = kind.kind_of(offering["details"])
    if price["alteration_lines"] is not None and offering_kind != kind.PLAN:
        raise unprocessable(f"a {offering_kind} offering has no multi-line discount")
    if (
        price["alteration_lines"] is None
        and offering_kind == kind.PLAN
        and price["details"].get("unitOfMeasure") is not None
    ):
        raise unprocessable(
            "a discount of a plan offering with a unitOfMeasure is a multi-line tier:"
            " unitOfMeasure {amount: N, units: lines}, N 2 or more"
        )
    if price["alteration_lines"] is None:
        return
    for other in catalog.prices_of_offering(conn, offering_id):
        if (
            other["price_type"] == "recurring"
            and other["currency"] == price["currency"]
            and other["recurring_period"] != price["recurring_period"]
        ):
            raise unprocessable(
                "a multi-line discount's recurringChargePeriodType must be the plan's"
                f" ({other['recurring_period']})"
            )


def _not_in_the_past(price_id: UUID, start: datetime, now: datetime) -> None:
    # Stage 3 catch-up billing charges every day since a product's start at the price
    # valid then: a price that starts in the past would add back-charges for days that
    # were already billed (or were free).
    if start < now:
        raise conflict(
            f"productOfferingPrice {price_id}: validFor.startDateTime is in the past;"
            " a price can only take effect from now on"
        )

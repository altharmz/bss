"""Read-only TMF recurring price views; the billing engine remains authoritative."""

from datetime import date
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from app.api.common import money, ref
from app.billing.core import discount_at, percent_of, tax_of
from app.billing.model import Price, Tax

CATALOG_BASE = "/tmf-api/productCatalogManagement/v5"


def tax_on(amount: Decimal, taxes: tuple[Tax, ...]) -> Decimal:
    """The tax of a full interval of `amount`: each tax item rounded once, as billing does.
    The view ignores the account's exemptions; the ABRs show what was applied."""
    return sum((tax_of(amount, t.rate) for t in taxes), Decimal("0.00"))


def total_rate(taxes: tuple[Tax, ...]) -> Decimal:
    return sum((t.rate for t in taxes), Decimal(0))


def unit_text(quantity: dict[str, Any]) -> str:
    """TMF620's unitOfMeasure is a Quantity; TMF622/637 state it as text ("Could be
    minutes, GB..."): its units, after the amount unless that is 1."""
    units = quantity.get("units", "")
    amount = quantity.get("amount", 1)
    return units if amount == 1 else f"{amount} {units}".strip()


PERIOD_ONE = {"daily": "day", "weekly": "week", "monthly": "month", "yearly": "year"}
PERIOD_MANY = {"daily": "days", "weekly": "weeks", "monthly": "months", "yearly": "years"}


def period_text(recurring_period: str, recurring_period_length: int) -> str:
    if recurring_period_length == 1:
        return PERIOD_ONE[recurring_period]
    return f"{recurring_period_length} {PERIOD_MANY[recurring_period]}"


def alterations(price: Price | None, day: date | None, tz: ZoneInfo) -> list[dict[str, Any]]:
    """TMF622/637 priceAlteration of a recurring price: its percentage discount valid at
    midnight of `day` (docs/decisions/catalog.md, "Percentage discounts"), with what it takes
    off a full period. Empty without one (or without a day, a draft order's item)."""
    if price is None or day is None:
        return []
    discount = discount_at(price, day, tz)
    if discount is None:
        return []
    return [
        {
            **({} if discount.name is None else {"name": discount.name}),
            "priceType": "discount",
            "priority": 1,
            "recurringChargePeriod": period_text(
                price.recurring_period, price.recurring_period_length
            ),
            "productOfferingPrice": ref(
                "ProductOfferingPrice",
                f"{CATALOG_BASE}/productOfferingPrice/{discount.id}",
                discount.id,
                discount.name,
            ),
            "price": {
                "percentage": discount.percentage,
                "dutyFreeAmount": money(
                    percent_of(price.amount, discount.percentage), price.currency
                ),
                "@type": "Price",
            },
            "@type": "PriceAlteration",
        }
    ]


def monthly_price(
    amount: Decimal,
    currency: str,
    *,
    resource_type: str,
    price_id: Any = None,
    name: str = "Monthly subscription",
    tax: Decimal = Decimal("0.00"),
    tax_rate: Decimal | None = Decimal(0),
    unit_of_measure: dict[str, Any] | None = None,
    billing_account: dict[str, Any] | None = None,
    price_name: str | None = None,
    recurring_period: str = "monthly",
    recurring_period_length: int = 1,
    price_alteration: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """`tax`: the tax on `amount`; `tax_rate`: Price.taxRate in percent (None: omitted -
    a total over items taxed at different rates has no one rate). `price_id`: the
    catalog price it comes from (named `price_name`, default `name`). `unit_of_measure`: the
    catalog price's, if it has one. `price_alteration`: its percentage discount
    (`alterations`); the amounts are the price's, before it."""
    body: dict[str, Any] = {
        "name": name,
        "description": "Full monthly recurring fee; actual charges are prorated by billing.",
        "priceType": "recurring",
        "recurringChargePeriod": period_text(recurring_period, recurring_period_length),
        "price": {
            "dutyFreeAmount": money(amount, currency),
            "taxIncludedAmount": money(amount + tax, currency),
            **({} if tax_rate is None else {"taxRate": tax_rate}),
            "@type": "Price",
        },
        "priceAlteration": price_alteration or [],
        "@type": resource_type,
    }
    if unit_of_measure is not None:
        body["unitOfMeasure"] = unit_text(unit_of_measure)
    if (recurring_period, recurring_period_length) != ("monthly", 1):
        body["description"] = "Full recurring fee; actual charges are prorated by billing."
    if billing_account is not None:
        body["billingAccount"] = billing_account
    if price_id is not None:
        body["productOfferingPrice"] = ref(
            "ProductOfferingPrice",
            f"{CATALOG_BASE}/productOfferingPrice/{price_id}",
            price_id,
            price_name or name,
        )
    return body

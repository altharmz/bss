"""TMF620 percentage discounts on prepaid plans (issue #532): every interval quote takes the
percentage discount valid on its start date off the recurring price, then the multi-line
tier off the result. docs/decisions/catalog.md, "Percentage discounts"."""
# ruff: noqa: F811

from decimal import Decimal as D

import pytest

from tests import apidata, timeline
from tests.apiclient import decimals
from tests.builders.prepaid.prepaid_plans import (  # noqa: F401 - fixtures
    ACCOUNTS,
    RATES,
    at,
    balance,
    build,
    create,
    offering,
    price,
    stubs,
)
from tests.builders.prepaid.prepaid_renewal_producer import tick

pytestmark = pytest.mark.capability("worker.percentageDiscounts")


def percent(api, recurring, percentage=10):
    return create(
        api,
        "productOfferingPrice",
        {
            "@type": "ProductOfferingPrice",
            "name": f"{percentage}% off",
            "lifecycleStatus": "Active",
            "priceType": "discount",
            "percentage": percentage,
            "validFor": {"startDateTime": timeline.iso(timeline.START)},
            "popRelationship": [
                {
                    "id": recurring["id"],
                    "relationshipType": "relyOn",
                    "@type": "ProductOfferingPriceRelationship",
                }
            ],
        },
    )


def tier(api, lines, value):
    return create(
        api,
        "productOfferingPrice",
        {
            "@type": "ProductOfferingPrice",
            "name": f"{lines}+ lines",
            "lifecycleStatus": "Active",
            "priceType": "discount",
            "price": {"unit": "USD", "value": value},
            "validFor": {"startDateTime": timeline.iso(timeline.START)},
            "unitOfMeasure": {"units": "lines", "amount": lines},
            "recurringChargePeriodType": "monthly",
        },
    )


@pytest.fixture
def world(api, db_conn, build):
    """Plan 30 a month (+20% VAT) with 10% off, and a 2-line tier of 5 off."""
    monthly = price(api, "recurring", 30, "Monthly", "monthly", 1)
    discount = percent(api, monthly)
    plan = offering(api, "Plan 30", [monthly, discount, tier(api, 2, 5)])
    made = build("1000", fee=False)
    made.plan, made.discount = plan, discount
    return made


def buy(api, db_conn, world) -> dict:
    placed = apidata.order(api, world.acc, apidata.add_item(world.plan))
    tick(db_conn, api.clock.now())
    done = api.get(placed["href"]).json()
    assert done["state"] == "completed", done
    return apidata.product_of(api, done)


def charges(db_conn, product_id) -> list[tuple]:
    """(amount, tax, percentage discount, tier) of the product's recurring ABRs, oldest first."""
    db_conn.commit()
    rows = db_conn.execute(
        "SELECT amount, tax_amount, percent_discount_amount, discount_amount"
        " FROM applied_customer_billing_rate WHERE product_id = %s AND charge_type = 'recurring'"
        " ORDER BY applied_at, id",
        (product_id,),
    ).fetchall()
    db_conn.commit()
    return [tuple(row) for row in rows]


def test_a_purchase_and_its_renewal_are_charged_net_of_the_percentage(api, db_conn, world):
    product = buy(api, db_conn, world)
    # 30 less 10% = 27.00, VAT on the net 5.40
    assert charges(db_conn, product["id"]) == [(D("27.00"), D("5.40"), D("3.00"), D("0.00"))]
    granted = db_conn.execute(
        "SELECT amount, upper(period) FROM funded_interval WHERE product_id = %s",
        (product["id"],),
    ).fetchone()
    db_conn.commit()
    assert granted[0] == D("27.00")  # a termination credit refunds the net
    assert balance(db_conn, world.acc) == D("1000") - D("32.40")
    api.clock.set(at(granted[1]))
    tick(db_conn, api.clock.now())
    assert charges(db_conn, product["id"])[-1] == (D("27.00"), D("5.40"), D("3.00"), D("0.00"))
    assert balance(db_conn, world.acc) == D("1000") - 2 * D("32.40")


def test_the_multi_line_tier_comes_off_after_the_percentage(api, db_conn, world):
    buy(api, db_conn, world)
    second = buy(api, db_conn, world)
    # 30 less 10% = 27, less the 2-line tier 5 = 22.00, VAT 4.40
    assert charges(db_conn, second["id"]) == [(D("22.00"), D("4.40"), D("3.00"), D("5.00"))]
    (rate,) = api.get(f"{RATES}?product.id={second['id']}").json()
    assert rate["taxExcludedAmount"]["value"] == D("22.00")
    assert "; 10% discount −$3.00 (productOfferingPrice" in rate["description"]
    assert "; multi-line discount −$5.00 (productOfferingPrice" in rate["description"]


def test_first_charge_shows_the_percentage_discount(api, db_conn, world):
    preview = api.get(
        f"{ACCOUNTS}/{world.acc['id']}/firstCharge?productOffering.id={world.plan['id']}"
        f"&startDate={timeline.START.date()}"
    )
    assert preview.status_code == 200, preview.text
    body = decimals(preview)
    assert body["price"]["value"] == D("30.00")  # the full price
    assert body["percentageDiscount"] == {
        "percentage": D("10.00"),
        "amount": {"unit": "USD", "value": D("3.00")},
        "productOfferingPrice": {"id": world.discount["id"]},
    }
    assert "discount" not in body  # one line: no tier
    assert body["required"]["value"] == D("32.40")

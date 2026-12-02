"""TMF620 percentage discounts (issue #532): a `discount` price with `percentage`, linked to a
recurring price of its offering by popRelationship, prices that price's charges net of it.
docs/decisions/catalog.md, "Percentage discounts". Bills are written by real runs on the
injected clock; every response is contract-checked."""

from datetime import date
from decimal import Decimal

import pytest

from app.repository import presentation
from tests import apidata
from tests.apiclient import decimals
from tests.apidata import CATALOG, PRODUCT, RATE, START, tax_item
from tests.builders.billing.billing_db import add, at, bill, delete
from tests.timeline import iso, midnight

D = Decimal
PRICE = f"{CATALOG}/productOfferingPrice"
OFFERING = f"{CATALOG}/productOffering"

pytestmark = pytest.mark.capability("worker.percentageDiscounts")


def post(api, url, body) -> dict:
    response = api.post(url, body)
    assert response.status_code == 201, response.text
    return response.json()


def recurring_price(api, value=300, **over) -> dict:
    return post(
        api,
        PRICE,
        {
            "@type": "ProductOfferingPrice",
            "name": "Monthly",
            "lifecycleStatus": "Active",
            "priceType": "recurring",
            "recurringChargePeriodType": "monthly",
            "price": {"unit": "USD", "value": value},
            "validFor": {"startDateTime": START},
            "tax": [tax_item("VAT", 20)],
            **over,
        },
    )


def discount_body(percentage=10, relies_on: dict | None = None, **over) -> dict:
    body = {
        "@type": "ProductOfferingPrice",
        "name": f"{percentage}% off",
        "lifecycleStatus": "Active",
        "priceType": "discount",
        "percentage": percentage,
        "validFor": {"startDateTime": START},
        **over,
    }
    if relies_on is not None:
        body["popRelationship"] = [
            {
                "id": relies_on["id"],
                "relationshipType": "relyOn",
                "@type": "ProductOfferingPriceRelationship",
            }
        ]
    return body


def offering_of(api, *prices: dict, name="Fiber 100") -> dict:
    spec = post(
        api,
        f"{CATALOG}/productSpecification",
        {"@type": "ProductSpecification", "name": "Fiber", "lifecycleStatus": "Active"},
    )
    return post(
        api,
        OFFERING,
        {
            "@type": "ProductOffering",
            "name": name,
            "lifecycleStatus": "Active",
            "validFor": {"startDateTime": START},
            "productSpecification": {"id": spec["id"], "@type": "ProductSpecificationRef"},
            "productOfferingPrice": [
                {"id": p["id"], "@type": "ProductOfferingPriceRef"} for p in prices
            ],
        },
    )


@pytest.fixture
def ten_percent(api):
    """300.00 a month plus 20% VAT, with a 10% discount relying on it."""
    monthly = recurring_price(api)
    discount = post(api, PRICE, discount_body(10, monthly))
    return offering_of(api, monthly, discount), monthly, discount


def rates(api, account) -> list[dict]:
    return decimals(api.get(f"{RATE}?billingAccount.id={account['id']}"))


def stored(db_conn, account) -> list[tuple]:
    """(type, amount, tax, percent discount amount, its price) of each ABR, oldest first."""
    rows = db_conn.execute(
        "SELECT charge_type::text, amount, tax_amount, percent_discount_amount,"
        " percent_discount_price_id::text FROM applied_customer_billing_rate"
        " WHERE billing_account_id = %s ORDER BY lower(period), charge_type, id",
        (account["id"],),
    ).fetchall()
    db_conn.commit()
    return [tuple(row) for row in rows]


# --- postpaid charges ---


def test_a_full_month_is_charged_net_of_the_discount_and_taxed_on_the_net(
    api, db_conn, ten_percent
):
    offering, _, discount = ten_percent
    account = apidata.account(api)
    add(api, account, offering, date(2026, 12, 1), on=at(date(2026, 11, 20)))
    bill(db_conn, account, date(2026, 12, 1))
    assert stored(db_conn, account) == [
        ("recurring", D("270.00"), D("54.00"), D("30.00"), discount["id"])
    ]
    (rate,) = rates(api, account)
    assert rate["taxExcludedAmount"]["value"] == D("270.00")
    assert rate["taxIncludedAmount"]["value"] == D("324.00")
    assert rate["description"].endswith(
        f"; 10% discount −$30.00 (productOfferingPrice {discount['id']})"
    )
    # the stored charge is checked with its discount: the next run writes nothing
    assert bill(db_conn, account, date(2026, 12, 2)).abrs == ()


def test_a_prorated_segment_takes_the_percentage_of_its_prorated_amount(api, db_conn, ten_percent):
    offering, _, discount = ten_percent
    account = apidata.account(api)
    add(api, account, offering, date(2026, 12, 10), on=at(date(2026, 11, 20)))
    bill(db_conn, account, date(2026, 12, 10))
    # 300 x 22 / 31 = 212.90; 10% of it 21.29 (rounded once); net 191.61, VAT 38.32
    assert stored(db_conn, account) == [
        ("recurring", D("191.61"), D("38.32"), D("21.29"), discount["id"])
    ]


def test_the_largest_valid_discount_applies_and_discounts_never_stack(api, db_conn):
    monthly = recurring_price(api)
    small = post(api, PRICE, discount_body(10, monthly))
    large = post(api, PRICE, discount_body(25, monthly))
    offering = offering_of(api, monthly, small, large)
    account = apidata.account(api)
    add(api, account, offering, date(2026, 12, 1), on=at(date(2026, 11, 20)))
    bill(db_conn, account, date(2026, 12, 1))
    assert stored(db_conn, account) == [
        ("recurring", D("225.00"), D("45.00"), D("75.00"), large["id"])
    ]


def test_a_discount_starting_mid_period_applies_from_the_next_period(api, db_conn):
    monthly = recurring_price(api)
    later = post(
        api,
        PRICE,
        discount_body(10, monthly, validFor={"startDateTime": iso(midnight(date(2026, 12, 15)))}),
    )
    offering = offering_of(api, monthly, later)
    account = apidata.account(api)
    add(api, account, offering, date(2026, 12, 1), on=at(date(2026, 11, 20)))
    bill(db_conn, account, date(2026, 12, 1))
    bill(db_conn, account, date(2027, 1, 1))
    assert [row[:4] for row in stored(db_conn, account)] == [
        ("recurring", D("300.00"), D("60.00"), D("0.00")),
        ("recurring", D("270.00"), D("54.00"), D("30.00")),
    ]


def test_a_termination_refunds_the_net_of_the_discounted_charge(api, db_conn, ten_percent):
    offering, _, _ = ten_percent
    account = apidata.account(api)
    product = add(api, account, offering, date(2026, 12, 1), on=at(date(2026, 11, 20)))
    bill(db_conn, account, date(2026, 12, 1))
    delete(api, account, product, date(2026, 12, 16), on=at(date(2026, 12, 5)))
    bill(db_conn, account, date(2026, 12, 6))
    # kept: 300 x 15 / 31 = 145.16, less 10% (14.52) = 130.64; refunded 270.00 - 130.64
    charge, refund = stored(db_conn, account)
    assert charge[:2] == ("recurring", D("270.00"))
    assert refund[:3] == ("refund", D("-139.36"), D("-27.87"))
    assert refund[3:] == (D("0.00"), None)


def test_a_recurring_price_may_name_its_discount_with_discounted_by(api, db_conn):
    discount = post(api, PRICE, discount_body(20))  # no relyOn: the recurring price names it
    monthly = recurring_price(
        api,
        popRelationship=[
            {
                "id": discount["id"],
                "relationshipType": "discountedBy",
                "@type": "ProductOfferingPriceRelationship",
            }
        ],
    )
    offering = offering_of(api, discount, monthly)
    account = apidata.account(api)
    add(api, account, offering, date(2026, 12, 1), on=at(date(2026, 11, 20)))
    bill(db_conn, account, date(2026, 12, 1))
    assert stored(db_conn, account) == [
        ("recurring", D("240.00"), D("48.00"), D("60.00"), discount["id"])
    ]


def test_the_bill_line_names_both_discounts():
    row = {
        "offering_name": "Plan X",
        "currency": "USD",
        "percent_discount_price_id": "p",
        "percent_discount_percentage": D("12.50"),
        "percent_discount_amount": D("3.75"),
        "discount_price_id": "t",
        "discount_amount": D("5.00"),
    }
    assert presentation._charge_name(row) == (
        "Plan X (12.5% discount −$3.75; multi-line discount −$5.00)"
    )
    assert presentation._charge_name({"offering_name": "Plan X", "currency": "USD"}) == "Plan X"


# --- TMF622 / TMF637 priceAlteration ---


def test_the_order_item_and_the_product_show_the_discount_as_a_price_alteration(api, ten_percent):
    offering, monthly, discount = ten_percent
    account = apidata.account(api)
    api.clock.set(at(date(2026, 11, 20)))
    placed = apidata.order(
        api,
        account,
        apidata.add_item(offering),
        requestedStartDate=iso(midnight(date(2026, 12, 1))),
    )
    expected = [
        {
            "name": "10% off",
            "priceType": "discount",
            "priority": 1,
            "recurringChargePeriod": "month",
            "productOfferingPrice": {
                "id": discount["id"],
                "href": f"{PRICE}/{discount['id']}",
                "name": "10% off",
                "@type": "ProductOfferingPriceRef",
                "@referredType": "ProductOfferingPrice",
            },
            "price": {
                "percentage": 10,
                "dutyFreeAmount": {"unit": "USD", "value": 30},
                "@type": "Price",
            },
            "@type": "PriceAlteration",
        }
    ]
    (item_price,) = placed["productOrderItem"][0]["itemPrice"]
    assert item_price["price"]["dutyFreeAmount"]["value"] == 300  # the price, before it
    assert item_price["priceAlteration"] == expected
    product = apidata.product_of(api, placed)
    api.clock.set(at(date(2026, 12, 2)))
    (product_price,) = api.get(f"{PRODUCT}/{product['id']}").json()["productPrice"]
    assert product_price["productOfferingPrice"]["id"] == monthly["id"]
    assert product_price["priceAlteration"] == expected


def test_a_plain_offering_still_answers_no_price_alteration(api):
    offering = apidata.sellable_offering(api)
    account = apidata.account(api)
    product = add(api, account, offering, date(2026, 12, 1), on=at(date(2026, 11, 20)))
    api.clock.set(at(date(2026, 12, 2)))
    (product_price,) = api.get(f"{PRODUCT}/{product['id']}").json()["productPrice"]
    assert product_price["priceAlteration"] == []


# --- catalog rules ---


@pytest.mark.parametrize(
    ("over", "message"),
    [
        ({"price": {"unit": "USD", "value": 5}}, "no price of its own"),
        ({"percentage": 0}, "more than 0 and at most 100"),
        ({"percentage": 100.5}, "more than 0 and at most 100"),
        ({"percentage": 10.555}, "at most 2 decimals"),
        (
            {
                "unitOfMeasure": {"amount": 2, "units": "lines"},
                "recurringChargePeriodType": "monthly",
            },
            "not a percentage",
        ),
    ],
)
def test_a_bad_percentage_discount_is_refused(api, over, message):
    refused = api.post(PRICE, discount_body() | over)
    assert refused.status_code == 422, refused.text
    assert message in refused.json()["message"]


def test_a_percentage_on_another_price_type_stays_a_record(api, db_conn):
    allowance = post(
        api, PRICE, discount_body(priceType="allowance", price={"unit": "USD", "value": 1})
    )
    assert allowance["percentage"] == 10
    row = db_conn.execute(
        "SELECT alteration_percentage FROM product_offering_price WHERE id = %s",
        (allowance["id"],),
    ).fetchone()
    db_conn.commit()
    assert row == (None,)


def test_a_percentage_discount_must_alter_a_recurring_price_of_its_offering(api):
    monthly = recurring_price(api)
    other = recurring_price(api)
    fee = post(
        api,
        PRICE,
        {
            "@type": "ProductOfferingPrice",
            "name": "Activation",
            "lifecycleStatus": "Active",
            "priceType": "oneTime",
            "price": {"unit": "USD", "value": 10},
            "validFor": {"startDateTime": START},
        },
    )
    offering = offering_of(api, monthly, fee)
    for target in (None, other, fee, {"id": "1741"}):
        discount = post(api, PRICE, discount_body(10, target))
        refused = api.patch(
            f"{OFFERING}/{offering['id']}",
            {"productOfferingPrice": [{"id": p["id"]} for p in (monthly, fee, discount)]},
        )
        assert refused.status_code == 422, (target, refused.text)
        assert "recurring price" in refused.json()["message"]
    good = post(api, PRICE, discount_body(10, monthly))
    attached = api.patch(
        f"{OFFERING}/{offering['id']}",
        {"productOfferingPrice": [{"id": p["id"]} for p in (monthly, fee, good)]},
    )
    assert attached.status_code == 200, attached.text  # attached with no amount of its own


def test_a_discount_is_frozen_once_it_priced_a_charge(api, db_conn, ten_percent):
    offering, monthly, discount = ten_percent
    # before anything was charged, its percentage may change
    changed = api.patch(f"{PRICE}/{discount['id']}", {"percentage": 15})
    assert changed.status_code == 200, changed.text
    # the recurring price it alters cannot go while the discount does
    altered = api.delete(f"{PRICE}/{monthly['id']}")
    assert altered.status_code == 409 and "delete the discount first" in altered.json()["message"]
    account = apidata.account(api)
    add(api, account, offering, date(2026, 12, 1), on=at(date(2026, 11, 20)))
    bill(db_conn, account, date(2026, 12, 1))
    assert stored(db_conn, account)[0][1:4] == (D("255.00"), D("51.00"), D("45.00"))
    for change in ({"percentage": 20}, {"popRelationship": []}, {"popRelationship": None}):
        refused = api.patch(f"{PRICE}/{discount['id']}", change)
        assert refused.status_code == 409, (change, refused.text)
    assert api.patch(f"{PRICE}/{discount['id']}", {"percentage": 15}).status_code == 200
    assert api.patch(f"{PRICE}/{discount['id']}", {"name": "Promo"}).status_code == 200

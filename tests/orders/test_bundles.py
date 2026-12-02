"""Bundles (docs/decisions/catalog.md#bundles-2026-11-30-issue-531): a TMF620 bundle offering's
add item creates the bundle and one member product per bundled offering (its default count,
or the nested add items sent for it), linked by TMF637 productRelationship bundles /
bundledBy. Billing charges the bundle's prices only; suspending, resuming and ending the
bundle does the same to its members in the same order. Prepaid bundles (#544) are
tests/prepaid/test_prepaid_bundles.py.

The bundle costs 900 a month, a line 100 and a TV box 50 when sold alone; the account's
cycle day is 1. Clock: the API's FixedClock and dated billing runs."""

from datetime import date, timedelta
from decimal import Decimal as D
from uuid import UUID

import psycopg
import pytest

from app.repository import dunning as dunning_repo
from tests import apidata, timeline
from tests.apidata import ORDER, PRODUCT
from tests.builders.billing.billing_db import at, bill
from tests.builders.orders.api_order_cancel import CANCEL, cancel_body, order_of
from tests.builders.orders.api_product_writes import product_body
from tests.builders.orders.api_suspension import status_item
from tests.builders.prepaid import prepaid_plans
from tests.timeline import iso, midnight

OCT2, NOV1, DEC1 = date(2026, 10, 2), date(2026, 11, 1), date(2026, 12, 1)
QUALIFICATION = "/tmf-api/productOfferingQualification/v5/checkProductOfferingQualification"


def bundled(offering: dict, **option) -> dict:
    entry = {"id": offering["id"], "@type": "BundledProductOffering"}
    if option:
        entry["bundledProductOfferingOption"] = {
            "@type": "BundledProductOfferingOption",
            **option,
        }
    return entry


def offer(api, **kwargs) -> dict:
    """A sellable offering, its prices valid from timeline.START: created at the start
    of the timeline, whatever the clock says."""
    now = api.clock.now()
    api.clock.set(timeline.NOW)
    try:
        return apidata.sellable_offering(api, **kwargs)
    finally:
        api.clock.set(now)


def make_bundle(api, *entries: dict, value=900, **extra) -> dict:
    offering = offer(api, value=value, name="Family")
    response = api.patch(
        offering["href"], {"isBundle": True, "bundledProductOffering": list(entries), **extra}
    )
    assert response.status_code == 200, response.text
    return response.json()


def with_msisdn(api, offering: dict) -> dict:
    response = api.patch(
        offering["productSpecification"]["href"],
        {"resourceSpecification": [{"id": "msisdn", "@type": "ResourceSpecificationRef"}]},
    )
    assert response.status_code == 200, response.text
    return offering


def pool(api, count: int) -> list[dict]:
    response = api.post("/internal/v1/number/pool", {"areaCode": "415", "count": count})
    assert response.status_code == 201, response.text
    return response.json()["numbers"]


@pytest.fixture
def shop(api):
    """A bundle of 1 to 4 lines (2 by default) and exactly one TV box, and an account."""
    line = offer(api, value=100, name="Line")
    tv = offer(api, value=50, name="TV box")
    bundle = make_bundle(
        api,
        bundled(
            line, numberRelOfferLowerLimit=1, numberRelOfferDefault=2, numberRelOfferUpperLimit=4
        ),
        bundled(tv),
    )
    api.clock.set(at(OCT2))
    return bundle, line, tv, apidata.account(api)


def codes(order: dict) -> list[str]:
    return [m["code"] for m in order.get("productOrderErrorMessage", [])]


def place(api, account, *items, **over) -> dict:
    return apidata.order(api, account, *items, **over)


def items_of(order: dict) -> list[dict]:
    out = []

    def walk(items):
        for item in items:
            out.append(item)
            walk(item.get("productOrderItem", []))

    walk(order["productOrderItem"])
    return out


def members(api, bundle_product: dict) -> list[dict]:
    return [
        api.get(r["href"]).json()
        for r in bundle_product.get("productRelationship", [])
        if r["relationshipType"] == "bundles"
    ]


def ordered(api, shop, *nested, **over) -> tuple[dict, dict]:
    bundle, _, _, account = shop
    order = place(api, account, apidata.add_item(bundle, productOrderItem=list(nested)), **over)
    assert order["state"] == "completed", order
    return order, apidata.product_of(api, order)


# --- ordering and inventory ---


def test_a_bundle_order_creates_its_members_at_their_default_counts(api, shop):
    bundle, line, tv, account = shop
    order, product = ordered(api, shop)
    (top,) = order["productOrderItem"]
    assert [(i["id"], i["productOffering"]["id"]) for i in top["productOrderItem"]] == [
        ("1.1", line["id"]),
        ("1.2", line["id"]),
        ("1.3", tv["id"]),
    ]
    assert all(i["state"] == "completed" for i in items_of(order))
    assert product["isBundle"] is True
    assert product["productPrice"][0]["price"]["dutyFreeAmount"]["value"] == 900
    kids = members(api, product)
    assert sorted(k["productOffering"]["id"] for k in kids) == sorted(
        [line["id"], line["id"], tv["id"]]
    )
    for kid in kids:
        assert kid["status"] == "active" and kid["startDate"] == product["startDate"]
        assert kid["productPrice"] == []  # never billed: the bundle's price is
        assert "isBundle" not in kid
        assert kid["productRelationship"] == [
            {
                "id": product["id"],
                "href": product["href"],
                "relationshipType": "bundledBy",
                "@referredType": "Product",
                "@type": "ProductRelationship",
            }
        ]


def test_members_sent_as_nested_items_count_within_the_limits(api, shop):
    bundle, line, tv, account = shop
    three = [apidata.add_item(line, f"L{n}") for n in range(3)]
    order, product = ordered(api, shop, *three)
    kids = members(api, product)
    assert [k["productOffering"]["id"] for k in kids].count(line["id"]) == 3
    assert [k["productOffering"]["id"] for k in kids].count(tv["id"]) == 1  # added: default 1
    assert {i["id"] for i in items_of(order)} == {"1", "L0", "L1", "L2", "1.1"}

    five = [apidata.add_item(line, f"L{n}") for n in range(5)]
    refused = place(api, account, apidata.add_item(bundle, productOrderItem=five))
    assert codes(refused) == ["bundleCardinality"]
    other = offer(api, name="Other")
    stray = place(
        api, account, apidata.add_item(bundle, productOrderItem=[apidata.add_item(other, "X")])
    )
    assert codes(stray) == ["bundleOfferingNotIncluded"]
    assert stray["productOrderItem"][0]["productOrderItem"][0]["state"] == "rejected"


def test_an_offering_that_cannot_be_ordered_as_a_bundle(api, shop, db_conn):
    _, line, _, account = shop
    nested = make_bundle(api, bundled(line))
    retired = offer(api, name="Retired")
    assert api.patch(retired["href"], {"lifecycleStatus": "Retired"}).status_code == 200
    cases = {
        "bundleEmpty": make_bundle(api),
        "bundleOptionInvalid": make_bundle(
            api, bundled(line, numberRelOfferLowerLimit=3, numberRelOfferUpperLimit=2)
        ),
        "bundleOfferingUnknown": make_bundle(api, bundled(retired)),
        "bundleNested": make_bundle(api, bundled(nested)),
        "bundleGroupsUnsupported": make_bundle(
            api,
            bundled(line),
            bundledGroupProductOffering=[
                {
                    "@type": "BundledGroupProductOffering",
                    "name": "Pick one",
                    "bundledProductOffering": [bundled(line)],
                }
            ],
        ),
    }
    for code, offering in cases.items():
        assert codes(place(api, account, apidata.add_item(offering))) == [code], code
    unknown = make_bundle(api, {"id": "15", "@type": "BundledProductOffering"})
    assert codes(place(api, account, apidata.add_item(unknown))) == ["bundleOfferingUnknown"]

    # a qualification check gives the order's reason
    check = api.post(
        QUALIFICATION,
        {
            "@type": "CheckProductOfferingQualification",
            "checkProductOfferingQualificationItem": [
                {
                    "@type": "CheckProductOfferingQualificationItem",
                    "id": "1",
                    "action": "add",
                    "productOffering": {
                        "id": cases["bundleEmpty"]["id"],
                        "@type": "ProductOfferingRef",
                    },
                    "product": {
                        "@type": "Product",
                        "billingAccount": {"id": account["id"], "@type": "BillingAccountRef"},
                    },
                }
            ],
        },
    )
    assert check.status_code == 201, check.text
    (item,) = check.json()["checkProductOfferingQualificationItem"]
    assert [r["code"] for r in item["eligibilityResultReason"]] == ["bundleEmpty"]

    prepaid = apidata.account(api)
    db_conn.execute(
        "UPDATE billing_account SET rating_type = 'prepaid' WHERE id = %s", (prepaid["id"],)
    )
    db_conn.commit()
    # a prepaid bundle and its members are plans (#544; prepaid bundles are
    # tests/prepaid/test_prepaid_bundles.py)
    api.clock.set(timeline.NOW)
    pack = prepaid_plans.offering(api, "Pack", [], kind="addOn")
    api.clock.set(at(OCT2))
    with_pack = make_bundle(api, bundled(pack))
    assert codes(place(api, prepaid, apidata.add_item(with_pack))) == ["bundleMemberKind"]


def test_a_member_takes_no_term_and_needs_no_price(api, shop):
    bundle, _, _, account = shop
    unpriced = offer(api, name="Unpriced")
    api.clock.set(timeline.NOW)
    unpriced = api.post(
        f"{apidata.CATALOG}/productOffering",
        {
            "@type": "ProductOffering",
            "name": "Unpriced",
            "lifecycleStatus": "Active",
            "validFor": {"startDateTime": timeline.START.isoformat()},
            "productSpecification": unpriced["productSpecification"],
        },
    ).json()
    api.clock.set(at(OCT2))
    alone = place(api, account, apidata.add_item(unpriced))
    assert codes(alone) == ["noRecurringPrice"]
    with_unpriced = make_bundle(api, bundled(unpriced))
    order = place(api, account, apidata.add_item(with_unpriced))
    assert order["state"] == "completed", order

    api.clock.set(timeline.NOW)
    pack = prepaid_plans.offering(api, "Data pack", [], kind="addOn")
    api.clock.set(at(OCT2))
    with_pack = make_bundle(api, bundled(pack))
    assert codes(place(api, account, apidata.add_item(with_pack))) == ["prepaidOnly"]

    termed = apidata.add_item(shop[1], "L", itemTerm=[{"@type": "OrderTerm", "name": "12 months"}])
    refused = place(api, account, apidata.add_item(bundle, productOrderItem=[termed]))
    assert codes(refused) == ["termUnknown"]


def test_bundle_relationships_and_is_bundle_are_derived(api, shop):
    bundle, line, _, account = shop
    sent = {
        "@type": "ProductRefOrValue",
        "productRelationship": [
            {"@type": "ProductRelationship", "relationshipType": "bundles", "id": apidata.NIL}
        ],
    }
    response = api.post(ORDER, apidata.order_body(account, apidata.add_item(bundle, product=sent)))
    assert response.status_code == 422, response.text

    created = api.post(PRODUCT, product_body(account, bundle))
    assert created.status_code == 201, created.text
    product = created.json()
    assert product["isBundle"] is True and len(members(api, product)) == 3
    assert api.post(PRODUCT, product_body(account, bundle, isBundle=False)).status_code == 422
    assert api.post(PRODUCT, product_body(account, line, isBundle=True)).status_code == 422
    assert api.patch(product["href"], {"isBundle": False}).status_code == 409
    kid = members(api, product)[0]
    relationship = {"@type": "ProductRelationship", "relationshipType": "bundledBy", "id": "x"}
    assert api.patch(kid["href"], {"productRelationship": [relationship]}).status_code == 409
    other = {"@type": "ProductRelationship", "relationshipType": "reliesOn", "id": product["id"]}
    patched = api.patch(kid["href"], {"productRelationship": [other]})
    assert patched.status_code == 200, patched.text
    assert [r["relationshipType"] for r in patched.json()["productRelationship"]] == [
        "reliesOn",
        "bundledBy",
    ]


def test_a_member_s_bundle_never_changes(api, shop, db_conn):
    _, product = ordered(api, shop)
    kid = members(api, product)[0]
    with pytest.raises(psycopg.errors.CheckViolation):
        db_conn.execute("UPDATE product SET bundle_product_id = NULL WHERE id = %s", (kid["id"],))
    db_conn.rollback()


# --- billing ---


def test_billing_charges_the_bundle_s_price_only(api, shop, db_conn):
    bundle, _, _, account = shop
    api.clock.set(at(date(2026, 10, 20)))
    order = place(api, account, apidata.add_item(bundle), requestedStartDate=iso(midnight(NOV1)))
    product = apidata.product_of(api, order)
    result = bill(db_conn, account, NOV1)
    charged = [(a.product_id, a.amount) for a in result.abrs]
    assert charged == [(UUID(product["id"]), D("900.00"))]
    assert all(a.product_id == UUID(product["id"]) for a in bill(db_conn, account, DEC1).abrs)


# --- the lifecycle cascade ---


def test_ending_the_bundle_ends_its_members_in_the_same_order(api, shop):
    _, _, _, account = shop
    _, product = ordered(api, shop)
    kids = members(api, product)
    alone = place(api, account, apidata.delete_item(kids[0]["id"]))
    assert codes(alone) == ["bundleMember"]

    ends = date(2026, 10, 20)
    ending = place(
        api,
        account,
        apidata.delete_item(product["id"]),
        requestedStartDate=iso(midnight(ends)),
    )
    assert ending["state"] == "completed", ending
    (top,) = ending["productOrderItem"]
    assert sorted(i["product"]["id"] for i in top["productOrderItem"]) == sorted(
        k["id"] for k in kids
    )
    for kid in [api.get(product["href"]).json(), *members(api, product)]:
        assert kid["status"] == "pendingTerminate"
        assert kid["terminationDate"] == timeline.z(midnight(ends))

    # cancelling the order restores the whole bundle
    response = api.post(
        CANCEL, cancel_body(order_of(api, api.get(product["href"]).json(), "termination"))
    )
    assert response.status_code == 201, response.text
    for kid in [api.get(product["href"]).json(), *members(api, product)]:
        assert kid["status"] == "active" and "terminationDate" not in kid

    # ended today: terminated together
    assert place(api, account, apidata.delete_item(product["id"]))["state"] == "completed"
    assert {k["status"] for k in [api.get(product["href"]).json(), *members(api, product)]} == {
        "terminated"
    }


def test_suspending_and_resuming_the_bundle_takes_its_members_along(api, shop):
    _, _, _, account = shop
    _, product = ordered(api, shop)
    kids = members(api, product)
    assert codes(place(api, account, status_item(kids[0], "suspended"))) == ["bundleMember"]

    suspended = place(api, account, status_item(product, "suspended"))
    assert suspended["state"] == "completed", suspended
    assert {k["status"] for k in [api.get(product["href"]).json(), *members(api, product)]} == {
        "suspended"
    }
    api.clock.set(at(OCT2 + timedelta(days=1)))
    assert place(api, account, status_item(product, "active"))["state"] == "completed"
    assert {k["status"] for k in [api.get(product["href"]).json(), *members(api, product)]} == {
        "active"
    }


def test_a_bundle_s_offering_does_not_change(api, shop):
    bundle, line, _, account = shop
    _, product = ordered(api, shop)
    plain = offer(api, name="Plain")
    api.clock.set(at(NOV1))

    def change(target, item_product):
        return place(
            api,
            account,
            {
                "@type": "ProductOrderItem",
                "id": "1",
                "action": "modify",
                "product": {"id": item_product["id"], "@type": "ProductRef"},
                "productOffering": {"id": target["id"], "@type": "ProductOfferingRef"},
            },
        )

    assert codes(change(plain, product)) == ["bundleOfferingChange"]
    assert codes(change(plain, members(api, product)[0])) == ["bundleMember"]
    single = place(api, account, apidata.add_item(line))
    assert codes(change(bundle, apidata.product_of(api, single))) == ["bundleOfferingChange"]


def test_dunning_suspends_the_bundle_not_its_members(api, shop, db_conn):
    _, _, _, account = shop
    _, product = ordered(api, shop)
    single = place(api, account, apidata.add_item(shop[1]))
    alone = apidata.product_of(api, single)
    rows = dunning_repo.active_products(db_conn, UUID(account["id"]), OCT2)
    db_conn.rollback()
    assert sorted(str(r["id"]) for r in rows) == sorted([product["id"], alone["id"]])


# --- family plans: member lines with numbers ---


def test_member_lines_take_sent_or_pool_numbers_all_or_nothing(api, shop):
    _, line, tv, account = shop
    with_msisdn(api, line)
    explicit, first = pool(api, 2)
    sent = apidata.add_item(
        line,
        "L1",
        product={
            "@type": "ProductRefOrValue",
            "realizingResource": [
                {
                    "id": explicit["id"],
                    "@type": "ResourceRef",
                    "@referredType": "LogicalResource",
                }
            ],
        },
    )
    order, product = ordered(api, shop, sent, apidata.add_item(line, "L2"))
    numbers = {
        k["realizingResource"][0]["id"]
        for k in members(api, product)
        if k["productOffering"]["id"] == line["id"]
    }
    assert numbers == {explicit["id"], first["id"]}

    (last,) = pool(api, 1)  # one number left, a default bundle needs two
    refused = place(api, account, apidata.add_item(shop[0]))
    assert refused["state"] == "rejected" and "numberUnavailable" in codes(refused)
    assert api.get(last["href"]).json()["usageState"] != "busy"

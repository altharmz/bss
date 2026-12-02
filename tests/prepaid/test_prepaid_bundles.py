"""Prepaid bundles (issue #544, docs/decisions/catalog.md#prepaid-bundles-2026-12-02-issue-544):
only the bundle is bought and renewed; its members are lines with no funded interval of their
own, whose entitlement follows the bundle's grant. The lifecycle (grace, suspension,
deactivation) acts on the bundle and reaches the members through the #531 cascade.

The Family bundle costs 20 a month (+20% VAT) with an activation fee of 5 (+20%): 30 to buy.
Its member Line, a network line with a number, costs 100 and has a fee of 7 when sold alone:
neither is ever charged in the bundle. The bundle takes 1 to 4 lines, 2 by default.
Clock: the API's FixedClock and the worker's ticks on business dates."""
# ruff: noqa: F811

from datetime import timedelta
from decimal import Decimal as D
from types import SimpleNamespace
from uuid import UUID

import pytest

from app.billing import multi_line
from app.integrations.network import adapter as network
from tests import apidata, timeline
from tests.apidata import ORDER
from tests.builders.billing.settlement_db import make_payment
from tests.builders.orders.api_order_cancel import CANCEL, cancel_body
from tests.builders.orders.api_suspension import status_item
from tests.builders.orders.bundles import modify_bundle
from tests.builders.prepaid.prepaid_lifecycle import go, top_up
from tests.builders.prepaid.prepaid_plans import (
    ADDON_PROFILE,
    add_on_item,
    balance,
    offering,
    price,
)
from tests.builders.prepaid.prepaid_renewal_producer import tick
from tests.builders.resources.network_provisioning import PROFILE, stub  # noqa: F401 - fixture
from tests.factories import NOW, prepaid_bucket

ACCOUNTS = "/internal/v1/billingAccount"
PAID_THROUGH = "paidThrough"


def bundled(offering_: dict, **option) -> dict:
    entry = {"id": offering_["id"], "@type": "BundledProductOffering"}
    if option:
        entry["bundledProductOfferingOption"] = {"@type": "BundledProductOfferingOption", **option}
    return entry


def make_bundle(api, name, prices, *entries) -> dict:
    bundle = offering(api, name, prices)
    response = api.patch(
        bundle["href"], {"isBundle": True, "bundledProductOffering": list(entries)}
    )
    assert response.status_code == 200, response.text
    return response.json()


def kinds() -> list[str]:
    return sorted(kind for kind, _ in network().received.values())


def codes(order: dict) -> list[str]:
    return [m["code"] for m in order.get("productOrderErrorMessage", [])]


@pytest.fixture
def family(api, db_conn, stub):
    """The catalog, a pool of numbers and a prepaid account holding 30; the clock at the
    start of the timeline (the catalog is written before it, prices only take effect later)."""
    line = offering(
        api,
        "Line",
        [
            price(api, "recurring", 100, "Line monthly", "monthly", 1),
            price(api, "oneTime", 7, "SIM"),
        ],
        profile=PROFILE,
    )
    response = api.patch(
        line["productSpecification"]["href"],
        {"resourceSpecification": [{"id": "msisdn", "@type": "ResourceSpecificationRef"}]},
    )
    assert response.status_code == 200, response.text
    bundle = make_bundle(
        api,
        "Family",
        [
            price(api, "recurring", 20, "Family monthly", "monthly", 1),
            price(api, "oneTime", 5, "Activation fee"),
        ],
        bundled(
            line, numberRelOfferLowerLimit=1, numberRelOfferDefault=2, numberRelOfferUpperLimit=4
        ),
    )
    addon = offering(
        api,
        "Extra 2 GB",
        [price(api, "oneTime", 4, "Extra 2 GB")],
        kind="addOn",
        profile=ADDON_PROFILE,
    )
    pool = api.post("/internal/v1/number/pool", {"areaCode": "415", "count": 6})
    assert pool.status_code == 201, pool.text
    acc = apidata.account(api)
    db_conn.execute(
        "UPDATE billing_account SET rating_type = 'prepaid' WHERE id = %s", (acc["id"],)
    )
    prepaid_bucket(db_conn, acc["id"], NOW)
    make_payment(db_conn, dict(acc, currency="USD"), "30")
    db_conn.commit()
    api.clock.set(timeline.START + timedelta(hours=9))
    return SimpleNamespace(line=line, bundle=bundle, addon=addon, acc=acc)


def bought(api, db_conn, world, **over) -> SimpleNamespace:
    """The Family bundle with its two default lines, bought and confirmed by the network."""
    placed = apidata.order(api, world.acc, apidata.add_item(world.bundle), **over)
    assert placed["state"] == "inProgress", placed
    for _ in range(3):
        tick(db_conn, api.clock.now())
    done = api.get(placed["href"]).json()
    assert done["state"] == "completed", done
    bundle_id = UUID(done["productOrderItem"][0]["product"]["id"])
    member_ids = [
        r[0]
        for r in db_conn.execute(
            "SELECT id FROM product WHERE bundle_product_id = %s ORDER BY id", (bundle_id,)
        ).fetchall()
    ]
    due = db_conn.execute(
        "SELECT upper(period) FROM funded_interval WHERE product_id = %s", (bundle_id,)
    ).fetchone()[0]
    db_conn.commit()
    return SimpleNamespace(order=done, bundle=bundle_id, members=member_ids, due=due)


def statuses(db_conn, ids) -> list[str]:
    db_conn.commit()
    return [
        db_conn.execute("SELECT status::text FROM product WHERE id = %s", (i,)).fetchone()[0]
        for i in ids
    ]


def shown(api, acc, product_id) -> dict:
    rows = api.get(f"{ACCOUNTS}/{acc['id']}/products").json()
    return next(p for p in rows if p["id"] == str(product_id))


def paid_through(api, product_id) -> str | None:
    body = api.get(f"{apidata.PRODUCT}/{product_id}").json()
    return next(
        (c["value"] for c in body.get("productCharacteristic", []) if c["name"] == PAID_THROUGH),
        None,
    )


def test_a_prepaid_bundle_is_bought_once_and_its_lines_live_on_its_paid_period(
    api, db_conn, family
):
    world = bought(api, db_conn, family)
    # one interval and one charge: the bundle's price and fee, never the lines' 100 and 7
    assert (
        db_conn.execute(
            "SELECT count(*) FROM funded_interval WHERE billing_account_id = %s",
            (family.acc["id"],),
        ).fetchone()[0]
        == 1
    )
    assert sorted(
        (r[0], r[1])
        for r in db_conn.execute(
            "SELECT charge_type::text, amount FROM applied_customer_billing_rate"
            " WHERE billing_account_id = %s",
            (family.acc["id"],),
        ).fetchall()
    ) == [("oneTime", D("5.00")), ("recurring", D("20.00"))]
    assert balance(db_conn, family.acc) == D("0.00")
    # each member line was activated on the network; the bundle is no line
    assert kinds() == ["activate", "activate"]
    assert len(world.members) == 2
    assert statuses(db_conn, [world.bundle, *world.members]) == ["active"] * 3
    # a member is paid through its bundle's date; it has no lifecycle of its own
    assert {paid_through(api, p) for p in [world.bundle, *world.members]} == {
        paid_through(api, world.bundle)
    }
    member = shown(api, family.acc, world.members[0])
    assert member["paidThrough"] == world.due.isoformat() and member["lifecycle"] is None
    assert shown(api, family.acc, world.bundle)["lifecycle"]["state"] == "active"
    # the bundle counts as one plan line for multi-line tiers, its members do not
    assert multi_line.live_plan_lines(db_conn, UUID(family.acc["id"]), world.due) == 1


def test_a_prepaid_bundle_and_its_members_are_plans(api, db_conn, family):
    now = api.clock.now()
    api.clock.set(timeline.NOW)
    with_pack = make_bundle(
        api,
        "Pack bundle",
        [price(api, "recurring", 20, "Pack bundle monthly", "monthly", 1)],
        bundled(family.addon),
    )
    api.clock.set(now)
    refused = apidata.order(api, family.acc, apidata.add_item(with_pack))
    assert refused["state"] == "rejected" and codes(refused) == ["bundleMemberKind"]
    assert balance(db_conn, family.acc) == D("30.00")


def test_prepaid_membership_does_not_buy_or_refund_a_grant(api, db_conn, family):
    world = bought(api, db_conn, family)
    change = apidata.order(
        api,
        family.acc,
        modify_bundle(
            world.bundle,
            apidata.delete_item(str(world.members[0]), "remove"),
            apidata.add_item(family.line, "new"),
        ),
    )
    assert change["state"] == "inProgress", change
    (removed, added) = change["productOrderItem"][0]["productOrderItem"]
    new = UUID(added["product"]["id"])
    assert statuses(db_conn, [world.members[0], new]) == ["active", "pendingActive"]
    for _ in range(3):
        tick(db_conn, api.clock.now())
    assert api.get(change["href"]).json()["state"] == "completed"
    assert statuses(db_conn, [UUID(removed["product"]["id"]), new]) == ["terminated", "active"]
    assert paid_through(api, new) == paid_through(api, world.bundle)
    assert balance(db_conn, family.acc) == D("0.00")
    assert kinds() == ["activate", "activate", "activate", "deactivate"]


@pytest.mark.parametrize("at_renewal", [False, True])
def test_prepaid_offering_change_to_plain_applies_members_with_funding(
    api, db_conn, family, at_renewal
):
    now = api.clock.now()
    api.clock.set(timeline.NOW)
    plain = offering(api, "Plain", [price(api, "recurring", 10, "Monthly", "monthly", 1)])
    api.clock.set(now)
    world = bought(api, db_conn, family)
    if not at_renewal:
        top_up(api, db_conn, family.acc, "12", now.date())
    day = world.due if at_renewal else now.date() + timedelta(days=3)
    change = apidata.order(
        api,
        family.acc,
        modify_bundle(world.bundle, offering=plain),
        requestedStartDate=timeline.iso(timeline.midnight(day)),
    )
    assert change["state"] == "inProgress", change
    assert statuses(db_conn, world.members) == ["active", "active"]
    go(api, db_conn, day)
    if at_renewal:
        assert api.get(change["href"]).json()["state"] == "inProgress"
        assert "terminated" not in statuses(db_conn, world.members)
        assert kinds() == ["activate", "activate"]
        top_up(api, db_conn, family.acc, "12", day)
    for _ in range(3):
        tick(db_conn, api.clock.now())
    assert api.get(change["href"]).json()["state"] == "completed"
    assert statuses(db_conn, world.members) == ["terminated", "terminated"]
    root = api.get(f"{apidata.PRODUCT}/{world.bundle}").json()
    assert root["productOffering"]["id"] == plain["id"] and not root.get("isBundle")
    assert db_conn.execute(
        "SELECT product_id FROM funded_interval WHERE billing_account_id = %s ORDER BY period",
        (family.acc["id"],),
    ).fetchall() == [(world.bundle,), (world.bundle,)]


def test_prepaid_change_to_bundle_can_cancel_and_recreate_its_members(api, db_conn, family):
    now = api.clock.now()
    api.clock.set(timeline.NOW)
    plain = offering(api, "Plain", [price(api, "recurring", 10, "Monthly", "monthly", 1)])
    api.clock.set(now)
    placed = apidata.order(api, family.acc, apidata.add_item(plain))
    tick(db_conn, now)
    root = placed["productOrderItem"][0]["product"]["id"]
    top_up(api, db_conn, family.acc, "20", now.date())
    day = now.date() + timedelta(days=3)

    def change():
        return apidata.order(
            api,
            family.acc,
            modify_bundle(root, offering=family.bundle),
            requestedStartDate=timeline.iso(timeline.midnight(day)),
        )

    first = change()
    assert first["state"] == "inProgress", first
    assert api.post(CANCEL, cancel_body(first)).status_code == 201
    second = change()
    assert second["state"] == "inProgress", second
    go(api, db_conn, day)
    for _ in range(3):
        tick(db_conn, api.clock.now())
    assert api.get(second["href"]).json()["state"] == "completed"
    product = api.get(f"{apidata.PRODUCT}/{root}").json()
    assert product["isBundle"]
    members = [
        r["id"] for r in product["productRelationship"] if r["relationshipType"] == "bundles"
    ]
    assert len(members) == 2
    assert {paid_through(api, member) for member in members} == {paid_through(api, root)}


def test_prepaid_nested_members_follow_the_root_grant(api, db_conn, family):
    now = api.clock.now()
    api.clock.set(timeline.NOW)
    parent = make_bundle(
        api,
        "Household",
        [price(api, "recurring", 20, "Household", "monthly", 1)],
        bundled(family.bundle),
    )
    api.clock.set(now)
    world = bought(api, db_conn, SimpleNamespace(bundle=parent, acc=family.acc))
    [child] = world.members
    leaf = db_conn.execute(
        "SELECT id FROM product WHERE bundle_product_id = %s", (child,)
    ).fetchall()
    assert len(leaf) == 2
    assert {paid_through(api, uid) for [uid] in leaf} == {paid_through(api, world.bundle)}


def test_a_future_dated_bundle_is_quoted_and_bought_on_its_date(api, db_conn, family):
    start = timeline.START.date() + timedelta(days=2)
    placed = apidata.order(
        api,
        family.acc,
        apidata.add_item(family.bundle),
        requestedStartDate=timeline.iso(timeline.midnight(start)),
    )
    assert placed["state"] == "inProgress", placed
    go(api, db_conn, start)
    done = api.get(placed["href"]).json()
    assert done["state"] == "completed", done
    assert (
        db_conn.execute(
            "SELECT count(*) FROM funded_interval WHERE billing_account_id = %s",
            (family.acc["id"],),
        ).fetchone()[0]
        == 1
    )
    assert balance(db_conn, family.acc) == D("0.00")
    db_conn.commit()
    members = db_conn.execute(
        "SELECT status::text FROM product WHERE bundle_product_id IS NOT NULL"
        " AND billing_account_id = %s",
        (family.acc["id"],),
    ).fetchall()
    assert [m[0] for m in members] == ["active", "active"]


def test_an_unfunded_bundle_suspends_and_deactivates_every_line(api, db_conn, family):
    world = bought(api, db_conn, family)
    network().received.clear()
    # the renewal cannot be paid: the bundle and its lines are unfunded together
    go(api, db_conn, world.due)
    assert shown(api, family.acc, world.members[0])["suspensionCause"] == "funding"
    assert shown(api, family.acc, world.bundle)["lifecycle"]["state"] == "grace"
    assert kinds() == []
    # after the grace days the bundle's suspension reaches each line on the network
    go(api, db_conn, world.due + timedelta(days=3))
    assert kinds() == ["suspend", "suspend"]
    assert statuses(db_conn, [world.bundle, *world.members]) == ["suspended"] * 3
    assert shown(api, family.acc, world.members[1])["suspensionCause"] == "lifecycle"
    # a top-up renews the bundle and restores every line
    top_up(api, db_conn, family.acc, "24", world.due + timedelta(days=4))
    go(api, db_conn, world.due + timedelta(days=5))
    assert kinds() == ["restore", "restore", "suspend", "suspend"]
    assert statuses(db_conn, [world.bundle, *world.members]) == ["active"] * 3
    assert (
        db_conn.execute(
            "SELECT count(*) FROM funded_interval WHERE billing_account_id = %s",
            (family.acc["id"],),
        ).fetchone()[0]
        == 2
    )


def test_an_unpaid_bundle_is_deactivated_with_its_lines(api, db_conn, family):
    world = bought(api, db_conn, family)
    network().received.clear()
    go(api, db_conn, world.due + timedelta(days=3))
    go(api, db_conn, world.due + timedelta(days=33))
    assert kinds() == ["deactivate", "deactivate", "suspend", "suspend"]
    assert statuses(db_conn, [world.bundle, *world.members]) == ["terminated"] * 3
    # each line's number ages
    aging = db_conn.execute(
        "SELECT count(*) FROM number_assignment WHERE product_id = ANY(%s) AND aging_days > 0",
        (world.members,),
    ).fetchone()[0]
    assert aging == 2


def test_ending_a_prepaid_bundle_credits_only_its_grant(api, db_conn, family):
    world = bought(api, db_conn, family)
    # a member changes only with its bundle
    alone = apidata.order(api, family.acc, status_item({"id": str(world.members[0])}, "suspended"))
    assert codes(alone) == ["bundleMember"]
    api.clock.set(api.clock.now() + timedelta(days=10))
    placed = api.post(
        ORDER,
        apidata.order_body(
            family.acc,
            {
                "id": "1",
                "action": "delete",
                "@type": "ProductOrderItem",
                "product": {"id": str(world.bundle), "@type": "ProductRefOrValue"},
            },
        ),
    )
    assert placed.status_code == 201, placed.text
    for _ in range(3):
        tick(db_conn, api.clock.now())
    assert api.get(placed.json()["href"]).json()["state"] == "completed"
    assert statuses(db_conn, [world.bundle, *world.members]) == ["terminated"] * 3
    refunds = db_conn.execute(
        "SELECT product_id FROM applied_customer_billing_rate WHERE charge_type = 'refund'"
        " AND billing_account_id = %s",
        (family.acc["id"],),
    ).fetchall()
    assert [r[0] for r in refunds] == [world.bundle]
    assert kinds().count("deactivate") == 2


def test_an_add_on_goes_on_a_member_line_and_ends_with_the_bundle_s_period(api, db_conn, family):
    world = bought(api, db_conn, family)
    make_payment(db_conn, dict(family.acc, currency="USD"), "10")
    db_conn.commit()
    on_bundle = apidata.order(api, family.acc, add_on_item(family, {"id": str(world.bundle)}))
    assert codes(on_bundle) == ["addOnParentNotPlan"]
    member = {"id": str(world.members[0])}
    placed = apidata.order(api, family.acc, add_on_item(family, member))
    assert placed["state"] == "inProgress", placed
    for _ in range(3):
        tick(db_conn, api.clock.now())
    assert api.get(placed["href"]).json()["state"] == "completed"
    db_conn.commit()
    ends = db_conn.execute(
        "SELECT termination_date FROM product WHERE parent_product_id = %s", (world.members[0],)
    ).fetchone()[0]
    assert ends == world.due
    assert "change_profile" in kinds()

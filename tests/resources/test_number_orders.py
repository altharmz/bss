"""Number claims are order-owned, interval checked and atomically reversible."""

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import UUID, uuid4

import psycopg
import pytest

from app.config import settings
from app.ordering.process import ItemRequest, OrderRequest, place_order
from tests import apidata, timeline
from tests.apidata import ORDER, PRODUCT
from tests.builders.resources.api_resource_inventory import URL, number
from tests.builders.resources.network_provisioning import stub  # noqa: F401 - fixture
from tests.builders.resources.number_orders import cancel, refs
from tests.builders.tmf.events import stored, subscribe


@pytest.fixture
def shop(api):
    offering = apidata.sellable_offering(api)
    spec = offering["productSpecification"]
    response = api.patch(
        spec["href"],
        {"resourceSpecification": [{"id": "msisdn", "@type": "ResourceSpecificationRef"}]},
    )
    assert response.status_code == 200, response.text
    account = apidata.account(api)
    api.clock.set(timeline.START + timedelta(hours=9))
    return offering, account


@pytest.mark.parametrize(
    "source_requires,target_requires", [(False, True), (True, False), (False, False), (True, True)]
)
def test_offering_change_preserves_number_requirement(api, source_requires, target_requires):
    source = apidata.sellable_offering(api, name="Source")
    target = apidata.sellable_offering(api, name="Target")
    for offering, required in [(source, source_requires), (target, target_requires)]:
        if required:
            response = api.patch(
                offering["productSpecification"]["href"],
                {"resourceSpecification": [{"id": "msisdn", "@type": "ResourceSpecificationRef"}]},
            )
            assert response.status_code == 200, response.text
    account = apidata.account(api)
    api.clock.set(timeline.START + timedelta(hours=9))
    uid = number(api)["id"] if source_requires else None
    purchase = add(api, (source, account), uid)
    product = apidata.product_of(api, purchase)
    order = apidata.order(
        api,
        account,
        {
            "id": "1",
            "action": "modify",
            "product": {"id": product["id"], "@type": "ProductRef"},
            "productOffering": {"id": target["id"], "@type": "ProductOfferingRef"},
        },
    )
    if source_requires != target_requires:
        assert order["state"] == "rejected"
        assert [error["code"] for error in order["productOrderErrorMessage"]] == [
            "numberRequirementDiffers"
        ]
        assert api.get(product["href"]).json()["productOffering"]["id"] == source["id"]
    else:
        assert order["state"] == "completed"
        assert api.get(product["href"]).json()["productOffering"]["id"] == target["id"]
    if uid:
        assert api.get(product["href"]).json()["realizingResource"][0]["id"] == uid


def add(api, shop, uid=None, day=None):
    offering, account = shop
    item = apidata.add_item(offering)
    if uid is not None:
        item["product"] = {"@type": "ProductRefOrValue", "realizingResource": refs(uid)}
    body = apidata.order_body(account, item)
    if day is not None:
        body["requestedStartDate"] = timeline.iso(timeline.midnight(day))
    response = api.post(ORDER, body)
    assert response.status_code == 201, response.text
    return response.json()


def modify(api, account, product, uid, day):
    body = apidata.order_body(
        account,
        {
            "id": "1",
            "action": "modify",
            "product": {
                "id": product["id"],
                "@type": "ProductRefOrValue",
                "realizingResource": refs(uid),
            },
        },
    )
    body["requestedStartDate"] = timeline.iso(timeline.midnight(day))
    response = api.post(ORDER, body)
    assert response.status_code == 201, response.text
    return response.json()


def pool(api, area_code, count=1):
    response = api.post("/internal/v1/number/pool", {"areaCode": area_code, "count": count})
    assert response.status_code == 201, response.text
    return response.json()["numbers"]


def test_valueless_resource_is_unavailable_for_explicit_and_automatic_orders(api, shop):
    pending = api.post(URL, {}).json()
    rejected = add(api, shop, pending["id"])
    assert rejected["state"] == "rejected" and errors(rejected) == ["numberUnavailable"]
    assert api.get(pending["href"]).json()["allocationStatus"] == "unavailable"
    (stock,) = pool(api, "415")
    purchase = add(api, shop)
    assigned = apidata.product_of(api, purchase)["realizingResource"]
    assert [ref["id"] for ref in assigned] == [stock["id"]]
    assert api.get(stock["href"]).json()["allocationStatus"] == "allocated"
    assert api.patch(pending["href"], {"value": "12025550195"}).status_code == 200
    purchase = add(api, shop, pending["id"])
    assert purchase["state"] == "completed"
    assert api.get(pending["href"]).json()["allocationStatus"] == "allocated"


def test_pool_selection_skips_locked_busy_future_and_quarantined_numbers(api, shop, monkeypatch):
    monkeypatch.setattr(settings, "msisdn_quarantine_days", 3)
    locked, busy, reserved, released, oldest = pool(api, "415", 5)
    api.clock.set(api.clock.now() + timedelta(minutes=1))
    (newer,) = pool(api, "212")
    number(api)
    assert api.patch(locked["href"], {"administrativeState": "locked"}).status_code == 200
    assert add(api, shop, busy["id"])["state"] == "completed"
    future = api.clock.today() + timedelta(days=2)
    assert add(api, shop, reserved["id"], future)["state"] == "completed"
    ended = apidata.product_of(api, add(api, shop, released["id"]))
    api.clock.set(api.clock.now() + timedelta(days=1))
    assert apidata.order(api, shop[1], apidata.delete_item(ended["id"]))["state"] == "completed"

    for expected in (oldest, newer):
        order = add(api, shop)
        (item,) = order["productOrderItem"]
        assert item["product"]["realizingResource"][0]["id"] == expected["id"]
        assert apidata.product_of(api, order)["realizingResource"][0]["id"] == expected["id"]
    refused = add(api, shop)
    assert refused["state"] == "rejected" and errors(refused) == ["numberUnavailable"]


def test_pool_selection_respects_explicit_numbers_on_other_items(api, shop):
    explicit, first, second = pool(api, "415", 3)
    offering, account = shop
    order = apidata.order(
        api,
        account,
        apidata.add_item(offering, "1"),
        apidata.add_item(offering, "2"),
        apidata.add_item(
            offering,
            "3",
            product={"@type": "ProductRefOrValue", "realizingResource": refs(explicit["id"])},
        ),
    )
    assert order["state"] == "completed"
    for item_id, expected in zip(("1", "2", "3"), (first, second, explicit), strict=True):
        assert (
            apidata.product_of(api, order, item_id)["realizingResource"][0]["id"] == expected["id"]
        )


@pytest.mark.parametrize("available", [1, 2])
def test_concurrent_pool_orders_skip_the_first_orders_number(api, shop, migrated_db_url, available):
    stock = pool(api, "415", available)
    offering, account = shop
    second_account = apidata.account(api)
    request = OrderRequest(
        UUID(account["id"]),
        (ItemRequest("1", "add", product_offering_id=UUID(offering["id"])),),
        assign_pool_numbers=True,
    )
    with ThreadPoolExecutor(max_workers=1) as executor:
        with psycopg.connect(migrated_db_url) as first:
            uid = place_order(first, request, now=api.clock.now(), today=api.clock.today())
            # The second order must finish while the first still holds its uncommitted claim.
            other = executor.submit(add, api, (offering, second_account)).result(timeout=10)
    order = api.get(f"{ORDER}/{uid}").json()
    assert apidata.product_of(api, order)["realizingResource"][0]["id"] == stock[0]["id"]
    if available == 1:
        assert other["state"] == "rejected" and errors(other) == ["numberUnavailable"]
    else:
        assert apidata.product_of(api, other)["realizingResource"][0]["id"] == stock[1]["id"]


def test_assignment_lookup_release_and_requirement_guard(api, shop):
    n = number(api)
    order = add(api, shop, n["id"])
    assert order["state"] == "completed"
    product = apidata.product_of(api, order)
    assert product["realizingResource"][0]["id"] == n["id"]
    assert api.get(n["href"]).json()["usageState"] == "busy"
    result = api.get(f"{PRODUCT}?realizingResource.id={n['id']}")
    assert [p["id"] for p in result.json()] == [product["id"]]
    params = {"realizingResource.id": n["id"], "billingAccount.id": shop[1]["id"]}
    assert [p["id"] for p in api.get(PRODUCT, params=params).json()] == [product["id"]]
    assert api.get(PRODUCT, params={**params, "billingAccount.id": apidata.NIL}).json() == []
    assert (
        api.patch(
            shop[0]["productSpecification"]["href"], {"resourceSpecification": []}
        ).status_code
        == 409
    )
    assert api.patch(product["href"], {"realizingResource": []}).status_code == 409
    ended = apidata.order(api, shop[1], apidata.delete_item(product["id"]))
    assert ended["state"] == "completed"
    assert api.get(n["href"]).json()["allocationStatus"] == "available"
    assert api.get(f"{PRODUCT}?realizingResource.id={n['id']}").json() == []
    assert add(api, shop, n["id"])["state"] == "completed"


@pytest.mark.parametrize("case", ["missing", "unknown", "locked", "busy", "future"])
def test_unavailable_numbers_reject_without_products(api, shop, db_conn, case):
    n = number(api)
    uid = n["id"]
    if case == "missing":
        uid = None
    elif case == "unknown":
        uid = str(uuid4())
    elif case == "locked":
        assert api.patch(n["href"], {"administrativeState": "locked"}).status_code == 200
    elif case in ("busy", "future"):
        day = timeline.TOMORROW + timedelta(days=10) if case == "future" else None
        assert add(api, shop, uid, day)["state"] == "completed"
    count = db_conn.execute("SELECT count(*) FROM product").fetchone()[0]
    refused = add(api, shop, uid)
    assert refused["state"] == "rejected" and errors(refused) == ["numberUnavailable"]
    assert db_conn.execute("SELECT count(*) FROM product").fetchone()[0] == count


def test_future_add_cancel_retains_history(api, shop, db_conn):
    n = number(api)
    order = add(api, shop, n["id"], timeline.TOMORROW + timedelta(days=3))
    assert api.get(n["href"]).json()["allocationStatus"] == "reserved"
    assert cancel(api, order).status_code == 201
    assert api.get(n["href"]).json()["allocationStatus"] == "available"
    assert db_conn.execute("SELECT cancelled_at IS NOT NULL FROM number_assignment").fetchone()[0]
    assert api.delete(n["href"]).status_code == 409


def test_number_change_and_cancellation_conflict(api, shop):
    old, new = number(api), number(api, "12025550124")
    product = apidata.product_of(api, add(api, shop, old["id"]))
    day = timeline.TOMORROW + timedelta(days=3)
    change = modify(api, shop[1], product, new["id"], day)
    assert change["state"] == "completed"
    assert api.get(product["href"]).json()["realizingResource"][0]["id"] == old["id"]
    assert cancel(api, change).status_code == 201
    change = modify(api, shop[1], product, new["id"], day)
    reused = add(api, shop, old["id"], day)
    assert reused["state"] == "completed"
    assert cancel(api, change).status_code == 409
    api.clock.set(timeline.midnight(day))
    assert api.get(product["href"]).json()["realizingResource"][0]["id"] == new["id"]


@pytest.mark.parametrize("days", [0, 3])
def test_quarantine_starts_at_effective_release(api, shop, monkeypatch, days):
    monkeypatch.setattr(settings, "msisdn_quarantine_days", days)
    n = number(api)
    product = apidata.product_of(api, add(api, shop, n["id"]))
    day = timeline.TOMORROW + timedelta(days=2)
    order = apidata.order(
        api,
        shop[1],
        apidata.delete_item(product["id"]),
        requestedStartDate=timeline.iso(timeline.midnight(day)),
    )
    assert order["state"] == "completed"
    assert api.get(n["href"]).json()["usageState"] == "busy"
    if days:
        assert add(api, shop, n["id"], day)["state"] == "rejected"
    assert add(api, shop, n["id"], day + timedelta(days=days))["state"] == "completed"


def test_reported_resource_states_do_not_control_assignment_or_reuse(api, shop, monkeypatch):
    monkeypatch.setattr(settings, "msisdn_quarantine_days", 3)
    resource = number(api)
    uid, href = resource["id"], resource["href"]
    purchase = add(api, shop, uid)
    assert purchase["state"] == "completed"
    product = apidata.product_of(api, purchase)
    changed = api.patch(href, {"operationalState": "disabled", "lifecycleState": "pendingRemoval"})
    assert changed.status_code == 200, changed.text
    assert changed.json()["usageState"] == "busy"
    assert changed.json()["allocationStatus"] == "allocated"
    assert api.get(product["href"]).json()["realizingResource"][0]["id"] == uid
    refused = add(api, shop, uid)
    assert refused["state"] == "rejected" and errors(refused) == ["numberUnavailable"]

    api.clock.set(api.clock.now() + timedelta(days=1))
    release = api.clock.today()
    ended = apidata.order(api, shop[1], apidata.delete_item(product["id"]))
    assert ended["state"] == "completed"
    changed = api.patch(
        href,
        {
            "availabilityStatus": "online",
            "operationalState": "enabled",
            "lifecycleState": "installed",
        },
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["usageState"] == "idle"
    assert changed.json()["allocationStatus"] == "quarantined"
    refused = add(api, shop, uid)
    assert refused["state"] == "rejected" and errors(refused) == ["numberUnavailable"]
    assert add(api, shop, uid, release + timedelta(days=3))["state"] == "completed"


@pytest.mark.parametrize("explicit", [True, False])
def test_draft_claims_at_submission(api, shop, explicit):
    (n,) = pool(api, "415")
    item = apidata.add_item(shop[0])
    if explicit:
        item["product"] = {"@type": "ProductRefOrValue", "realizingResource": refs(n["id"])}
    body = apidata.order_body(shop[1], item)
    body["requestedInitialState"] = "draft"
    draft = api.post(ORDER, body)
    assert draft.status_code == 201, draft.text
    assert api.get(n["href"]).json()["allocationStatus"] == "available"
    submitted = api.patch(draft.json()["href"], {"state": "acknowledged"})
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["state"] == "completed"
    assert apidata.product_of(api, submitted.json())["realizingResource"][0]["id"] == n["id"]


def test_unknown_nested_resource_attribute_is_refused(api, shop):
    item = apidata.add_item(shop[0])
    item["product"] = {
        "@type": "ProductRefOrValue",
        "realizingResource": [{**refs(str(uuid4()))[0], "unknown": True}],
    }
    assert api.post(ORDER, apidata.order_body(shop[1], item)).status_code == 400


def test_concurrent_number_claim_waits_and_rejects(api, shop, migrated_db_url):
    n = number(api)
    result = {}
    with psycopg.connect(migrated_db_url) as first:
        with first.transaction():
            place_order(
                first,
                OrderRequest(
                    UUID(shop[1]["id"]),
                    (
                        ItemRequest(
                            "1",
                            "add",
                            product_offering_id=UUID(shop[0]["id"]),
                            details={"product": {"realizingResource": refs(n["id"])}},
                        ),
                    ),
                ),
                now=api.clock.now(),
                today=api.clock.today(),
            )
            second = threading.Thread(target=lambda: result.update(order=add(api, shop, n["id"])))
            second.start()
            second.join(timeout=1)
            assert second.is_alive(), "second claim must wait for the number lock"
        second.join(timeout=10)
        assert not second.is_alive()
    assert result["order"]["state"] == "rejected"


def test_future_release_cancel_conflict_is_atomic(api, shop):
    n = number(api)
    product = apidata.product_of(api, add(api, shop, n["id"]))
    day = timeline.TOMORROW + timedelta(days=3)
    release = apidata.order(
        api,
        shop[1],
        apidata.delete_item(product["id"]),
        requestedStartDate=timeline.iso(timeline.midnight(day)),
    )
    assert add(api, shop, n["id"], day)["state"] == "completed"
    assert cancel(api, release).status_code == 409
    assert api.get(release["href"]).json()["state"] == "completed"
    assert "terminationDate" in api.get(product["href"]).json()


def test_setting_increase_and_lock_preserve_accepted_future_claim(api, shop, monkeypatch):
    n = number(api)
    product = apidata.product_of(api, add(api, shop, n["id"]))
    day = timeline.TOMORROW + timedelta(days=3)
    apidata.order(
        api,
        shop[1],
        apidata.delete_item(product["id"]),
        requestedStartDate=timeline.iso(timeline.midnight(day)),
    )
    accepted = add(api, shop, n["id"], day)
    monkeypatch.setattr(settings, "msisdn_quarantine_days", 10)
    assert api.patch(n["href"], {"administrativeState": "locked"}).status_code == 200
    api.clock.set(timeline.midnight(day))
    assert api.get(n["href"]).json()["usageState"] == "busy"
    assert apidata.product_of(api, accepted)["realizingResource"][0]["id"] == n["id"]


def test_unchecked_resources_remain_documents(api):
    offering = apidata.sellable_offering(api)
    account = apidata.account(api)
    api.clock.set(timeline.START + timedelta(hours=9))
    uid = str(uuid4())
    order = add(api, (offering, account), uid)
    assert order["state"] == "completed"
    product = apidata.product_of(api, order)
    assert product["realizingResource"] == refs(uid)
    assert api.patch(product["href"], {"realizingResource": []}).status_code == 200


def test_same_day_change_retains_empty_assignment(api, shop, db_conn):
    old, new = number(api), number(api, "12025550124")
    product = apidata.product_of(api, add(api, shop, old["id"]))
    assert modify(api, shop[1], product, new["id"], api.clock.today())["state"] == "completed"
    assert (
        db_conn.execute(
            "SELECT count(*) FROM number_assignment WHERE isempty(valid_for)"
        ).fetchone()[0]
        == 1
    )
    assert api.get(old["href"]).json()["allocationStatus"] == "available"


def test_assignment_emits_schema_valid_resource_events(api, shop, db_conn):
    n = number(api)
    subscribe(api, "TMF639")
    assert add(api, shop, n["id"])["state"] == "completed"
    events = stored(db_conn, "TMF639")
    assert {kind for kind, _ in events} == {
        "ResourceStateChangeEvent",
        "ResourceAttributeValueChangeEvent",
    }
    assert all(payload["event"]["resource"]["usageState"] == "busy" for _, payload in events)


def test_delete_unstarted_product_keeps_empty_number_history(api, shop, db_conn):
    n = number(api)
    product = apidata.product_of(
        api, add(api, shop, n["id"], timeline.TOMORROW + timedelta(days=3))
    )
    ended = apidata.order(api, shop[1], apidata.delete_item(product["id"]))
    assert ended["state"] == "completed"
    assert api.get(n["href"]).json()["allocationStatus"] == "available"
    assert db_conn.execute("SELECT isempty(valid_for) FROM number_assignment").fetchone()[0]


# --- refusals: what an order may not do to numbers, and cancellations that come too late ---


def errors(order):
    return [e["code"] for e in order.get("productOrderErrorMessage", [])]


def later(days):
    return timeline.TOMORROW + timedelta(days=days)


def cancel_refused(api, order, text):
    response = cancel(api, order)
    assert response.status_code == 409, response.text
    assert text in response.json()["message"], response.json()["message"]
    assert api.get(order["href"]).json()["state"] == "completed"


def test_a_number_change_that_took_effect_cannot_be_cancelled(api, shop):
    old, new = number(api), number(api, "12025550124")
    product = apidata.product_of(api, add(api, shop, old["id"]))
    change = modify(api, shop[1], product, new["id"], later(3))
    api.clock.set(timeline.midnight(later(3)) + timedelta(hours=9))
    cancel_refused(api, change, "item 1 (modify): the number change has already taken effect")
    assert api.get(product["href"]).json()["realizingResource"][0]["id"] == new["id"]


def test_a_number_change_a_later_termination_ends_cannot_be_cancelled(api, shop):
    old, new = number(api), number(api, "12025550124")
    product = apidata.product_of(api, add(api, shop, old["id"]))
    change = modify(api, shop[1], product, new["id"], later(3))
    ended = apidata.order(
        api,
        shop[1],
        apidata.delete_item(product["id"]),
        requestedStartDate=timeline.iso(timeline.midnight(later(6))),
    )
    assert ended["state"] == "completed", errors(ended)
    cancel_refused(api, change, "item 1 (modify): another order ended the number assignment")
    api.clock.set(timeline.midnight(later(3)) + timedelta(hours=9))
    assert api.get(product["href"]).json()["realizingResource"][0]["id"] == new["id"]


def test_a_future_product_whose_number_another_order_changes_cannot_be_cancelled(api, shop):
    old, new = number(api), number(api, "12025550124")
    created = add(api, shop, old["id"], later(3))
    product = apidata.product_of(api, created)
    assert product["status"] == "created"
    change = modify(api, shop[1], product, new["id"], later(5))
    assert change["state"] == "completed", errors(change)
    cancel_refused(api, created, "item 1 (add): another order changes its product number")
    assert api.get(product["href"]).json()["status"] == "created"


def test_a_number_change_must_follow_a_later_one(api, shop):
    old, first, second = number(api), number(api, "12025550124"), number(api, "12025550125")
    product = apidata.product_of(api, add(api, shop, old["id"]))
    assert modify(api, shop[1], product, first["id"], later(5))["state"] == "completed"
    earlier = modify(api, shop[1], product, second["id"], later(3))
    assert earlier["state"] == "rejected"
    assert [(e["code"], e["reason"]) for e in earlier["productOrderErrorMessage"]] == [
        ("numberUnavailable", "msisdn changes must follow existing assignments")
    ]
    assert api.get(second["href"]).json()["allocationStatus"] == "available"


def test_a_reference_that_is_no_uuid_names_no_number(api, shop, db_conn):
    order = add(api, shop, "not-a-uuid")
    assert order["state"] == "rejected" and errors(order) == ["numberUnavailable"]
    assert db_conn.execute("SELECT count(*) FROM product").fetchone()[0] == 0


def test_a_product_without_numbers_keeps_its_resource_documents_out_of_orders(api):
    offering, acc = apidata.sellable_offering(api), apidata.account(api)
    api.clock.set(timeline.START + timedelta(hours=9))
    product = apidata.product_of(api, apidata.order(api, acc, apidata.add_item(offering)))
    change = modify(api, acc, product, str(uuid4()), later(1))
    assert change["state"] == "rejected" and errors(change) == ["numberNotRequired"]
    assert "through product inventory" in change["productOrderErrorMessage"][0]["reason"]
    assert "realizingResource" not in api.get(product["href"]).json()

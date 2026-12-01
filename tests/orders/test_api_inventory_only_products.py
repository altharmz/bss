"""TMF637 POST /product without billingAccount or productOffering (#547): an
inventory-only product, recorded in inventory_product, never billed, charged to a prepaid
balance or provisioned. A PATCH that supplies both references places the add order that
makes it a product with the same id (docs/decisions/tmf-api.md, "Inventory-only products").
"""
# ruff: noqa: F811

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest

from tests import apidata, timeline
from tests.builders.orders.api_order_cancel import rates, run, worker
from tests.builders.orders.api_product_writes import (  # noqa: F401 - fixtures
    NOV1,
    OCT20,
    orders_of,
    product_body,
    shop,
    timeline_z,
)
from tests.builders.prepaid.api_topup import Acc, current_balance
from tests.builders.prepaid.prepaid_orders import shop as prepaid_shop
from tests.builders.resources.api_resource_inventory import number
from tests.builders.resources.number_orders import refs
from tests.timeline import iso, midnight

PRODUCT = apidata.PRODUCT
__all__ = ["worker"]


def _record(api, **body):
    response = api.post(PRODUCT, {"@type": "Product", **body})
    assert response.status_code == 201, response.text
    created = response.json()
    assert response.headers["location"] == created["href"]
    return created


def _refs(account=None, offering=None):
    body = {}
    if account is not None:
        body["billingAccount"] = {"id": account["id"]}
    if offering is not None:
        body["productOffering"] = {"id": offering["id"]}
    return body


@pytest.mark.parametrize("kept", ["account", "offering", "neither"])
def test_post_without_a_reference_records_an_inventory_only_product(api, shop, kept):
    offering, account = shop
    body = _refs(account if kept == "account" else None, offering if kept == "offering" else None)
    created = _record(
        api,
        **body,
        name="Router in the attic",
        description="customer premises equipment",
        startDate=iso(midnight(NOV1)),
        productCharacteristic=[{"name": "colour", "value": "red", "@type": "StringCharacteristic"}],
    )
    assert created["status"] == "created"
    assert created["name"] == "Router in the attic"
    assert created["startDate"] == timeline_z(NOV1)
    assert created["creationDate"]
    # no order created it and nothing prices it
    assert "productOrderItem" not in created and "productPrice" not in created
    assert "orderDate" not in created
    assert ("billingAccount" in created) is (kept == "account")
    assert ("relatedParty" in created) is (kept == "account")
    assert ("productOffering" in created) is (kept == "offering")
    assert ("productSpecification" in created) is (kept == "offering")
    assert api.get(created["href"]).json() == created
    assert orders_of(api, account) == []
    listed = api.get(PRODUCT).json()
    assert [p["id"] for p in listed] == [created["id"]]
    if kept == "account":
        assert api.get(f"{PRODUCT}?billingAccount.id={account['id']}").json() == [created]
    assert api.get(f"{PRODUCT}?status=active").json() == []
    assert api.get(f"{PRODUCT}?status=created").json() == [created]


def test_an_empty_post_records_a_bare_product(api, shop):
    created = _record(api)
    assert {k for k in created} == {"id", "href", "status", "creationDate", "@type"}


def test_invalid_supplied_references_are_refused(api, shop, db_conn):
    offering, account = shop
    nil = {"id": apidata.NIL}
    assert api.post(PRODUCT, {"billingAccount": nil}).status_code == 422
    assert api.post(PRODUCT, {"productOffering": nil}).status_code == 422
    stale = {"id": offering["id"], "version": "99"}
    assert api.post(PRODUCT, {"productOffering": stale}).status_code == 422
    mode = {"id": account["id"], "ratingType": "prepaid"}
    assert api.post(PRODUCT, {"billingAccount": mode}).status_code == 422
    bundled = {"productRelationship": [{"id": apidata.NIL, "relationshipType": "bundledBy"}]}
    assert api.post(PRODUCT, {**_refs(account), **bundled}).status_code == 422
    two_terms = [{"name": "a", "@type": "ProductTerm"}, {"name": "b", "@type": "ProductTerm"}]
    assert api.post(PRODUCT, {"productTerm": two_terms}).status_code == 422
    ends_first = {"startDate": iso(midnight(NOV1)), "terminationDate": iso(midnight(OCT20))}
    assert api.post(PRODUCT, ends_first).status_code == 422
    assert api.post(PRODUCT, {"status": "active"}).status_code == 422
    assert db_conn.execute("SELECT count(*) FROM inventory_product").fetchone() == (0,)


def test_ids_are_unique_across_products_and_inventory_only_products(api, shop):
    offering, account = shop
    chosen = str(uuid.uuid4())
    _record(api, id=chosen, **_refs(account))
    assert api.post(PRODUCT, {"id": chosen}).status_code == 409
    assert api.post(PRODUCT, product_body(account, offering, id=chosen)).status_code == 409
    billable = api.post(PRODUCT, product_body(account, offering)).json()
    assert api.post(PRODUCT, {"id": billable["id"]}).status_code == 409


def test_an_inventory_only_product_is_never_billed(api, shop, worker, db_conn):
    offering, account = shop
    inventory = _record(api, **_refs(account), startDate=iso(midnight(OCT20)))
    billable = api.post(PRODUCT, product_body(account, offering)).json()
    for day in (OCT20, NOV1, NOV1 + timedelta(days=1)):
        run(worker, api, day)
    assert rates(api, inventory) == []
    assert rates(api, billable) != []
    assert api.get(inventory["href"]).json()["status"] == "created"
    # the ordinary product of the same account was billed as before
    assert sum((amount for _, amount in rates(api, billable)), Decimal(0)) > 0
    assert db_conn.execute(
        "SELECT count(*) FROM applied_customer_billing_rate WHERE product_id = %s",
        (inventory["id"],),
    ).fetchone() == (0,)


def test_an_inventory_only_product_touches_no_prepaid_balance_or_network(api, db_conn, worker):
    _, shopped = prepaid_shop(api, db_conn, "24", numbers=False)
    account = Acc(shopped)
    before = current_balance(api, account)
    inventory = _record(api, **_refs(account), name="spare SIM")
    assert inventory["billingAccount"]["ratingType"] == "prepaid"
    assert current_balance(api, account) == before
    for table in ("funding_hold", "network_command", "prepaid_command", "funded_interval"):
        assert db_conn.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,), table  # noqa: S608
    run(worker, api, timeline.TOMORROW + timedelta(days=1))
    assert current_balance(api, account) == before
    assert db_conn.execute("SELECT count(*) FROM network_command").fetchone() == (0,)
    # an order cannot name it: it is not a product yet
    response = api.post(
        apidata.ORDER, apidata.order_body(account, apidata.delete_item(inventory["id"]))
    )
    assert response.status_code in (201, 422), response.text
    if response.status_code == 201:
        assert response.json()["state"] == "rejected"
    assert api.get(inventory["href"]).json()["status"] == "created"


def test_supplying_both_references_orders_the_product(api, shop, worker):
    offering, account = shop
    inventory = _record(
        api,
        **_refs(account),
        name="Home fibre",
        startDate=iso(midnight(NOV1)),
        description="installed by the partner",
        **{"@baseType": "Product"},
    )
    # changes before it is billable are direct: no order
    renamed = api.patch(inventory["href"], {"name": "Home fibre 300"})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Home fibre 300"
    assert orders_of(api, account) == []
    response = api.patch(inventory["href"], {"productOffering": {"id": offering["id"]}})
    assert response.status_code == 200, response.text
    product = response.json()
    assert product["id"] == inventory["id"]
    assert product["name"] == "Home fibre 300"
    assert product["description"] == "installed by the partner"
    assert product["@baseType"] == "Product"
    assert product["status"] == "created" and product["startDate"] == timeline_z(NOV1)
    (order,) = orders_of(api, account)
    assert order["state"] == "completed"
    (creation,) = product["productOrderItem"]
    assert creation["role"] == "creation" and creation["orderId"] == order["id"]
    assert product["productPrice"]
    # from now on it is an ordinary product: billed, and ended by a delete order
    run(worker, api, NOV1)
    assert api.get(product["href"]).json()["status"] == "active"
    assert rates(api, product) != []
    assert api.delete(product["href"]).status_code == 204
    assert api.get(product["href"]).json()["status"] == "terminated"


def test_ordering_an_inventory_only_product_with_an_end(api, shop):
    offering, account = shop
    inventory = _record(
        api, **_refs(offering=offering), terminationDate=iso(midnight(date(2026, 12, 15)))
    )
    response = api.patch(inventory["href"], {"billingAccount": {"id": account["id"]}})
    assert response.status_code == 200, response.text
    product = response.json()
    assert product["status"] == "pendingTerminate"
    assert product["terminationDate"] == timeline_z(date(2026, 12, 15))
    assert {r["role"] for r in product["productOrderItem"]} == {"creation", "termination"}


def test_an_order_that_would_be_rejected_keeps_the_inventory_only_product(api, shop):
    offering, account = shop
    inventory = _record(api, **_refs(account), startDate=iso(midnight(OCT20)))
    api.patch(offering["href"], {"isSellable": False})
    response = api.patch(inventory["href"], {"productOffering": {"id": offering["id"]}})
    assert response.status_code == 409 and "offeringNotSellable" in response.json()["message"]
    assert api.get(inventory["href"]).json() == inventory
    assert orders_of(api, account) == []
    # a start date that has passed is the order's to refuse
    api.patch(offering["href"], {"isSellable": True})
    api.clock.set(midnight(NOV1))
    late = api.patch(inventory["href"], {"productOffering": {"id": offering["id"]}})
    assert late.status_code == 409 and "requestedStartDateInPast" in late.text
    moved = api.patch(
        inventory["href"],
        {"productOffering": {"id": offering["id"]}, "startDate": iso(midnight(NOV1))},
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["productOrderItem"]


def test_patch_and_delete_of_an_inventory_only_product(api, shop):
    _, account = shop
    inventory = _record(api, **_refs(account), name="old")
    href = inventory["href"]
    # numbers are attached by orders only (#477): no bare reference on inventory
    msisdn = number(api, value="79991234567")
    assert api.post(PRODUCT, {"realizingResource": refs(msisdn["id"])}).status_code == 409
    assert api.patch(href, {"realizingResource": refs(msisdn["id"])}).status_code == 409
    assert api.patch(href, {"status": "active"}).status_code == 409
    assert api.patch(href, {"productOffering": {"id": apidata.NIL}}).status_code == 422
    assert api.patch(href, {"terminationDate": iso(midnight(OCT20))}).status_code == 422
    assert api.patch(href, {"productOrderItem": []}).status_code == 422
    # references and dates of inventory may be changed or removed
    response = api.patch(href, {"billingAccount": None, "name": None, "description": "x"})
    assert response.status_code == 200, response.text
    assert set(response.json()) == {"id", "href", "status", "creationDate", "description", "@type"}
    assert api.delete(href).status_code == 204
    assert api.get(href).status_code == 404
    assert api.patch(href, {"name": "gone"}).status_code == 404
    assert api.delete(href).status_code == 404
    assert orders_of(api, account) == []


def test_the_list_pages_products_and_inventory_only_products_in_creation_order(api, shop):
    offering, account = shop
    created = []
    for i in range(3):
        created.append(_record(api, name=f"spare {i}")["id"])
        created.append(api.post(PRODUCT, product_body(account, offering)).json()["id"])
    paged = [
        p["id"]
        for offset in range(len(created))
        for p in api.get(f"{PRODUCT}?limit=1&offset={offset}").json()
    ]
    assert paged == created
    assert [p["id"] for p in api.get(f"{PRODUCT}?limit=4&offset=2").json()] == created[2:]
    by_account = api.get(f"{PRODUCT}?billingAccount.id={account['id']}").json()
    assert [p["id"] for p in by_account] == created[1::2]

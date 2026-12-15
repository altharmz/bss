"""Nothing a TMF client sends is dropped or rewritten (docs/decisions/tmf-api.md,
"Nothing dropped or rewritten"): @baseType and @schemaLocation are stored and returned,
a client may choose the id, server-set attributes may be repeated but not set, a
payment keeps its method's name and @type apart, order items keep their order and
carry the order's account, and a customer's engagedParty may change while the customer
has no billing account."""

from datetime import date
from pathlib import Path
from typing import Any

import pytest

from app.main import app
from app.routes import routes
from tests import apidata
from tests.apidata import CATALOG, CUSTOMER, NIL, ORDER, PARTY, PAYMENT, PRODUCT
from tests.builders.billing.billing_completion import DEMAND
from tests.builders.billing.billing_db import at
from tests.builders.care.notifications import CONSENT, MSG, agreement
from tests.builders.catalog.api_catalog import make_spec, offering_body, price_body
from tests.builders.orders.api_order_cancel import CANCEL
from tests.builders.orders.qualification import CHECK, QUERY, account_ref, check_item, sellable
from tests.builders.prepaid import api_adjust, api_reserve, api_topup, api_transfer
from tests.builders.prepaid.payg_rating import USAGE
from tests.builders.prepaid.payment_gateway import METHODS, card_body

ACCOUNTS = "/tmf-api/accountManagement/v5"
ROLES = "/tmf-api/partyRoleManagement/v5"
EXEMPT = Path(__file__).resolve().parents[1] / "tmf-meta-exempt.txt"
REFUND = "/tmf-api/payment/v4/refund"
JOBS = "/tmf-api/productCatalogManagement/v5"
REPORT = "/tmf-api/usageConsumption/v5/usageConsumptionReport"
META = {"@baseType": "Party", "@schemaLocation": "https://example.org/x.schema.json"}


def _orderable(api) -> dict[str, Any]:
    """An offering, with the clock moved past the start of its price and validity."""
    created = apidata.sellable_offering(api)
    api.clock.set(at(date(2026, 10, 20)))
    return created


def _prepaid(fx, funds="100"):
    """A funded prepaid account with its bucket (`acc.bucket`)."""
    return api_topup.prepaid(fx("api"), fx("db_conn"), funds)[1]


def _without_type(body: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in body.items() if k != "@type"}


def _pending_order(api) -> dict[str, Any]:
    """A completed order whose product starts later, so it may still be cancelled."""
    offering, acc = apidata.sellable_offering(api, value=300), apidata.account(api)
    api.clock.set(at(date(2026, 10, 20)))
    return apidata.order(
        api, acc, apidata.add_item(offering), requestedStartDate="2026-11-01T00:00:00+03:00"
    )


def _usage(api) -> dict[str, Any]:
    """A network usage record of a product."""
    product = apidata.product_of(
        api, apidata.order(api, apidata.account(api), apidata.add_item(_orderable(api)))
    )
    traits = [
        {"@type": "IntegerCharacteristic", "name": "quantity", "valueType": "integer", "value": 5}
    ]
    return {
        "usageSpecification": {"id": "data", "@type": "ProductUsageSpecificationRef"},
        "product": {"id": product["id"], "@type": "ProductRef", "@referredType": "Product"},
        "usageCharacteristic": traits,
        "externalIdentifier": [{"@type": "ExternalIdentifier", "owner": "mediation", "id": "r1"}],
    }


def _owner(party: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "role": "owner",
            "partyOrPartyRole": {"id": party["id"], "@referredType": party["@type"]},
            "@type": "RelatedPartyRefOrPartyRoleRef",
        }
    ]


def _engaged(party: dict[str, Any]) -> dict[str, Any]:
    return {"id": party["id"], "@referredType": party["@type"]}


def _as_customer(customer: dict[str, Any]) -> list[dict[str, Any]]:
    ref = {"id": customer["id"], "@type": "PartyRoleRef", "@referredType": "Customer"}
    return [{"role": "customer", "partyOrPartyRole": ref}]


# resource -> (collection URL, a valid create body; `api` given for what it references)
CREATES = {
    "individual": (f"{PARTY}/individual", lambda api, fx: {"givenName": "A", "familyName": "B"}),
    "organization": (f"{PARTY}/organization", lambda api, fx: {"name": "Romashka"}),
    "customer": (CUSTOMER, lambda api, fx: apidata.customer_body(apidata.individual(api))),
    "financialAccount": (
        f"{ACCOUNTS}/financialAccount",
        lambda api, fx: {"name": "F", "relatedParty": _owner(apidata.organization(api))},
    ),
    "partyAccount": (
        f"{ACCOUNTS}/partyAccount",
        lambda api, fx: {"name": "P", "relatedParty": _owner(apidata.organization(api))},
    ),
    "billFormat": (f"{ACCOUNTS}/billFormat", lambda api, fx: {"name": "JSON detailed"}),
    "billPresentationMedia": (
        f"{ACCOUNTS}/billPresentationMedia",
        lambda api, fx: {"name": "email"},
    ),
    "billingCycleSpecification": (
        f"{ACCOUNTS}/billingCycleSpecification",
        lambda api, fx: {"name": "Business"},
    ),
    "productSpecification": (
        f"{CATALOG}/productSpecification",
        lambda api, fx: {"name": "Fiber", "lifecycleStatus": "In Design"},
    ),
    "troubleTicketSpecification": (
        "/tmf-api/troubleTicket/v5/troubleTicketSpecification",
        lambda api, fx: {"name": "Service outage"},
    ),
    "category": (f"{CATALOG}/category", lambda api, fx: {"name": "Home"}),
    "productCatalog": (f"{CATALOG}/productCatalog", lambda api, fx: {"name": "Retail"}),
    "productOrder": (
        ORDER,
        lambda api, fx: apidata.order_body(apidata.account(api), apidata.add_item(_orderable(api))),
    ),
    "settlementAccount": (
        f"{ACCOUNTS}/settlementAccount",
        lambda api, fx: {"name": "S", "relatedParty": _owner(apidata.organization(api))},
    ),
    "partyRoleSpecification": (
        f"{ROLES}/partyRoleSpecification",
        lambda api, fx: {"name": "Agent"},
    ),
    "productOfferingPrice": (f"{CATALOG}/productOfferingPrice", lambda api, fx: price_body()),
    "productOffering": (
        f"{CATALOG}/productOffering",
        lambda api, fx: offering_body(make_spec(api)),
    ),
    "partyRole": (
        f"{ROLES}/partyRole",
        lambda api, fx: {"name": "Supplier", "engagedParty": _engaged(apidata.organization(api))},
    ),
    "troubleTicket": (
        "/tmf-api/troubleTicket/v5/troubleTicket",
        lambda api, fx: {
            "description": "No data since yesterday",
            "severity": "major",
            "ticketType": "incident",
            "relatedParty": _as_customer(apidata.customer(api)),
        },
    ),
    "partyInteraction": (
        "/tmf-api/partyInteractionManagement/v5/partyInteraction",
        lambda api, fx: {
            "direction": "inbound",
            "reason": "Asked about the last bill",
            "status": "inProgress",  # a completed interaction only takes more notes
            "relatedChannel": [{"role": "interaction", "channel": {"id": "phone"}}],
            "relatedParty": _as_customer(apidata.customer(api)),
        },
    ),
    "paymentMethod": (METHODS, lambda api, fx: _without_type(card_body(_prepaid(fx)))),
    "resource": (
        "/tmf-api/resourceInventory/v5/resource",
        lambda api, fx: {
            "resourceSpecification": {"id": "msisdn", "@type": "ResourceSpecificationRef"},
            "value": "79990000001",
        },
    ),
    "topupBalance": (
        api_topup.TOPUP,
        lambda api, fx: _without_type(api_topup.body(_prepaid(fx), 5)),
    ),
    "adjustBalance": (
        api_adjust.ADJUST,
        lambda api, fx: _without_type(api_adjust.body(_prepaid(fx), 5)),
    ),
    "reserveBalance": (
        api_reserve.RESERVE,
        lambda api, fx: _without_type(api_reserve.body(_prepaid(fx), 5, reason="On hold")),
    ),
    "transferBalance": (
        api_transfer.TRANSFER,
        lambda api, fx: _without_type(api_transfer.body(*api_transfer.pair(api, fx("db_conn")), 1)),
    ),
    "communicationMessage": (
        MSG,
        lambda api, fx: {
            "messageType": "SMS",
            "content": "Hello from the operator",
            "receiver": [{"@type": "Receiver", "phoneNumber": "12125550123"}],
            "sender": {"@type": "Sender", "name": "ops"},
        },
    ),
    "checkProductOfferingQualification": (
        CHECK,
        lambda api, fx: {
            "checkProductOfferingQualificationItem": [
                check_item(apidata.add_item(sellable(api)), apidata.account(api))
            ]
        },
    ),
    "queryProductOfferingQualification": (
        QUERY,
        lambda api, fx: {
            "searchCriteria": {
                "@type": "QueryProductOfferingQualificationItem",
                "product": {
                    "@type": "Product",
                    "billingAccount": account_ref(apidata.account(api)),
                },
            }
        },
    ),
}
# The spec's discriminator, where it is not the resource's name.
KINDS = {"paymentMethod": "tokenizedCard", "resource": "LogicalResource"}
# What the resource's update schema requires: repeated as created in the meta PATCH.
UPDATE_REQUIRES = {
    "paymentMethod": ("@type", "name"),
    "topupBalance": ("status",),
    "adjustBalance": ("status",),
    "reserveBalance": ("status", "reason"),
    "transferBalance": ("reason", "receiverLogicalResource", "channel", "logicalResource"),
}
# The v4 _Create schemas have no id: a client cannot choose it there.
V4_CREATE = {
    "paymentMethod",
    "topupBalance",
    "adjustBalance",
    "reserveBalance",
    "transferBalance",
    "communicationMessage",
}
# A list that is read per line needs a filter.
LIST_BY_ID = {"productUsage"}

# Task and action resources without PATCH (#744): POST and GET keep the meta, and a client
# may choose the id. resource -> (collection URL, body maker, listed)
TASKS = {
    "exportJob": (f"{JOBS}/exportJob", lambda api, fx: {}, True),
    "importJob": (
        f"{JOBS}/importJob",
        lambda api, fx: {"url": api.post(f"{JOBS}/exportJob", {}).json()["url"]},
        True,
    ),
    "partyPrivacyAgreement": (
        CONSENT,
        lambda api, fx: agreement(apidata.customer(api)["id"], "marketingSms", True, "call"),
        True,
    ),
    "customerBillOnDemand": (
        DEMAND,
        lambda api, fx: {"billingAccount": {"id": apidata.account(api)["id"]}},
        True,
    ),
    "cancelProductOrder": (
        CANCEL,
        lambda api, fx: {"productOrder": {"id": _pending_order(api)["id"]}},
        True,
    ),
    "productUsage": (USAGE, lambda api, fx: _usage(api), True),
    "usageConsumptionReport": (
        REPORT,
        lambda api, fx: {"partyAccount": [{"id": _prepaid(fx)["id"]}]},
        False,  # no list operation
    ),
}


def _kind(resource: str) -> str:
    return KINDS.get(resource, resource[0].upper() + resource[1:])


def _listed(api, url: str, resource: str, uid: str) -> list[dict[str, Any]]:
    query = f"id={uid}" if resource in LIST_BY_ID else "limit=100"
    response = api.get(f"{url}?{query}")
    assert response.status_code == 200, response.text
    return [item for item in response.json() if item["id"] == uid]


def _served_creates() -> set[str]:
    """Every POST collection operation of /tmf-api the app serves."""
    return {
        route.path
        for route, _ in routes(app)
        if "POST" in route.methods
        and route.path.startswith("/tmf-api/")
        and not route.path.endswith("}")
    }


def _exempt() -> dict[str, str]:
    out = {}
    for line in EXEMPT.read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        path, sep, reason = line.partition("#")
        assert sep and reason.strip(), f"tmf-meta-exempt.txt: {line!r} has no # reason"
        out[path.strip()] = reason.strip()
    return out


def test_every_post_operation_is_covered_by_the_meta_test():
    """A new POST operation fails here until it is a key of CREATES or TASKS (and so gets
    the meta and id tests) or a line of tests/tmf-meta-exempt.txt with a reason (#697)."""
    covered = {url for url, _ in CREATES.values()} | {url for url, _, _ in TASKS.values()}
    exempt = _exempt()
    served = _served_creates()
    assert not covered & set(exempt), "in CREATES or TASKS and exempt"
    assert sorted(served - covered - set(exempt)) == [], "classify these POST operations"
    assert sorted(set(exempt) - served) == [], "stale tmf-meta-exempt.txt lines"
    assert sorted(covered - served) == [], "CREATES or TASKS lists an operation not served"
    assert not set(CREATES) & set(TASKS)


@pytest.mark.parametrize("resource", sorted(CREATES))
def test_base_type_and_schema_location_are_stored_returned_and_patchable(api, request, resource):
    url, body = CREATES[resource]
    kind = _kind(resource)  # the spec's discriminator value
    created = api.post(url, {**body(api, request.getfixturevalue), **META, "@type": kind})
    assert created.status_code == 201, created.text
    new = created.json()
    assert {k: new[k] for k in META} == META and new["@type"] == kind
    assert api.get(new["href"]).json() == new
    assert _listed(api, url, resource, new["id"]) == [new]
    selected = api.get(f"{new['href']}?fields=@baseType,@schemaLocation").json()
    assert selected == {"id": new["id"], "href": new["href"], "@type": new["@type"], **META}
    required = {name: new[name] for name in UPDATE_REQUIRES.get(resource, ())}
    patched = api.patch(
        new["href"], {**required, "@schemaLocation": "https://example.org/y", "@baseType": None}
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["@schemaLocation"] == "https://example.org/y"
    assert "@baseType" not in patched.json()
    assert api.get(new["href"]).json() == patched.json()


@pytest.mark.parametrize("resource", sorted(TASKS))
def test_a_task_keeps_base_type_and_schema_location(api, request, resource):
    """A task or action resource has no PATCH: what POST stored is what GET, the list and
    `fields=` return (#744)."""
    url, body, listed = TASKS[resource]
    kind = _kind(resource)
    created = api.post(url, {**body(api, request.getfixturevalue), **META, "@type": kind})
    assert created.status_code == 201, created.text
    new = created.json()
    assert {k: new[k] for k in META} == META and new["@type"] == kind
    assert api.get(new["href"]).json() == new
    if listed:
        assert _listed(api, url, resource, new["id"]) == [new]
    selected = api.get(f"{new['href']}?fields=@baseType,@schemaLocation").json()
    assert selected == {"id": new["id"], "href": new["href"], "@type": kind, **META}


def test_an_empty_base_type_is_refused(api):
    response = api.post(f"{PARTY}/organization", {"name": "R", "@baseType": ""})
    assert response.status_code == 422
    assert api.get(f"{PARTY}/organization").json() == []


def test_server_made_resources_select_meta_without_a_value(api):
    for url in (apidata.BILL, apidata.RATE, "/tmf-api/customerBillManagement/v5/billCycle"):
        assert api.get(f"{url}?fields=@baseType,@schemaLocation").status_code == 200


def test_payments_and_products_keep_meta(api):
    acc = apidata.account(api)
    payment = api.post(PAYMENT, {**apidata.payment_body(acc), **META})
    assert payment.status_code == 201, payment.text
    assert {k: payment.json()[k] for k in META} == META
    offering = _orderable(api)
    body = {
        "billingAccount": {"id": acc["id"]},
        "productOffering": {"id": offering["id"]},
        "id": NIL,
        **META,
    }
    product = api.post(PRODUCT, body)
    assert product.status_code == 201, product.text
    assert product.json()["id"] == NIL and product.json()["href"].endswith(NIL)
    assert {k: product.json()[k] for k in META} == META
    assert api.get(product.json()["href"]).json() == product.json()
    assert api.post(PRODUCT, body).status_code == 409  # the id is taken, nothing ordered
    meta_only = api.patch(product.json()["href"], {"@baseType": None})
    assert meta_only.status_code == 200 and "@baseType" not in meta_only.json()


@pytest.mark.parametrize(
    "meta", [META, {"@baseType": "Refund"}, {"@schemaLocation": "https://example.com/s.json"}]
)
def test_a_refund_keeps_meta_written_once(api, meta):
    """A recorded refund is immutable (its trigger refuses any UPDATE), so the meta goes
    into the INSERT: before #612 a refund with either attribute answered 500."""
    acc = apidata.account(api)
    apidata.payment(api, acc, 50)
    body = {
        "account": {"id": acc["id"], "@referredType": "BillingAccount"},
        "paymentMethod": {"name": "refund method", "description": "test"},
        "totalAmount": {"unit": "USD", "value": 12.5},
        **meta,
    }
    refund = api.post(REFUND, body)
    assert refund.status_code == 201, refund.text
    assert {k: refund.json().get(k) for k in META} == {k: meta.get(k) for k in META}
    assert api.get(refund.json()["href"]).json() == refund.json()


CHOOSE_ID = {
    **{name: url for name, (url, _) in CREATES.items() if name not in V4_CREATE},
    **{name: url for name, (url, _, _) in TASKS.items()},
}


def _body(resource: str):
    return CREATES[resource][1] if resource in CREATES else TASKS[resource][1]


@pytest.mark.parametrize("resource", sorted(CHOOSE_ID))
def test_a_client_may_choose_the_id(api, request, resource):
    url = CHOOSE_ID[resource]
    body = _body(resource)(api, request.getfixturevalue)
    chosen = "11111111-2222-3333-4444-555555555555"
    created = api.post(url, {**body, "id": chosen})
    assert created.status_code == 201, created.text
    assert created.json()["id"] == chosen and created.json()["href"].endswith(f"/{chosen}")
    assert created.headers["Location"] == created.json()["href"]
    assert api.get(created.json()["href"]).status_code == 200
    again = api.post(url, {**body, "id": chosen})
    assert again.status_code == 409 and "already in use" in again.json()["message"]
    assert api.post(url, {**body, "id": "abc"}).status_code == 422
    assert api.post(url, {**body, "id": 5}).status_code == 422
    if resource not in TASKS or TASKS[resource][2]:
        assert len(_listed(api, url, resource, chosen)) == 1


@pytest.mark.parametrize("resource", sorted(V4_CREATE))
def test_a_v4_create_has_no_id(api, request, resource):
    """The TMF v4 _Create schemas (TMF654, TMF670, TMF681) define no id: the server sets it."""
    url, body = CREATES[resource]
    sent = {**body(api, request.getfixturevalue), "@type": _kind(resource), "id": NIL}
    response = api.post(url, sent)
    assert response.status_code == 400 and response.json()["message"] == "id is read-only"


def test_customer_identity_is_accepted_unchanged(api):
    person = apidata.individual(api)
    chosen = "22222222-2222-3333-4444-555555555555"
    href = f"{CUSTOMER}/{chosen}"
    assert (
        api.post(CUSTOMER, apidata.customer_body(person, id=chosen, href=href)).status_code == 201
    )
    other_href = apidata.customer_body(person, href=f"{CUSTOMER}/{NIL}")
    assert api.post(CUSTOMER, other_href).status_code == 422  # not the new customer's href
    assert api.patch(href, {"id": chosen, "href": href, "name": "B"}).status_code == 200
    assert api.patch(href, {"id": NIL}).status_code == 422
    assert api.patch(href, {"href": "/x"}).status_code == 422
    assert api.get(href).json()["name"] == "B"


def test_engaged_party_changes_only_without_billing_accounts(api):
    ivan, anna = apidata.individual(api), apidata.individual(api, "Anna", "Petrova")
    customer = apidata.customer(api, ivan)
    same = api.patch(customer["href"], {"engagedParty": customer["engagedParty"]})
    assert same.status_code == 200
    wrong_type = {"id": anna["id"], "@referredType": "Organization"}
    assert api.patch(customer["href"], {"engagedParty": wrong_type}).status_code == 422
    moved = api.patch(customer["href"], {"engagedParty": {"id": anna["id"]}})
    assert moved.status_code == 200, moved.text
    assert moved.json()["engagedParty"]["id"] == anna["id"]
    apidata.account(api, moved.json())
    refused = api.patch(customer["href"], {"engagedParty": {"id": ivan["id"]}})
    assert refused.status_code == 409 and "billing accounts" in refused.json()["message"]
    unchanged = api.patch(customer["href"], {"engagedParty": {"id": anna["id"]}, "name": "C"})
    assert unchanged.status_code == 200
    assert api.get(customer["href"]).json()["engagedParty"]["id"] == anna["id"]


def test_order_items_keep_their_order_and_carry_the_order_account(api):
    acc = apidata.account(api)
    offering = _orderable(api)
    ids = ["2", "10", "1"]
    placed = apidata.order(
        api,
        acc,
        *(apidata.add_item(offering, i, billingAccount={"id": acc["id"]}) for i in ids),
    )
    assert placed["state"] == "completed"
    assert [item["id"] for item in placed["productOrderItem"]] == ids
    assert [item["billingAccount"]["id"] for item in placed["productOrderItem"]] == [acc["id"]] * 3
    assert api.get(placed["href"]).json() == placed


def test_server_set_order_attributes_may_be_repeated_but_not_set(api):
    acc = apidata.account(api)
    offering = _orderable(api)
    body = apidata.order_body(acc, apidata.add_item(offering))
    assert api.post(ORDER, {**body, "state": "completed"}).status_code == 201
    refused = api.post(ORDER, {**body, "state": "acknowledged"})
    assert refused.status_code == 422 and "state is set by the server" in refused.json()["message"]
    assert len(api.get(f"{ORDER}?billingAccount.id={acc['id']}").json()) == 1  # rolled back

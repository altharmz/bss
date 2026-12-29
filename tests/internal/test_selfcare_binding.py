"""Self-care requests bound to one customer (#732)."""

import subprocess
import sys
from datetime import date, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from app import selfcare_binding as binding
from app.config import settings
from app.events.types import BASES
from app.metrics import SELFCARE_UNBOUND
from app.selfcare_principal import BSS_ACCOUNT, CUSTOMER_HEADER, NUMBER_OWNER, OPERATIONS
from tests import apidata, timeline
from tests.builders.billing.api_bill_settlement import (  # noqa: F401 - fixture
    account_with_bills,
    offering,
)
from tests.builders.prepaid.payment_gateway import card_body, save
from tests.builders.resources.api_resource_inventory import number
from tests.builders.resources.number_orders import refs
from tests.factories import NOW

SECRET = "test-selfcare-credential"
CARD = f"{BASES['TMF670']}/paymentMethod"
TICKET = f"{BASES['TMF621']}/troubleTicket"
MSISDN = "12025550147"
DEC1 = date(2026, 12, 1)
ITEM_READS = {op for op, rule in binding.RULES.items() if isinstance(rule, binding.Item)}
LISTS = {op for op, rule in binding.RULES.items() if isinstance(rule, binding.Listed)}


@pytest.fixture(autouse=True)
def enforce(monkeypatch):
    monkeypatch.setattr(settings, "bss_selfcare_secret", SECRET)
    monkeypatch.setattr(settings, "bss_selfcare_binding", "enforce")


def as_customer(customer_id, **headers):
    return {"X-Bss-Service": SECRET, CUSTOMER_HEADER: str(customer_id), **headers}


def ticket_body(customer, **over):
    return {
        "@type": "TroubleTicket",
        "description": "No data",
        "severity": "major",
        "ticketType": "incident",
        "relatedParty": [
            {
                "role": "customer",
                "partyOrPartyRole": {
                    "id": customer["id"],
                    "@type": "PartyRoleRef",
                    "@referredType": "Customer",
                },
            }
        ],
        **over,
    }


@pytest.fixture
def two(api):
    """A customer with a prepaid account, a line holding MSISDN and a card; and another."""
    mine = SimpleNamespace(customer=apidata.customer(api))
    mine.account = apidata.account(api, mine.customer, ratingType="prepaid")
    mine.card = save(api, mine.account)
    other = SimpleNamespace(customer=apidata.customer(api))
    other.account = apidata.account(api, other.customer, ratingType="prepaid")
    return SimpleNamespace(mine=mine, other=other)


@pytest.mark.parametrize("module", ["app.auth", "app.selfcare_binding", "app.worker.housekeeping"])
def test_the_module_loads_first(module):
    """The worker loads app.auth without app.main: no import cycle through the check."""
    subprocess.run(  # noqa: S603 - our own interpreter, fixed arguments
        [sys.executable, "-c", f"import {module}"], check=True, timeout=60
    )


def test_every_operation_of_the_credential_has_a_rule():
    assert set(binding.RULES) == set(OPERATIONS)
    kinds = {rule.kind for rule in binding.RULES.values() if hasattr(rule, "kind")}
    assert kinds - {"customer"} == set(binding.OWNED)


@pytest.mark.parametrize("operation", sorted(set(OPERATIONS)), ids=" ".join)
def test_an_operation_without_the_customer_is_refused_unless_unbound(api, operation):
    method, path = operation
    for name in ("account_id", "command_id"):
        path = path.replace(f"{{{name}}}", str(uuid4()))
    path = path.split("{")[0] + (str(uuid4()) if "{" in path else "")
    response = api.request(method, path, json={}, headers={"X-Bss-Service": SECRET})
    refused = "X-Bss-Customer-Id" in response.text
    assert refused is not isinstance(binding.RULES[operation], binding.Unbound), response.text


@pytest.mark.parametrize("sent", ["", "not-a-uuid"])
def test_the_header_names_one_customer(api, two, sent):
    response = api.get(two.mine.account["href"], headers=as_customer(sent))
    assert response.status_code == 400 and "X-Bss-Customer-Id" in response.text


@pytest.mark.parametrize("operation", sorted(ITEM_READS), ids=" ".join)
def test_an_object_that_is_not_the_customers_is_a_404(api, two, operation):
    """An unknown id: another customer's objects are in the tests below."""
    method, path = operation
    path = path.replace("{command_id}", str(uuid4()))
    path = path.split("{")[0] + str(uuid4()) + (path.split("}", 1)[1] if "}" in path else "")
    response = api.request(method, path, json={}, headers=as_customer(two.mine.customer["id"]))
    assert response.status_code == 404, response.text


@pytest.mark.parametrize("operation", sorted(LISTS), ids=" ".join)
def test_a_list_needs_an_owned_filter(api, two, operation):
    rule, path = binding.RULES[operation], operation[1]
    headers = as_customer(two.mine.customer["id"])
    assert api.get(path, headers=headers).status_code == 403
    foreign = {"customer": two.other.customer, "billingAccount": two.other.account}
    value = foreign.get(rule.kind, {"id": str(uuid4())})["id"]
    assert api.get(path, params={rule.param: value}, headers=headers).status_code == 404
    twice = [(rule.param, two.mine.account["id"]), (rule.param, value)]
    assert api.get(path, params=twice, headers=headers).status_code == 403


def seen(api, customer, href):
    return api.get(href, headers=as_customer(customer["id"])).status_code


def test_reads_and_writes_on_an_account(api, two):
    mine, other = two.mine, two.other
    base = BSS_ACCOUNT.format(account_id=mine.account["id"])
    for href in (mine.customer["href"], mine.account["href"], f"{base}/autoTopup"):
        assert seen(api, mine.customer, href) == 200, href
        assert seen(api, other.customer, href) == 404, href
    for path, param in (
        (apidata.ACCOUNT, {"relatedParty.id": mine.customer["id"]}),
        (CARD, {"account.id": mine.account["id"]}),
        (TICKET, {"relatedParty.id": mine.customer["id"]}),
        (f"{BASES['TMF678']}/customerBill", {"billingAccount.id": mine.account["id"]}),
        (f"{BASES['TMF654']}/bucket", {"partyAccount.id": mine.account["id"]}),
    ):
        ok = api.get(path, params=param, headers=as_customer(mine.customer["id"]))
        assert ok.status_code == 200, ok.text
        refused = api.get(path, params=param, headers=as_customer(other.customer["id"]))
        assert refused.status_code == 404, path

    rule = {
        "enabled": True,
        "threshold": {"unit": "USD", "value": 10},
        "amount": {"unit": "USD", "value": 20},
    }
    patch = as_customer(other.customer["id"])
    assert api.patch(f"{base}/autoTopup", rule, headers=patch).status_code == 404
    patch = as_customer(mine.customer["id"])
    assert api.patch(f"{base}/autoTopup", rule, headers=patch).status_code == 200
    patch["Content-Type"] = "application/json-patch+json"  # reads the rule in-process first
    ops = [{"op": "replace", "path": "/enabled", "value": False}]
    answer = api.client.patch(f"{base}/autoTopup", json=ops, headers=patch)
    assert answer.status_code == 200, answer.text

    href = mine.card["href"]
    assert api.request("DELETE", href, headers=as_customer(other.customer["id"])).status_code == 404
    assert api.request("DELETE", href, headers=as_customer(mine.customer["id"])).status_code == 204


def test_a_line_its_order_its_number_and_the_number_lookup(api, two):
    mine, other = two.mine, two.other
    resource = number(api, value=MSISDN)
    lookup = {"params": {"msisdn": MSISDN}, "headers": {"X-Bss-Service": SECRET}}
    assert api.get(NUMBER_OWNER, **lookup).status_code == 404
    account = apidata.account(api, mine.customer)
    plan = apidata.sellable_offering(api)
    needs_number = {
        "resourceSpecification": [{"id": "msisdn", "@type": "ResourceSpecificationRef"}]
    }
    patched = api.patch(plan["productSpecification"]["href"], needs_number)
    assert patched.status_code == 200, patched.text
    api.clock.set(timeline.START + timedelta(hours=9))
    line = apidata.add_item(
        plan,
        product={
            "@type": "ProductRefOrValue",
            "realizingResource": refs(resource["id"]),
        },
    )
    body = apidata.order_body(account, line)
    refused = api.post(apidata.ORDER, body, headers=as_customer(other.customer["id"]))
    assert refused.status_code == 422 and account["id"] in refused.text
    placed = api.post(apidata.ORDER, body, headers=as_customer(mine.customer["id"]))
    assert placed.status_code == 201, placed.text
    order = placed.json()
    assert order["state"] == "completed", order.get("productOrderErrorMessage")
    product = order["productOrderItem"][0]["product"]
    href = f"{BASES['TMF637']}/product/{product['id']}"
    for path in (order["href"], href, resource["href"]):
        assert seen(api, mine.customer, path) == 200, path
        assert seen(api, other.customer, path) == 404, path
    by_line = {"product.id": product["id"]}
    for owner, status in ((mine, 200), (other, 404)):
        headers = as_customer(owner.customer["id"])
        assert api.get(binding.PRODUCT_USAGE, params=by_line, headers=headers).status_code == status

    found = api.get(NUMBER_OWNER, **lookup)
    assert found.status_code == 200, found.text
    assert found.json() == {"customer": {"id": mine.customer["id"]}}

    # a line named deep in a body is the other customer's too
    item = apidata.delete_item(product["id"])
    ended = apidata.order_body(apidata.account(api, other.customer), item)
    refused = api.post(apidata.ORDER, ended, headers=as_customer(other.customer["id"]))
    assert refused.status_code == 422 and product["id"] in refused.text

    # the number goes back to the pool: neither sign-in nor the reads find the customer
    apidata.order(api, account, apidata.delete_item(product["id"]))
    api.clock.set(api.clock.now() + timedelta(days=40))
    assert api.get(NUMBER_OWNER, **lookup).status_code == 404
    assert seen(api, mine.customer, resource["href"]) == 404
    assert seen(api, mine.customer, href) == 200


@pytest.mark.parametrize("query", ["", "msisdn=+12025550147", "msisdn=1202&msisdn=1203", "a=1"])
def test_the_number_lookup_takes_one_number(api, query):
    response = api.get(f"{NUMBER_OWNER}?{query}", headers={"X-Bss-Service": SECRET})
    assert response.status_code == 400, response.text


def test_the_number_lookup_is_the_self_care_credentials_alone(api):
    assert api.get(NUMBER_OWNER, params={"msisdn": MSISDN}).status_code == 403


def test_bills_usage_balances_and_tickets_are_their_customers(api, db_conn, two, offering):  # noqa: F811
    mine, other = two.mine, two.other
    account = account_with_bills(api, db_conn, offering, DEC1)
    owner = {"id": api.get(account["href"]).json()["relatedParty"][0]["partyOrPartyRole"]["id"]}
    by_account = {"billingAccount.id": account["id"]}
    base = BASES["TMF678"]
    (bill,) = api.get(f"{base}/customerBill", params=by_account).json()
    rates = api.get(f"{base}/appliedCustomerBillingRate", params=by_account).json()
    (product,) = api.get(f"{BASES['TMF637']}/product", params=by_account).json()
    record, derived = str(uuid4()), str(uuid4())
    db_conn.execute(
        "INSERT INTO usage_record (id, network_record_id, kind, quantity, event_at, event_date,"
        " product_id, billing_account_id, status, created_at)"
        " VALUES (%s, 'net-732', 'data', 1, %s, %s, %s, %s, 'notRated', %s)",
        (record, NOW, NOW.date(), product["id"], account["id"], NOW),
    )
    db_conn.commit()
    for path in (bill["href"], rates[0]["href"], f"{binding.PRODUCT_USAGE}/{record}"):
        assert seen(api, owner, path) == 200, path
        assert seen(api, other.customer, path) == 404, path

    ((bucket, balance),) = db_conn.execute(
        "SELECT id, accumulated_balance_id FROM prepaid_bucket WHERE billing_account_id = %s",
        (mine.account["id"],),
    ).fetchall()
    db_conn.execute(
        "INSERT INTO allowance_bucket_key (bucket_id, billing_account_id, period_start,"
        " period_end) VALUES (%s, %s, %s, %s)",
        (derived, mine.account["id"], DEC1, DEC1 + timedelta(days=31)),
    )
    db_conn.commit()
    base = BASES["TMF654"]
    ticket = api.post(TICKET, ticket_body(mine.customer)).json()
    for path in (
        f"{base}/bucket/{bucket}",
        f"{base}/accumulatedBalance/{balance}",
        ticket["href"],
    ):
        assert seen(api, mine.customer, path) == 200, path
        assert seen(api, other.customer, path) == 404, path
    # a derived bucket has only its key here, so the check itself is asked
    for customer, owned in ((mine.customer, True), (other.customer, False)):
        found = binding._owned(db_conn, "bucket", UUID(derived), UUID(customer["id"]), api.clock)
        assert found is owned


def test_creates_name_only_the_customers_objects(api, two):
    mine, other = two.mine, two.other
    headers = as_customer(mine.customer["id"])
    for path, body in (
        (apidata.ACCOUNT, apidata.account_body(other.customer)),
        (CARD, card_body(other.account, token="tok_mastercard")),
        (TICKET, ticket_body(other.customer)),
    ):
        refused = api.post(path, body, headers=headers)
        assert refused.status_code == 422 and "does not exist" in refused.text, refused.text
    for path, body in (
        (apidata.ACCOUNT, apidata.account_body(mine.customer)),
        (CARD, card_body(mine.account, token="tok_mastercard")),
        (TICKET, ticket_body(mine.customer)),
    ):
        created = api.post(path, body, headers=headers)
        assert created.status_code == 201, created.text
        assert api.get(created.json()["href"], headers=headers).status_code in (200, 403)


def test_signup_creates_the_customer_it_is_bound_to(api, two):
    signup = str(uuid4())
    headers = as_customer(signup)
    party = apidata.individual(api)
    unnamed = api.post(apidata.CUSTOMER, apidata.customer_body(party), headers=headers)
    assert unnamed.status_code == 422, unnamed.text
    theirs = {"id": two.other.customer["engagedParty"]["id"], "@type": "Individual"}
    theirs["href"] = f"{BASES['TMF632']}/individual/{theirs['id']}"
    taken = api.post(apidata.CUSTOMER, apidata.customer_body(theirs, id=signup), headers=headers)
    assert taken.status_code == 422 and theirs["id"] in taken.text
    made = api.post(apidata.CUSTOMER, apidata.customer_body(party, id=signup), headers=headers)
    assert made.status_code == 201, made.text
    account = api.post(apidata.ACCOUNT, apidata.account_body(made.json()), headers=headers)
    assert account.status_code == 201, account.text


def test_malformed_bodies_stay_the_handlers(api, two):
    headers = as_customer(two.mine.customer["id"])
    for content in (b"{", b"[]", b""):
        answer = api.client.post(
            TICKET, content=content, headers={**headers, "Content-Type": "application/json"}
        )
        assert answer.status_code == 400, answer.text


def test_warn_serves_logs_and_counts(api, two, monkeypatch, caplog):
    monkeypatch.setattr(settings, "bss_selfcare_binding", "warn")
    href = two.mine.account["href"]
    template = f"{apidata.ACCOUNT}/{{account_id}}"

    def counted(reason):
        return SELFCARE_UNBOUND.labels("GET", template, reason)._value.get()

    before = counted("item"), counted("header")
    assert seen(api, two.mine.customer, href) == 200
    assert (counted("item"), counted("header")) == before
    assert seen(api, two.other.customer, href) == 200
    assert api.get(href, headers={"X-Bss-Service": SECRET}).status_code == 200
    assert (counted("item"), counted("header")) == (before[0] + 1, before[1] + 1)
    assert "would refuse GET" in caplog.text


def test_other_principals_are_not_bound(api, two):
    assert api.get(two.mine.account["href"]).status_code == 200
    assert settings.__class__.model_fields["bss_selfcare_binding"].default == "warn"

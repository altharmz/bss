"""The round trips to the database of the load test's busiest requests (#952): on the lab a
request's statements are half of its time, and throughput grows with less CPU per request.
docs/decisions/infra.md, "Round trips of a request"."""
# ruff: noqa: F811

import re
from datetime import date, timedelta
from uuid import uuid4

import pytest

from tests import apidata, factories
from tests.builders.billing.api_bill_settlement import (  # noqa: F401 - fixture
    account_with_bills,
    offering,
)
from tests.builders.prepaid.api_topup import BASE as BALANCE
from tests.builders.prepaid.usage import line_on
from tests.builders.resources.network_provisioning import (  # noqa: F401 - fixtures
    stub,
    world,
)
from tests.perf.guard import round_trips

USAGE = "/tmf-api/productUsageManagement/v5/productUsage"
INTERNAL = "/internal/v1/billingAccount"
# the pool checks the connection it hands out, to the sign-in check and to the handler
OVERHEAD = ["", "SELECT session", ""]


def read_only(seen: list[str]) -> bool:
    return all(
        re.match(r"(SELECT|WITH)\b", s) and not re.search(r"\bFOR (UPDATE|SHARE|NO KEY)", s)
        for s in seen
        if s
    )


@pytest.fixture
def line(api, db_conn, world, stub):
    """A prepaid account with one line and its money bucket."""
    product = line_on(api, db_conn, world.off, world.acc)
    bucket = factories.prepaid_bucket(db_conn, world.acc["id"], api.clock.now())
    db_conn.commit()
    account = api.get(f"{apidata.ACCOUNT}/{world.acc['id']}").json()
    (customer,) = [p for p in account["relatedParty"] if p["role"] == "customer"]
    return {
        "account": account["id"],
        "bucket": str(bucket["id"]),
        "customer": customer["partyOrPartyRole"]["id"],
        "product": product["id"],
    }


# What a read sends besides OVERHEAD: what its body needs.
READS = {
    f"{apidata.CUSTOMER}/{{customer}}": 3,
    f"{apidata.ACCOUNT}/{{account}}": 5,
    f"{apidata.PRODUCT}/{{product}}": 9,
    f"{BALANCE}/bucket/{{bucket}}": 4,
    f"{BALANCE}/bucket?partyAccount.id={{account}}": 14,
    f"{INTERNAL}/{{account}}/products": 13,
    f"{INTERNAL}/{{account}}/settlement": 2,
    f"{INTERNAL}/{{account}}/charges?limit=20": 5,
    f"{INTERNAL}/{{account}}/transactions?limit=20": 2,
}


def test_a_read_sends_its_own_statements_and_one_for_the_session(api, line, monkeypatch):
    found = {}
    for url in READS:
        # a connection's first balance read also asks the schema once (has_balance_ledger)
        assert api.client.get(url.format(**line)).status_code == 200
        with round_trips(monkeypatch) as seen:
            response = api.client.get(url.format(**line))
        assert response.status_code == 200, response.text
        assert read_only(seen), (url, seen)
        found[url] = len(seen) - len(OVERHEAD)
    assert found == READS


def test_the_account_card_reads_every_line_at_once(api, db_conn, line, world, monkeypatch):
    def sent():
        url = f"{INTERNAL}/{line['account']}/products"
        assert api.client.get(url).status_code == 200
        with round_trips(monkeypatch) as seen:
            response = api.client.get(url)
        assert response.status_code == 200, response.text
        return len(response.json()), len(seen)

    lines, one = sent()
    assert lines == 1
    for value in ("12025550171", "12025550172"):
        line_on(api, db_conn, world.off, world.acc, value)
    db_conn.commit()
    assert sent() == (3, one)


def test_the_card_of_an_account_without_a_product_reads_only_them(api, monkeypatch):
    account = apidata.account(api)
    url = f"{INTERNAL}/{account['id']}/products"
    with round_trips(monkeypatch) as seen:
        response = api.client.get(url)
    assert (response.status_code, response.json()) == (200, [])
    assert len(seen) - len(OVERHEAD) == 2  # the account and its open products


def test_a_bill_and_the_lists_send_no_transaction_either(api, db_conn, offering, monkeypatch):
    account_with_bills(api, db_conn, offering, date(2026, 12, 1))
    (bill,) = api.get(apidata.BILL).json()
    product = api.get(apidata.PRODUCT).json()[0]["id"]
    for url in (
        f"{apidata.BILL}/{bill['id']}",
        apidata.BILL,
        apidata.CUSTOMER,
        apidata.ACCOUNT,
        apidata.PRODUCT,
        f"{USAGE}?product.id={product}",
    ):
        with round_trips(monkeypatch) as seen:
            response = api.client.get(url)
        assert response.status_code == 200, response.text
        assert read_only(seen), (url, seen)


def test_a_usage_record_reads_its_product_and_its_network_id_once(api, line, monkeypatch):
    body = {
        "@type": "ProductUsage",
        "usageSpecification": {"id": "data", "@type": "ProductUsageSpecificationRef"},
        "product": {"id": line["product"], "@type": "ProductRef", "@referredType": "Product"},
        "usageCharacteristic": [
            {
                "@type": "IntegerCharacteristic",
                "name": "quantity",
                "valueType": "integer",
                "value": 1048576,
            }
        ],
        "externalIdentifier": [
            {"@type": "ExternalIdentifier", "owner": "mediation", "id": str(uuid4())}
        ],
    }
    with round_trips(monkeypatch) as seen:
        response = api.client.post(USAGE, json=body)
    assert response.status_code == 201, response.text
    assert sum("FROM product WHERE" in s or 'FROM "product" WHERE' in s for s in seen) == 1
    assert sum("WHERE network_record_id =" in s for s in seen) == 1
    # BEGIN, COMMIT, and: product, network id, INSERT, plan, period, profile, used so far
    assert len(seen) - len(OVERHEAD) == 9
    stored = api.get(f"{USAGE}/{response.json()['id']}").json()
    assert stored == response.json()


def test_the_session_is_written_only_when_it_is_due(api, monkeypatch):
    def written():
        with round_trips(monkeypatch) as seen:
            assert api.client.get(f"{apidata.CUSTOMER}?limit=1").status_code == 200
        return sum("UPDATE app_session" in s for s in seen)

    assert written() == 0
    api.clock.set(api.clock.now() + timedelta(seconds=61))
    assert (written(), written()) == (1, 0)

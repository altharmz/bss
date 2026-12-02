"""TMF638 reads through the vendored contract and follows confirmations."""
# ruff: noqa: F811

from datetime import timedelta
from uuid import uuid4

import pytest

from tests import apidata, timeline
from tests.builders.orders.api_suspension import status_item
from tests.builders.prepaid.prepaid_orders import shop
from tests.builders.prepaid.prepaid_renewal_producer import tick
from tests.builders.prepaid.prepaid_terminations import terminate
from tests.builders.resources.network_provisioning import PROFILE, buy, stub, world  # noqa: F401

SERVICES = "/tmf-api/serviceInventory/v5/service"


@pytest.mark.capability("api.tmf638.service.list", "api.tmf638.service.get")
def test_mobile_line_service_tracks_network_confirmations(api, db_conn, world, stub):
    order = buy(api, world, "79991234500")
    uid = order["productOrderItem"][0]["product"]["id"]
    url = f"{SERVICES}/{uid}"
    product = api.get(f"{apidata.PRODUCT}/{uid}").json()
    (link,) = product["realizingService"]
    assert (link["id"], link["href"], link["@type"]) == (uid, url, "ServiceRef")
    assert api.get(apidata.PRODUCT).json()[0]["realizingService"] == [link]

    designed = api.get(url).json()
    assert designed["state"] == "designed" and "startDate" not in designed
    assert designed["serviceType"] == designed["serviceSpecification"]["id"] == "mobileLine"
    assert designed["serviceCharacteristic"] == designed["supportingResource"] == []
    assert designed["relatedParty"][0]["role"] == "customer"
    customer = designed["relatedParty"][0]["partyOrPartyRole"]["id"]

    active_at = api.clock.now()
    tick(db_conn, active_at)
    active = api.get(url).json()
    assert active["state"] == "active" and active["startDate"] == timeline.z(active_at)
    assert {c["name"]: c["value"] for c in active["serviceCharacteristic"]} == {
        **PROFILE,
        "msisdn": "79991234500",
    }
    (resource,) = active["supportingResource"]
    assert api.get(resource["href"]).json()["value"] == "79991234500"
    products = api.get(f"{apidata.PRODUCT}?realizingResource.id={resource['id']}").json()
    assert [p["realizingService"] for p in products] == [[link]]
    filters = (
        f"id={uid}&state=active&relatedParty.id={customer}&supportingResource.id={resource['id']}"
    )
    assert api.get(f"{SERVICES}?{filters}").json() == [active]
    assert api.get(f"{SERVICES}?supportingResource.id={uuid4()}").json() == []
    assert api.get(f"{SERVICES}?state=designed").json() == []
    assert api.get(f"{url}?fields=state").json() == {
        "id": uid,
        "href": url,
        "@type": "Service",
        "state": "active",
    }

    for wanted in ("suspended", "active", "terminated"):
        api.clock.set(api.clock.now() + timedelta(days=1))
        previous = api.get(url).json()["state"]
        if wanted == "terminated":
            terminate(api, world.acc, product)
        else:
            apidata.order(api, world.acc, status_item(product, wanted))
        assert api.get(url).json()["state"] == previous
        tick(db_conn, api.clock.now())
        current = api.get(url).json()
        assert current["state"] == wanted and current["startDate"] == timeline.z(active_at)
    assert current["endDate"] == timeline.z(api.clock.now())
    assert current["supportingResource"] == [resource]


def test_refused_activation_terminates_without_dates_or_identifiers(api, db_conn, world, stub):
    stub.refuse_kinds.add("activate")
    order = buy(api, world, "79991234500")
    uid = order["productOrderItem"][0]["product"]["id"]
    tick(db_conn, api.clock.now())
    service = api.get(f"{SERVICES}/{uid}").json()
    assert service["state"] == "terminated"
    assert "startDate" not in service and "endDate" not in service
    assert service["serviceCharacteristic"] == service["supportingResource"] == []


def test_services_page_and_refuse_writes(api, db_conn, world, stub):
    for value in ("79991234500", "79991234501"):
        buy(api, world, value)
    response = api.get(f"{SERVICES}?state=designed&limit=1")
    assert response.headers["X-Result-Count"] == "1"
    next_page = response.headers["Link"].split(">")[0].removeprefix("<")
    assert "state=designed" in next_page
    assert api.get(next_page).json()[0]["id"] != response.json()[0]["id"]
    url = response.json()[0]["href"]
    assert api.post(SERVICES, {}).status_code == 405
    assert api.patch(url, {}).status_code == 405
    assert api.delete(url).status_code == 405
    assert api.get(f"{SERVICES}?supportingResource.id=invalid").status_code == 400
    assert api.get(f"{SERVICES}?unknown=value").status_code == 400


def test_non_network_product_has_no_service(api, db_conn):
    offering, account = shop(api, db_conn, numbers=False)
    order = apidata.order(api, account, apidata.add_item(offering))
    uid = order["productOrderItem"][0]["product"]["id"]
    assert "realizingService" not in api.get(f"{apidata.PRODUCT}/{uid}").json()
    assert api.get(f"{SERVICES}/{uid}").status_code == 404
    assert api.get(SERVICES).json() == []

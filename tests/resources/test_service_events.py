"""TMF638 service events: a hub on /serviceInventory/v5/hub receives the mobile-line service's
events when the network confirms a command (issue #595, docs/decisions/events.md).

A confirmed activate is a ServiceCreateEvent; any other confirmed command a StateChange
and/or AttributeValueChange from comparing the service before and after. A refused,
unanswered or cancelled command emits nothing, and a retried one emits once.
"""
# ruff: noqa: F811

import json
from datetime import timedelta

import pytest

from app.config import settings
from app.events import deliver
from tests import apidata
from tests.apidata import ORDER
from tests.builders.orders.api_suspension import status_item
from tests.builders.prepaid.prepaid_offering_changes import switch
from tests.builders.prepaid.prepaid_renewal_producer import tick
from tests.builders.prepaid.prepaid_terminations import terminate
from tests.builders.resources.api_resource_inventory import number
from tests.builders.resources.network_provisioning import (  # noqa: F401 - fixtures
    PROFILE,
    buy,
    cheaper,
    line,
    make_line,
    state,
    stub,
    world,
)
from tests.builders.resources.number_orders import refs
from tests.builders.resources.sim_inventory import (  # noqa: F401 - fixtures
    activate_line,
    by_imsi,
    line_world,
    live_product,
    sim,
    stock,
    swap_order,
)
from tests.builders.tmf.events import stored, subscribe
from tests.builders.tmf.listener import Listener

SERVICES = "/tmf-api/serviceInventory/v5/service"
NET = "/internal/v1/network/command"
HOME = {
    "@type": "GeographicAddress",
    "streetNr": "742",
    "streetName": "Evergreen",
    "city": "Springfield",
    "stateOrProvince": "OR",
    "postcode": "97403",
    "country": "US",
}
OFFICE = HOME | {"streetNr": "1", "streetName": "Market", "postcode": "94105"}


def events(conn) -> list[tuple[str, dict]]:
    """(event type, service body) of the stored TMF638 events, each checked against the
    listener schema of the vendored spec."""
    return [(kind, payload["event"]["service"]) for kind, payload in stored(conn, "TMF638")]


def kinds(conn) -> list[str]:
    return [kind for kind, _ in events(conn)]


def product_of(order: dict) -> str:
    return order["productOrderItem"][0]["product"]["id"]


def next_day(api):
    api.clock.set(api.clock.now() + timedelta(days=1))


@pytest.mark.capability("api.tmf638.hub.create", "api.tmf638.hub.delete")
def test_service_hub_create_and_delete(api, db_conn):
    hub = subscribe(api, "TMF638", "ServiceStateChangeEvent")
    assert hub["href"] == f"/tmf-api/serviceInventory/v5/hub/{hub['id']}"
    assert (
        api.post(
            "/tmf-api/serviceInventory/v5/hub",
            {"callback": "http://listener.test/x", "query": "eventType=ResourceCreateEvent"},
        ).status_code
        == 400
    )  # another API's event
    assert api.delete(hub["href"]).status_code == 204
    assert api.delete(hub["href"]).status_code == 404


def test_lifecycle_confirmations_create_then_change_the_state(api, db_conn, world, stub):
    subscribe(api, "TMF638")
    order = buy(api, world, "79991234500")
    uid = product_of(order)
    url = f"{SERVICES}/{uid}"
    assert kinds(db_conn) == []  # accepted, not confirmed: the service is only designed
    tick(db_conn, api.clock.now())
    ((kind, body),) = events(db_conn)
    assert kind == "ServiceCreateEvent"
    assert body == api.get(url).json() and body["state"] == "active"

    product = api.get(f"{apidata.PRODUCT}/{uid}").json()
    for wanted in ("suspended", "active", "terminated"):
        next_day(api)
        if wanted == "terminated":
            terminate(api, world.acc, product)
        else:
            apidata.order(api, world.acc, status_item(product, wanted))
        count = len(kinds(db_conn))
        tick(db_conn, api.clock.now())
        ((kind, body),) = events(db_conn)[count:]
        assert kind == "ServiceStateChangeEvent"
        assert body["state"] == wanted and body == api.get(url).json()
    assert "endDate" in body  # follows the state: no AttributeValueChange of its own
    tick(db_conn, api.clock.now() + timedelta(days=1))  # nothing is confirmed twice
    assert kinds(db_conn) == ["ServiceCreateEvent"] + ["ServiceStateChangeEvent"] * 3


def test_a_profile_change_is_an_attribute_change(api, db_conn, world, cheaper, stub):
    product = line(api, db_conn, world)
    subscribe(api, "TMF638")
    api.clock.set(api.clock.now() + timedelta(seconds=1))
    order = switch(api, world.acc, product, cheaper, api.clock.now().date())
    assert kinds(db_conn) == []
    tick(db_conn, api.clock.now())
    assert state(api, order) == "completed"
    ((kind, body),) = events(db_conn)
    assert kind == "ServiceAttributeValueChangeEvent" and body["state"] == "active"
    values = {c["name"]: c["value"] for c in body["serviceCharacteristic"]}
    assert values["dataAllowanceMb"] == 1000 and values["voiceMinutes"] == 60
    assert body == api.get(f"{SERVICES}/{product['id']}").json()


def test_a_sim_swap_is_an_attribute_change(api, db_conn, line_world, stub):
    stock(api, "B1", "physical", 2)
    activate_line(api, db_conn, line_world, "79991234500", "physical")
    product = live_product(db_conn)
    subscribe(api, "TMF638", "ServiceAttributeValueChangeEvent")
    api.clock.set(api.clock.now() + timedelta(seconds=1))
    new = by_imsi(api, sim(2)["imsi"])
    order = swap_order(api, db_conn, line_world, product, new["id"]).json()
    assert kinds(db_conn) == []
    tick(db_conn, api.clock.now())
    assert state(api, order) == "completed"
    ((kind, body),) = events(db_conn)
    assert kind == "ServiceAttributeValueChangeEvent"
    values = {c["name"]: c["value"] for c in body["serviceCharacteristic"]}
    assert (values["imsi"], values["iccid"]) == (sim(2)["imsi"], sim(2)["iccid"])
    assert new["id"] in {ref["id"] for ref in body["supportingResource"]}


def _place(address):
    return [{"@type": "RelatedPlaceRefOrValue", "role": "e911Address", "place": address}]


def test_an_e911_change_is_an_attribute_change_once_confirmed(api, db_conn, world, stub):
    make_line(api, world.off, wifiCalling=1)
    item = apidata.add_item(world.off)
    item["product"] = {
        "@type": "ProductRefOrValue",
        "realizingResource": refs(number(api, value="79991234500")["id"]),
        "place": _place(HOME),
    }
    order = api.post(ORDER, apidata.order_body(world.acc, item)).json()
    tick(db_conn, api.clock.now())
    assert state(api, order) == "completed"
    uid = product_of(order)
    subscribe(api, "TMF638")

    def change(address):
        api.clock.set(api.clock.now() + timedelta(seconds=1))
        modify = {
            "@type": "ProductOrderItem",
            "id": "1",
            "action": "modify",
            "product": {"id": uid, "@type": "ProductRef", "place": _place(address)},
        }
        response = api.post(ORDER, apidata.order_body(world.acc, modify))
        assert response.status_code == 201, response.text
        tick(db_conn, api.clock.now())
        return response.json()

    refused = change(OFFICE | {"postcode": "00911"})  # the stub refuses this address
    assert state(api, refused) == "failed" and kinds(db_conn) == []
    assert state(api, change(OFFICE)) == "completed"
    ((kind, body),) = events(db_conn)
    assert kind == "ServiceAttributeValueChangeEvent" and body["state"] == "active"
    values = {c["name"]: c["value"] for c in body["serviceCharacteristic"]}
    assert values["e911Address"]["streetName"] == "Market"


def test_refused_commands_emit_nothing(api, db_conn, world, cheaper, stub):
    product = line(api, db_conn, world)
    subscribe(api, "TMF638")
    stub.refuse_kinds.add("change_profile")
    order = switch(api, world.acc, product, cheaper, api.clock.now().date())
    tick(db_conn, api.clock.now())
    assert state(api, order) == "failed"
    stub.refuse_kinds.add("activate")
    order = buy(api, world, "79991234501")
    tick(db_conn, api.clock.now())
    assert state(api, order) == "failed"
    # the aborted line's service is terminated, but the network never had it
    assert api.get(f"{SERVICES}/{product_of(order)}").json()["state"] == "terminated"
    assert kinds(db_conn) == []


def test_a_retried_command_emits_once(api, db_conn, world, stub, monkeypatch):
    monkeypatch.setattr(settings, "network_max_attempts", 2)
    subscribe(api, "TMF638")
    order = buy(api, world, "79990000001")  # the stub answers a temporary error
    now = api.clock.now()
    tick(db_conn, now)
    tick(db_conn, now + timedelta(minutes=1))
    assert kinds(db_conn) == []  # unanswered, then exhausted
    stub.recover("79990000001")
    (cmd_id,) = db_conn.execute("SELECT id FROM network_command").fetchone()
    assert api.post(f"{NET}/{cmd_id}/retry", None).status_code == 202
    tick(db_conn, now + timedelta(minutes=2))
    tick(db_conn, now + timedelta(days=1))
    assert state(api, order) == "completed"
    assert kinds(db_conn) == ["ServiceCreateEvent"]


@pytest.mark.capability("worker.eventDelivery")
def test_a_service_event_reaches_the_hub_callback(api, db_conn, world, stub):
    server = Listener()
    try:
        subscribe_to = {"callback": server.url, "query": "eventType=ServiceCreateEvent"}
        assert api.post("/tmf-api/serviceInventory/v5/hub", subscribe_to).status_code == 201
        order = buy(api, world, "79991234500")
        tick(db_conn, api.clock.now())
        deliver.process(db_conn, clock=api.clock)
        db_conn.commit()
        ((headers, body),) = server.received
        event = json.loads(body)
        assert headers["Content-Type"] == "application/json"
        assert event["eventType"] == event["@type"] == "ServiceCreateEvent"
        assert event["event"]["service"] == api.get(f"{SERVICES}/{product_of(order)}").json()
        (payload,) = [p for _, p in stored(db_conn, "TMF638")]
        assert event == payload
    finally:
        server.close()

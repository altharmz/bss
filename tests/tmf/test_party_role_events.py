"""TMF669 party role events: a hub on /partyRoleManagement/v5/hub receives the events of
every party role and party role specification write, emitted in the writing transaction
(issue #640, docs/decisions/events.md).

Create and Delete carry the resource as GET answered it; a PATCH compares the resource
before and after: the state attribute (a role's `status`, a specification's
`lifecycleStatus`) gives a StateChange, any other attribute an AttributeValueChange.
"""

import json
from datetime import timedelta

import pytest

from app.events import deliver
from tests import apidata
from tests.builders.tmf.events import stored, subscribe
from tests.builders.tmf.listener import Listener

BASE = "/tmf-api/partyRoleManagement/v5"
HUB = f"{BASE}/hub"
ROLES = f"{BASE}/partyRole"
SPECIFICATIONS = f"{BASE}/partyRoleSpecification"


def events(conn) -> list[tuple[str, dict]]:
    """(event type, resource body) of the stored TMF669 events, each checked against the
    listener schema of the vendored spec."""
    return [
        (kind, next(iter(payload["event"].values()))) for kind, payload in stored(conn, "TMF669")
    ]


def kinds(conn) -> list[str]:
    return [kind for kind, _ in events(conn)]


def post(api, path: str, body: dict) -> dict:
    response = api.post(path, body)
    assert response.status_code == 201, response.text
    return response.json()


def patch(api, href: str, body: dict) -> dict:
    api.clock.set(api.clock.now() + timedelta(minutes=1))
    response = api.patch(href, body)
    assert response.status_code == 200, response.text
    return response.json()


def role_body(party: dict, **over) -> dict:
    engaged = {"id": party["id"], "@referredType": party["@type"]}
    return {"name": "Handset supplier", "engagedParty": engaged, "status": "pending", **over}


@pytest.mark.capability("api.tmf669.hub.create", "api.tmf669.hub.delete")
def test_party_role_hub_create_and_delete(api):
    hub = subscribe(api, "TMF669", "PartyRoleCreateEvent")
    assert hub["href"] == f"{HUB}/{hub['id']}"
    other = {"callback": "http://listener.test/x", "query": "eventType=ServiceCreateEvent"}
    assert api.post(HUB, other).status_code == 400  # another API's event
    assert api.delete(hub["href"]).status_code == 204
    assert api.delete(hub["href"]).status_code == 404


def test_party_role_writes_emit_create_change_and_delete(api, db_conn):
    party = apidata.organization(api)
    subscribe(api, "TMF669")
    role = post(api, ROLES, role_body(party))
    assert events(db_conn) == [("PartyRoleCreateEvent", role)]

    approved = patch(api, role["href"], {"status": "approved"})
    assert events(db_conn)[1:] == [("PartyRoleStateChangeEvent", approved)]

    renamed = patch(api, role["href"], {"role": "handset vendor"})
    assert events(db_conn)[2:] == [("PartyRoleAttributeValueChangeEvent", renamed)]

    both = patch(api, role["href"], {"status": "suspended", "description": "late deliveries"})
    assert events(db_conn)[3:] == [
        ("PartyRoleStateChangeEvent", both),
        ("PartyRoleAttributeValueChangeEvent", both),
    ]

    patch(api, role["href"], {"status": "suspended"})  # nothing changed: no event
    assert len(events(db_conn)) == 5

    assert api.delete(role["href"]).status_code == 204
    assert events(db_conn)[5:] == [("PartyRoleDeleteEvent", both)]


def test_party_role_specification_writes_emit_create_change_and_delete(api, db_conn):
    subscribe(api, "TMF669")
    spec = post(api, SPECIFICATIONS, {"name": "Supplier", "lifecycleStatus": "draft"})
    assert events(db_conn) == [("PartyRoleSpecificationCreateEvent", spec)]

    active = patch(api, spec["href"], {"lifecycleStatus": "active"})
    assert events(db_conn)[1:] == [("PartyRoleSpecificationStateChangeEvent", active)]

    # `status` is not the specification's state: TMF669 names lifecycleStatus for it
    described = patch(api, spec["href"], {"status": "reviewed", "version": "2"})
    assert events(db_conn)[2:] == [("PartyRoleSpecificationAttributeValueChangeEvent", described)]

    assert api.delete(spec["href"]).status_code == 204
    assert events(db_conn)[3:] == [("PartyRoleSpecificationDeleteEvent", described)]


def test_a_hub_gets_only_the_events_it_names(api, db_conn):
    party = apidata.individual(api)
    subscribe(api, "TMF669", "PartyRoleStateChangeEvent")
    role = post(api, ROLES, role_body(party))
    spec = post(api, SPECIFICATIONS, {"name": "Reseller"})
    patch(api, role["href"], {"name": "Reseller role"})
    patch(api, spec["href"], {"lifecycleStatus": "active"})
    assert kinds(db_conn) == []
    patch(api, role["href"], {"status": "approved"})
    assert kinds(db_conn) == ["PartyRoleStateChangeEvent"]


def test_a_refused_write_emits_nothing(api, db_conn):
    subscribe(api, "TMF669")
    unknown = {"id": apidata.NIL, "@referredType": "Organization"}
    refused = api.post(ROLES, {"name": "Ghost", "engagedParty": unknown})
    assert refused.status_code == 422
    spec = post(api, SPECIFICATIONS, {"name": "Supplier"})
    party = apidata.organization(api)
    post(api, ROLES, role_body(party, partyRoleSpecification={"id": spec["id"]}))
    assert api.delete(spec["href"]).status_code == 409  # a role refers to it
    assert api.patch(spec["href"], {"name": None}).status_code in (400, 422)
    assert kinds(db_conn) == ["PartyRoleSpecificationCreateEvent", "PartyRoleCreateEvent"]


@pytest.mark.capability("worker.eventDelivery")
def test_a_party_role_event_reaches_the_callback(api, db_conn):
    server = Listener()
    try:
        query = "eventType=PartyRoleCreateEvent"
        assert api.post(HUB, {"callback": server.url, "query": query}).status_code == 201
        role = post(api, ROLES, role_body(apidata.organization(api)))
        deliver.process(db_conn, clock=api.clock)
        db_conn.commit()
        [(_, body)] = server.received
        sent = json.loads(body)
        assert sent["eventType"] == sent["@type"] == "PartyRoleCreateEvent"
        assert sent["event"]["partyRole"] == role
        [(_, payload)] = stored(db_conn, "TMF669")
        assert sent == payload
    finally:
        server.close()

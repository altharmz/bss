"""TMF644 privacy events: a hub on /privacyManagement/v5/hub receives the events of each
recorded marketing consent decision (issue #600, docs/decisions/events.md).

A new agreement is a PartyPrivacyAgreementCreateEvent; the agreement it supersedes on the
same purpose (its period now ends) an AttributeValueChange; the customer's profile a Create
on the first decision and an AttributeValueChange when a choice changes. Delete,
StatusChange and the specification's events are never sent.
"""

import json
from datetime import timedelta

import pytest

from app.events import deliver
from tests import apidata
from tests.builders.care.notifications import CONSENT, PROFILE, agreement, choices
from tests.builders.tmf.events import stored, subscribe
from tests.builders.tmf.listener import Listener

HUB = "/tmf-api/privacyManagement/v5/hub"


def events(conn) -> list[tuple[str, dict]]:
    """(event type, resource body) of the stored TMF644 events, each checked against the
    listener schema of the vendored spec."""
    return [
        (kind, next(iter(payload["event"].values()))) for kind, payload in stored(conn, "TMF644")
    ]


def kinds(conn) -> list[str]:
    return [kind for kind, _ in events(conn)]


def record(api, customer, purpose, opted_in, source="call") -> dict:
    api.clock.set(api.clock.now() + timedelta(minutes=1))
    response = api.post(CONSENT, agreement(customer, purpose, opted_in, source))
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.capability("api.tmf644.hub.create", "api.tmf644.hub.delete")
def test_privacy_hub_create_and_delete(api):
    hub = subscribe(api, "TMF644", "PartyPrivacyAgreementCreateEvent")
    assert hub["href"] == f"{HUB}/{hub['id']}"
    other = {"callback": "http://listener.test/x", "query": "eventType=ServiceCreateEvent"}
    assert api.post(HUB, other).status_code == 400  # another API's event
    assert api.delete(hub["href"]).status_code == 204
    assert api.delete(hub["href"]).status_code == 404


def test_each_decision_creates_its_agreement_and_changes_what_it_supersedes(api, db_conn):
    customer = apidata.customer(api)["id"]
    subscribe(api, "TMF644")
    sms = record(api, customer, "marketingSms", True, "signup")
    profile = f"{PROFILE}/{customer}"
    (agreement_created, profile_created) = events(db_conn)
    assert agreement_created == ("PartyPrivacyAgreementCreateEvent", sms)
    assert profile_created == ("PartyPrivacyProfileCreateEvent", api.get(profile).json())

    email = record(api, customer, "marketingEmail", True)  # a new purpose: the profile changes
    assert events(db_conn)[2:] == [
        ("PartyPrivacyAgreementCreateEvent", email),
        ("PartyPrivacyProfileAttributeValueChangeEvent", api.get(profile).json()),
    ]

    opt_out = record(api, customer, "marketingSms", False, "STOP")
    ended = api.get(sms["href"]).json()
    assert ended["agreementPeriod"]["endDateTime"] == opt_out["agreementPeriod"]["startDateTime"]
    after = api.get(profile).json()
    assert choices(after) == {"marketingSms": False, "marketingEmail": True}
    assert events(db_conn)[4:] == [
        ("PartyPrivacyAgreementCreateEvent", opt_out),
        ("PartyPrivacyAgreementAttributeValueChangeEvent", ended),  # its period ended
        ("PartyPrivacyProfileAttributeValueChangeEvent", after),
    ]

    again = record(api, customer, "marketingSms", False, "STOP")  # the same choice again
    assert events(db_conn)[7:] == [
        ("PartyPrivacyAgreementCreateEvent", again),
        ("PartyPrivacyAgreementAttributeValueChangeEvent", api.get(opt_out["href"]).json()),
    ]  # the profile did not change
    never = ("Delete", "StatusChange", "Specification")
    assert not any(word in kind for kind in kinds(db_conn) for word in never)


def test_a_hub_gets_only_the_events_it_names(api, db_conn):
    customer = apidata.customer(api)["id"]
    subscribe(api, "TMF644", "PartyPrivacyProfileAttributeValueChangeEvent")
    record(api, customer, "marketingSms", True)
    assert kinds(db_conn) == []  # the profile was created, not changed
    record(api, customer, "marketingSms", True)
    assert kinds(db_conn) == []  # the same choice: the profile is unchanged
    record(api, customer, "marketingSms", False)
    assert kinds(db_conn) == ["PartyPrivacyProfileAttributeValueChangeEvent"]


def test_a_refused_decision_emits_nothing(api, db_conn):
    subscribe(api, "TMF644")
    unknown = api.post(CONSENT, agreement(apidata.NIL, "marketingSms", True, "call"))
    assert unknown.status_code == 404
    customer = apidata.customer(api)["id"]
    bad = api.post(CONSENT, agreement(customer, "marketingFax", True, "call"))
    assert bad.status_code in (400, 422)
    assert kinds(db_conn) == []


@pytest.mark.capability("worker.eventDelivery")
def test_a_privacy_event_reaches_the_callback_and_a_retry_does_not_duplicate_it(api, db_conn):
    server = Listener(statuses=(500, 204))
    try:
        query = "eventType=PartyPrivacyAgreementCreateEvent"
        assert api.post(HUB, {"callback": server.url, "query": query}).status_code == 201
        customer = apidata.customer(api)["id"]
        created = record(api, customer, "marketingEmail", True)
        assert deliver.process(db_conn, clock=api.clock).retrying  # the listener failed
        db_conn.commit()
        api.clock.set(api.clock.now() + timedelta(minutes=1))
        deliver.process(db_conn, clock=api.clock)
        db_conn.commit()
        api.clock.set(api.clock.now() + timedelta(days=1))
        deliver.process(db_conn, clock=api.clock)  # delivered: nothing is sent again
        db_conn.commit()
        assert len(server.received) == 2
        first, second = (json.loads(body) for _, body in server.received)
        assert first == second  # the same event, the same id
        assert first["eventType"] == first["@type"] == "PartyPrivacyAgreementCreateEvent"
        assert first["event"]["partyPrivacyAgreement"] == created
        (payload,) = [p for _, p in stored(db_conn, "TMF644")]
        assert first == payload
    finally:
        server.close()

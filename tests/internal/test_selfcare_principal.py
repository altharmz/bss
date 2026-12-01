"""The external self-care application's BSS credential and its write attribution."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api.deps import get_transaction
from app.config import Settings, settings
from app.events.types import BASES
from app.integrations.payment import adapter
from app.main import app
from tests import apidata
from tests.apiclient import TmfClient, decimals
from tests.builders.prepaid.api_reserve import post as reserve
from tests.builders.prepaid.api_topup import post as record_topup
from tests.builders.prepaid.api_topup import prepaid, remaining
from tests.builders.prepaid.payment_gateway import card_body, run, save
from tests.builders.resources.api_resource_inventory import URL as RESOURCE
from tests.builders.resources.api_resource_inventory import number
from tests.builders.tmf.events import stored, subscribe

SECRET = "test-selfcare-credential"
HEADERS = {"X-Bss-Service": SECRET}
LOGIN_HEADER = "X-Bss-Customer-Login-Id"
INDIVIDUAL = f"{BASES['TMF632']}/individual"
METHOD = f"{BASES['TMF670']}/paymentMethod"
TICKET = f"{BASES['TMF621']}/troubleTicket"
MONEY_API = "/tmf-api/bss/v1/billingAccount"


@pytest.fixture
def credential(monkeypatch):
    monkeypatch.setattr(settings, "bss_selfcare_secret", SECRET)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/internal/v1/context"),
        ("POST", "/internal/v1/session"),
        ("GET", "/internal/v1/unknown"),
        ("GET", "/healthz"),
        ("GET", "/self-care/v1/account"),
        ("PATCH", f"{apidata.CUSTOMER}/some-id"),
        ("PATCH", f"{TICKET}/some-id"),
        ("POST", f"{BASES['TMF621']}/hub"),
        ("POST", f"{BASES['TMF629']}/hub"),
        ("POST", RESOURCE),
        ("PATCH", f"{RESOURCE}/some-id"),
        ("DELETE", f"{RESOURCE}/some-id"),
        ("POST", f"{BASES['TMF639']}/hub"),
        ("GET", f"{BASES['TMF639']}/hub/some-id"),
        ("DELETE", f"{BASES['TMF639']}/hub/some-id"),
        ("GET", f"{apidata.CUSTOMER}/"),
        ("GET", f"{BASES['TMF678']}/customerBill/some-id/document.pdf"),
        ("GET", f"{BASES['TMF654']}/balanceActionHistory"),
        ("GET", f"{BASES['TMF654']}/balanceActionHistory/some-id"),
        ("POST", f"{BASES['TMF654']}/topupBalance"),
        ("POST", f"{BASES['TMF676']}/payment"),
        ("POST", f"{MONEY_API}/some-id/cardTopup/command-id/retry"),
        ("DELETE", f"{MONEY_API}/some-id/autoTopup"),
    ],
)
def test_outside_scope_is_forbidden_before_transaction(credential, monkeypatch, method, path):
    def unexpected_transaction():
        pytest.fail("an out-of-scope request reached the transaction dependency")

    monkeypatch.setitem(app.dependency_overrides, get_transaction, unexpected_transaction)
    response = TestClient(app).request(method, path, headers={**HEADERS, LOGIN_HEADER: "login-1"})
    assert response.status_code == 403


def test_secret_must_be_distinct():
    with pytest.raises(ValidationError, match="credential must differ") as exc:
        Settings(bss_service_secret=SECRET, bss_selfcare_secret=SECRET)
    assert SECRET not in str(exc.value)
    with pytest.raises(ValidationError, match="credential must differ"):
        Settings(bss_smoke_secret=SECRET, bss_selfcare_secret=SECRET)


def test_read_and_credential_separation(api, credential, monkeypatch):
    customer = apidata.customer(api)
    raw = api.client
    raw.cookies.clear()
    response = raw.get(customer["href"], headers=HEADERS)
    assert response.status_code == 200 and response.json()["id"] == customer["id"]
    assert raw.get(customer["href"], headers={"X-Remote-User": "selfcare"}).status_code == 401
    assert (
        raw.get(
            customer["href"],
            headers={"X-Bss-Service": settings.bss_service_secret, "X-Remote-User": "selfcare"},
        ).status_code
        == 403
    )
    monkeypatch.setattr(settings, "bss_selfcare_secret", "")
    assert raw.get(customer["href"], headers=HEADERS).status_code == 401


def test_selfcare_reads_resource_by_id_and_filters_by_msisdn(api, credential):
    msisdn = "12025550123"
    resource = number(api, value=msisdn)
    number(api, value="12025550124")
    raw = api.client
    raw.cookies.clear()

    response = raw.get(RESOURCE, params={"value": msisdn}, headers=HEADERS)
    assert response.status_code == 200, response.text
    (match,) = response.json()
    assert (match["id"], match["value"]) == (resource["id"], msisdn)

    response = raw.get(resource["href"], headers=HEADERS)
    assert response.status_code == 200, response.text
    assert response.json() == match


def test_write_audit_and_v5_event_name_authenticated_principal(api, db_conn, credential):
    subscribe(api, "TMF632", "IndividualCreateEvent")
    response = api.post(
        INDIVIDUAL,
        {"@type": "Individual", "givenName": "Ivan", "familyName": "Ivanov"},
        headers={**HEADERS, LOGIN_HEADER: "login-1138", "X-Remote-User": "forged-operator"},
    )
    assert response.status_code == 201, response.text
    resource_id = response.json()["id"]
    audit = api.client.get(
        "/internal/v1/security/audit",
        params={"operator": "selfcare", "action": "selfcare_tmf_write"},
    )
    assert audit.status_code == 200, audit.text
    (row,) = audit.json()
    assert row["operator"] == row["role"] == "selfcare"
    assert row["detail"] == {
        "method": "POST",
        "route": INDIVIDUAL,
        "resourceId": resource_id,
        "requestId": response.headers["X-Request-Id"],
        "customerLoginId": "login-1138",
    }
    apidata.individual(api)
    attributed, operator_event = [payload for _, payload in stored(db_conn, "TMF632")]
    assert attributed["source"] == {"id": "selfcare", "@type": "EntityRef"}
    assert "login-1138" not in str(attributed)
    assert "source" not in operator_event


def test_selfcare_opens_ticket_with_audit_and_event_attribution(api, db_conn, credential):
    customer = apidata.customer(api)
    identifiers = [{"@type": "ExternalIdentifier", "id": "web-123", "owner": "selfcare"}]
    subscribe(api, "TMF621", "TroubleTicketCreateEvent")
    response = api.post(
        TICKET,
        {
            "@type": "TroubleTicket",
            "description": "No data since yesterday",
            "severity": "major",
            "ticketType": "incident",
            "externalIdentifier": identifiers,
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
        },
        headers={**HEADERS, LOGIN_HEADER: "login-ticket"},
    )
    assert response.status_code == 201, response.text
    ticket = response.json()
    assert ticket["status"] == "acknowledged"
    assert ticket["externalIdentifier"] == identifiers
    refused = api.patch(ticket["href"], {"status": "inProgress"}, headers=HEADERS)
    assert refused.status_code == 403, refused.text
    refused = api.patch(ticket["href"], {"relatedParty": ticket["relatedParty"]}, headers=HEADERS)
    assert refused.status_code == 403, refused.text

    other = apidata.customer(api)
    refused = api.post(
        TICKET,
        {
            "description": "Cross-customer relationship",
            "severity": "major",
            "ticketType": "incident",
            "relatedParty": [{"role": "customer", "partyOrPartyRole": {"id": other["id"]}}],
            "troubleTicketRelationship": [
                {
                    "@type": "TroubleTicketRelationship",
                    "id": ticket["id"],
                    "relationshipType": "duplicateOf",
                }
            ],
        },
        headers=HEADERS,
    )
    assert refused.status_code == 422, refused.text
    assert "troubleTicketRelationship.0.id" in refused.json()["message"]
    assert api.get(ticket["href"]).json() == ticket

    audit = api.get("/internal/v1/security/audit", params={"customer.id": customer["id"]})
    assert audit.status_code == 200, audit.text
    entries = {entry["action"]: entry for entry in audit.json()}
    opened = entries["ticket_opened"]
    assert opened["operator"] == opened["role"] == "selfcare"
    assert opened["detail"]["ticket"] == ticket["id"]
    write = entries["selfcare_tmf_write"]
    assert write["operator"] == write["role"] == "selfcare"
    assert write["detail"] == {
        "method": "POST",
        "route": TICKET,
        "resourceId": ticket["id"],
        "requestId": response.headers["X-Request-Id"],
        "customerLoginId": "login-ticket",
    }

    ((event_type, event),) = stored(db_conn, "TMF621")
    assert event_type == "TroubleTicketCreateEvent"
    assert event["source"] == {"id": "selfcare", "@type": "EntityRef"}
    assert event["event"]["troubleTicket"]["id"] == ticket["id"]
    assert event["event"]["troubleTicket"]["externalIdentifier"] == identifiers
    assert "login-ticket" not in str(event)


def test_card_create_and_remove_audit_and_v4_events(api, db_conn, credential):
    account = apidata.account(api, ratingType="prepaid")
    subscribe(api, "TMF670")
    response = api.post(METHOD, card_body(account), headers=HEADERS)
    assert response.status_code == 201, response.text
    assert api.get(METHOD, headers=HEADERS).status_code == 200
    assert api.request("DELETE", response.json()["href"], headers=HEADERS).status_code == 204
    entries = db_conn.execute(
        "SELECT detail FROM account_audit WHERE action = 'selfcare_tmf_write' ORDER BY seq"
    ).fetchall()
    assert [entry["method"] for (entry,) in entries] == ["POST", "DELETE"]
    assert all("customerLoginId" not in entry for (entry,) in entries)
    events = stored(db_conn, "TMF670")
    assert [event for event, _ in events] == [
        "PaymentMethodCreateEvent",
        "PaymentMethodDeleteEvent",
    ]
    assert all(payload["description"] == "Requested by selfcare" for _, payload in events)


def test_order_replay_keeps_one_audit_entry(api, db_conn, credential):
    customer = apidata.customer(api)
    account = apidata.account(api, customer)
    offering = apidata.sellable_offering(api)
    body = apidata.order_body(account, apidata.add_item(offering))
    headers = {**HEADERS, "Idempotency-Key": "selfcare-test-order"}
    first = api.post(apidata.ORDER, body, headers={**headers, LOGIN_HEADER: "login-1"})
    replay = api.post(apidata.ORDER, body, headers={**headers, LOGIN_HEADER: "login-2"})
    assert first.status_code == replay.status_code == 201, (first.text, replay.text)
    assert first.json() == replay.json()
    assert api.get(first.json()["href"], headers=HEADERS).status_code == 200
    ((detail,),) = db_conn.execute(
        "SELECT detail FROM account_audit WHERE action = 'selfcare_tmf_write'"
    ).fetchall()
    assert detail["customerLoginId"] == "login-1"


def extension_response(response, status=200):
    assert response.status_code == status, response.text
    return decimals(response)


@pytest.fixture
def payment_stub():
    adapter().reset()
    yield adapter()
    adapter().reset()


@pytest.mark.parametrize(
    ("token", "outcome"), [("tok_visa", "confirmed"), ("tok_decline", "declined")]
)
def test_extension_card_topup(api, db_conn, credential, payment_stub, token, outcome):
    _, account = prepaid(api, db_conn)
    card = save(api, account, token)
    other = apidata.account(api, ratingType="prepaid")
    base = f"{MONEY_API}/{account.id}/cardTopup"
    raw = TestClient(app)
    client = TmfClient(raw)
    headers = {**HEADERS, LOGIN_HEADER: "login-topup"}
    data = {
        "amount": {"unit": "USD", "value": 25},
        "paymentMethod": {"id": card["id"]},
        "idempotencyKey": "card-top-up-test",
    }
    posted = client.post(base, data, headers=headers)
    queued = extension_response(posted, 202)
    assert queued["state"] == "pending"
    assert queued["href"] == posted.headers["Location"]
    assert remaining(api, account) == 0
    replay = client.post(base, data, headers={**headers, LOGIN_HEADER: "other-login"})
    assert extension_response(replay) == queued
    assert (
        client.post(
            base, {**data, "amount": {"unit": "USD", "value": 30}}, headers=headers
        ).status_code
        == 409
    )
    assert (
        client.get(queued["href"].replace(account.id, other["id"]), headers=HEADERS).status_code
        == 404
    )
    assert raw.get(queued["href"]).status_code == 401
    assert api.client.get(queued["href"]).status_code == 403

    run(db_conn, api, 2)
    polled = extension_response(client.get(queued["href"], headers=HEADERS))
    assert polled["state"] == outcome
    if outcome == "confirmed":
        assert polled["declineReason"] is None and remaining(api, account) == 25
    else:
        assert "card_declined" in polled["declineReason"] and remaining(api, account) == 0
    assert extension_response(client.post(base, data, headers=headers)) == polled
    assert set(payment_stub.charges) == {queued["id"]}
    ((detail,),) = db_conn.execute(
        "SELECT detail FROM account_audit WHERE action = 'selfcare_tmf_write'"
    ).fetchall()
    assert detail["resourceId"] == queued["id"] and detail["customerLoginId"] == "login-topup"


def test_extension_auto_topup(api, db_conn, credential):
    account = apidata.account(api, ratingType="prepaid")
    base = f"{MONEY_API}/{account['id']}/autoTopup"
    client = TmfClient(TestClient(app))
    before = extension_response(client.get(base, headers=HEADERS))
    assert before == {
        "enabled": False, "amount": None, "threshold": None,
        "defaultPaymentMethod": None, "changedAt": None,
    }  # fmt: skip
    card = save(api, account)
    data = {
        "enabled": True,
        "threshold": {"unit": "USD", "value": 10},
        "amount": {"unit": "USD", "value": 20},
    }
    headers = {**HEADERS, LOGIN_HEADER: "login-auto"}
    invalid_login = client.patch(base, data, headers={**headers, LOGIN_HEADER: "not valid"})
    assert invalid_login.status_code == 400
    updated = extension_response(client.patch(base, data, headers=headers))
    assert updated["defaultPaymentMethod"]["id"] == card["id"]
    assert {key: updated[key] for key in data} == data
    internal = api.get(f"/internal/v1/billingAccount/{account['id']}/autoTopup")
    assert decimals(internal) == updated
    disabled = extension_response(client.patch(base, {"enabled": False}, headers=headers))
    assert not disabled["enabled"] and disabled["threshold"] == data["threshold"]
    assert extension_response(client.get(base, headers=HEADERS)) == disabled
    audit = db_conn.execute(
        "SELECT detail FROM account_audit WHERE action = 'selfcare_tmf_write'"
    ).fetchall()
    assert len(audit) == 2
    for (detail,) in audit:
        assert detail["method"] == "PATCH" and detail["customerLoginId"] == "login-auto"


def test_extension_quote_subtracts_holds_and_ledger_pages(api, db_conn, credential):
    offering, account = prepaid(api, db_conn)
    other = apidata.account(api, ratingType="prepaid")
    assert record_topup(api, account, 5).status_code == 201
    assert record_topup(api, account, 2).status_code == 201
    valid_until = (api.clock.now() + timedelta(days=2)).isoformat()
    held = reserve(api, account, 3, validFor={"endDateTime": valid_until})
    assert held.status_code == 201, held.text

    client = TmfClient(TestClient(app))
    base = f"{MONEY_API}/{account.id}"
    params = {
        "productOffering.id": offering["id"],
        "startDate": (api.clock.today() + timedelta(days=1)).isoformat(),
    }
    quote = extension_response(client.get(f"{base}/firstCharge", headers=HEADERS, params=params))
    assert quote["amount"] == {"unit": "USD", "value": 12}
    assert quote["available"] == {"unit": "USD", "value": 4}
    assert quote["shortfall"] == {"unit": "USD", "value": 8}

    response = client.get(f"{base}/transactions?limit=1", headers=HEADERS)
    newest = extension_response(response)
    assert response.headers["X-Result-Count"] == "1" and len(newest) == 1
    assert newest[0]["balanceAfter"] == {"unit": "USD", "value": 7}
    next_page = response.links["next"]["url"]
    older = extension_response(client.get(next_page, headers=HEADERS))
    assert len(older) == 1 and older[0]["id"] != newest[0]["id"]
    internal = api.get(f"/internal/v1/billingAccount/{account.id}/transactions")
    assert newest + older == [
        {key: value for key, value in entry.items() if key != "href"}
        for entry in decimals(internal)
    ]
    assert (
        extension_response(client.get(f"{MONEY_API}/{other['id']}/transactions", headers=HEADERS))
        == []
    )

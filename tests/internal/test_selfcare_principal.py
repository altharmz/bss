"""The external self-care application's BSS credential and its write attribution."""

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api.deps import get_transaction
from app.config import Settings, settings
from app.events.types import BASES
from app.main import app
from tests import apidata
from tests.builders.prepaid.payment_gateway import card_body
from tests.builders.tmf.events import stored, subscribe

SECRET = "test-selfcare-credential"
HEADERS = {"X-Bss-Service": SECRET}
LOGIN_HEADER = "X-Bss-Customer-Login-Id"
INDIVIDUAL = f"{BASES['TMF632']}/individual"
METHOD = f"{BASES['TMF670']}/paymentMethod"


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
        ("POST", f"{BASES['TMF621']}/troubleTicket"),
        ("POST", f"{BASES['TMF629']}/hub"),
        ("GET", f"{apidata.CUSTOMER}/"),
        ("GET", f"{BASES['TMF678']}/customerBill/some-id/document.pdf"),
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

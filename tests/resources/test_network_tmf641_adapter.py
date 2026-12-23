"""The TMF641 service ordering client adapter, BSS_NETWORK_ADAPTER=tmf641 (#661), against a
fake TMF641 provider whose answers validate against the vendored schema
(tests/builders/resources/tmf641_provider.py; docs/decisions/network.md)."""
# ruff: noqa: F811

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from app import config
from app.config import Settings, settings
from app.integrations import network as network_integration
from app.integrations.network import CommandStatus, NetworkRefused, NetworkTemporary
from app.integrations.network.tmf641 import Tmf641Network, status_of
from tests.builders.prepaid.prepaid_renewal_producer import tick
from tests.builders.resources.network_provisioning import (  # noqa: F401 - fixtures
    buy,
    state,
    stub,
    world,
)
from tests.builders.resources.tmf641_provider import DROP, FakeTmf641

KEY = "6f1c3f0e-6b7e-5c55-9f1e-2a0d1b8d4c11"
PROFILE = {"dataAllowanceMb": 5000, "hotspot": 1}
ISTANBUL = ZoneInfo("Europe/Istanbul")


def request(**over):
    """A retained request as app.worker.network.line_request builds it."""
    characteristics = [{"name": k, "value": v} for k, v in sorted(PROFILE.items())]
    return {
        "externalId": KEY,
        "command": "activate",
        "msisdn": "15415550100",
        "imsi": "001991234560001",
        "iccid": "8999123456000000001",
        "simType": "esim",
        "portedIn": False,
        "profile": PROFILE,
        "serviceOrderItem": {
            "id": "1",
            "action": "add",
            "service": {"serviceCharacteristic": characteristics, "state": "active"},
        },
        "dueDate": "2026-12-23",
    } | over


@pytest.fixture
def provider():
    with FakeTmf641() as fake:
        yield fake


@pytest.fixture
def client(provider):
    return Tmf641Network(provider.url, token="partner-token", timeout=5, tz=ISTANBUL)


def test_a_create_posts_the_service_order_and_polls_it_to_completion(provider, client):
    accepted = client.send(KEY, "activate", request())
    assert accepted == CommandStatus("acknowledged", "SO-1")
    # TMF641 has no idempotency key: the order is looked up by externalId before the POST
    assert [method for method, _ in provider.calls] == ["GET", "POST"]
    assert provider.calls[0][1].endswith(f"/serviceOrder?externalId={KEY}")
    assert provider.headers[1]["Authorization"] == "Bearer partner-token"
    (body,) = provider.posted
    assert body["externalId"] == KEY
    assert body["requestedStartDate"] == "2026-12-22T21:00:00Z"  # 00:00 in BILLING_TZ
    assert "relatedParty" not in body
    (item,) = body["serviceOrderItem"]
    assert (item["id"], item["action"], item["service"]["state"]) == ("1", "add", "active")
    assert {c["name"]: c["value"] for c in item["service"]["serviceCharacteristic"]} == {
        "dataAllowanceMb": 5000,
        "hotspot": 1,
        "msisdn": "15415550100",
        "imsi": "001991234560001",
        "iccid": "8999123456000000001",
    }
    # the adapter's envelope is not TMF641
    assert not {"msisdn", "profile", "command", "dueDate", "simType"} & set(body)

    assert client.command_status(KEY, "SO-1") == CommandStatus("inProgress", "SO-1")
    assert client.command_status(KEY, "SO-1") == CommandStatus("completed", "SO-1")
    assert provider.posts() == 1


def test_a_failed_order_is_refused_with_the_providers_code(provider, client):
    provider.states = ["acknowledged", "failed"]
    provider.error = {"code": "numberBlocked", "reason": "the number is blocked"}
    client.send(KEY, "activate", request())
    assert client.command_status(KEY, "SO-1") == CommandStatus(
        "failed", "SO-1", "numberBlocked", "the number is blocked"
    )


def test_a_rejected_order_is_refused_and_without_a_code_it_is_network_refused(provider, client):
    provider.states = ["rejected"]
    refused = client.send(KEY, "activate", request())
    assert (refused.state, refused.code) == ("failed", "networkRefused")


@pytest.mark.parametrize("status", [400, 422])
def test_a_400_or_422_answer_to_the_post_is_a_refusal(provider, client, status):
    provider.answers = [(200, []), (status, {"code": "invalidMsisdn", "reason": "bad number"})]
    with pytest.raises(NetworkRefused) as refused:
        client.send(KEY, "activate", request())
    assert (refused.value.code, refused.value.reason) == ("invalidMsisdn", "bad number")


@pytest.mark.parametrize(
    ("order_state", "code"), [("cancelled", "cancelled"), ("partial", "partial")]
)
def test_cancelled_and_partial_are_refused_with_that_code(order_state, code):
    status = status_of({"id": "SO-9", "state": order_state})
    assert (status.state, status.code) == ("failed", code)


@pytest.mark.parametrize(
    "order_state",
    ["acknowledged", "pending", "held", "inProgress", "assessingCancellation",
     "pendingCancellation"],
)  # fmt: skip
def test_the_open_states_stay_open(order_state):
    assert status_of({"id": "SO-9", "state": order_state}) == CommandStatus(order_state, "SO-9")


@pytest.mark.parametrize("order", [{"id": "SO-9", "state": "lost"}, {"state": "completed"}, []])
def test_an_answer_outside_tmf641_is_temporary(order):
    with pytest.raises(NetworkTemporary):
        status_of(order)


def test_a_resend_after_a_lost_answer_adopts_the_order_found_by_external_id(provider, client):
    provider.answers = [(200, []), DROP]  # the partner creates the order, the answer is lost
    with pytest.raises(NetworkTemporary):
        client.send(KEY, "activate", request())
    assert provider.posts() == 1

    assert client.send(KEY, "activate", request()) == CommandStatus("acknowledged", "SO-1")
    assert provider.posts() == 1  # found by externalId, never posted twice
    assert len(provider.orders) == 1


def test_a_5xx_is_temporary_and_the_retry_creates_the_order(provider, client):
    provider.answers = [(503, {"code": "unavailable", "reason": "try later"})]
    with pytest.raises(NetworkTemporary, match="HTTP 503"):
        client.send(KEY, "activate", request())
    assert provider.posts() == 0
    provider.answers = [(200, []), (500, {"code": "boom", "reason": "boom"})]
    with pytest.raises(NetworkTemporary, match="HTTP 500"):
        client.send(KEY, "activate", request())
    assert client.send(KEY, "activate", request()).state == "acknowledged"
    assert len(provider.orders) == 1


def test_an_unreachable_partner_is_temporary(provider):
    gone = Tmf641Network("http://127.0.0.1:9/tmf-api/serviceOrdering/v4", timeout=1)
    with pytest.raises(NetworkTemporary):
        gone.send(KEY, "activate", request())
    with pytest.raises(NetworkTemporary):
        gone.command_status(KEY, "SO-1")


def test_a_sim_swap_names_the_sim_the_line_moves_to(provider, client):
    swap = request(
        command="swap_sim",
        newImsi="001991234560002",
        newIccid="8999123456000000002",
        serviceOrderItem={
            "id": "1",
            "action": "modify",
            "service": {"serviceCharacteristic": [], "state": "active"},
        },
    )
    client.send(KEY, "swap_sim", swap)
    (item,) = provider.posted[0]["serviceOrderItem"]
    sent = {c["name"]: c["value"] for c in item["service"]["serviceCharacteristic"]}
    assert (sent["imsi"], sent["iccid"]) == ("001991234560002", "8999123456000000002")


def test_a_request_retained_before_the_due_date_was_kept_has_no_start_date(provider, client):
    old = request()
    del old["dueDate"]
    client.send(KEY, "activate", old)
    assert "requestedStartDate" not in provider.posted[0]


def test_a_body_that_does_not_conform_is_never_sent(provider, client):
    broken = request(serviceOrderItem={"id": "1", "service": {}})  # no action
    with pytest.raises(ValueError, match="serviceOrderItem.0.action: Field required"):
        client.send(KEY, "activate", broken)
    assert provider.calls == []


def test_what_a_tmf641_partner_does_not_offer_is_temporary_or_empty(client):
    for call in (
        lambda: client.check_device("350000001234567"),
        lambda: client.request_numbers("541", 1),
        lambda: client.generate_esim_profiles("b", 1),
        lambda: client.submit_port_in("k", {"msisdn": "1"}),
        lambda: client.port_in_status("r"),
    ):
        with pytest.raises(NetworkTemporary):
            call()
    assert client.usage_records(10) == [] and client.port_out_requests() == []


def test_the_adapter_setting_needs_a_url_and_https_outside_dev_and_test(monkeypatch):
    monkeypatch.setenv("BSS_NETWORK_ADAPTER", "tmf641")
    monkeypatch.setenv("APP_ENV", "test")
    with pytest.raises(ValidationError, match="needs BSS_TMF641_URL"):
        Settings()
    monkeypatch.setenv("BSS_TMF641_URL", "http://partner.example/tmf-api/serviceOrdering/v4")
    assert Settings().network_adapter == "tmf641"
    monkeypatch.setenv("APP_ENV", "staging")
    with pytest.raises(ValidationError, match="must be https"):
        Settings()
    monkeypatch.setenv("BSS_TMF641_URL", "https://partner.example/tmf-api/serviceOrdering/v4")
    assert Settings().tmf641_url.startswith("https://")
    with pytest.raises(ValueError, match="no query"):
        config.check_tmf641_url("dev", "https://partner.example/v4?x=1")


def test_adapter_builds_the_tmf641_client_from_the_settings(monkeypatch):
    with monkeypatch.context() as patch:  # undone before the stub fixture's teardown
        patch.setattr(settings, "network_adapter", "tmf641")
        patch.setattr(settings, "tmf641_url", "https://partner.example/tmf-api/so/v4")
        patch.setattr(settings, "tmf641_timeout", 3.0)
        patch.setattr(network_integration, "_ADAPTERS", {})
        built = network_integration.adapter()
    assert isinstance(built, Tmf641Network)
    assert (built.host, built.port, built.root, built.timeout) == (
        "partner.example",
        443,
        "/tmf-api/so/v4",
        3.0,
    )


@pytest.mark.capability("worker.networkTmf641Adapter")
def test_the_worker_activates_a_line_through_a_tmf641_partner(api, db_conn, world, monkeypatch):
    with FakeTmf641() as partner, monkeypatch.context() as patch:
        patch.setattr(settings, "network_adapter", "tmf641")
        patch.setitem(
            network_integration._ADAPTERS,
            "tmf641",
            Tmf641Network(partner.url, tz=ZoneInfo(settings.billing_tz)),
        )
        order = buy(api, world, "79991234500")
        now = api.clock.now()
        tick(db_conn, now)
        (listed,) = api.get(f"/internal/v1/network/command?productOrder.id={order['id']}").json()
        assert (listed["state"], listed["providerReference"]) == ("acknowledged", "SO-1")
        (body,) = partner.posted
        assert body["externalId"] == listed["id"]
        start = datetime.combine(
            date.fromisoformat(listed["dueDate"]), time(), ZoneInfo(settings.billing_tz)
        )
        assert body["requestedStartDate"] == start.astimezone(UTC).isoformat().replace(
            "+00:00", "Z"
        )
        assert state(api, order) == "inProgress"

        tick(db_conn, now + timedelta(minutes=1))
        tick(db_conn, now + timedelta(minutes=2))
        assert state(api, order) == "completed"
        assert partner.posts() == 1

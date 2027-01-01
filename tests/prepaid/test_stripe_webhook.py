"""Stripe's webhook (#923): a signed event makes the BSS read that charge at once and record
it through the worker's step, once (docs/decisions/payments.md)."""

import hashlib
import hmac
import json
from datetime import timedelta
from uuid import UUID, uuid4

import psycopg
import pytest

from app.config import settings
from app.integrations import payment as payment_integration
from app.integrations.payment.stripe import StripePayment
from app.internal.stripe_webhook import PATH
from app.repository import payment_commands as commands
from app.worker import payments
from tests.builders.prepaid.api_topup import prepaid
from tests.builders.prepaid.payment_gateway import topup
from tests.builders.prepaid.prepaid_posting import TZ
from tests.builders.prepaid.stripe_api import DROP, KEY, FakeStripe

SECRET = "whsec_test"

pytestmark = pytest.mark.capability("api.internal.stripeWebhook")


@pytest.fixture
def stripe(monkeypatch):
    # not in a context of its own: a test that patches these again would undo them after it
    with FakeStripe() as fake:
        monkeypatch.setattr(settings, "payment_adapter", "stripe")
        monkeypatch.setattr(settings, "stripe_webhook_secret", SECRET)
        client = StripePayment(KEY, timeout=5, url=fake.url)
        monkeypatch.setitem(payment_integration._ADAPTERS, "stripe", client)
        yield fake


@pytest.fixture
def worker(migrated_db_url):
    with psycopg.connect(migrated_db_url, autocommit=True) as conn:
        yield conn


@pytest.fixture
def sent(api, db_conn, worker, stripe):
    """A charge the worker has confirmed and Stripe is still working on."""
    _, acc = prepaid(api, db_conn, funds="10")
    saved = api.post(
        "/tmf-api/paymentMethod/v4/paymentMethod",
        {
            "@type": "tokenizedCard",
            "name": "Card",
            "account": [{"id": acc["id"]}],
            "token": stripe.add("pm_1", "processing"),
        },
    )
    assert saved.status_code == 201, saved.text
    uid = UUID(topup(api, acc, value=20).json()["id"])
    tick(worker, api)
    assert command(worker, uid)["state"] == "sent"
    stripe.calls.clear()
    return uid


def tick(worker, api):
    return payments.process_payments(worker, clock=api.clock, tz=TZ)


def command(conn, uid):
    return commands.get(conn, uid)


def event(uid, intent="pi_1", kind="payment_intent.succeeded", **over):
    return {
        "id": "evt_1",
        "object": "event",
        "type": kind,
        "livemode": False,
        "data": {"object": {"id": intent, "metadata": {"bss_command": str(uid)}}},
    } | over


def signature(raw, at, secret=SECRET):
    stamp = str(int(at.timestamp()))
    mac = hmac.new(secret.encode(), f"{stamp}.".encode() + raw, hashlib.sha256)
    return f"t={stamp},v1={mac.hexdigest()}"


def send(api, body, header=None):
    """As Stripe sends it: no session, no CSRF header, only the signature."""
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    header = signature(raw, api.clock.now()) if header is None else header
    headers = {"Content-Type": "application/json", "Stripe-Signature": header}
    api.client.cookies.clear()
    return api.client.post(PATH, content=raw, headers=headers)


def payments_of(conn):
    return conn.execute("SELECT count(*) FROM payment").fetchone()[0]


def test_a_signed_event_records_the_charge_at_once_and_a_repeated_one_changes_nothing(
    api, worker, stripe, sent
):
    before = payments_of(worker)
    stripe.decide("pi_1")
    for _ in range(3):
        assert send(api, event(sent)).status_code == 204
    cmd = command(worker, sent)
    assert cmd["state"] == "confirmed" and cmd["payment_id"] and cmd["topup_id"]
    assert payments_of(worker) == before + 1
    assert stripe.calls == ["GET /payment_intents/pi_1"]  # the repeated ones ask nothing
    tick(worker, api)
    assert payments_of(worker) == before + 1


def test_what_the_event_says_is_not_believed(api, worker, stripe, sent):
    before = payments_of(worker)
    assert send(api, event(sent)).status_code == 204  # "succeeded", and Stripe is undecided
    assert command(worker, sent)["state"] == "sent" and payments_of(worker) == before


def test_a_refused_charge_is_cancelled_and_declined(api, worker, stripe, sent):
    stripe.intents["pi_1"] |= {
        "status": "requires_payment_method",
        "last_payment_error": {"code": "card_declined", "message": "No."},
    }
    assert send(api, event(sent, kind="payment_intent.payment_failed")).status_code == 204
    cmd = command(worker, sent)
    assert (cmd["state"], cmd["decline_reason"]) == ("declined", "card_declined: No.")
    assert stripe.intents["pi_1"]["status"] == "canceled"


@pytest.mark.parametrize("first", ["worker", "webhook"])
def test_a_webhook_that_races_the_poll_records_one_payment(
    api, worker, stripe, sent, monkeypatch, first
):
    """Both have read the charge as taken before either records it."""
    before = payments_of(worker)
    stripe.decide("pi_1")
    client = payment_integration._ADAPTERS["stripe"]
    read, other = client.result, []

    def result(ref):
        answer = read(ref)
        if not other:
            other.append("started")
            if first == "worker":
                tick(worker, api)
            else:
                assert send(api, event(sent)).status_code == 204
        return answer

    monkeypatch.setattr(client, "result", result)
    if first == "worker":
        assert send(api, event(sent)).status_code == 204
    else:
        tick(worker, api)
    assert other and command(worker, sent)["state"] == "confirmed"
    assert payments_of(worker) == before + 1


def test_an_invalid_signature_changes_nothing_and_asks_nothing(api, worker, stripe, sent):
    stripe.decide("pi_1")
    now, raw = api.clock.now(), json.dumps(event(sent)).encode()
    good = signature(raw, now)
    bad = [
        "",
        "t=,v1=",
        good.replace("v1=", "v0="),
        good.split(",")[0],
        "t=x," + good.split(",")[1],
        "t=²," + good.split(",")[1],
        signature(raw, now, "whsec_other"),
        signature(raw + b" ", now),
        signature(raw, now - timedelta(seconds=301)),
        signature(raw, now + timedelta(seconds=301)),
    ]
    for header in bad:
        refused = send(api, raw, header.encode())
        assert (refused.status_code, refused.json()["code"]) == (400, "invalidSignature"), header
    assert send(api, b"not json", signature(b"{}", now)).json()["code"] == "invalidSignature"
    assert command(worker, sent)["state"] == "sent" and stripe.calls == []
    old = signature(raw, now - timedelta(seconds=299), "whsec_old")
    assert send(api, raw, f"{old}, {good.split(',')[1]}").status_code == 400  # another time's
    both = f"{good},{signature(raw, now, 'whsec_old').split(',')[1]}"
    assert send(api, raw, both).status_code == 204  # while the secret is being replaced
    assert command(worker, sent)["state"] == "confirmed"


def test_an_event_that_is_not_about_a_waiting_charge_is_accepted_and_ignored(
    api, worker, stripe, sent
):
    stripe.decide("pi_1")
    for body in (
        event(sent, intent="pi_2"),  # of a repeated `prepare`: never confirmed
        event(uuid4()),
        event("not-a-command"),
        event(sent, kind="charge.succeeded"),
        event(sent, data=None),
        event(sent, data={"object": {"id": "pi_1"}}),
        [],
    ):
        assert send(api, body).status_code == 204, body
    assert command(worker, sent)["state"] == "sent" and stripe.calls == []


def test_an_unconfirmed_charge_is_left_to_the_worker(api, worker, stripe, sent):
    stripe.intents["pi_1"]["status"] = "requires_confirmation"
    assert send(api, event(sent)).status_code == 204
    assert stripe.calls == ["GET /payment_intents/pi_1"]
    assert command(worker, sent)["state"] == "sent"


def test_when_stripe_does_not_answer_the_event_is_asked_for_again(api, worker, stripe, sent):
    stripe.decide("pi_1")
    stripe.answers = [DROP]
    refused = send(api, event(sent))
    assert (refused.status_code, refused.json()["code"]) == (503, "gatewayUnavailable")
    assert refused.headers["Retry-After"]
    assert send(api, event(sent)).status_code == 204
    assert command(worker, sent)["state"] == "confirmed"


def test_a_live_event_and_a_body_that_is_not_json_are_refused(api, worker, stripe, sent):
    assert send(api, event(sent, livemode=True)).status_code == 400
    assert send(api, b"not json").status_code == 400
    assert send(api, b"[" * 65 + b"]" * 65).status_code == 400
    assert stripe.calls == []


@pytest.mark.parametrize(
    ("name", "value"), [("payment_adapter", "stub"), ("stripe_webhook_secret", "")]
)
def test_it_is_off_without_the_adapter_or_the_secret(api, stripe, monkeypatch, name, value):
    monkeypatch.setattr(settings, name, value)
    assert send(api, event(uuid4())).status_code == 404

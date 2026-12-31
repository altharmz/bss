"""The Stripe adapter, BSS_PAYMENT_ADAPTER=stripe (#922), against a fake Stripe that keeps
state (tests/builders/prepaid/stripe_api.py; docs/decisions/payments.md). The shapes of its
requests are checked against stripe-mock by `make stripe-shapes`."""

import socket
from datetime import UTC, datetime
from decimal import Decimal as D
from uuid import UUID

import psycopg
import pytest
from pydantic import ValidationError

from app.config import Settings, settings
from app.integrations import payment as payment_integration
from app.integrations.payment import (
    Card,
    CardRejected,
    ChargeResult,
    PaymentDeclined,
    PaymentTemporary,
    PaymentUnreachable,
)
from app.integrations.payment.stripe import LiveMode, StripePayment, minor_units
from app.repository import payment_commands as commands
from app.worker import payments
from tests.builders.prepaid.api_topup import prepaid
from tests.builders.prepaid.payment_gateway import topup
from tests.builders.prepaid.prepaid_posting import TZ
from tests.builders.prepaid.stripe_api import DROP, KEY, FakeStripe


@pytest.fixture
def stripe():
    with FakeStripe() as fake:
        yield fake


@pytest.fixture
def client(stripe):
    return StripePayment(KEY, timeout=5, url=stripe.url)


def kept(stripe, client, behaviour="ok"):
    token = stripe.add("pm_1", behaviour)
    client.card(token)
    stripe.calls.clear()
    return token


# --- amounts ---


@pytest.mark.parametrize(
    ("amount", "currency", "units"),
    [
        ("10.99", "USD", 1099),
        ("0.10", "USD", 10),
        ("1234567.89", "EUR", 123456789),
        ("500.00", "JPY", 500),
        ("5.00", "ISK", 500),
        ("5.00", "UGX", 500),
    ],
)
def test_an_amount_is_sent_in_the_currencys_minor_unit(amount, currency, units):
    assert minor_units(D(amount), currency) == units


@pytest.mark.parametrize(
    ("amount", "currency"),
    [
        ("10.999", "USD"),
        ("500.50", "JPY"),
        ("5.50", "ISK"),
        ("0.00", "USD"),
        ("-1.00", "USD"),
        ("5.00", "KWD"),
    ],
)
def test_an_amount_that_does_not_convert_exactly_is_refused(stripe, client, amount, currency):
    token = kept(stripe, client)
    with pytest.raises(PaymentDeclined):
        client.prepare("k", token, D(amount), currency)
    assert stripe.calls == []


# --- saving a card ---


def test_saving_a_card_attaches_it_to_a_customer_of_its_own_once(stripe, client):
    token = stripe.add("pm_1")
    card = Card("visa", "4242", datetime(2031, 1, 1, tzinfo=UTC))  # valid through 12/2030
    assert client.card(token) == card
    assert stripe.methods[token]["customer"] == "cus_1"
    assert client.card(token) == card and stripe.customers == ["cus_1"]
    client.card(stripe.add("pm_2"))
    assert stripe.methods["pm_2"]["customer"] == "cus_2"
    assert stripe.recorded[1] == ("POST", "/v1/customers", {})  # nothing about the person
    assert stripe.headers[0]["Authorization"] == f"Bearer {KEY}"
    assert stripe.headers[0]["Stripe-Version"] == "2026-12-16.endive"


@pytest.mark.parametrize("token", ["tok_visa", "pm_unknown", "pm_1/attach", "pm_1?x=1", ""])
def test_a_token_that_is_no_card_at_stripe_is_rejected(stripe, client, token):
    stripe.add("pm_1")
    with pytest.raises(CardRejected):
        client.card(token)
    assert stripe.customers == []


def test_a_bank_account_a_refused_card_and_a_test_alias_are_rejected(stripe, client):
    for token in (
        stripe.add("pm_bank", type="us_bank_account"),
        stripe.add("pm_bad", "refused at attach"),
        stripe.add("pm_card_visa", id="pm_other"),
    ):
        with pytest.raises(CardRejected):
            client.card(token)


def test_a_card_attached_by_a_request_at_the_same_moment_is_kept(stripe, client):
    token = stripe.add("pm_1")
    unattached = dict(stripe.methods[token])
    stripe.methods[token]["customer"] = "cus_other"
    stripe.answers = [(200, unattached)]
    assert client.card(token).last_four == "4242"
    assert stripe.methods[token]["customer"] == "cus_other"


# --- a charge ---


def test_a_charge_is_created_unconfirmed_then_confirmed_and_read_by_its_id(stripe, client):
    token = kept(stripe, client)
    ref = client.prepare("command-1", token, D("11.00"), "USD")
    intent = stripe.intents[ref]
    assert (intent["amount"], intent["currency"], intent["customer"]) == (1100, "usd", "cus_1")
    assert intent["metadata"] == {"bss_command": "command-1"}
    assert client.result(ref) == ChargeResult("unconfirmed") and not stripe.taken
    client.charge(ref)
    client.charge(ref)  # as after a lost answer
    assert client.result(ref) == ChargeResult("succeeded")
    assert stripe.taken == {ref: 1100}
    # a repeated key would replay Stripe's first answer, an error included
    assert not any("Idempotency-Key" in sent for sent in stripe.headers)


def test_a_confirmation_whose_answer_is_lost_is_found_by_reading(stripe, client):
    ref = client.prepare("k", kept(stripe, client), D("11.00"), "USD")
    stripe.answers = [DROP]
    with pytest.raises(PaymentUnreachable):
        client.charge(ref)
    assert client.result(ref) == ChargeResult("succeeded") and stripe.taken == {ref: 1100}


@pytest.mark.parametrize(
    ("behaviour", "reason"),
    [
        ("declined", "card_declined: Your card has insufficient funds."),
        ("expired", "expired_card: Your card has expired."),
        ("authentication", "authentication_required: Your card was declined."),
        ("action", "authentication_required: the card needs the customer present"),
    ],
)
def test_a_refused_charge_is_cancelled_so_that_it_never_succeeds(stripe, client, behaviour, reason):
    token = kept(stripe, client, behaviour)
    ref = client.prepare("k", token, D("11.00"), "USD")
    with pytest.raises(PaymentDeclined) as refused:
        client.charge(ref)
    assert refused.value.reason == reason
    assert stripe.intents[ref]["status"] == "canceled"
    stripe.cards[token] = "ok"
    client.charge(ref)  # nothing is taken any more
    assert client.result(ref).status == "declined" and not stripe.taken


@pytest.mark.parametrize("behaviour", ["declined", "action"])
def test_a_refusal_is_not_final_until_the_charge_is_cancelled(stripe, client, behaviour):
    ref = client.prepare("k", kept(stripe, client, behaviour), D("11.00"), "USD")
    confirmed = stripe._confirm(stripe.intents[ref], {"off_session": "true"})
    stripe.answers = [confirmed, (500, {})]
    with pytest.raises(PaymentTemporary):
        client.charge(ref)
    assert stripe.intents[ref]["status"] != "canceled"
    assert client.result(ref).status == "declined"  # the next read cancels it
    assert stripe.intents[ref]["status"] == "canceled"


def test_money_taken_before_the_cancellation_is_reported_as_taken(stripe, client):
    ref = client.prepare("k", kept(stripe, client), D("11.00"), "USD")
    stripe.decide(ref)
    refused = {"error": {"type": "card_error", "code": "card_declined", "message": "no"}}
    stripe.answers = [(402, refused)]
    client.charge(ref)  # not declined
    assert client.result(ref) == ChargeResult("succeeded")


def test_an_undecided_charge_is_neither_taken_nor_refused(stripe, client):
    ref = client.prepare("k", kept(stripe, client, "processing"), D("11.00"), "USD")
    client.charge(ref)
    assert client.result(ref) is None
    stripe.decide(ref)
    assert client.result(ref) == ChargeResult("succeeded")


def test_a_card_that_is_not_kept_or_an_amount_stripe_refuses_is_declined(stripe, client):
    with pytest.raises(PaymentDeclined, match="save it again"):
        client.prepare("k", "tok_visa", D("11.00"), "USD")  # saved with the stub
    with pytest.raises(PaymentDeclined, match="save it again"):
        client.prepare("k", stripe.add("pm_2"), D("11.00"), "USD")
    with pytest.raises(PaymentDeclined, match="amount_too_small"):
        client.prepare("k", kept(stripe, client), D("0.10"), "USD")
    assert not stripe.intents


def test_a_charge_of_the_stub_is_never_read_as_an_answer(stripe, client):
    for call in (client.charge, client.result):
        with pytest.raises(PaymentTemporary, match="not a charge at Stripe"):
            call("stub_ch_1")
    assert stripe.calls == []


# --- errors ---


@pytest.mark.parametrize(
    "answer",
    [
        (401, {"error": {"message": "Invalid API Key provided: sk_test_****fake"}}),
        (409, {"error": {"code": "lock_timeout"}}),
        (429, {"error": {"code": "rate_limit"}}),
        (500, {}),
        (200, b"<html>"),
        (200, []),
        (400, {"error": {"type": "invalid_request_error", "message": "Unknown parameter"}}),
    ],
)
def test_an_answer_that_decides_nothing_is_temporary(stripe, client, answer):
    token = kept(stripe, client)
    ref = client.prepare("k", token, D("11.00"), "USD")
    for call in (
        lambda: client.card(token),
        lambda: client.prepare("k", token, D("11.00"), "USD"),
        lambda: client.charge(ref),
        lambda: client.result(ref),
    ):
        stripe.answers = [answer]
        with pytest.raises(PaymentTemporary) as failure:
            call()
        assert not isinstance(failure.value, PaymentUnreachable)
        assert "sk_test" not in str(failure.value)
    assert not stripe.taken


def test_an_unknown_state_is_temporary(stripe, client):
    ref = client.prepare("k", kept(stripe, client), D("11.00"), "USD")
    stripe.intents[ref]["status"] = "requires_capture"
    with pytest.raises(PaymentTemporary, match="requires_capture"):
        client.result(ref)


def test_an_answer_of_the_live_mode_is_an_error(stripe, client):
    token = kept(stripe, client)
    ref = client.prepare("k", token, D("11.00"), "USD")
    stripe.livemode = True
    for call in (
        lambda: client.card(token),
        lambda: client.prepare("k", token, D("11.00"), "USD"),
        lambda: client.result(ref),
    ):
        with pytest.raises(LiveMode):
            call()


# --- settings ---


@pytest.mark.parametrize("key", ["", "sk_live_fake", "rk_live_fake", "pk_test_fake", "nonsense"])
def test_only_a_test_mode_key_starts(monkeypatch, key):
    monkeypatch.setenv("BSS_PAYMENT_ADAPTER", "stripe")
    monkeypatch.setenv("BSS_STRIPE_SECRET_KEY", key)
    with pytest.raises(ValidationError, match="a live key is refused") as refused:
        Settings()
    assert not key or key not in str(refused.value)
    with pytest.raises(ValueError, match="a live key is refused"):
        StripePayment(key)


def test_the_adapter_is_built_from_the_settings(monkeypatch):
    monkeypatch.setenv("BSS_PAYMENT_ADAPTER", "stripe")
    monkeypatch.setenv("BSS_STRIPE_SECRET_KEY", "rk_test_fake")
    monkeypatch.setenv("BSS_STRIPE_TIMEOUT", "3")
    chosen = Settings()
    with monkeypatch.context() as patch:
        patch.setattr(payment_integration, "settings", chosen)
        patch.setattr(payment_integration, "_ADAPTERS", {})
        built = payment_integration.adapter()
    assert isinstance(built, StripePayment)
    assert (built.https, built.host, built.port) == (True, "api.stripe.com", 443)
    assert (built.key, built.timeout) == ("rk_test_fake", 3.0)


# --- the BSS with Stripe ---


@pytest.fixture
def switched(stripe, client, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(settings, "payment_adapter", "stripe")
        patch.setitem(payment_integration._ADAPTERS, "stripe", client)
        yield stripe


def save(api, acc, token):
    return api.post(
        "/tmf-api/paymentMethod/v4/paymentMethod",
        {
            "@type": "tokenizedCard",
            "name": "Card",
            "account": [{"id": acc["id"]}],
            "token": token,
        },
    )


@pytest.fixture
def worker(migrated_db_url):
    with psycopg.connect(migrated_db_url, autocommit=True) as conn:
        yield conn


def tick(worker, api):
    return payments.process_payments(worker, clock=api.clock, tz=TZ)


@pytest.mark.capability("worker.stripeAdapter")
@pytest.mark.parametrize(
    ("behaviour", "state", "taken"), [("ok", "confirmed", [2000]), ("action", "declined", [])]
)
def test_a_card_top_up_goes_through_stripe(api, db_conn, worker, switched, behaviour, state, taken):
    _, acc = prepaid(api, db_conn, funds="10")
    saved = save(api, acc, switched.add("pm_1", behaviour))
    assert saved.status_code == 201, saved.text
    assert saved.json()["lastFourDigits"] == "4242"
    queued = topup(api, acc, value=20)
    assert queued.status_code == 202, queued.text
    uid = UUID(queued.json()["id"])
    tick(worker, api)
    tick(worker, api)
    cmd = commands.get(worker, uid)
    assert (cmd["state"], cmd["gateway_ref"]) == (state, "pi_1")
    assert list(switched.taken.values()) == taken
    assert (cmd["payment_id"] is not None) == bool(taken)


def test_saving_a_card_while_stripe_does_not_answer_is_a_503(api, db_conn, switched):
    _, acc = prepaid(api, db_conn, funds="10")
    token = switched.add("pm_1")
    switched.answers = [DROP]
    refused = save(api, acc, token)
    assert (refused.status_code, refused.json()["code"]) == (503, "gatewayUnavailable")
    assert refused.headers["Retry-After"]
    assert save(api, acc, token).status_code == 201


def test_a_gateway_that_does_not_answer_ends_the_pass(api, db_conn, worker, switched):
    """Each charge would cost the worker the whole timeout, and its other work with it."""
    _, acc = prepaid(api, db_conn, funds="10")
    assert save(api, acc, switched.add("pm_1")).status_code == 201
    queued = [topup(api, acc, value=20, key=f"k-{n}").json()["id"] for n in range(5)]
    switched.calls.clear()
    switched.answers = [DROP] * 9
    assert tick(worker, api) == []
    assert len(switched.calls) == payments.UNREACHABLE_LIMIT == 3
    rows = [commands.get(worker, UUID(uid)) for uid in queued]
    assert (
        sorted((row["state"], row["attempts"]) for row in rows)
        == [("pending", 0)] * 2 + [("pending", 1)] * 3
    )
    switched.answers = []
    tick(worker, api)  # the two that were left; the others wait out their backoff
    assert sorted(switched.taken.values()) == [2000, 2000]
    # reading the results stops the same way, and one that answers starts the count again
    switched.calls.clear()
    switched.answers = [DROP]
    tick(worker, api)
    assert len(switched.calls) == 2
    states = [commands.get(worker, UUID(uid))["state"] for uid in queued]
    assert sorted(states) == ["confirmed"] + ["pending"] * 3 + ["sent"]


def test_no_connection_at_all_is_unreachable():
    with socket.socket() as taken:  # bound, not listening: the connection is refused
        taken.bind(("127.0.0.1", 0))
        client = StripePayment(KEY, timeout=1, url=f"http://127.0.0.1:{taken.getsockname()[1]}")
        with pytest.raises(PaymentUnreachable):
            client.result("pi_1")

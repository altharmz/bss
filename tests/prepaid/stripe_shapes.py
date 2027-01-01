"""`make stripe-shapes`: every request the Stripe adapter makes, sent to stripe-mock, which
checks the path, the parameters and their types against Stripe's published OpenAPI (#922).

Not collected by the suite (the name): it needs the stripe-mock container. The mock keeps no
state, so it says nothing about retries or declines: tests/prepaid/test_payment_stripe.py does.
"""

import os
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest

from app.integrations.payment import PaymentDeclined
from app.integrations.payment.stripe import StripePayment
from tests.builders.prepaid.stripe_api import KEY, FakeStripe


def requests_and_answers():
    """One of each request, with the answer our fake gave."""
    with FakeStripe() as fake:
        client = StripePayment(KEY, url=fake.url)
        ok, bad = fake.add("pm_1"), fake.add("pm_2", "declined")
        for token in (ok, bad):
            client.card(token)
            ref = client.prepare("command", token, D("11.00"), "USD")
            try:
                client.charge(ref)
            except PaymentDeclined:
                pass
            client.result(ref)
        now = datetime.now(UTC)
        assert len(list(client.charges(now - timedelta(days=1), now + timedelta(days=1)))) == 2
        seen = {}
        for method, path, form in fake.recorded:
            shape = f"{method} {path.replace('pm_2', 'pm_1').replace('pi_2', 'pi_1')}"
            shape = re.sub(r"=\d{10}", "=", shape)
            seen.setdefault(shape, (method, path.removeprefix("/v1"), form))
        return {shape: (*sent, fake) for shape, sent in seen.items()}


SENT = requests_and_answers()


def test_every_kind_of_request_is_covered():
    assert sorted(SENT) == [
        "GET /v1/payment_intents/pi_1",
        "GET /v1/payment_intents?limit=100&created%5Bgte%5D=&created%5Blt%5D=",
        "GET /v1/payment_methods/pm_1",
        "POST /v1/customers",
        "POST /v1/payment_intents",
        "POST /v1/payment_intents/pi_1/cancel",
        "POST /v1/payment_intents/pi_1/confirm",
        "POST /v1/payment_methods/pm_1/attach",
    ]


@pytest.mark.parametrize("shape", sorted(SENT))
def test_stripe_mock_accepts_the_request_and_answers_what_the_fake_does(shape):
    method, path, form, fake = SENT[shape]
    real = StripePayment(KEY, url=os.environ["STRIPE_MOCK_URL"])
    status, answer = real._call(method, path, form)
    assert status == 200, answer
    kind = {"payment_methods": fake.methods, "payment_intents": fake.intents}.get(
        path.split("/")[1], {}
    )
    for ours in kind.values():  # the fake invents no attribute
        assert set(ours) <= set(answer), shape
        assert set(ours.get("card", {})) <= set(answer.get("card") or {}), shape

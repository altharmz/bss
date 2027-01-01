"""Stripe's charges against the BSS's card payments, both directions (#924), on the fake
Stripe that keeps state; each difference is made by changing one side by hand."""

from uuid import UUID, uuid4

import psycopg
import pytest

from app import payment_reconciliation
from app.config import settings
from app.integrations import payment as payment_integration
from app.integrations.payment import PaymentTemporary
from app.integrations.payment.stripe import StripePayment
from app.integrations.payment.stub import StubPayment
from app.repository import payment_commands as commands
from app.worker import payments
from tests.builders.prepaid.api_topup import prepaid
from tests.builders.prepaid.payment_gateway import topup
from tests.builders.prepaid.prepaid_posting import TZ
from tests.builders.prepaid.stripe_api import DROP, KEY, FakeStripe

pytestmark = pytest.mark.capability("worker.stripeReconciliation")


@pytest.fixture
def stripe(monkeypatch):
    with FakeStripe() as fake:
        client = StripePayment(KEY, timeout=5, url=fake.url)
        monkeypatch.setattr(settings, "payment_adapter", "stripe")
        monkeypatch.setattr(settings, "stripe_secret_key", KEY)
        monkeypatch.setitem(payment_integration._ADAPTERS, "stripe", client)
        monkeypatch.setattr(payment_reconciliation, "StripePayment", lambda key, timeout: client)
        yield fake


@pytest.fixture
def worker(migrated_db_url):
    with psycopg.connect(migrated_db_url, autocommit=True) as conn:
        yield conn


@pytest.fixture
def charge(api, db_conn, worker, stripe):
    """Charge a new card through the worker: (the command's id, its PaymentIntent)."""
    _, acc = prepaid(api, db_conn, funds="10")

    def charge(behaviour="ok", ticks=2):
        n = len(stripe.cards) + 1
        saved = api.post(
            "/tmf-api/paymentMethod/v4/paymentMethod",
            {
                "@type": "tokenizedCard",
                "name": "Card",
                "account": [{"id": acc["id"]}],
                "token": stripe.add(f"pm_{n}", behaviour),
            },
        )
        assert saved.status_code == 201, saved.text
        body = {"paymentMethod": {"id": saved.json()["id"]}}
        uid = UUID(topup(api, acc, value=20, key=f"k-{n}", **body).json()["id"])
        for _ in range(ticks):
            payments.process_payments(worker, clock=api.clock, tz=TZ)
        ref = commands.get(worker, uid)["gateway_ref"]
        stripe.intents[ref]["created"] -= 60  # before the second the report starts in
        return uid, ref

    return charge


@pytest.fixture
def report(api, capsys):
    def report(*argv):
        code = payment_reconciliation.main(list(argv))
        out, err = capsys.readouterr()
        lines = out.splitlines()
        counts = {
            line.split(":")[0].split(maxsplit=1)[1]: int(line.split()[0])
            for line in lines
            if line.startswith(" ")
        }
        different = [line for line in lines if line.startswith("DIFFERENT")]
        return code, {kind: n for kind, n in counts.items() if n}, different, err

    return report


def test_everything_matches_and_nothing_is_changed(stripe, charge, report, worker):
    stripe.page_size = 2  # more than one page
    for behaviour in ("ok", "ok", "declined", "ok"):
        charge(behaviour)
    charge("processing", ticks=1)
    before = worker.execute("SELECT * FROM payment_command ORDER BY id").fetchall()
    stripe.calls.clear()
    code, counts, different, _ = report()
    assert (code, different) == (0, [])
    assert counts == {"matched": 3, "no money": 1, "waiting": 1}
    assert worker.execute("SELECT * FROM payment_command ORDER BY id").fetchall() == before
    assert len(stripe.calls) == 3 and all(call.startswith("GET ") for call in stripe.calls)


def test_money_stripe_took_that_the_bss_does_not_have(stripe, charge, report, worker):
    uid, ref = charge()
    lost = stripe.intents["pi_lost"] = stripe.intents[ref] | {"id": "pi_lost"}
    unknown = uuid4()
    stripe.intents["pi_none"] = lost | {"id": "pi_none", "metadata": {"bss_command": str(unknown)}}
    stripe.intents["pi_shop"] = lost | {"id": "pi_shop", "metadata": {}}  # not ours
    code, counts, different, _ = report()
    assert code == 1 and counts == {"matched": 1, "different": 2, "not ours": 1}
    assert sorted(different) == [
        f"DIFFERENT pi_lost command {uid}: Stripe took 2000 USD (minor units) on a charge the"
        f" command did not store (it has {ref})",
        f"DIFFERENT pi_none command {unknown}: Stripe took 2000 USD (minor units), and the BSS"
        " has no such command",
    ]


def test_money_taken_after_a_decline_or_for_another_amount(stripe, charge, report):
    declined, ref = charge("declined")
    stripe.decide(ref)
    short, other = charge()
    stripe.intents[other]["amount_received"] = 1999
    wrong, third = charge()
    stripe.intents[third]["currency"] = "eur"
    code, _, different, _ = report()
    assert code == 1
    assert sorted(line.partition(": ")[2] for line in different) == [
        "Stripe took 1999 USD (minor units), the command is 20.00 USD",
        "Stripe took 2000 EUR (minor units), the command is 20.00 USD",
        "Stripe took 2000 USD (minor units), and the command is declined",
    ]


def test_a_payment_recorded_without_money_at_stripe(stripe, charge, report, worker):
    _, ref = charge()
    stripe.intents[ref] |= {"status": "canceled", "amount_received": 0}
    code, _, different, _ = report()
    assert code == 1 and "recorded a payment; at Stripe it is canceled" in different[0]
    # from the BSS's side: a PaymentIntent the list does not have is read by its id
    worker.execute("UPDATE payment_command SET created_at = now()")
    stripe.intents[ref]["created"] -= 30 * 86400
    assert report()[0] == 1
    del stripe.intents[ref]
    code, counts, different, _ = report()
    assert (code, counts) == (1, {"different": 1})
    assert "the command is confirmed, unknown to Stripe" in different[0]


def test_an_edge_of_the_period_is_no_difference(stripe, charge, report, worker):
    _, ref = charge()
    stripe.intents[ref]["created"] -= 2 * 86400
    worker.execute("UPDATE payment_command SET created_at = now()")
    assert report("--days", "1")[:2] == (0, {"matched": 1})  # only the BSS's side has it
    worker.execute("UPDATE payment_command SET created_at = now() - interval '30 days'")
    assert report("--days", "3")[:2] == (0, {"matched": 1})  # only Stripe's side has it
    assert report("--days", "1")[:2] == (0, {})


def test_money_not_recorded_within_the_hour_is_a_difference(stripe, charge, report):
    _, ref = charge("processing", ticks=1)
    stripe.decide(ref)
    assert report()[:2] == (0, {"waiting": 1})
    stripe.intents[ref]["created"] -= 3600
    code, _, different, _ = report()
    assert code == 1 and "no payment is recorded yet" in different[0]


def test_it_works_on_the_stub_and_counts_its_charges_apart(
    stripe, charge, report, worker, monkeypatch
):
    uid, ref = charge()
    monkeypatch.setattr(settings, "payment_adapter", "stub")
    worker.execute(
        "UPDATE payment_command SET created_at = now(), gateway_ref = %s", (f"stub_ch_{uid}",)
    )
    del stripe.intents[ref]
    assert report()[:2] == (0, {"another gateway": 1})


def test_when_stripe_cannot_be_asked_nothing_is_claimed(stripe, charge, report, monkeypatch):
    charge()
    for prepare in (
        lambda: stripe.answers.append(DROP),
        lambda: stripe.answers.append((401, {})),
        lambda: setattr(stripe, "livemode", True),
    ):
        prepare()
        code, counts, different, err = report()
        assert (code, counts, different) == (2, {}, []) and err.startswith("could not compare")
    monkeypatch.undo()
    assert payment_reconciliation.main([]) == 2  # no key


@pytest.mark.parametrize("days", ["0", "367", "-1", "x", "1.5"])
def test_the_period_is_a_whole_number_of_days(report, days):
    with pytest.raises(SystemExit):
        report("--days", days)


def test_the_stub_never_answers_for_a_charge_of_stripe(stripe, charge, worker, api, monkeypatch):
    """After the way back, an open charge must not raise the balance on the stub's word."""
    uid, _ = charge("processing", ticks=1)
    stub = StubPayment()
    for ask in (stub.result, stub.charge):
        with pytest.raises(PaymentTemporary):
            ask("pi_1")
    monkeypatch.setattr(settings, "payment_adapter", "stub")
    monkeypatch.setitem(payment_integration._ADAPTERS, "stub", stub)
    for _ in range(3):
        payments.process_payments(worker, clock=api.clock, tz=TZ)
    assert commands.get(worker, uid)["state"] == "sent"

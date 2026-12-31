"""One charge at most, whatever stops the worker and wherever (#920).

The worker's own kind of connection (autocommit) runs here: what a step committed before a
crash is what the next worker finds. A crash is a BaseException, which no handler of the
worker takes for a gateway error."""

from datetime import timedelta
from decimal import Decimal as D
from uuid import UUID

import psycopg
import pytest
from psycopg.pq import TransactionStatus

from app.clock import FixedClock
from app.integrations.payment import ChargeResult, PaymentDeclined, PaymentTemporary
from app.integrations.payment.stub import StubPayment
from app.repository import funding
from app.repository import payment_commands as commands
from app.worker import payments
from tests.builders.prepaid.api_topup import prepaid
from tests.builders.prepaid.payment_gateway import save, topup
from tests.builders.prepaid.prepaid_posting import TZ


class Crash(BaseException):
    """The worker's process ends here."""


class Gateway(StubPayment):
    """The stub with one hook around each call; `taken` counts the money per reference, as a
    gateway that is asked for two references would take it twice."""

    def __init__(self):
        super().__init__()
        self.before = {}
        self.after = {}
        self.calls: list[str] = []
        self.references = 0

    def _around(self, name, call):
        self.calls.append(name)
        self.before.pop(name, lambda: None)()
        answer = call()
        self.after.pop(name, lambda: None)()
        return answer

    def prepare(self, key, token, amount, currency):
        def fresh():  # a new reference each time, as once a gateway has forgotten the key
            self.references += 1
            return f"ref-{self.references}-{key}"

        return self._around("prepare", fresh)

    def charge(self, gateway_ref):
        return self._around("charge", lambda: self.charges.setdefault(gateway_ref, None))

    def result(self, gateway_ref):
        def read():
            taken = gateway_ref in self.charges
            return ChargeResult("succeeded" if taken else "unconfirmed")

        return self._around("result", read)


def crash():
    raise Crash


@pytest.fixture
def gateway(monkeypatch):
    fake = Gateway()
    monkeypatch.setattr(payments, "adapter", lambda: fake)
    return fake


@pytest.fixture
def worker(migrated_db_url):
    with psycopg.connect(migrated_db_url, autocommit=True) as conn:
        yield conn


@pytest.fixture
def queued(api, db_conn):
    _, acc = prepaid(api, db_conn, funds="10")
    save(api, acc)
    response = topup(api, acc)
    assert response.status_code == 202, response.text
    return acc, UUID(response.json()["id"])


def process(worker, api, minutes=0):
    return payments.process_payments(
        worker, clock=FixedClock(api.clock.now() + timedelta(minutes=minutes)), tz=TZ
    )


def money(worker, acc):
    with worker.transaction():
        balance = funding.load(worker, UUID(acc["id"])).spendable
    [paid] = worker.execute(
        "SELECT count(*) FROM payment WHERE billing_account_id = %s"
        " AND payment_method_name LIKE '%% card ending %%'",
        (acc["id"],),
    ).fetchone()
    return balance, paid


CRASHES = {
    "before the charge is prepared": lambda gateway, _: gateway.before.update(prepare=crash),
    "prepared, no answer": lambda gateway, _: gateway.after.update(prepare=crash),
    "prepared, the reference not stored": lambda _, patch: patch("mark_sent"),
    "stored, not confirmed": lambda gateway, _: gateway.before.update(charge=crash),
    "confirmed, no answer": lambda gateway, _: gateway.after.update(charge=crash),
    "before the result is read": lambda gateway, _: gateway.before.update(result=crash),
    "read, not recorded": lambda gateway, _: gateway.after.update(result=crash),
    "while the payment is recorded": lambda _, patch: patch("confirm"),
}


@pytest.mark.parametrize("step", CRASHES)
def test_a_crash_at_any_step_ends_in_one_charge_and_one_payment(
    api, worker, gateway, queued, monkeypatch, step
):
    acc, cid = queued

    def patch(name):
        original = getattr(commands, name)

        def once(*args, **kwargs):
            monkeypatch.setattr(commands, name, original)
            crash()

        monkeypatch.setattr(commands, name, once)

    CRASHES[step](gateway, patch)
    crashed = 0
    for minute in range(6):
        try:
            process(worker, api, minutes=minute)
        except Crash:
            crashed += 1
    assert crashed == 1
    done = commands.get(worker, cid)
    assert done["state"] == "confirmed"
    assert list(gateway.charges) == [done["gateway_ref"]]  # one reference took money
    assert money(worker, acc) == (D("35"), 1)


def test_no_gateway_call_runs_in_a_transaction_or_under_a_lock(
    api, db_conn, worker, gateway, queued
):
    _, cid = queued

    def free():
        assert worker.info.transaction_status == TransactionStatus.IDLE
        with db_conn.transaction():
            db_conn.execute(
                "SELECT 1 FROM payment_command c JOIN billing_account a"
                " ON a.id = c.billing_account_id WHERE c.id = %s FOR UPDATE NOWAIT",
                (cid,),
            )
        db_conn.commit()

    gateway.before = {"prepare": free, "charge": free, "result": free}
    process(worker, api)
    process(worker, api, minutes=1)
    assert gateway.calls == ["prepare", "charge", "result"]
    assert commands.get(worker, cid)["state"] == "confirmed"


def raises(error):
    def failing():
        raise error

    return failing


def test_an_unanswered_confirmation_is_never_exhausted_and_its_money_is_found(
    api, worker, gateway, queued
):
    acc, cid = queued
    # the gateway takes the money, its answer is lost, and it cannot be read for a long time
    gateway.after["charge"] = raises(PaymentTemporary("read timed out"))
    process(worker, api)
    for minute in range(1, 20):
        gateway.before["result"] = raises(TimeoutError("the gateway is down"))
        process(worker, api, minutes=minute * 100)
    waiting = commands.get(worker, cid)
    assert (waiting["state"], waiting["last_error"]) == ("sent", "read timed out")
    assert money(worker, acc) == (D("10"), 0)
    process(worker, api, minutes=3000)
    assert commands.get(worker, cid)["state"] == "confirmed"
    assert gateway.calls.count("charge") == 1 and money(worker, acc) == (D("35"), 1)


def test_a_charge_the_gateway_never_took_is_confirmed_again_with_backoff(
    api, worker, gateway, queued
):
    acc, cid = queued
    for minute in range(0, 1000, 100):  # ten failures, twice payment_max_attempts
        gateway.before["charge"] = raises(PaymentTemporary())
        process(worker, api, minutes=minute)
    waiting = commands.get(worker, cid)
    assert waiting["state"] == "sent" and waiting["last_error"] == "PaymentTemporary"
    assert waiting["next_attempt_at"] == api.clock.now() + timedelta(minutes=960)
    calls = gateway.calls.count("charge")
    assert process(worker, api, minutes=930) == []  # read, but too early to confirm again
    assert gateway.calls.count("charge") == calls and not gateway.charges
    process(worker, api, minutes=960)
    process(worker, api, minutes=961)
    assert commands.get(worker, cid)["state"] == "confirmed"
    assert gateway.calls.count("prepare") == 1 and money(worker, acc) == (D("35"), 1)


def test_a_refusal_at_the_confirmation_is_final(api, worker, gateway, queued):
    acc, cid = queued
    gateway.before["charge"] = raises(PaymentDeclined("authentication_required: use another card"))
    process(worker, api)
    declined = commands.get(worker, cid)
    assert declined["state"] == "declined"
    assert declined["decline_reason"] == "authentication_required: use another card"
    assert process(worker, api, minutes=100) == [] and money(worker, acc) == (D("10"), 0)


@pytest.mark.parametrize("answer", [None, PaymentTemporary("late")], ids=["answered", "failed"])
def test_a_command_handled_while_it_was_prepared_is_not_charged(
    api, db_conn, worker, gateway, queued, answer
):
    _, cid = queued

    def handled():
        db_conn.execute("UPDATE payment_command SET state = 'cancelled' WHERE id = %s", (cid,))
        db_conn.commit()
        if answer is not None:
            raise answer

    gateway.before["prepare"] = handled
    assert process(worker, api) == []
    assert gateway.calls == ["prepare"] and not gateway.charges
    assert commands.get(worker, cid)["state"] == "cancelled"


@pytest.mark.parametrize("call", ["charge", "result"])
def test_an_answer_for_a_command_handled_meanwhile_changes_nothing(
    api, db_conn, worker, gateway, queued, call
):
    acc, cid = queued

    def handled():
        db_conn.execute("UPDATE payment_command SET state = 'cancelled' WHERE id = %s", (cid,))
        db_conn.commit()
        if call == "charge":
            raise PaymentTemporary("late")

    gateway.before[call] = handled
    process(worker, api)
    process(worker, api, minutes=1)
    after = commands.get(worker, cid)
    assert (after["state"], after["last_error"]) == ("cancelled", None)
    assert money(worker, acc) == (D("10"), 0)


@pytest.mark.parametrize("state", ["sent", "exhausted"])
def test_a_command_from_before_the_change_is_prepared_and_charged_once(
    api, worker, gateway, queued, state
):
    """Only the stub was ever deployed with the old contract, so no such command took money."""
    acc, cid = queued
    worker.execute(
        "UPDATE payment_command SET state = %s, attempts = 5, sent_at = %s WHERE id = %s",
        (state, api.clock.now() if state == "sent" else None, cid),
    )
    if state == "exhausted":
        assert process(worker, api) == []
        retried = api.post(f"/internal/v1/payment/command/{cid}/retry", None)
        assert retried.status_code == 202, retried.text
    for minute in range(1, 5):
        process(worker, api, minutes=minute)
    done = commands.get(worker, cid)
    assert done["state"] == "confirmed" and list(gateway.charges) == [done["gateway_ref"]]
    assert money(worker, acc) == (D("35"), 1)


def test_an_old_command_handled_while_it_was_read_is_left_alone(
    api, db_conn, worker, gateway, queued, monkeypatch
):
    _, cid = queued
    worker.execute("UPDATE payment_command SET state = 'sent' WHERE id = %s", (cid,))
    get = commands.get

    def raced(conn, uid, *, lock=False):
        if lock:
            db_conn.execute("UPDATE payment_command SET state = 'cancelled' WHERE id = %s", (uid,))
            db_conn.commit()
        return get(conn, uid, lock=lock)

    monkeypatch.setattr(commands, "get", raced)
    assert process(worker, api) == []
    assert get(worker, cid)["state"] == "cancelled" and gateway.calls == []

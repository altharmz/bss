"""Contract and ledger tests for voucher redemption and scheduled card receipts."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from app.clock import FixedClock
from app.integrations.payment.stub import StubPayment
from app.repository.housekeeping import delete_idempotency_keys
from app.worker import payments
from tests import apidata, factories
from tests.builders.prepaid.api_topup import BASE, TOPUP, Acc, post, remaining
from tests.builders.prepaid.payment_gateway import save
from tests.builders.prepaid.prepaid_posting import TZ

HISTORY = f"{BASE}/balanceActionHistory"


@pytest.fixture
def gateway(monkeypatch):
    stub = StubPayment()
    monkeypatch.setattr(payments, "adapter", lambda: stub)
    return stub


def issue(db, now, amount=10, currency="USD"):
    code = uuid4().hex
    db.execute(
        "INSERT INTO prepaid_voucher (code, amount, currency, issued_at) VALUES (%s, %s, %s, %s)",
        (code, amount, currency, now),
    )
    db.commit()
    return code


def prepaid(api, db):
    account = apidata.account(api)
    bucket = factories.prepaid_bucket(db, account["id"], api.clock.now())
    db.commit()
    return Acc(account, bucket=str(bucket["id"]))


def key(value):
    return {"Idempotency-Key": value}


def projected(api, resource, action_id, fields):
    response = api.get(f"{resource}/{action_id}?fields={','.join(fields)}")
    assert response.status_code == 200, response.text
    return {name: response.json().get(name) for name in fields}


def tick(db, at, count=1):
    for _ in range(count):
        payments.process_payments(db, clock=FixedClock(at), tz=TZ)
        db.commit()


def scheduled(api, account, **kwargs):
    return post(api, account, 10.25, headers=key("schedule"), recurringPeriod="monthly", **kwargs)


def test_voucher_mismatch_replay_consumption_and_history(api, db_conn):
    account = prepaid(api, db_conn)
    other = prepaid(api, db_conn)
    code = issue(db_conn, api.clock.now())
    assert post(api, account, 10, voucher="unknown").status_code == 422
    assert post(api, account, 9, voucher=code).status_code == 422
    assert post(api, account, 10, voucher=code, paymentMethod={"id": "cash"}).status_code == 422
    db_conn.execute("UPDATE billing_account SET state = 'Closed' WHERE id = %s", (other.id,))
    db_conn.commit()
    refused = post(api, other, 10, voucher=code).json()
    assert refused["status"] == "failed" and "voucher" not in refused

    receipt = post(api, account, 10, headers=key("voucher-key"), voucher=code)
    assert receipt.status_code == 201, receipt.text
    action = receipt.json()
    replay = post(api, account, 10, headers=key("voucher-key"), voucher=code)
    assert replay.status_code == 201 and replay.json() == action
    assert post(api, account, 11, headers=key("voucher-key"), voucher=code).status_code == 409
    assert post(api, account, 10, voucher=code).status_code == 409
    for resource in (TOPUP, HISTORY):
        assert projected(api, resource, action["id"], ["voucher"]) == {"voucher": code}
    assert remaining(api, account) == 10
    assert db_conn.execute(
        "SELECT v.redeemed_action_id::text, p.amount, p.payment_method_name"
        " FROM prepaid_voucher v JOIN balance_action a ON a.id = v.redeemed_action_id"
        " JOIN payment p ON p.id = a.payment_id WHERE v.code = %s",
        (code,),
    ).fetchone() == (action["id"], 10, "Prepaid voucher")
    db_conn.commit()

    reverse = api.patch(f"{TOPUP}/{action['id']}", {"status": "cancelled", "voucher": code})
    assert reverse.status_code == 200, reverse.text
    assert remaining(api, account) == 0
    assert post(api, account, 10, voucher=code).status_code == 409


def test_monthly_schedule_anchors_to_start_and_records_one_receipt_per_due_date(
    api, db_conn, gateway
):
    account = prepaid(api, db_conn)
    method = save(api, account, isPreferred=True)
    start = datetime(2026, 1, 31, 12, tzinfo=UTC)
    api.clock.set(start)
    first = scheduled(api, account, numberOfPeriods=3)
    assert first.status_code == 201, first.text
    schedule = first.json()
    url = f"{TOPUP}/{schedule['id']}"
    assert schedule["status"] == "created"
    assert schedule["paymentMethod"]["id"] == method["id"]
    assert schedule["isAutoTopup"] is True
    assert scheduled(api, account, numberOfPeriods=3).json() == schedule
    assert scheduled(api, account, numberOfPeriods=4).status_code == 409
    assert remaining(api, account) == 0
    terms = {"recurringPeriod": "monthly", "numberOfPeriods": 3}
    for resource in (TOPUP, HISTORY):
        assert projected(api, resource, schedule["id"], list(terms)) == terms

    for i, due in enumerate((start, start + timedelta(days=28), start + timedelta(days=59)), 1):
        tick(db_conn, due - timedelta(seconds=1), count=2)
        assert len(gateway.charges) == i - 1
        tick(db_conn, due, count=4)
        assert len(gateway.charges) == i
        assert remaining(api, account) == Decimal("10.25") * i
    tick(db_conn, start + timedelta(days=130), count=3)
    assert len(gateway.attempts) == 3
    assert api.get(url).json()["status"] == "completed"
    delete_idempotency_keys(db_conn, now=start + timedelta(days=130), batch=10)
    db_conn.commit()
    assert scheduled(api, account, numberOfPeriods=3).json() == schedule
    receipts = api.get(TOPUP, params={"partyAccount.id": account.id}).json()
    assert len(receipts) == 4
    for receipt in receipts:
        if receipt["id"] == schedule["id"]:
            continue
        assert receipt["balanceTopup"]["id"] == schedule["id"]
        assert projected(api, HISTORY, receipt["id"], list(terms)) == terms
    commands = api.get("/internal/v1/payment/command", params={"billingAccount.id": account.id})
    assert [row["purpose"] for row in commands.json()] == ["scheduled_topup"] * 3


def test_gateway_refusal_ends_schedule_and_creates_no_payment(api, db_conn, gateway):
    account = prepaid(api, db_conn)
    card = save(api, account, "tok_decline")
    response = scheduled(api, account, paymentMethod={"id": card["id"]})
    assert response.status_code == 201, response.text
    schedule = response.json()
    now = api.clock.now()
    tick(db_conn, now, count=3)
    refused = api.get(schedule["href"]).json()
    assert refused["status"] == "failed" and "card_declined" in refused["reason"]
    assert "numberOfPeriods" not in refused
    tick(db_conn, now + timedelta(days=70), count=2)
    assert len(gateway.attempts) == 1
    assert remaining(api, account) == 0
    assert db_conn.execute("SELECT count(*) FROM payment").fetchone() == (0,)


def test_temporary_gateway_retry_reuses_key_and_cancel_stops_next_period(api, db_conn, gateway):
    account = prepaid(api, db_conn)
    token = "tok_fail"
    card = save(api, account, token)
    response = post(
        api, account, 10, headers=key("open"), recurringPeriod="fortnightly",
        paymentMethod={"id": card["id"]},
    )  # fmt: skip
    assert response.status_code == 201, response.text
    schedule = response.json()
    now = api.clock.now()
    tick(db_conn, now, count=3)
    assert len(gateway.attempts) == 1 and not gateway.charges
    gateway.recover(token)
    tick(db_conn, now + timedelta(minutes=1))
    assert gateway.attempts == [gateway.attempts[0]] * 2
    assert remaining(api, account) == 0

    cancelled = api.patch(
        schedule["href"], {"status": "cancelled", "recurringPeriod": "fortnightly"}
    )
    assert cancelled.status_code == 200, cancelled.text
    tick(db_conn, now + timedelta(minutes=2), count=3)
    tick(db_conn, now + timedelta(days=15), count=3)
    assert remaining(api, account) == 10 and len(gateway.charges) == 1
    assert api.get(schedule["href"]).json()["status"] == "cancelled"


def test_scheduled_request_needs_valid_terms_and_owned_card(api, db_conn):
    account = prepaid(api, db_conn)
    other = prepaid(api, db_conn)
    foreign = save(api, other)
    assert post(api, account, 10, recurringPeriod="weekly").status_code == 409
    assert scheduled(api, account, numberOfPeriods=0).status_code == 422
    assert scheduled(api, account, isAutoTopup=False).status_code == 422
    assert scheduled(api, account, paymentMethod={"id": foreign["id"]}).status_code == 422
    assert scheduled(api, account).status_code == 409
    assert db_conn.execute("SELECT count(*) FROM prepaid_topup_schedule").fetchone() == (0,)
    db_conn.commit()
    card = save(api, account, isPreferred=True)
    accepted = post(api, account, 10, recurringPeriod="weekly")
    assert accepted.status_code == 201 and accepted.json()["paymentMethod"]["id"] == card["id"]

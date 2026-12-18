"""The financial reconciliation suite (loadtest/reconcile.py, #773): it passes on a clean
dataset, runs read-only, and one planted fault fails exactly the check that guards it.

The dataset is built through the API and the worker: a prepaid account that buys a plan
(a funding hold converted into a settled bill) and a pay-as-you-go line whose usage is
rated, charged and paid from the balance, and a postpaid account billed by a daily run and
partly paid. A fault is planted with the triggers off (session_replication_role =
replica), as a bug or a hand edit would leave it, and committed: the suite then reads the
database as `make reconcile` does, in its own read-only transaction."""
# ruff: noqa: F811

import json
from datetime import timedelta

import psycopg
import pytest

from app.worker.process import bill_date
from loadtest import reconcile
from tests import apidata, timeline
from tests.builders.billing.billing_db import add
from tests.builders.prepaid.payg_rating import next_day, payg, report  # noqa: F401 - fixtures
from tests.builders.prepaid.prepaid_plans import VAT, build, buy, stubs  # noqa: F401 - fixtures

MIB = 1024 * 1024
NAMES = [check.name for check in reconcile.CHECKS]


@pytest.fixture
def dataset(api, db_conn, payg, migrated_db_url):
    offering = apidata.sellable_offering(api, value=30, tax=VAT)  # priced before time moves
    world = payg("40")
    buy(api, db_conn, world)  # the plan: a hold converted into a settled bill
    start = api.clock.now()
    report(api, world.product, "data", 2 * MIB, start)
    report(api, world.product, "voice", 90, start + timedelta(hours=1))
    report(api, world.product, "sms", 3, start + timedelta(hours=2))
    next_day(api, db_conn)  # rated, charged and paid from the balance

    postpaid = apidata.account(api, name="Postpaid")
    day = (api.clock.today() + timedelta(days=31)).replace(day=1)  # its first cycle day
    add(api, postpaid, offering, day, on=api.clock.now())
    api.clock.set(timeline.midnight(day) + timedelta(minutes=30))
    # db_conn is the worker connection: the prepaid ticks took the ownership on it
    run = bill_date(db_conn, day, clock=api.clock, tz=timeline.TZ, trigger="scheduled")
    assert run["status"] == "completed", run
    db_conn.commit()
    api.clock.set(timeline.midnight(day) + timedelta(hours=10))
    apidata.payment(api, postpaid, 10)  # a part of the bill
    db_conn.commit()

    counts = db_conn.execute(
        "SELECT (SELECT count(*) FROM usage_charge),"
        " (SELECT count(*) FROM funding_hold_conversion),"
        " (SELECT count(*) FROM bill_allocation WHERE payment_id IS NOT NULL),"
        " (SELECT count(*) FROM billing_run_account),"
        " (SELECT count(*) FROM customer_bill WHERE state = 'partiallyPaid')"
    ).fetchone()
    assert all(counts), counts  # every part the checks read is there
    db_conn.commit()
    return migrated_db_url


def plant(url: str, *statements: str) -> None:
    """Writes `statements` with every trigger off, and commits them."""
    with psycopg.connect(url) as conn:
        conn.execute("SET session_replication_role = replica")
        for statement in statements:
            assert conn.execute(statement).rowcount >= 1, statement


def failed(report: dict) -> list[str]:
    return [c["name"] for c in report["checks"] if c["status"] == "fail"]


def test_every_check_passes_on_a_clean_dataset_read_only(dataset, tmp_path, capsys):
    status = reconcile.main(["--url", dataset, "--out", str(tmp_path)])
    out = capsys.readouterr().out
    assert status == 0, out
    (path,) = tmp_path.glob("reconcile-*.json")
    report = json.loads(path.read_text())
    assert report["passed"] and report["read_only"]
    assert [c["name"] for c in report["checks"]] == NAMES
    assert all(c["status"] == "pass" and c["violations"] == 0 for c in report["checks"])
    assert report["digest"]["parts"]["bills"]["count"] >= 1
    for name in NAMES:  # one line per check on the terminal
        assert any(line.startswith(f"{name} ") and " pass " in line for line in out.splitlines())
    assert "PASSED" in out
    assert "@" not in report["database"]  # no user or password in the report


def test_the_checks_cannot_write(dataset, monkeypatch):
    """Every check runs in the one READ ONLY transaction: a write there is refused."""

    def writes(conn, check):
        conn.execute("UPDATE payment SET amount = amount + 1")

    monkeypatch.setattr(reconcile, "violations", writes)
    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        reconcile.run(dataset)


FAULTS = {
    "usage_charges": (
        "DELETE FROM usage_charge WHERE usage_record_id ="
        " (SELECT min(usage_record_id::text)::uuid FROM usage_charge)",
    ),
    "balance_ledger": (
        # a top-up recorded for more than the payment it records
        "INSERT INTO balance_action (kind, status, billing_account_id, currency, bucket_id,"
        " request, amount, operator, requested_at, confirmed_at, payment_id)"
        " SELECT 'topup', 'completed', p.billing_account_id, p.currency, b.id, '{}',"
        " p.amount + 1, 'planted', p.received_at, p.received_at, p.id"
        " FROM payment p JOIN prepaid_bucket b ON b.billing_account_id = p.billing_account_id",
    ),
    "bill_totals": (
        "UPDATE customer_bill SET amount_due = amount_due + 0.01 WHERE id ="
        " (SELECT b.id FROM customer_bill b WHERE b.state = 'partiallyPaid')",
    ),
    "line_tax": (
        # the tax amount stays: only the applied taxes no longer add up to it
        "UPDATE applied_customer_billing_rate SET applied_tax ="
        " jsonb_set(applied_tax, '{0,taxAmount}',"
        " to_jsonb((applied_tax->0->>'taxAmount')::numeric + 1))"
        " WHERE id = (SELECT min(id::text)::uuid FROM applied_customer_billing_rate"
        " WHERE usage_command_id IS NOT NULL AND jsonb_array_length(applied_tax) > 0)",
    ),
    "allocations": (
        # the postpaid payment allocated a second time to its bill
        "INSERT INTO bill_allocation (billing_account_id, currency, customer_bill_id, payment_id,"
        " amount, kind, allocated_at) SELECT a.billing_account_id, a.currency,"
        " a.customer_bill_id, a.payment_id, 5, 'explicit', now() FROM bill_allocation a"
        " JOIN customer_bill b ON b.id = a.customer_bill_id WHERE b.state = 'partiallyPaid'",
    ),
    "bill_states": ("UPDATE customer_bill SET state = 'settled' WHERE state = 'partiallyPaid'",),
    "billing_outcomes": (
        # a second outcome of an account on the date of its daily run, from another run
        "WITH k AS (INSERT INTO billing_run (kind, command_id, run_date, status, trigger,"
        " started_at, finished_at) SELECT 'prepaidCommand', gen_random_uuid(), run_date,"
        " status, trigger, started_at, finished_at FROM billing_run WHERE kind = 'daily'"
        " LIMIT 1 RETURNING id, run_date)"
        " INSERT INTO billing_run_account (run_id, billing_account_id, status, finished_at)"
        " SELECT k.id, o.billing_account_id, o.status, o.finished_at FROM k"
        " JOIN billing_run d ON d.run_date = k.run_date AND d.kind = 'daily'"
        " JOIN billing_run_account o ON o.run_id = d.id LIMIT 1",
    ),
    "funding_holds": (
        "UPDATE funding_hold SET released_at = released_at + interval '1 second' WHERE id ="
        " (SELECT min(hold_id::text)::uuid FROM funding_hold_conversion)",
    ),
    "billing_digest": (
        "UPDATE billing_run_account SET attempts = attempts + 1, status = 'failed',"
        " error = 'planted'",
    ),
}


def test_every_check_has_a_planted_fault():
    assert sorted(FAULTS) == sorted(NAMES)


@pytest.mark.parametrize("check", NAMES)
def test_a_planted_fault_fails_exactly_its_check(dataset, tmp_path, check, capsys):
    clean = reconcile.run(dataset)
    assert clean["passed"], failed(clean)
    expected = tmp_path / "clean.json"
    expected.write_text(json.dumps(clean, default=str))

    plant(dataset, *FAULTS[check])
    # the digest is compared only with an earlier report: it changes with any billing
    expect = ["--expect", str(expected)] if check == "billing_digest" else []
    status = reconcile.main(["--url", dataset, "--out", str(tmp_path), *expect])
    out = capsys.readouterr().out
    assert status == 1, out
    (path,) = tmp_path.glob("reconcile-*.json")
    report = json.loads(path.read_text())
    assert failed(report) == [check], out
    (result,) = [c for c in report["checks"] if c["name"] == check]
    assert result["violations"] >= 1 and result["samples"], result
    assert "FAILED" in out

"""Issuing prepaid vouchers with `python -m app.vouchers` (#727)."""

import csv
import io
import logging
import re
import sys
from datetime import datetime
from decimal import Decimal

import psycopg
import pytest

from app import vouchers
from app.config import settings
from tests import apidata, factories
from tests.builders.prepaid.api_topup import Acc, post, remaining

CODE = re.compile(r"^[0-9A-HJKMNP-TV-Z]{5}(-[0-9A-HJKMNP-TV-Z]{5}){3}$")
pytestmark = pytest.mark.capability("worker.voucherIssue")


def cli(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["app.vouchers", *argv])
    vouchers.main()


def issued(capsys):
    rows = list(csv.reader(io.StringIO(capsys.readouterr().out)))
    assert rows[0] == ["code", "amount", "currency", "issued_at"]
    return rows[1:]


def stored(db_conn):
    rows = db_conn.execute(
        "SELECT code, amount, currency, issued_at FROM prepaid_voucher ORDER BY code"
    ).fetchall()
    db_conn.rollback()
    return rows


def test_issue_prints_unique_codes_once_and_logs_none(api, db_conn, monkeypatch, capsys, caplog):
    caplog.set_level(logging.DEBUG)
    cli(monkeypatch, "issue", "--count", "25", "--amount", "10", "--currency", "USD")
    captured = capsys.readouterr()
    rows = list(csv.reader(io.StringIO(captured.out)))
    assert rows[0] == ["code", "amount", "currency", "issued_at"]
    rows = rows[1:]
    codes = [row[0] for row in rows]
    assert len(codes) == len(set(codes)) == 25
    assert all(CODE.match(code) for code in codes), codes
    assert {(row[1], row[2]) for row in rows} == {("10.00", "USD")}
    assert len({row[3] for row in rows}) == 1
    datetime.fromisoformat(rows[0][3])  # one instant, ISO 8601

    in_db = stored(db_conn)
    assert sorted(codes) == [row[0] for row in in_db]
    assert {(row[1], row[2], row[3]) for row in in_db} == {
        (Decimal("10.00"), "USD", datetime.fromisoformat(rows[0][3]))
    }
    assert "issued 25 prepaid voucher(s) of 10.00 USD" in caplog.text
    for code in codes:
        assert code not in caplog.text and code not in captured.err

    cli(monkeypatch, "list")
    listed = capsys.readouterr().out
    assert listed == "amount,currency,count\n10.00,USD,25\n"


def test_an_issued_code_redeems_through_tmf654(api, db_conn, monkeypatch, capsys):
    account = apidata.account(api)
    bucket = factories.prepaid_bucket(db_conn, account["id"], api.clock.now())
    db_conn.commit()
    acc = Acc(account, bucket=str(bucket["id"]))
    cli(monkeypatch, "issue", "--count", "2", "--amount", "12.50", "--currency", "USD")
    (code, _, _, _), _ = issued(capsys)

    receipt = post(api, acc, 12.5, voucher=code)
    assert receipt.status_code == 201, receipt.text
    assert receipt.json()["status"] == "completed"
    assert remaining(api, acc) == Decimal("12.50")
    assert post(api, acc, 12.5, voucher=code).status_code == 409

    cli(monkeypatch, "list", "--unredeemed")
    assert capsys.readouterr().out == "amount,currency,count\n12.50,USD,1\n"
    cli(monkeypatch, "list")
    assert capsys.readouterr().out == "amount,currency,count\n12.50,USD,2\n"


def test_a_failed_batch_issues_and_prints_nothing(api, db_conn, monkeypatch, capsys):
    taken = "AAAAA-AAAAA-AAAAA-AAAAA"
    db_conn.execute(
        "INSERT INTO prepaid_voucher (code, amount, currency, issued_at)"
        " VALUES (%s, 5, 'USD', now())",
        (taken,),
    )
    db_conn.commit()
    # Three fresh codes, then one that exists: the collision fails the whole batch.
    fresh = iter(
        ["BBBBB-BBBBB-BBBBB-BBBBB", "CCCCC-CCCCC-CCCCC-CCCCC", "DDDDD-DDDDD-DDDDD-DDDDD", taken]
    )
    monkeypatch.setattr(vouchers, "new_code", lambda: next(fresh))
    with pytest.raises(psycopg.errors.UniqueViolation):
        cli(monkeypatch, "issue", "--count", "4", "--amount", "5", "--currency", "USD")
    assert capsys.readouterr().out == ""
    assert [row[0] for row in stored(db_conn)] == [taken]


@pytest.mark.parametrize("app_env", ["prod", "staging"])
def test_a_deployed_instance_needs_confirm(api, db_conn, monkeypatch, capsys, app_env):
    monkeypatch.setattr(settings, "app_env", app_env)
    with pytest.raises(SystemExit) as exited:
        cli(monkeypatch, "issue", "--count", "1", "--amount", "5", "--currency", "USD")
    assert exited.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == "" and "--confirm" in captured.err
    assert stored(db_conn) == []

    cli(monkeypatch, "issue", "--count", "1", "--amount", "5", "--currency", "USD", "--confirm")
    assert len(issued(capsys)) == 1
    assert len(stored(db_conn)) == 1


@pytest.mark.parametrize(
    "argv",
    [
        ["--count", "0", "--amount", "5", "--currency", "USD"],
        ["--count", "10001", "--amount", "5", "--currency", "USD"],
        ["--count", "1", "--amount", "5.001", "--currency", "USD"],
        ["--count", "1", "--amount", "-5", "--currency", "USD"],
        ["--count", "1", "--amount", "NaN", "--currency", "USD"],
        ["--count", "1", "--amount", "5", "--currency", "usd"],
    ],
)
def test_invalid_arguments_issue_nothing(api, db_conn, monkeypatch, capsys, argv):
    with pytest.raises(SystemExit) as exited:
        cli(monkeypatch, "issue", *argv)
    assert exited.value.code == 2
    assert capsys.readouterr().out == ""
    assert stored(db_conn) == []

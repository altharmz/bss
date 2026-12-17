"""Every statement of an API request is bounded by DB_STATEMENT_TIMEOUT_MS (issue #679): a
statement past it is cancelled and the request gets 503 `statementTimeout` instead of
holding its pooled connection."""

import logging

import pytest

from app import db, metrics
from app.config import settings
from app.repository import reports

KPI = "/internal/v1/report/kpi"


def _slow_line_movements(conn, currency, first, last):
    conn.execute("SELECT pg_sleep(1)")
    return 0, {}


def timeouts(route: str) -> float:
    return metrics.STATEMENT_TIMEOUT.labels(route)._value.get()


@pytest.fixture
def bound_100ms(api, migrated_db_url, monkeypatch):
    """The API with a 100 ms bound; its pool reopens, as a pool takes the bound on connect."""
    monkeypatch.setattr(settings, "db_statement_timeout_ms", 100)
    db.close(migrated_db_url)
    monkeypatch.setattr(reports, "line_movements", _slow_line_movements)
    return api


def test_a_statement_past_the_bound_is_503_statement_timeout(bound_100ms, caplog):
    before = timeouts(KPI)
    with caplog.at_level(logging.WARNING, logger="app.api"):
        response = bound_100ms.client.get(KPI)

    assert response.status_code == 503
    body = response.json()
    assert body["code"] == "statementTimeout"
    assert body["reason"] == "Request took too long"
    assert body["status"] == "503"
    assert "100 ms" in body["message"]
    assert timeouts(KPI) == before + 1
    [record] = [r for r in caplog.records if r.getMessage().startswith("statement timeout")]
    assert f"(route {KPI})" in record.getMessage()
    assert record.request_id == response.headers["X-Request-Id"]


def _slower_line_movements(conn, currency, first, last):
    conn.execute("SELECT pg_sleep(3)")
    return 0, {}


def test_the_connection_serves_the_next_request(api, migrated_db_url, monkeypatch):
    """The cancelled transaction is rolled back and the same pooled connection answers.

    The second request runs the real KPI queries, which under the full parallel suite took
    more than 100 ms: a 2 s bound, and a 3 s statement past it."""
    monkeypatch.setattr(settings, "db_statement_timeout_ms", 2000)
    monkeypatch.setattr(settings, "db_pool_size", 1)
    db.close(migrated_db_url)
    real = reports.line_movements
    with monkeypatch.context() as slow:
        slow.setattr(reports, "line_movements", _slower_line_movements)
        assert api.client.get(KPI).status_code == 503
    assert reports.line_movements is real
    assert api.client.get(KPI).status_code == 200


@pytest.mark.parametrize(("ms", "shown"), [(15000, "15s"), (0, "0")])
def test_pooled_connections_run_with_the_setting(migrated_db_url, monkeypatch, ms, shown):
    monkeypatch.setattr(settings, "database_url", migrated_db_url)
    monkeypatch.setattr(settings, "db_statement_timeout_ms", ms)
    with db.connection() as conn:
        assert conn.execute("SHOW statement_timeout").fetchone() == (shown,)


def test_a_wholesale_import_may_run_statements_past_the_bound(api, migrated_db_url, monkeypatch):
    """Its one INSERT of up to 200,000 lines takes longer than the request bound."""
    from app.internal import wholesale
    from app.repository import wholesale as repo

    monkeypatch.setattr(settings, "db_statement_timeout_ms", 100)
    db.close(migrated_db_url)
    real = repo.insert_lines

    def slow_insert_lines(conn, invoice_id, lines):
        conn.execute("SELECT pg_sleep(0.3)")
        return real(conn, invoice_id, lines)

    monkeypatch.setattr(repo, "insert_lines", slow_insert_lines)
    response = api.client.post(
        f"{wholesale.BASE}/invoice?invoiceNumber=T-1",
        content=b"msisdn,iccid,period_start,period_end,charge_type,quantity,unit,amount,currency\n"
        b"12025550101,,2026-03-01,2026-04-01,data,100,MB,1.00,USD\n",
        headers={"Content-Type": "text/csv"},
    )
    assert response.status_code == 201, response.text


@pytest.mark.parametrize(
    ("bound", "allowed", "shown"), [(100, 500, "500ms"), (900, 500, "900ms"), (0, 500, "0")]
)
def test_a_transaction_may_only_lengthen_the_bound(
    migrated_db_url, monkeypatch, bound, allowed, shown
):
    monkeypatch.setattr(settings, "database_url", migrated_db_url)
    monkeypatch.setattr(settings, "db_statement_timeout_ms", bound)
    with db.connection() as conn:
        with conn.transaction():
            db.allow_statements_up_to(conn, allowed)
            assert conn.execute("SHOW statement_timeout").fetchone() == (shown,)
        # SET LOCAL ends with its transaction
        assert conn.execute("SHOW statement_timeout").fetchone() == (
            f"{bound}ms" if bound else "0",
        )

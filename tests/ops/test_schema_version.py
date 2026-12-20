"""The app and the worker against a schema older or newer than their code (issue #722;
app/schema_version.py). The check is on here only; tests/conftest.py turns it off."""

import logging
import signal
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import schema_version
from app.config import settings
from app.main import app
from app.worker import __main__ as worker_main

HEAD = schema_version.code_head()
PREVIOUS = schema_version._scripts().get_revision(HEAD).down_revision
CUSTOMERS = "/tmf-api/customer/v5/customer"


@pytest.fixture
def checked(monkeypatch, migrated_db_url, db_conn):
    """The check on, the app's database the clone at head; `at(rev)` moves its version."""
    monkeypatch.setattr(settings, "bss_schema_check", "on")
    monkeypatch.setattr(settings, "database_url", migrated_db_url)

    def at(revision: str | None) -> None:
        if revision is None:
            db_conn.execute("DELETE FROM alembic_version")
        else:
            db_conn.execute("UPDATE alembic_version SET version_num = %s", (revision,))
        db_conn.commit()

    yield at
    schema_version.GATE.reset()  # later clients without a lifespan must not see this state


def client() -> TestClient:
    return TestClient(app, raise_server_exceptions=False)


def test_the_code_head_is_the_newest_migration_and_the_previous_one_is_behind():
    assert schema_version.compare(HEAD).status == "current"
    assert schema_version.compare(PREVIOUS).status == "behind"
    assert schema_version.compare(None).status == "behind"  # an empty database
    assert schema_version.compare("9999").status == "ahead"  # a later release's revision


def test_a_database_one_revision_behind_answers_503_until_the_migration(checked, monkeypatch):
    checked(PREVIOUS)
    with client() as raw:
        health = raw.get("/healthz")
        assert health.status_code == 503
        assert health.json() == {"status": "degraded", "db": "up", "schema": "behind"}
        refused = raw.get(CUSTOMERS)
        assert refused.status_code == 503
        assert refused.json()["code"] == "schemaBehind"
        assert raw.get("/").status_code == 503

        checked(HEAD)  # the migration ran: served again without a restart
        assert raw.get(CUSTOMERS).status_code == 503  # read again only after RECHECK_SECONDS
        monkeypatch.setattr(schema_version, "RECHECK_SECONDS", 0.0)
        assert raw.get("/healthz").status_code == 200
        assert raw.get(CUSTOMERS).status_code == 401  # served: no credentials


def test_a_database_without_a_version_is_behind(checked):
    checked(None)
    with client() as raw:
        assert raw.get("/healthz").json()["schema"] == "behind"


def test_a_database_ahead_of_the_code_warns_and_serves(checked, caplog):
    checked("9999")
    with caplog.at_level(logging.WARNING, logger="app.schema"), client() as raw:
        assert raw.get("/healthz").status_code == 200
        assert raw.get(CUSTOMERS).status_code == 401  # served: no credentials
    assert [r.getMessage() for r in caplog.records if r.name == "app.schema"] == [
        f"schema 9999 is ahead of the code's {HEAD}: an older release runs against a newer schema"
    ]


def test_a_database_at_the_code_head_serves(checked):
    checked(HEAD)
    with client() as raw:
        assert raw.get("/healthz").json() == {"status": "ok", "db": "up"}
        assert raw.get(CUSTOMERS).status_code == 401  # served: no credentials


def test_the_check_off_serves_any_schema(checked, monkeypatch):
    checked(PREVIOUS)
    monkeypatch.setattr(settings, "bss_schema_check", "off")
    with client() as raw:
        assert raw.get("/healthz").status_code == 200


@pytest.fixture
def worker(monkeypatch, tmp_path, checked, migrated_db_url):
    """main() on the clone, without its start checks, log setup and DB poller; `ticks`
    counts the wake-ups it ran."""
    handlers = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    ticks: list[int] = []
    real_connect = worker_main.db.connect
    monkeypatch.setattr(worker_main.db, "connect", lambda: real_connect(migrated_db_url))
    monkeypatch.setattr(worker_main, "check_run_at", lambda value: None)
    monkeypatch.setattr(
        worker_main, "clock_from_environment", lambda: SimpleNamespace(now=lambda: None)
    )
    monkeypatch.setattr(worker_main.logsetup, "configure", lambda name: None)
    monkeypatch.setattr(worker_main.logsetup, "start_db_poller", lambda now, report=None: None)
    monkeypatch.setattr(worker_main, "tick", lambda conn, **kwargs: ticks.append(1) or "ok")
    monkeypatch.setenv(worker_main.LIVENESS, str(tmp_path / "alive"))
    yield SimpleNamespace(at=checked, ticks=ticks)
    for number, handler in handlers.items():
        signal.signal(number, handler)
    worker_main.logsetup.request_id.set(None)


def test_the_worker_exits_2_on_a_schema_behind_the_code(worker, capsys):
    worker.at(PREVIOUS)
    assert worker_main.main(["--once"]) == 2
    assert worker.ticks == []
    assert capsys.readouterr().err == (
        f"worker: schema {PREVIOUS} is behind the code's {HEAD}: run the migration\n"
    )


@pytest.mark.parametrize("revision", [HEAD, "9999"])
def test_the_worker_runs_on_a_current_or_newer_schema(worker, revision):
    worker.at(revision)
    assert worker_main.main(["--once"]) == 0
    assert worker.ticks == [1]

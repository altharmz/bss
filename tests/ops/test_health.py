from unittest.mock import patch

import psycopg
import pytest
from fastapi.testclient import TestClient

from app import schema_version
from app.main import app

pytestmark = pytest.mark.smoke

client = TestClient(app)


def test_root_reports_service_status():
    resp = client.get("/")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_healthz_ok_when_db_reachable():
    with patch("app.db.ping", return_value=True):
        resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json()["db"] == "up"


def test_healthz_degraded_when_db_down():
    with patch("app.db.ping", side_effect=RuntimeError("no route to db")):
        resp = client.get("/healthz")
    assert resp.status_code == 503
    assert resp.json()["db"] == "down"


def test_healthz_fails_under_the_rollback_drill():
    """BSS_HEALTH_DRILL=unhealthy (deploy.sh's BSS_DEPLOY_DRILL=unhealthy) answers 503
    without asking the database, so the drill's release really fails the health gate."""
    with (
        patch("app.main.settings.bss_health_drill", "unhealthy"),
        patch("app.db.ping", return_value=True) as ping,
    ):
        resp = client.get("/healthz")
    assert resp.status_code == 503
    assert resp.json() == {"status": "degraded", "drill": "unhealthy"}
    ping.assert_not_called()


def unreachable(url):
    raise psycopg.OperationalError(f"connection to {url} failed: Connection refused")


def test_livez_ok_and_healthz_degraded_when_db_unreachable():
    """K-07: a database outage fails readiness (/healthz) but never liveness (/livez), so
    a Kubernetes liveness probe does not restart every pod during the outage."""
    schema_version.GATE.reset()  # due for a re-read, as after a restart
    try:
        with patch("app.db._pool", side_effect=unreachable):
            live = client.get("/livez")
            health = client.get("/healthz")
    finally:
        schema_version.GATE.reset()
    assert (live.status_code, live.json()) == (200, {"status": "ok"})
    assert (health.status_code, health.json()) == (503, {"status": "degraded", "db": "down"})


def test_livez_ok_when_db_reachable():
    with patch("app.db.ping", return_value=True):
        assert client.get("/livez").json() == {"status": "ok"}
        assert client.get("/healthz").status_code == 200


def test_livez_takes_no_database_connection():
    """Not from the pool, not through the schema gate's re-read, not even while the
    schema is behind the code (every other route but /healthz answers 503 then)."""
    schema_version.GATE.reset()
    try:
        with patch("app.db._pool") as pool, patch("app.db.connection") as connection:
            resp = client.get("/livez")
        pool.assert_not_called()
        connection.assert_not_called()
        assert resp.status_code == 200
        with patch.object(schema_version.GATE, "behind", return_value=True):
            assert client.get("/livez").status_code == 200
            assert client.get("/").status_code == 503
    finally:
        schema_version.GATE.reset()

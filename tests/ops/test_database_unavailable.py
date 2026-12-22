"""A request that cannot reach the database is answered 503 `databaseUnavailable` with
Retry-After (#790): the lab's database failover and outage cut the api off its database,
and its clients must see what the unready api answers behind the ingress, not a 500."""

import psycopg
import psycopg_pool
import pytest

from app import db
from app.api.errors import DATABASE_RETRY_AFTER, database_unavailable
from app.config import settings
from app.main import app  # noqa: F401 - logsetup.configure before any test's root handlers

KPI = "/internal/v1/report/kpi"
# nothing listens on the discard port of the loopback address
UNREACHABLE = "postgresql://bss:unused@127.0.0.1:9/bss"


@pytest.fixture
def unreachable(api, monkeypatch):
    """The API with its database out of reach; the pool gives up after a second."""
    monkeypatch.setattr(settings, "database_url", UNREACHABLE)
    monkeypatch.setattr(settings, "db_connect_timeout", 1)
    yield api
    db.close(UNREACHABLE)


def test_a_request_without_its_database_is_503_database_unavailable(unreachable):
    response = unreachable.client.get(KPI)

    assert response.status_code == 503
    body = response.json()
    assert body["code"] == "databaseUnavailable"
    assert body["status"] == "503"
    assert response.headers["Retry-After"] == DATABASE_RETRY_AFTER
    assert "X-Request-Id" in response.headers


@pytest.mark.parametrize(
    ("exc", "unavailable"),
    [
        (psycopg_pool.PoolTimeout("couldn't get a connection after 10.00 sec"), True),
        (psycopg.OperationalError("connection failed: Connection refused"), True),
        (psycopg.OperationalError("consuming input failed: server closed the connection"), True),
        (psycopg.errors.AdminShutdown("terminating connection due to administrator command"), True),
        (psycopg.errors.CannotConnectNow("the database system is starting up"), True),
        (psycopg.errors.ConnectionFailure("connection failure"), True),
        # the database answered: not a lost connection, still a 500 (or its own handler)
        (psycopg.errors.LockNotAvailable("could not obtain lock"), False),
        (psycopg.errors.SerializationFailure("could not serialize access"), False),
        (psycopg.errors.UniqueViolation("duplicate key"), False),
        (RuntimeError("boom"), False),
    ],
)
def test_only_a_lost_or_refused_connection_counts(exc, unavailable):
    assert database_unavailable(exc) is unavailable


def test_another_operational_error_stays_500(api, monkeypatch):
    from app.repository import reports

    def locked(*_args, **_kwargs):
        raise psycopg.errors.LockNotAvailable("could not obtain lock on row")

    monkeypatch.setattr(reports, "line_movements", locked)
    response = api.client.get(KPI)

    assert response.status_code == 500
    assert response.json()["code"] == "500"

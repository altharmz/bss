"""GET /metrics: token access, HTTP series, database series (issue #240)."""

import threading
import uuid
from datetime import date, timedelta
from decimal import Decimal as D
from unittest.mock import patch

import psycopg
import pytest
from fastapi.testclient import TestClient

from app import metrics
from app.config import settings
from app.main import app
from app.repository import billing, network_commands, ports, review_queue, usage_bars
from app.repository import prepaid_commands as commands
from app.worker import db as worker_db
from app.worker import memory
from app.worker.process import mark_failed, retry_run
from app.worker.runs import start_run
from tests import factories
from tests.builders.prepaid.prepaid_commands import enqueue
from tests.builders.resources.number_persistence import number
from tests.builders.worker import usage_feed
from tests.builders.worker.sessions import wait_until_gone
from tests.builders.worker.worker_failures import accounts_with_products
from tests.builders.worker.worker_process import DEC1, DEC3, at, scenario, set_currency
from tests.timeline import TZ, midnight

TOKEN = "scrape-token-for-tests"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
FAMILIES = (
    "bss_build_info",
    "bss_http_requests_total",
    "bss_http_request_duration_seconds",
    "bss_http_requests_in_progress",
    "bss_http_in_flight",
    "bss_http_rejected_overload_total",
    "bss_db_up",
    "bss_billing_last_run_status",
    "bss_billing_last_run_age_seconds",
    "bss_queue_pending",
    "bss_queue_oldest_pending_age_seconds",
    "bss_queue_failed",
    "bss_products",
    "bss_usage_record_default_rows",
    "bss_usage_last_record_age_seconds",
    "bss_prepaid_commands_awaiting_funds",
    "bss_worker_connected",
    "bss_worker_active_statement_seconds",
    "bss_billing_accounts_due",
    "bss_billing_accounts_unbilled",
    "bss_billing_oldest_unbilled_age_seconds",
    "bss_billing_runs_failed",
    "bss_review_accounts_due",
    "bss_worker_memory_rss_bytes",
    "bss_worker_memory_limit_bytes",
)


@pytest.fixture
def client(api, db_conn, monkeypatch):
    monkeypatch.setattr(settings, "bss_metrics_token", TOKEN)
    metrics.DB_COLLECTOR._at = None  # the 30 s cache is process-wide
    with TestClient(app, raise_server_exceptions=False) as raw:
        raw.clock = api.clock
        yield raw
    metrics.DB_COLLECTOR._at = None


def sample(text: str, name: str, **labels) -> float | None:
    for line in text.splitlines():
        if line.startswith(name + "{") or line.startswith(name + " "):
            if all(f'{k}="{v}"' in line for k, v in labels.items()):
                return float(line.rsplit(" ", 1)[1])
    return None


def test_disabled_without_token_is_404(client, monkeypatch):
    monkeypatch.setattr(settings, "bss_metrics_token", "")
    assert client.get("/metrics", headers=AUTH).status_code == 404


def test_wrong_or_missing_bearer_is_401(client):
    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/metrics", headers={"Authorization": TOKEN}).status_code == 401


def test_right_bearer_exposes_every_family(client, db_conn):
    factories.run(db_conn)
    usage_feed.arrived(db_conn, client.clock.now())
    db_conn.commit()
    response = client.get("/metrics", headers=AUTH)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain; version=0.0.4")
    for family in FAMILIES:
        assert f"# TYPE {family} " in response.text, family
    assert sample(response.text, "bss_db_up") == 1
    statuses = ("ok", "running", "stale", "failed", "none")
    assert [sample(response.text, "bss_billing_last_run_status", status=s) for s in statuses] == [
        0,
        1,
        0,
        0,
        0,
    ]  # the factory's run is still running


def test_requests_count_the_route_template_not_the_raw_path(client):
    client.get("/tmf-api/customer/v5/customer/00000000-0000-0000-0000-000000000001")
    client.get("/no/such/path")
    client.get("/healthz")
    text = client.get("/metrics", headers=AUTH).text
    assert 'route="/tmf-api/customer/v5/customer/{customer_id}"' in text or (
        'route="/tmf-api/customer/v5/customer/{id}"' in text
    ), text
    assert "00000000-0000-0000-0000-000000000001" not in text
    assert sample(text, "bss_http_requests_total", route="unmatched", status="404") is not None
    assert 'route="/healthz"' not in text and 'route="/metrics"' not in text


def test_metrics_is_not_in_the_openapi_schema():
    assert "/metrics" not in app.openapi()["paths"]


def test_pending_network_command_shows_after_the_cache_expires(client, db_conn):
    before = client.get("/metrics", headers=AUTH).text
    assert sample(before, "bss_queue_pending", queue="network_command") == 0
    world = factories.world(db_conn)
    order = db_conn.execute("SELECT product_order_id, id FROM product_order_item").fetchone()
    network_commands.insert(
        db_conn,
        order_id=order[0],
        order_item_id=order[1],
        product_id=world.product["id"],
        kind="activate",
        due_date=date(2026, 10, 2),
        profile={},
        now=client.clock.now(),
    )
    db_conn.commit()
    cached = client.get("/metrics", headers=AUTH).text
    assert sample(cached, "bss_queue_pending", queue="network_command") == 0
    client.clock.set(client.clock.now() + timedelta(seconds=metrics.CACHE_SECONDS + 1))
    text = client.get("/metrics", headers=AUTH).text
    assert sample(text, "bss_queue_pending", queue="network_command") == 1
    assert sample(text, "bss_queue_oldest_pending_age_seconds", queue="network_command") == 31
    assert sample(text, "bss_queue_failed", queue="network_command") == 0
    assert sample(text, "bss_queue_failed", queue="worker_request") is None


def test_a_renewal_waiting_for_a_top_up_is_not_a_stuck_prepaid_queue(client, db_conn):
    """#445: an unpaid renewal stays pending by design; the queue age counts only the
    commands the worker owes an attempt, and the wait for money has its own series."""
    now = client.clock.now()
    acc = factories.account(db_conn)
    hour = timedelta(hours=1)

    def renewal(created):
        return enqueue(db_conn, acc, kind="renewal", due_date=created.date(), now=created)["id"]

    unpaid = renewal(now - 30 * 24 * hour)
    commands.record_shortfall(
        db_conn, unpaid, required=D(20), available=D(5), now=now - 29 * 24 * hour
    )
    retried = renewal(now - 3 * hour)  # a shortfall, then a technical failure and its retry
    commands.record_shortfall(db_conn, retried, required=D(20), available=D(5), now=now - 3 * hour)
    commands.fail(db_conn, retried, "broken posting", now=now - 2 * hour)
    commands.retry(db_conn, retried, now=now - 2 * hour)
    renewal(now - hour)  # never attempted
    db_conn.commit()
    text = client.get("/metrics", headers=AUTH).text
    assert sample(text, "bss_queue_pending", queue="prepaid_command") == 2
    assert sample(text, "bss_queue_oldest_pending_age_seconds", queue="prepaid_command") == 3 * 3600
    assert sample(text, "bss_prepaid_commands_awaiting_funds") == 1


def test_a_usage_record_without_its_months_partition_shows_in_the_default_gauge(client, db_conn):
    """#282: the DEFAULT partition is the safety net of a missing monthly partition."""
    assert sample(client.get("/metrics", headers=AUTH).text, "bss_usage_record_default_rows") == 0
    db_conn.execute(
        "INSERT INTO usage_record (id, network_record_id, kind, quantity, msisdn, event_at,"
        " event_date, status, rejection_reason, created_at)"
        " VALUES (gen_random_uuid(), 'n-1', 'sms', 1, '79990000001', '2040-01-02T12:00Z',"
        " '2040-01-02', 'rejected', 'noLine', now())"
    )
    db_conn.commit()
    client.clock.set(client.clock.now() + timedelta(seconds=metrics.CACHE_SECONDS + 1))
    assert sample(client.get("/metrics", headers=AUTH).text, "bss_usage_record_default_rows") == 1


def test_a_pending_bar_and_a_refusal_in_force_show_in_the_usage_bar_queue(client, db_conn):
    """#721: a bar that never lands lets a line at zero balance keep using the network; a
    refusal needs an operator only while it is still the line's state on a live line."""
    now = client.clock.now()
    hour = timedelta(hours=1)
    world = factories.world(db_conn)

    def line():
        return factories.product(
            db_conn, world.account["id"], world.offering["id"], date(2026, 1, 1)
        )["id"]

    def refused(product, at):
        bar = usage_bars.create(db_conn, product, "suspend", at)
        usage_bars.refuse(db_conn, bar["id"], code="denied", reason="no")

    usage_bars.create(db_conn, world.product["id"], "suspend", now - 2 * hour)  # stuck
    refused(line(), now - 5 * hour)  # in force: needs an operator
    superseded = line()
    refused(superseded, now - 6 * hour)
    usage_bars.create(db_conn, superseded, "restore", now - hour)  # replaces the refusal
    ended = line()
    refused(ended, now - 7 * hour)
    db_conn.execute("UPDATE product SET status = 'terminated' WHERE id = %s", (ended,))
    db_conn.commit()
    text = client.get("/metrics", headers=AUTH).text
    assert sample(text, "bss_queue_pending", queue="usage_bar") == 2
    assert sample(text, "bss_queue_oldest_pending_age_seconds", queue="usage_bar") == 2 * 3600
    assert sample(text, "bss_queue_failed", queue="usage_bar") == 1


def test_open_port_ins_show_in_the_port_request_queue(client, db_conn):
    """#721: a stuck port-in leaves a customer without their number; a rejection is the
    carrier's answer, and a port-out is decided as it is recorded."""
    now = client.clock.now()
    minute = timedelta(minutes=1)

    def port_in(value, at):
        return ports.insert_in(
            db_conn,
            value=value,
            number_id=number(db_conn, value),
            carrier_account_number="A1",
            billing_zip="10001",
            first_name="Ann",
            last_name="Lee",
            transfer_pin="1234",
            now=at,
        )["id"]

    port_in("12025550101", now - 90 * minute)  # submitted: to send
    with_carrier = port_in("12025550102", now - 30 * minute)
    db_conn.execute("UPDATE port_request SET state = 'pending' WHERE id = %s", (with_carrier,))
    rejected = port_in("12025550103", now - 300 * minute)
    db_conn.execute(
        "UPDATE port_request SET state = 'rejected', rejection_code = 'pinInvalid' WHERE id = %s",
        (rejected,),
    )
    ports.insert_out(
        db_conn,
        reference="out-1",
        value="12025550104",
        number_id=None,
        product_id=None,
        account_id=None,
        now=now - 600 * minute,
    )
    db_conn.commit()
    text = client.get("/metrics", headers=AUTH).text
    assert sample(text, "bss_queue_pending", queue="port_request") == 2
    assert sample(text, "bss_queue_oldest_pending_age_seconds", queue="port_request") == 90 * 60
    assert sample(text, "bss_queue_failed", queue="port_request") is None


def test_the_feed_age_counts_from_the_latest_usage_record(client, db_conn):
    """#721: an unreachable network feed is only logged; the age shows usage stopped."""
    assert (
        sample(client.get("/metrics", headers=AUTH).text, "bss_usage_last_record_age_seconds")
        is None
    )
    now = client.clock.now()
    usage_feed.arrived(db_conn, now - timedelta(hours=5), "feed-1")
    usage_feed.arrived(db_conn, now - timedelta(hours=4), "feed-2")
    db_conn.commit()
    client.clock.set(now + timedelta(seconds=metrics.CACHE_SECONDS + 1))
    text = client.get("/metrics", headers=AUTH).text
    assert sample(text, "bss_usage_last_record_age_seconds") == 4 * 3600 + metrics.CACHE_SECONDS + 1


def fresh(client) -> str:
    """A scrape past the 30 s cache."""
    client.clock.set(client.clock.now() + timedelta(seconds=metrics.CACHE_SECONDS + 1))
    return client.get("/metrics", headers=AUTH).text


def test_worker_connected_follows_the_ownership_lock(client, migrated_db_url):
    """#692: the worker has no endpoint; the scrape sees its session hold the lock."""
    assert sample(client.get("/metrics", headers=AUTH).text, "bss_worker_connected") == 0
    worker = worker_db.connect(migrated_db_url)
    try:
        assert sample(fresh(client), "bss_worker_connected") == 0  # connected, not owner
        assert worker_db.acquire_ownership(worker)
        assert sample(fresh(client), "bss_worker_connected") == 1
    finally:
        worker.close()  # releases the lock
    assert sample(fresh(client), "bss_worker_connected") == 0


def sleep_in_background(conn: psycopg.Connection, seconds: float) -> threading.Thread:
    thread = threading.Thread(target=conn.execute, args=(f"SELECT pg_sleep({seconds})",))
    thread.start()
    return thread


def wait_for(check, what: str) -> None:
    for _ in range(100):
        if check():
            return
        threading.Event().wait(0.05)
    raise AssertionError(f"timed out waiting for {what}")


def test_a_long_statement_on_a_worker_connection_shows_its_age(client, db_conn, migrated_db_url):
    """#692: an idle worker is 0, another application's long statement does not count, and a
    statement still running on a bss-worker connection counts from its start."""

    def active(app: str) -> bool:
        found = db_conn.execute(
            "SELECT EXISTS (SELECT FROM pg_stat_activity WHERE datname = current_database()"
            " AND application_name = %s AND state = 'active')",
            (app,),
        ).fetchone()[0]
        db_conn.rollback()  # pg_stat_activity is a snapshot per transaction
        return found

    worker = worker_db.connect(migrated_db_url)
    other = psycopg.connect(migrated_db_url, autocommit=True, application_name="bss-other")
    try:
        assert worker_db.acquire_ownership(worker)
        assert sample(client.get("/metrics", headers=AUTH).text, "bss_worker_connected") == 1
        assert sample(fresh(client), "bss_worker_active_statement_seconds") == 0

        sleeping = sleep_in_background(other, 2)
        wait_for(lambda: active("bss-other"), "the other sleep")
        assert sample(fresh(client), "bss_worker_active_statement_seconds") == 0
        sleeping.join()

        sleeping = sleep_in_background(worker, 3)
        ages: list[float] = []
        wait_for(
            lambda: (
                ages.append(sample(fresh(client), "bss_worker_active_statement_seconds"))
                or ages[-1] >= 1
            ),
            "a second of the worker's sleep",
        )
        assert 1 <= ages[-1] < 3, ages
        sleeping.join()
        assert sample(fresh(client), "bss_worker_active_statement_seconds") == 0
    finally:
        worker.close()
        other.close()


def test_accounts_due_counts_queued_and_claimed_accounts_until_commit(client, api, migrated_db_url):
    """#782: bss_billing_accounts_due is the queue of the running run. A claimed account
    still counts while its transaction is open (its delete is not committed), drops at
    commit, and a run that failed as a whole counts 0."""
    accounts_with_products(api)
    assert sample(client.get("/metrics", headers=AUTH).text, "bss_billing_accounts_due") == 0
    worker = worker_db.connect(migrated_db_url)
    pool = worker_db.connect(migrated_db_url, application_name=worker_db.POOL_APPLICATION)
    try:
        api.clock.set(at(DEC1, 0, 30))
        run = start_run(worker, DEC1, now=api.clock.now(), trigger="scheduled").run
        assert sample(fresh(client), "bss_billing_accounts_due") == 3
        with pool.transaction():
            assert billing.guard_running(pool, run["id"]) is not None
            claimed = billing.claim_queued(pool, run["id"], None)
            assert sample(fresh(client), "bss_billing_accounts_due") == 3  # in flight
            billing.record_outcome(pool, run["id"], claimed, "ok", now=api.clock.now())
        assert sample(fresh(client), "bss_billing_accounts_due") == 2
        assert mark_failed(worker, run, RuntimeError("test"), api.clock)
        assert sample(fresh(client), "bss_billing_accounts_due") == 0  # queued, not running
    finally:
        worker.close()
        pool.close()


def unbilled(text: str) -> dict[str, float | None]:
    return {
        "failed": sample(text, "bss_billing_accounts_unbilled", reason="failed"),
        "blocked": sample(text, "bss_billing_accounts_unbilled", reason="blocked"),
        "age": sample(text, "bss_billing_oldest_unbilled_age_seconds"),
        "runs": sample(text, "bss_billing_runs_failed", kind="accounts"),
        "whole": sample(text, "bss_billing_runs_failed", kind="run"),
    }


NOTHING_UNBILLED = {"failed": 0, "blocked": 0, "age": 0, "runs": 0, "whole": 0}


def test_an_account_left_unbilled_shows_until_it_is_billed(client, api, migrated_db_url):
    """#877: an account failed on Dec 1 and blocked on Dec 2 and 3 is one failed and one
    blocked account, although the latest run has no failure of its own; the age counts from
    Dec 1, also after a retry that fails again, and all of it ends once it is billed."""
    assert unbilled(client.get("/metrics", headers=AUTH).text) == NOTHING_UNBILLED
    worker = worker_db.connect(migrated_db_url)
    try:
        s = scenario(api, worker, broken=True)
        assert (s["runs"][DEC3]["failed_count"], s["runs"][DEC3]["blocked_count"]) == (0, 1)

        def left() -> dict[str, float]:
            age = (client.clock.now() - midnight(DEC1)).total_seconds()
            assert age > 2 * 24 * 3600
            return {"failed": 1, "blocked": 1, "age": age, "runs": 3, "whole": 0}

        text = fresh(client)
        assert unbilled(text) == left()
        assert str(s["ids"]["x"]) not in text

        api.clock.set(at(DEC3, 12))
        retry_run(worker, s["runs"][DEC1]["id"], clock=api.clock, tz=TZ)
        retried = billing.get_run(worker, DEC1)
        assert (retried["status"], retried["attempt"]) == ("failed", 2)
        assert unbilled(fresh(client)) == left()

        set_currency(worker, s["fragile"]["id"], "USD")
        retry_run(worker, s["runs"][DEC1]["id"], clock=api.clock, tz=TZ)
        assert unbilled(fresh(client)) == NOTHING_UNBILLED
    finally:
        worker.close()


def test_a_run_that_failed_as_a_whole_is_not_an_unbilled_account(client, api, migrated_db_url):
    """#877: a stopped run and a run with missed accounts are different series."""
    accounts_with_products(api)
    worker = worker_db.connect(migrated_db_url)
    try:
        api.clock.set(at(DEC1, 0, 30))
        run = start_run(worker, DEC1, now=api.clock.now(), trigger="scheduled").run
        assert unbilled(fresh(client)) == NOTHING_UNBILLED  # running
        assert mark_failed(worker, run, RuntimeError("test"), api.clock)
        assert unbilled(fresh(client)) == NOTHING_UNBILLED | {"whole": 1}
    finally:
        worker.close()


def test_review_accounts_due_counts_queued_and_claimed_accounts_until_commit(
    client, migrated_db_url
):
    """#783: bss_review_accounts_due is the full review's queue, every pass. A claimed
    account still counts while its transaction is open, and drops at commit."""
    assert sample(client.get("/metrics", headers=AUTH).text, "bss_review_accounts_due") == 0
    worker = worker_db.connect(migrated_db_url)
    pool = worker_db.connect(migrated_db_url, application_name=worker_db.POOL_APPLICATION)
    try:
        accounts = [uuid.uuid4() for _ in range(3)]
        review_queue.enqueue(worker, "lifecycle", accounts[:2])
        review_queue.enqueue(worker, "entitlements", accounts[2:])
        assert sample(fresh(client), "bss_review_accounts_due") == 3
        with pool.transaction():
            assert review_queue.claim(pool, "lifecycle", None) is not None
            assert sample(fresh(client), "bss_review_accounts_due") == 3  # in flight
        assert sample(fresh(client), "bss_review_accounts_due") == 2
    finally:
        worker.close()
        pool.close()


def test_a_long_statement_on_a_billing_worker_connection_counts_too(client, migrated_db_url):
    """#782: bss_worker_active_statement_seconds also covers the pool's sessions."""
    pool = worker_db.connect(migrated_db_url, application_name=worker_db.POOL_APPLICATION)
    try:
        assert sample(fresh(client), "bss_worker_active_statement_seconds") == 0
        sleeping = sleep_in_background(pool, 3)
        ages: list[float] = []
        wait_for(
            lambda: (
                ages.append(sample(fresh(client), "bss_worker_active_statement_seconds"))
                or ages[-1] >= 1
            ),
            "a second of the billing worker's sleep",
        )
        sleeping.join()
    finally:
        pool.close()


def test_worker_memory_is_each_live_worker_sessions_latest_reading(client, migrated_db_url):
    """#683: a worker's reading shows per role and host while its session lives; no
    limit series without a limit; a reading older than 5 minutes or of an ended session is
    not exported."""
    coordinator = worker_db.connect(migrated_db_url)
    billing_worker = worker_db.connect(migrated_db_url)
    try:
        memory.Reporter("coordinator", "worker-0", rss=lambda: 150 << 20, limit=lambda: 256 << 20)(
            coordinator
        )
        memory.Reporter("pool", "billing-worker-a", rss=lambda: 90 << 20, limit=lambda: None)(
            billing_worker
        )
        text = fresh(client)
        assert sample(
            text, "bss_worker_memory_rss_bytes", role="coordinator", host="worker-0"
        ) == float(150 << 20)
        assert sample(
            text, "bss_worker_memory_limit_bytes", role="coordinator", host="worker-0"
        ) == float(256 << 20)
        assert sample(
            text, "bss_worker_memory_rss_bytes", role="pool", host="billing-worker-a"
        ) == float(90 << 20)
        assert sample(text, "bss_worker_memory_limit_bytes", role="pool") is None
        # not `instance` or `pod`: the scrape's own target labels would rename them
        worker_lines = [line for line in text.splitlines() if line.startswith("bss_worker_mem")]
        assert worker_lines and not [line for line in worker_lines if "instance=" in line]
        coordinator.execute(
            "UPDATE worker_memory SET reported_at = now() - interval '6 minutes'"
            " WHERE backend_pid = pg_backend_pid()"
        )
        billing_worker_pid = billing_worker.info.backend_pid
        billing_worker.close()
        wait_until_gone(migrated_db_url, billing_worker_pid)  # its backend lingers (#814)
        text = fresh(client)
        assert sample(text, "bss_worker_memory_rss_bytes", role="coordinator") is None
        assert sample(text, "bss_worker_memory_rss_bytes", role="pool") is None
    finally:
        coordinator.close()
        billing_worker.close()
        with psycopg.connect(migrated_db_url, autocommit=True) as conn:
            conn.execute("DELETE FROM worker_memory")


def test_database_failure_gives_db_up_zero_and_no_other_database_series(client):
    with patch("app.metrics.db.connection", side_effect=RuntimeError("down")):
        text = client.get("/metrics", headers=AUTH).text
    assert sample(text, "bss_db_up") == 0
    assert "bss_queue_pending{" not in text
    assert "bss_products{" not in text
    assert "bss_billing_last_run_status{" not in text
    assert sample(text, "bss_worker_connected") is None
    assert "bss_worker_memory_rss_bytes{" not in text


def test_a_scrape_sums_the_counters_of_every_app_process(client):
    """WEB_CONCURRENCY app processes share PROMETHEUS_MULTIPROC_DIR (#288): another process
    counts 3 requests on a route, this one 1, and one scrape shows 4."""
    import os
    import subprocess
    import sys

    route = "/test/another/process"
    other = f"from app import metrics\nmetrics.REQUESTS.labels('GET', {route!r}, '200').inc(3)\n"
    subprocess.run(  # noqa: S603 - a fixed child Python, same environment and directory
        [sys.executable, "-c", other], check=True, env=os.environ.copy()
    )
    metrics.REQUESTS.labels("GET", route, "200").inc()
    text = client.get("/metrics", headers=AUTH).text
    assert sample(text, "bss_http_requests_total", route=route, status="200") == 4


def test_no_per_process_collectors_are_exported(client):
    text = client.get("/metrics", headers=AUTH).text
    assert "process_resident_memory_bytes" not in text and "python_info" not in text

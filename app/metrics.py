# ruff: noqa: E402 - PROMETHEUS_MULTIPROC_DIR must be set before prometheus_client loads
"""Prometheus metrics for the app (issue #240; docs/operations.md, "Metrics").

One non-default registry with the process and platform collectors, the HTTP metrics of
`HttpMetricsMiddleware`, and `DbCollector`, which reads queue depth, billing freshness,
product counts and the rows of the DEFAULT usage partition from the database at scrape
time (cached for 30 s). `/metrics` is off (404) unless BSS_METRICS_TOKEN is set, then needs
`Authorization: Bearer <token>`; the check lives in `app/auth.py` so the route-protection
test covers it. Not part of the API contract:
not in the OpenAPI schema, so no MCP tool and no scope item.
"""

import logging
import os
import threading
import time as monotonic
from collections.abc import Iterable
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

# Multiprocess mode, always (one code path for 1 or WEB_CONCURRENCY processes, #288): each
# process writes its values to files here and a scrape adds them up. prometheus_client picks
# the mode when it is first imported, so this comes before that import. /tmp is the
# container's tmpfs: empty at every start.
MULTIPROC_DIR = os.environ.setdefault("PROMETHEUS_MULTIPROC_DIR", "/tmp/prometheus")  # noqa: S108
Path(MULTIPROC_DIR).mkdir(parents=True, exist_ok=True)

from fastapi import APIRouter, Depends, Response
from prometheus_client import (
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.multiprocess import MultiProcessCollector
from prometheus_client.registry import Collector
from psycopg.rows import dict_row
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import db
from app.api.deps import get_clock
from app.clock import Clock, SystemClock
from app.config import settings
from app.repository._sql import present
from app.repository.billing import ACCOUNTS_DUE, ACCOUNTS_UNBILLED, RUNS_FAILED
from app.repository.review_queue import ACCOUNTS_DUE as REVIEW_ACCOUNTS_DUE
from app.status import freshness
from app.worker.db import CONNECTION as WORKER_CONNECTION
from app.worker.db import OWNERSHIP_KEY, POOL_APPLICATION

log = logging.getLogger("app.metrics")

METRICS_PATH = "/metrics"
CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10)
CACHE_SECONDS = 30

# The process's own metrics are registered nowhere: their values live in MULTIPROC_DIR and
# the scrape registry (below) reads every process's files. No ProcessCollector or
# PlatformCollector: they describe one process and are wrong when summed (container CPU
# and memory come from docker stats).
BUILD_INFO = Gauge(
    "bss_build_info", "Build version.", ["version"], registry=None, multiprocess_mode="livesum"
)
REQUESTS = Counter(
    "bss_http_requests_total",
    "HTTP requests by method, matched route template and status.",
    ["method", "route", "status"],
    registry=None,
)
DURATION = Histogram(
    "bss_http_request_duration_seconds",
    "HTTP request duration by method and matched route template.",
    ["method", "route"],
    buckets=BUCKETS,
    registry=None,
)
IN_PROGRESS = Gauge(
    "bss_http_requests_in_progress",
    "HTTP requests being served.",
    registry=None,
    multiprocess_mode="livesum",
)
APP_METRICS = {"bss_build_info", "bss_http_requests", "bss_http_request_duration_seconds"}
REJECTED_OVERLOAD = Counter(
    "bss_http_rejected_overload",
    "HTTP requests refused with 503 at the per-process bound BSS_MAX_IN_FLIGHT.",
    registry=None,
)
IN_FLIGHT = Gauge(
    "bss_http_in_flight",
    "HTTP requests admitted under the bound and being served (app/overload.py).",
    registry=None,
    multiprocess_mode="livesum",
)
APP_METRICS |= {"bss_http_requests_in_progress", "bss_http_rejected_overload"}
APP_METRICS |= {"bss_http_in_flight"}
STATEMENT_TIMEOUT = Counter(
    "bss_http_statement_timeout",
    "HTTP requests answered 503 because a statement ran past DB_STATEMENT_TIMEOUT_MS, by"
    " matched route template.",
    ["route"],
    registry=None,
)
APP_METRICS |= {"bss_http_statement_timeout"}
SELFCARE_UNBOUND = Counter(
    "bss_selfcare_unbound",
    "Self-care requests not bound to one customer (app/selfcare_binding.py): refused, or only"
    " logged with BSS_SELFCARE_BINDING=warn.",
    ["method", "route", "reason"],
    registry=None,
)
APP_METRICS |= {"bss_selfcare_unbound"}


class AppProcesses(Collector):
    """Every app process's values from MULTIPROC_DIR, summed, and only the app's own
    series: in tests the MCP connector's metrics share the process and the directory."""

    def __init__(self) -> None:
        self._all = MultiProcessCollector(None, MULTIPROC_DIR)

    def collect(self) -> Iterable:
        return [family for family in self._all.collect() if family.name in APP_METRICS]


# Scrape and probe traffic is not request traffic.
EXCLUDED = {METRICS_PATH, "/livez", "/healthz"}


def set_build_info() -> None:
    BUILD_INFO.clear()
    BUILD_INFO.labels(settings.build).set(1)


class HttpMetricsMiddleware:
    """Pure ASGI (not BaseHTTPMiddleware: no extra task per request, no body buffering)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in EXCLUDED:
            await self.app(scope, receive, send)
            return
        status = {"code": 500}  # an exception before the response start is a 500

        async def capture(message: Message) -> None:
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
            await send(message)

        IN_PROGRESS.inc()
        # perf_counter is a monotonic duration clock, not the wall clock: the rule that only
        # app/clock.py reads the wall clock is about dates and instants (tests/ops/test_clock.py)
        started = monotonic.perf_counter()
        try:
            await self.app(scope, receive, capture)
        finally:
            elapsed = monotonic.perf_counter() - started
            IN_PROGRESS.dec()
            route = getattr(scope.get("route"), "path", None) or "unmatched"
            REQUESTS.labels(scope["method"], route, str(status["code"])).inc()
            DURATION.labels(scope["method"], route).observe(elapsed)


# A shortfall observed at or after the command's last recorded attempt (its creation when
# never attempted): an unpaid renewal stays pending until a top-up or the line ends
# (docs/decisions/prepaid.md). The shortfall's primary key (command_id, observed_at) serves it.
AWAITING_FUNDS = (
    "EXISTS (SELECT FROM prepaid_funding_shortfall s WHERE s.command_id = prepaid_command.id"
    " AND s.observed_at >= coalesce(prepaid_command.attempted_at, prepaid_command.created_at))"
)

# A refused bar stays refused forever: it needs an operator only while it is the line's
# barring state (no later command replaced it, cancelled ones do not count;
# app/repository/usage_bars.py `latest`) on a line that has not ended. The unique
# (product_id, seq) key and the product's primary key serve the lookups.
BAR_IN_FORCE = (
    "NOT EXISTS (SELECT FROM usage_bar n WHERE n.product_id = usage_bar.product_id"
    " AND n.seq > usage_bar.seq AND n.state <> 'cancelled')"
    " AND EXISTS (SELECT FROM product p WHERE p.id = usage_bar.product_id"
    " AND p.status NOT IN ('terminated', 'cancelled', 'aborted'))"
)

# queue -> (pending SQL condition, failed SQL condition or None, timestamp column the age
# counts from). Statuses follow docs/db/<table>.md; a final business outcome (declined,
# cancelled, a rejected port) is not a failure of the queue; a refused usage bar is, since
# the line stays at the wrong barring state until an operator acts.
QUEUES: dict[str, tuple[str, str | None, str]] = {
    # no status column: done_at IS NULL is pending; a retry request is not a failure
    "worker_request": ("done_at IS NULL", None, "requested_at"),
    # pending = to send or retried, acknowledged = accepted, the final answer is awaited;
    # exhausted = automatic attempts (or the answer timeout) used up, an operator retries
    "network_command": (
        "state IN ('pending', 'acknowledged')",
        "state = 'exhausted'",
        "created_at",
    ),
    # pending or sent (the gateway's result is awaited) are open; exhausted as above
    "payment_command": ("state IN ('pending', 'sent')", "state = 'exhausted'", "created_at"),
    # pending = the worker owes an attempt; failedTechnical = last attempt failed, awaiting
    # its retry. A pending command whose latest decision was a funding shortfall waits for
    # money, not for the worker (#445): bss_prepaid_commands_awaiting_funds counts those.
    "prepaid_command": (
        "state = 'pending' AND NOT " + AWAITING_FUNDS,
        "state = 'failedTechnical'",
        "created_at",
    ),
    # initial = queued, inProgress = a send failed and a retry is scheduled; failed = used up
    "notification_message": (
        "state IN ('initial', 'inProgress')",
        "state = 'failed'",
        "created_at",
    ),
    # pending = to deliver (next_attempt_at set exactly while pending); failed = retries used up
    "event_delivery": ("state = 'pending'", "state = 'failed'", "created_at"),
    # barring at zero balance and its lifting (#721): pending = to send or retried (never
    # exhausted); a pending bar that never lands lets a line at zero keep using the network.
    # A refusal is final and needs an operator while it is still the line's state.
    "usage_bar": ("state = 'pending'", "state = 'refused' AND " + BAR_IN_FORCE, "created_at"),
    # port-ins: submitted = to send, pending = the carrier has it; rejected is the carrier's
    # answer, not a failure. A port-out is decided in the transaction that records it.
    "port_request": ("direction = 'in' AND state IN ('submitted', 'pending')", None, "created_at"),
}


def queue_query(name: str) -> str:
    """A queue's pending count, oldest pending time and failed count. Each condition is in
    its own WHERE, so the queue's partial index serves it instead of a scan of the whole
    table, completed rows included (#311)."""
    pending, failed, since = QUEUES[name]
    failed_sql = f"(SELECT count(*) FROM {name} WHERE {failed})" if failed else "0"  # noqa: S608 - QUEUES is code
    return f"SELECT count(*), min({since}), {failed_sql} FROM {name} WHERE {pending}"  # noqa: S608 - QUEUES is code


# The feed's latest arrival over every partition: one backward probe of each partition's
# usage_record_created_idx (#721), not a scan of the month.
LAST_USAGE = "SELECT max(created_at) FROM usage_record"

BILLING_STATUSES = ("ok", "running", "stale", "failed", "none")

# The billing worker has no endpoint (#692): the scrape sees it in the database it shares.
# Connected = some session of this database holds the ownership lock (a bigint advisory key
# shows up as classid = high 32 bits, objid = low 32 bits, objsubid = 1; app/worker/db.py).
# Stalled = the oldest statement still running on a worker connection (application_name:
# the coordinator's or a pool billing worker's, #782), measured on the database's own
# clock, 0 when every worker is idle.
WORKER_QUERY = """
SELECT
  EXISTS (
    SELECT FROM pg_locks
     WHERE locktype = 'advisory' AND granted AND classid = %(high)s AND objid = %(low)s
       AND objsubid = 1
       AND database = (SELECT oid FROM pg_database WHERE datname = current_database())),
  (SELECT coalesce(max(extract(epoch FROM clock_timestamp() - query_start)), 0)::float
     FROM pg_stat_activity
    WHERE datname = current_database() AND application_name = ANY(%(apps)s)
      AND state = 'active')
"""
WORKER_PARAMS = {
    "high": OWNERSHIP_KEY >> 32,
    "low": OWNERSHIP_KEY & 0xFFFFFFFF,
    "apps": [WORKER_CONNECTION["application_name"], POOL_APPLICATION],
}

# Each worker process's memory (#683): the reading its log level poller writes to
# worker_memory (app/worker/memory.py), only while the session that wrote it is alive and
# for at most 5 minutes after it was written (a poller that stopped writing).
WORKER_MEMORY = """
SELECT m.role, m.host, m.rss_bytes, m.limit_bytes
  FROM worker_memory m
  JOIN pg_stat_activity a ON a.pid = m.backend_pid AND a.datname = current_database()
 WHERE m.reported_at > now() - interval '5 minutes'
 ORDER BY m.role, m.host, m.reported_at DESC
"""


class DbCollector(Collector):
    """Database-backed series, read at scrape time. One read-only transaction with a 2 s
    statement timeout; the result is reused for 30 s. On any error only `bss_db_up 0` is
    exported (never stale values)."""

    def __init__(self) -> None:
        self.clock: Clock = SystemClock()
        self._lock = threading.Lock()
        self._at: datetime | None = None
        self._families: list[GaugeMetricFamily] = []

    def collect(self) -> Iterable[GaugeMetricFamily]:
        now = self.clock.now()
        with self._lock:
            if self._at is None or not (
                timedelta(0) <= now - self._at < timedelta(seconds=CACHE_SECONDS)
            ):
                self._families = self._read(now)
                self._at = now
            return list(self._families)

    @staticmethod
    def _up(value: int) -> GaugeMetricFamily:
        up = GaugeMetricFamily("bss_db_up", "1 when the database answered the scrape.")
        up.add_metric([], value)
        return up

    def _read(self, now: datetime) -> list[GaugeMetricFamily]:
        try:
            return [self._up(1), *self._query(now)]
        except Exception as exc:  # noqa: BLE001 - any failure means "db down" for this scrape
            log.warning("metrics: database read failed: %s", exc)
            return [self._up(0)]

    def _query(self, now: datetime) -> list[GaugeMetricFamily]:
        with db.connection() as conn:
            conn.execute("SET TRANSACTION READ ONLY")
            conn.execute("SET LOCAL statement_timeout = '2s'")
            latest = (
                conn.cursor(row_factory=dict_row)
                .execute(
                    "SELECT * FROM billing_run WHERE kind = 'daily' ORDER BY run_date DESC LIMIT 1"
                )
                .fetchone()
            )
            queues = {}
            for name in QUEUES:
                queues[name] = present(conn.execute(queue_query(name)).fetchone())
            products = conn.execute(
                "SELECT status::text, count(*) FROM product GROUP BY 1"
            ).fetchall()
            awaiting_funds = present(
                conn.execute(
                    "SELECT count(*) FROM prepaid_command"  # noqa: S608 - fixed SQL fragment
                    " WHERE state = 'pending' AND " + AWAITING_FUNDS
                ).fetchone()
            )
            # the safety net of a missing partition (#282): should stay empty, so cheap
            default_rows = present(
                conn.execute("SELECT count(*) FROM usage_record_default").fetchone()
            )
            # the network feed's latest arrival (#721), one probe per partition's index
            last_usage = present(conn.execute(LAST_USAGE).fetchone())[0]
            worker_connected, worker_statement = present(
                conn.execute(WORKER_QUERY, WORKER_PARAMS).fetchone()
            )
            # the running run's queue: unclaimed plus claimed but not committed (#782)
            accounts_due = present(conn.execute(ACCOUNTS_DUE).fetchone())[0]
            # what the runs left unbilled, over every date, not only the latest run (#877)
            unbilled_failed, unbilled_blocked, unbilled_since = present(
                conn.execute(ACCOUNTS_UNBILLED).fetchone()
            )
            failed_accounts, failed_whole = present(conn.execute(RUNS_FAILED).fetchone())
            # the full prepaid review's queue, counted the same way (#783)
            review_due = present(conn.execute(REVIEW_ACCOUNTS_DUE).fetchone())[0]
            worker_memory = conn.execute(WORKER_MEMORY).fetchall()
            conn.rollback()

        families = []
        tz = ZoneInfo(settings.billing_tz)
        _, body = freshness(
            latest,
            now,
            tz,
            time.fromisoformat(settings.billing_run_at),
        )
        status = GaugeMetricFamily(
            "bss_billing_last_run_status",
            "1 for the current billing freshness status.",
            labels=["status"],
        )
        for name in BILLING_STATUSES:
            status.add_metric([name], 1 if body["status"] == name else 0)
        families.append(status)
        if body["ageSeconds"] is not None:
            age = GaugeMetricFamily(
                "bss_billing_last_run_age_seconds",
                "Seconds since the latest daily run finished (or started).",
            )
            age.add_metric([], body["ageSeconds"])
            families.append(age)

        unbilled = GaugeMetricFamily(
            "bss_billing_accounts_unbilled",
            "Distinct accounts some billing run left unbilled: failed, or blocked behind an"
            " earlier failure. An account can be in both; do not add them up.",
            labels=["reason"],
        )
        unbilled.add_metric(["failed"], unbilled_failed)
        unbilled.add_metric(["blocked"], unbilled_blocked)
        unbilled_age = GaugeMetricFamily(
            "bss_billing_oldest_unbilled_age_seconds",
            "Seconds since 00:00 of the earliest run date an account is still unbilled for;"
            " 0 when there is none.",
        )
        since = datetime.combine(unbilled_since, time(), tzinfo=tz) if unbilled_since else now
        unbilled_age.add_metric([], max(0, now.timestamp() - since.timestamp()))
        runs_failed = GaugeMetricFamily(
            "bss_billing_runs_failed",
            "Daily billing runs that are failed: accounts (some left unbilled, later dates go"
            " on) or run (the whole run; no later date is billed until it succeeds).",
            labels=["kind"],
        )
        runs_failed.add_metric(["accounts"], failed_accounts)
        runs_failed.add_metric(["run"], failed_whole)
        families += [unbilled, unbilled_age, runs_failed]

        pending = GaugeMetricFamily("bss_queue_pending", "Open rows per queue.", labels=["queue"])
        oldest = GaugeMetricFamily(
            "bss_queue_oldest_pending_age_seconds", "Age of the oldest open row.", labels=["queue"]
        )
        failed = GaugeMetricFamily(
            "bss_queue_failed", "Rows that need an operator.", labels=["queue"]
        )
        for name, (count, first, failures) in queues.items():
            pending.add_metric([name], count)
            oldest.add_metric([name], max(0, (now - first).total_seconds()) if first else 0)
            if QUEUES[name][1]:
                failed.add_metric([name], failures)
        families += [pending, oldest, failed]

        waiting = GaugeMetricFamily(
            "bss_prepaid_commands_awaiting_funds",
            "Pending prepaid commands waiting for a top-up after a funding shortfall.",
        )
        waiting.add_metric([], awaiting_funds[0])
        families.append(waiting)

        by_status = GaugeMetricFamily("bss_products", "Products by status.", labels=["status"])
        for name, count in products:
            by_status.add_metric([name], count)
        families.append(by_status)

        unpartitioned = GaugeMetricFamily(
            "bss_usage_record_default_rows",
            "Usage records in the DEFAULT partition (a month without its partition); alert if > 0.",
        )
        unpartitioned.add_metric([], default_rows[0])
        families.append(unpartitioned)

        if last_usage is not None:  # no record yet: no age (nothing has stalled)
            feed = GaugeMetricFamily(
                "bss_usage_last_record_age_seconds",
                "Seconds since the latest usage record arrived from the network feed.",
            )
            feed.add_metric([], max(0, (now - last_usage).total_seconds()))
            families.append(feed)

        connected = GaugeMetricFamily(
            "bss_worker_connected",
            "1 when a billing worker session holds the ownership lock, else 0.",
        )
        connected.add_metric([], 1 if worker_connected else 0)
        running = GaugeMetricFamily(
            "bss_worker_active_statement_seconds",
            "Age of the oldest statement running on a billing worker connection; 0 when idle.",
        )
        running.add_metric([], worker_statement)
        due = GaugeMetricFamily(
            "bss_billing_accounts_due",
            "Accounts of running billing runs not billed yet: queued, or claimed by a"
            " drainer whose transaction is still open.",
        )
        due.add_metric([], accounts_due)
        review = GaugeMetricFamily(
            "bss_review_accounts_due",
            "Prepaid accounts the full review must still evaluate: queued, or claimed by a"
            " drainer whose transaction is still open.",
        )
        review.add_metric([], review_due)
        families += [connected, running, due, review]

        rss = GaugeMetricFamily(
            "bss_worker_memory_rss_bytes",
            "Resident set of each live worker process (role coordinator or pool; host:"
            " its host name), as it last reported it.",
            labels=["role", "host"],
        )
        limit = GaugeMetricFamily(
            "bss_worker_memory_limit_bytes",
            "Memory limit of each live worker process's container; no series without a limit.",
            labels=["role", "host"],
        )
        seen: set[tuple[str, str]] = set()
        for role, host, rss_bytes, limit_bytes in worker_memory:
            if (role, host) in seen:  # two sessions of one host: the latest reading
                continue
            seen.add((role, host))
            rss.add_metric([role, host], rss_bytes)
            if limit_bytes is not None:
                limit.add_metric([role, host], limit_bytes)
        families += [rss, limit]
        return families


DB_COLLECTOR = DbCollector()
REGISTRY = CollectorRegistry()
REGISTRY.register(AppProcesses())
REGISTRY.register(DB_COLLECTOR)

router = APIRouter()
_scrape = threading.Lock()


def render(clock: Clock) -> bytes:
    with _scrape:  # the collector reads the request's clock (tests move it)
        DB_COLLECTOR.clock = clock
        return generate_latest(REGISTRY)


@router.get(METRICS_PATH, include_in_schema=False)
def metrics(clock: Clock = Depends(get_clock)) -> Response:
    return Response(render(clock), media_type=CONTENT_TYPE)

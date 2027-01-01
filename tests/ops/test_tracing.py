"""Tracing of API requests and their SQL (#935, docs/decisions/platform.md, K-13 "Tracing"):
off by default, nothing of a customer in a span, and no request that waits for the collector."""

import asyncio
import json
import logging
import socket
import subprocess
import sys
import time

import anyio
import httpx2
import psycopg
import pytest
from opentelemetry import trace as otel
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from psycopg import sql
from pydantic import ValidationError
from starlette.testclient import TestClient

from app import db, tracing
from app.config import Settings, settings
from tests.collector import collector
from tests.mcpclient import Mcp

CUSTOMERS = "/tmf-api/customer/v5/customer"
INDIVIDUALS = "/tmf-api/partyManagement/v5/individual"
PARENT = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"
SECRET = "test-service-credential"  # the api fixture's BSS_SERVICE_SECRET


@pytest.fixture
def spans(api, migrated_db_url):
    """Every request traced, into memory; the pool made again so that its cursors are ours."""
    db.close(migrated_db_url)
    exporter = InMemorySpanExporter()
    tracing.install("test", SimpleSpanProcessor(exporter), 1.0)
    yield exporter
    tracing.stop()
    db.close(migrated_db_url)


def in_request(work, headers=()):
    """`work()` inside a traced request, without the app."""

    async def app(scope, receive, send):
        work()

    scope = {
        "type": "http",
        "method": "GET",
        "path": "/x",
        "headers": list(headers),
        "state": {"request_id": "r-1"},
    }
    anyio.run(tracing.TracingMiddleware(app), scope, None, None)


def text_of(exporter):
    """Everything the collector would get, as text."""
    return "\n".join(span.to_json() for span in exporter.get_finished_spans())


def by_name(exporter, name):
    return [s for s in exporter.get_finished_spans() if s.name == name]


# --- off ---


def test_without_the_setting_no_exporter_starts_and_the_sdk_is_not_loaded():
    code = (
        "import sys, threading; import app.main; from app import tracing; tracing.start('x');"
        "assert not tracing.enabled();"
        "assert not [m for m in sys.modules if m.startswith(('opentelemetry.sdk',"
        " 'opentelemetry.exporter'))]; assert threading.active_count() == 1"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)  # noqa: S603 - fixed code
    assert done.returncode == 0, done.stderr


def test_while_off_the_pool_has_the_plain_cursor(api, migrated_db_url):
    with db.connection() as conn:
        assert conn.cursor_factory is psycopg.Cursor
    assert tracing.trace_id() is None


@pytest.mark.parametrize(
    "url", ["tempo:4318", "ftp://tempo/v1", "http://", "http://u:p@tempo/v1", "http://tempo/?k=v"]
)
def test_a_url_that_cannot_be_right_or_holds_credentials_fails_startup(url):
    with pytest.raises(ValidationError):
        Settings(bss_tracing_url=url)
    Settings(bss_tracing_url="http://tempo:4318/v1/traces")


# --- what is traced ---


def test_a_request_has_its_wait_and_its_statements(api, spans, capsys):
    answer = api.client.get(f"{CUSTOMERS}?limit=1", headers={"X-Request-Id": "r-42"})
    assert answer.status_code == 200
    (request,) = by_name(spans, f"GET {CUSTOMERS}")
    assert request.parent is None and request.kind is otel.SpanKind.SERVER
    assert dict(request.attributes) == {
        "http.request.method": "GET",
        "http.route": CUSTOMERS,
        "http.response.status_code": 200,
        "bss.request_id": "r-42",
    }
    children = [s for s in spans.get_finished_spans() if s is not request]
    assert {s.parent.span_id for s in children} == {request.context.span_id}
    assert {s.attributes["bss.request_id"] for s in children} == {"r-42"}
    assert by_name(spans, "db.pool.wait")
    statements = [s.attributes["db.query.text"] for s in by_name(spans, "SELECT")]
    assert any("customer" in text and "%" in text for text in statements), statements
    assert all(text for text in statements)  # the pool's own check is none of them


def test_the_log_lines_of_a_traced_request_carry_its_trace(api, spans):
    import io

    from app import logsetup

    stream = io.StringIO()
    logsetup.configure("app", stream)
    try:
        api.client.get(f"{CUSTOMERS}?limit=1")
        tracing.stop()
        api.client.get(f"{CUSTOMERS}?limit=1")
    finally:
        logsetup.configure("app")
    lines = [json.loads(line) for line in stream.getvalue().splitlines()]
    traced, untraced = [line for line in lines if line["logger"] == "app.request"]
    (request,) = by_name(spans, f"GET {CUSTOMERS}")
    assert traced["trace_id"] == f"{request.context.trace_id:032x}"
    assert "trace_id" not in untraced


def test_probes_are_not_traced_and_an_unknown_path_is_not_recorded(api, spans):
    for path in ("/healthz", "/livez", "/metrics"):
        api.client.get(path)
    assert spans.get_finished_spans() == ()
    api.client.request("BREW", "/customers/Ivan-Petrov")
    (span,) = [s for s in spans.get_finished_spans() if s.kind is otel.SpanKind.SERVER]
    assert span.name == "_OTHER unmatched" and "Petrov" not in text_of(spans)


def test_spans_of_other_libraries_do_not_reach_our_exporter(spans):
    with otel.get_tracer("mcp").start_as_current_span("theirs"):
        in_request(lambda: None)
    (ours,) = spans.get_finished_spans()
    assert ours.name == "GET unmatched" and ours.parent is None


# --- nothing of a customer ---


def test_no_value_of_a_request_appears_in_its_spans(api, spans):
    person = {"givenName": "Zebulon", "familyName": "Quackenbush", "@type": "Individual"}
    phone = {"@type": "PhoneContactMedium", "contactType": "mobile", "phoneNumber": "+15550123987"}
    created = api.client.post(INDIVIDUALS, json={**person, "contactMedium": [phone]})
    assert created.status_code == 201, created.text
    for url in (
        f"{INDIVIDUALS}?familyName=Quackenbush",
        f"{INDIVIDUALS}/{created.json()['id']}",
        "/internal/v1/party?q=Quackenbush",
        "/internal/v1/subscriber?q=15550123987",
    ):
        answer = api.client.get(url)
        assert answer.status_code == 200, (url, answer.text)
    api.client.get(
        "/internal/v1/context",
        headers={"Authorization": "Bearer hunter2-token", "X-Bss-Service": "hunter2-secret"},
    )
    found = text_of(spans)
    assert "INSERT" in found and "/individual" in found
    ids = (created.json()["id"], api.client.cookies.get("bss_session") or "no-cookie")
    for value in ("Zebulon", "Quackenbush", "15550123987", "familyName=", "hunter2", *ids):
        assert value not in found, value


@pytest.mark.parametrize("many", [False, True])
def test_a_failed_statement_records_its_type_and_sqlstate_alone(api, spans, many):
    """PostgreSQL's message quotes the values: the SDK would copy it."""

    def work():
        with db.connection() as conn:
            conn.execute("CREATE TEMP TABLE t (phone text UNIQUE CHECK (phone <> 'x'))")
            query = "INSERT INTO t VALUES (%s)"
            values = [("+15550123987",), ("+15550123987",)]
            with conn.cursor() as cur:
                if many:
                    cur.executemany(query, values)
                for row in values:
                    cur.execute(query, row)

    with pytest.raises(psycopg.errors.UniqueViolation) as raised:
        in_request(work)
    assert "+15550123987" in str(raised.value)  # what must not get out
    found = text_of(spans)
    assert "15550123987" not in found
    failed = by_name(spans, "INSERT")[-1]
    assert failed.attributes["error.type"] == "UniqueViolation"
    assert failed.attributes["db.response.status_code"] == "23505"
    assert failed.status.status_code is otel.StatusCode.ERROR
    assert failed.status.description is None and failed.events == ()
    request = by_name(spans, "GET unmatched")[0]
    assert request.attributes["http.response.status_code"] == 500 and request.events == ()


def test_a_value_composed_into_a_statement_is_replaced(api, spans):
    query = sql.SQL(
        "SELECT {c} FROM (VALUES ({v}, {n})) AS t(a, b) WHERE a = {p} OR {nested}"
    ).format(
        c=sql.Identifier("a"),
        v=sql.Literal("+15550123987"),
        n="Quackenbush",  # wrapped in a Literal by format
        p=sql.Placeholder("p"),
        nested=sql.SQL(" OR ").join([sql.SQL("b = {}").format("Quackenbush")] * 2),
    )

    def work():
        with db.connection() as conn:
            assert conn.execute(query, {"p": "+15550123987"}).fetchall() == [("+15550123987",)]
            with conn.cursor(name="c") as cur:
                cur.execute(query, {"p": "+15550123987"})

    in_request(work)
    texts = [s.attributes["db.query.text"] for s in by_name(spans, "SELECT")]
    expected = 'SELECT "a" FROM (VALUES (?, ?)) AS t(a, b) WHERE a = %(p)s OR b = ? OR b = ?'
    assert texts == [expected, expected]
    assert tracing.statement_text(object()) == "?"
    assert tracing.statement_text(b"SELECT 1") == "SELECT 1"


def test_a_long_statement_is_cut(spans):
    in_request(lambda: tracing._statement("SELECT " + "x" * 10_000).__enter__())
    with tracing.child("outside a request"):
        pass
    assert all(
        len(s.attributes.get("db.query.text", "")) <= 4096 for s in spans.get_finished_spans()
    )


# --- who decides the sampling ---


@pytest.mark.parametrize(
    "headers",
    [
        [(b"traceparent", PARENT.encode())],
        [(b"traceparent", PARENT.encode()), (b"x-bss-service", b"wrong")],
        [(b"traceparent", PARENT.encode()), (b"x-bss-service", b"")],
        [(b"traceparent", b"nonsense"), (b"x-bss-service", SECRET.encode())],
    ],
)
def test_a_traceparent_without_the_service_secret_is_ignored(spans, headers):
    in_request(lambda: None, headers)
    (span,) = spans.get_finished_spans()
    assert span.parent is None and f"{span.context.trace_id:032x}" != PARENT.split("-")[1]


def test_without_a_service_secret_no_traceparent_is_trusted(spans, monkeypatch):
    monkeypatch.setattr(settings, "bss_service_secret", "")
    in_request(lambda: None, [(b"traceparent", PARENT.encode()), (b"x-bss-service", b"")])
    assert spans.get_finished_spans()[0].parent is None


def test_the_connectors_trace_is_continued_and_its_decision_kept(spans):
    trusted = (b"x-bss-service", SECRET.encode())
    in_request(lambda: None, [(b"traceparent", PARENT.encode()), trusted])
    (span,) = spans.get_finished_spans()
    assert f"{span.context.trace_id:032x}" == PARENT.split("-")[1]
    assert f"{span.parent.span_id:016x}" == PARENT.split("-")[2]
    spans.clear()
    unsampled = PARENT[:-2] + "00"
    in_request(lambda: None, [(b"traceparent", unsampled.encode()), trusted])
    assert spans.get_finished_spans() == ()


def test_the_share_of_the_requests_that_is_traced(migrated_db_url):
    for share, least, most in ((0.0, 0, 0), (0.1, 50, 160), (1.0, 1000, 1000)):
        exporter = InMemorySpanExporter()
        tracing.install("test", SimpleSpanProcessor(exporter), share)
        try:
            for _ in range(1000):
                in_request(lambda: None)
        finally:
            tracing.stop()
        assert least <= len(exporter.get_finished_spans()) <= most


# --- the collector ---


@pytest.fixture
def configured(api, migrated_db_url, monkeypatch):
    def configure(port):
        monkeypatch.setattr(settings, "bss_tracing_url", f"http://127.0.0.1:{port}/v1/traces")
        monkeypatch.setattr(settings, "bss_tracing_sample", 1.0)
        level = logging.getLogger("opentelemetry").level
        db.close(migrated_db_url)
        tracing.start("bss-api")
        cleanup.append(lambda: logging.getLogger("opentelemetry").setLevel(level))

    cleanup = [lambda: db.close(migrated_db_url), tracing.stop]
    yield configure
    for undo in reversed(cleanup):
        undo()


def test_the_spans_reach_the_collector(api, configured):
    with collector() as kept:
        configured(int(kept.url.split(":")[2].split("/")[0]))
        api.client.get(f"{CUSTOMERS}?limit=1")
        tracing.stop()  # sends what is left
    names = [span.name for span in kept.spans()]
    assert f"GET {CUSTOMERS}" in names and "SELECT" in names and "db.pool.wait" in names
    assert b"bss-api" in b"".join(kept.bodies)


@pytest.mark.parametrize("answering", [False, True], ids=["refused", "silent"])
def test_a_dead_collector_neither_fails_nor_blocks_a_request(api, configured, answering):
    """Nobody listens, or somebody who never answers; the queue stays bounded either way."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        if answering:
            sock.listen(1)
        configured(sock.getsockname()[1])
        processor = tracing._provider._active_span_processor._span_processors[0]
        queue = processor._batch_processor._queue
        for _ in range(tracing.QUEUE_SIZE * 2 + tracing.BATCH_SIZE):
            in_request(lambda: None)
        assert len(queue) <= queue.maxlen == tracing.QUEUE_SIZE
        started = time.perf_counter()
        for _ in range(5):
            assert api.client.get(f"{CUSTOMERS}?limit=1").status_code == 200
        assert time.perf_counter() - started < tracing.EXPORT_TIMEOUT
        started = time.perf_counter()
        tracing.stop()
        assert time.perf_counter() - started < tracing.STOP_TIMEOUT + 1


# --- a trace of its own: tool calls and the worker (#936) ---


@pytest.fixture
def connector(api, spans, mcp_settings):
    """The MCP connector before the app, each in a context of its own as in two processes."""
    from app.main import app
    from bss_mcp.clock import FixedClock
    from bss_mcp.server import build_app
    from bss_mcp.store import Store

    class Apart(httpx2.ASGITransport):
        async def handle_async_request(self, request):
            return await asyncio.create_task(super().handle_async_request(request))

    clock = FixedClock()
    store = Store(mcp_settings.mcp_store, clock)
    mcp_app = build_app(mcp_settings, clock=clock, store=store, transport=Apart(app=app))
    with TestClient(mcp_app, base_url="https://mcp.test") as client:
        spans.clear()
        yield Mcp(client, store, clock)


def test_one_trace_from_a_tool_call_to_its_sql(connector, spans):
    token = connector.token("demo", "read")
    failed, _ = connector.result(token, "list_customers", {"limit": 1})
    assert not failed
    (tool,) = by_name(spans, "tool list_customers")
    (request,) = by_name(spans, f"GET {CUSTOMERS}")
    assert tool.parent is None and tool.kind is otel.SpanKind.SERVER
    assert request.parent.span_id == tool.context.span_id
    assert tool.attributes["bss.outcome"] == 200
    assert tool.attributes["bss.request_id"] == request.attributes["bss.request_id"]
    statements = by_name(spans, "SELECT")
    assert request.context.span_id in {s.parent.span_id for s in statements}
    assert {s.context.trace_id for s in spans.get_finished_spans()} == {tool.context.trace_id}


def test_no_value_of_a_tool_call_appears_in_its_spans(connector, spans):
    token = connector.token("demo", "write")
    person = {"givenName": "Zebulon", "familyName": "Quackenbush"}
    failed, made = connector.result(token, "create_individual", {"body": person})
    assert not failed, made
    connector.result(token, "search_parties", {"q": "Quackenbush"})
    connector.result(token, "get_individual", {"individual_id": "not-a-uuid-Zebulon"})
    connector.result(token, "Quackenbush", {})  # a tool's name is the caller's text
    found = text_of(spans)
    assert "tool create_individual" in found and "tool unknown" in found
    for value in ("Zebulon", "Quackenbush", made["body"]["id"], token):
        assert value not in found, value


def test_a_tool_call_does_not_wait_for_a_silent_collector(mcp, configured):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        configured(sock.getsockname()[1])
        token = mcp.token("demo", "read")
        started = time.perf_counter()
        for _ in range(5):
            failed, _ = mcp.result(token, "list_customers", {"limit": 1})
            assert not failed
        assert time.perf_counter() - started < tracing.EXPORT_TIMEOUT
        tracing.stop()


def test_a_call_that_is_not_sampled_tells_the_app_so(api, mcp_settings, spans):
    tracing.stop()
    exporter = InMemorySpanExporter()
    tracing.install("test", SimpleSpanProcessor(exporter), 0.0)
    with tracing.root("tool x"):
        assert tracing.trace_id() is None
        header = tracing.traceparent()
    assert int(header[-2:], 16) & 1 == 0  # the sampled bit
    assert tracing.traceparent() is None
    tracing.stop()
    tracing.install("test", SimpleSpanProcessor(exporter), 1.0)
    in_request(
        lambda: None, [(b"traceparent", header.encode()), (b"x-bss-service", SECRET.encode())]
    )
    assert exporter.get_finished_spans() == ()


def test_a_trace_inside_another_is_its_own_and_the_outer_goes_on(spans):
    with tracing.root("wake-up"):
        outer = tracing.trace_id()
        with pytest.raises(ValueError, match="secret"), tracing.root("account"):
            assert tracing.trace_id() != outer
            raise ValueError("a secret of a customer")
        assert tracing.trace_id() == outer
        with tracing.child("after"):
            pass
    (account,) = by_name(spans, "account")
    assert account.parent is None and account.attributes["error.type"] == "ValueError"
    (after,), (wake,) = by_name(spans, "after"), by_name(spans, "wake-up")
    assert after.context.trace_id == wake.context.trace_id
    assert "secret" not in text_of(spans)


def test_one_trace_has_a_bounded_number_of_spans(spans):
    with tracing.root("wake-up"):
        for _ in range(tracing.MAX_CHILDREN + 7):
            with tracing.child("SELECT"):
                pass
    assert len(by_name(spans, "SELECT")) == tracing.MAX_CHILDREN
    assert by_name(spans, "wake-up")[0].attributes["bss.spans_left_out"] == 7

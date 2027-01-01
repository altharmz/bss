"""Distributed tracing (#935, #936, docs/decisions/platform.md "Tracing"): spans of an API
request, its wait for a pooled connection and its SQL statements, of an MCP tool call, of a
worker's wake-up and of each account it bills or reviews, sent to an OpenTelemetry collector.

Off until `BSS_TRACING_URL` is set: then `start` (each process's beginning) makes a tracer
provider of our own. It is never the global one, so spans of other libraries cannot reach our
collector.

What a span may hold is decided here and nowhere else: the method, the route template, the
status, the request id, a statement's text with its placeholders, an exception's type and
SQLSTATE, a tool's name, a run's date. Never a parameter, a composed value, a query string,
a body, a header or an exception's message (PostgreSQL's quote the row). So the SDK's own
recording of exceptions, which copies the message, is not used.

What is not sampled has no span at all and costs one lookup per statement.
"""

import hmac
import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

import psycopg
from opentelemetry.context import Context
from opentelemetry.trace import Span, SpanKind, Status, StatusCode, Tracer, set_span_in_context
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from psycopg import sql
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import settings

UNTRACED_PATHS = {"/metrics", "/livez", "/healthz"}
METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}
# Bounds: a dead collector costs at most this many spans of memory, and no request waits
QUEUE_SIZE = 2048
BATCH_SIZE = 512
BATCH_DELAY_MS = 5000
EXPORT_TIMEOUT = 3.0  # seconds for one batch, retries included
STOP_TIMEOUT = 2.0  # seconds a stopping process gives the last batch
MAX_TEXT = 4096  # characters of one attribute: the longest statements are cut
MAX_CHILDREN = 500  # spans inside one: a long wake-up must not become one huge trace

log = logging.getLogger("app.tracing")


@dataclass
class Active:
    """The sampled work being done: its span, and what its child spans are made with."""

    tracer: Tracer
    span: Span
    context: Context
    request_id: str
    children: int = 0  # started, and those beyond MAX_CHILDREN that were not


_provider: Any = None
_tracer: Tracer | None = None
_active: ContextVar[Active | None] = ContextVar("trace", default=None)
# what a call to the API says of the trace; set for an unsampled one too, so the API keeps
# the decision instead of making its own
_traceparent: ContextVar[str | None] = ContextVar("traceparent", default=None)


# --- start and stop ------------------------------------------------------------------------


def start(service: str) -> None:
    """Trace this process when a collector is configured; otherwise load nothing."""
    if not settings.bss_tracing_url:
        return
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    # one line per batch that failed; the SDK's retries and drops are below that
    logging.getLogger("opentelemetry").setLevel(logging.ERROR)
    exporter = OTLPSpanExporter(endpoint=settings.bss_tracing_url, timeout=EXPORT_TIMEOUT)
    processor = BatchSpanProcessor(
        exporter,
        max_queue_size=QUEUE_SIZE,
        schedule_delay_millis=BATCH_DELAY_MS,
        max_export_batch_size=BATCH_SIZE,
    )
    install(service, processor, settings.bss_tracing_sample)
    log.info("tracing %.0f %% of the requests", settings.bss_tracing_sample * 100)


def install(service: str, processor: Any, share: float) -> None:
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import SpanLimits, TracerProvider
    from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased

    global _provider, _tracer
    _provider = TracerProvider(
        # a caller's decision holds (only a trusted one is read, `_parent`), else the share
        sampler=ParentBased(TraceIdRatioBased(share)),
        resource=Resource({"service.name": service, "service.version": settings.build}),
        shutdown_on_exit=False,  # `stop` does, within a bound
        span_limits=SpanLimits(max_span_attribute_length=MAX_TEXT),
    )
    _provider.add_span_processor(processor)
    _tracer = _provider.get_tracer("bss")


def stop() -> None:
    """Send what is left, for at most STOP_TIMEOUT: the SDK alone waits up to 30 s."""
    global _provider, _tracer
    provider, _provider, _tracer = _provider, None, None
    if provider is not None:
        thread = threading.Thread(target=provider.shutdown, name="tracing-stop", daemon=True)
        thread.start()
        thread.join(STOP_TIMEOUT)


def enabled() -> bool:
    return _tracer is not None


def trace_id() -> str | None:
    """The trace of the current work, for its log lines; None when it is not sampled."""
    active = _active.get()
    return None if active is None else f"{active.span.get_span_context().trace_id:032x}"


def traceparent() -> str | None:
    """The header for a call to the API; None outside a `root` and while tracing is off."""
    return _traceparent.get()


# --- spans ---------------------------------------------------------------------------------


def _failed(span: Span, exc: BaseException) -> None:
    """The exception's type and SQLSTATE: its message can hold customer data."""
    span.set_attribute("error.type", type(exc).__qualname__)
    sqlstate = getattr(exc, "sqlstate", None)
    if sqlstate:
        span.set_attribute("db.response.status_code", sqlstate)
    span.set_status(Status(StatusCode.ERROR))


@contextmanager
def root(
    name: str,
    attributes: dict[str, str] | None = None,
    *,
    kind: SpanKind = SpanKind.INTERNAL,
) -> Iterator[None]:
    """A trace of its own for one piece of work, sampled by itself: inside another one too (an
    account of a wake-up), which goes on after it."""
    tracer = _tracer
    if tracer is None:
        yield
        return
    from app.logsetup import request_id as current  # which imports this module

    request_id = current.get() or ""
    span = tracer.start_span(name, context=Context(), kind=kind, attributes=attributes)
    context = span.get_span_context()
    active = None
    if span.is_recording():
        if request_id:
            span.set_attribute("bss.request_id", request_id)
        active = Active(tracer, span, set_span_in_context(span, Context()), request_id)
    sent = f"00-{context.trace_id:032x}-{context.span_id:016x}-{int(context.trace_flags):02x}"
    outer, outer_sent = _active.set(active), _traceparent.set(sent)
    try:
        yield
    except BaseException as exc:
        _failed(span, exc)
        raise
    finally:
        _end(span, active)
        _active.reset(outer)
        _traceparent.reset(outer_sent)


def _end(span: Span, active: Active | None) -> None:
    if active is not None and active.children > MAX_CHILDREN:
        span.set_attribute("bss.spans_left_out", active.children - MAX_CHILDREN)
    span.end()


def note(name: str, value: str | int, *, error: bool = False) -> None:
    """An attribute of the current trace's first span: a word or a code of ours, never data."""
    active = _active.get()
    if active is not None:
        active.span.set_attribute(name, value)
        if error:
            active.span.set_status(Status(StatusCode.ERROR))


@contextmanager
def child(name: str, attributes: dict[str, str] | None = None) -> Iterator[None]:
    """A span inside the current one; nothing when that is not sampled or has enough."""
    active = _active.get()
    if active is None:
        yield
        return
    active.children += 1
    if active.children > MAX_CHILDREN:
        yield
        return
    span = active.tracer.start_span(
        name,
        context=active.context,
        kind=SpanKind.CLIENT,
        attributes={
            **({"bss.request_id": active.request_id} if active.request_id else {}),
            **(attributes or {}),
        },
    )
    try:
        yield
    except BaseException as exc:
        _failed(span, exc)
        raise
    finally:
        span.end()


@contextmanager
def pool_wait() -> Iterator[None]:
    """The wait for a pooled connection, without the pool's own check of it as a statement."""
    with child("db.pool.wait"):
        token = _active.set(None)
        try:
            yield
        finally:
            _active.reset(token)


def _parent(scope: Scope) -> Context:
    """The caller's trace when the MCP connector sent the request (its service secret says so),
    else an empty one: anyone else could choose what is sampled and join traces at will."""
    headers = {
        key: value
        for key, value in scope.get("headers", [])
        if key in (b"traceparent", b"x-bss-service")
    }
    secret = settings.bss_service_secret.encode()
    if not secret or not hmac.compare_digest(headers.get(b"x-bss-service", b""), secret):
        return Context()
    carrier = {"traceparent": headers.get(b"traceparent", b"").decode("latin-1")}
    return TraceContextTextMapPropagator().extract(carrier, context=Context())


class TracingMiddleware:
    """Pure ASGI, just inside the request log (which has made the request id, and whose line
    carries the trace id: both run in the request's one task)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        tracer = _tracer
        if tracer is None or scope["type"] != "http" or scope["path"] in UNTRACED_PATHS:
            await self.app(scope, receive, send)
            return
        span = tracer.start_span("request", context=_parent(scope), kind=SpanKind.SERVER)
        if not span.is_recording():
            await self.app(scope, receive, send)
            return
        request_id = str(scope.get("state", {}).get("request_id", ""))
        active = Active(tracer, span, set_span_in_context(span, Context()), request_id)
        _active.set(active)
        status = {"code": 500}  # an exception before the response start is a 500

        async def capture(message: Message) -> None:
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, capture)
        except BaseException as exc:
            _failed(span, exc)
            raise
        finally:
            method = scope["method"] if scope["method"] in METHODS else "_OTHER"
            route = getattr(scope.get("route"), "path", None) or "unmatched"
            span.update_name(f"{method} {route}")
            span.set_attributes(
                {
                    "http.request.method": method,
                    "http.route": route,
                    "http.response.status_code": status["code"],
                    "bss.request_id": request_id,
                }
            )
            if status["code"] >= 500:
                span.set_status(Status(StatusCode.ERROR))
            _end(span, active)


# --- SQL -----------------------------------------------------------------------------------


def statement_text(query: Any) -> str:
    """The statement as written, placeholders included. A value composed into it
    (`sql.Literal`, and anything else that is not known to be text of ours) becomes `?`."""
    if isinstance(query, str):
        return query
    if isinstance(query, bytes):
        return query.decode("utf-8", "replace")
    if isinstance(query, sql.Composed):
        return "".join(statement_text(part) for part in query)
    if isinstance(query, (sql.SQL, sql.Identifier, sql.Placeholder)):
        return query.as_string(None)
    return "?"


def _statement(query: Any) -> Any:
    text = " ".join(statement_text(query).split())
    return child(
        text.split(" ", 1)[0].upper()[:20] or "SQL",
        {"db.system.name": "postgresql", "db.query.text": text},
    )


class TracedCursor(psycopg.Cursor[Any]):
    """Every statement of the app's pool (app/db.py) and of the worker's connection
    (app/worker/db.py) runs through one of these two."""

    def execute(self, query: Any, params: Any = None, **kwargs: Any) -> Any:
        if _active.get() is None:
            return super().execute(query, params, **kwargs)
        with _statement(query):
            return super().execute(query, params, **kwargs)

    def executemany(self, query: Any, params_seq: Any, **kwargs: Any) -> None:
        if _active.get() is None:
            super().executemany(query, params_seq, **kwargs)
            return
        with _statement(query):
            super().executemany(query, params_seq, **kwargs)


class TracedServerCursor(psycopg.ServerCursor[Any]):
    """A named cursor: the span is its DECLARE, not the fetches."""

    def execute(self, query: Any, params: Any = None, **kwargs: Any) -> Any:
        if _active.get() is None:
            return super().execute(query, params, **kwargs)
        with _statement(query):
            return super().execute(query, params, **kwargs)


def trace_connection(conn: psycopg.Connection) -> None:
    """Called for each new connection; changes nothing while tracing is off."""
    if enabled():
        conn.cursor_factory = TracedCursor
        conn.server_cursor_factory = TracedServerCursor

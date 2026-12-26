"""TMF630 error bodies. Every non-2xx response of the service has this shape - including
FastAPI's own validation errors, unknown routes and unhandled exceptions."""

import logging
from http import HTTPStatus

import psycopg
import psycopg_pool
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from pydantic_core import ErrorDetails
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.tmfjson import TmfJSONResponse
from app.config import settings

log = logging.getLogger("app.api")


# SQLSTATEs of a lost or refused connection: class 08 (connection exception) and the
# server shutting down or not yet accepting (57P01 to 57P03)
CONNECTION_STATES = ("57P01", "57P02", "57P03")
DATABASE_RETRY_AFTER = "5"


def database_unavailable(exc: Exception) -> bool:
    """Whether `exc` means the database could not be reached: the pool gave no connection
    in time, or the connection failed or was lost (no SQLSTATE: it never got an answer)."""
    if isinstance(exc, psycopg_pool.PoolTimeout):
        return True
    if not isinstance(exc, psycopg.OperationalError):
        return False
    state = exc.sqlstate
    return state is None or state.startswith("08") or state in CONNECTION_STATES


class TmfError(Exception):
    def __init__(
        self,
        status: int,
        message: str,
        *,
        headers: dict[str, str] | None = None,
        code: str | None = None,
    ):
        super().__init__(message)
        self.code = code  # machine-readable; replaces the status in the body's `code`
        self.status = status
        self.message = message
        self.headers = headers


def bad_request(message: str) -> TmfError:
    return TmfError(400, message)


def not_found(resource: str, resource_id: str) -> TmfError:
    return TmfError(404, f"{resource} {resource_id} not found")


def conflict(message: str) -> TmfError:
    return TmfError(409, message)


def unprocessable(message: str) -> TmfError:
    return TmfError(422, message)


def error_response(
    status: int,
    message: str,
    headers: dict[str, str] | None = None,
    code: str | None = None,
    reason: str | None = None,
) -> TmfJSONResponse:
    body = {
        "@type": "Error",
        "code": code or str(status),
        "reason": reason or HTTPStatus(status).phrase,
        "message": message,
        "status": str(status),
    }
    return TmfJSONResponse(body, status_code=status, headers=headers)


# (where, message, unknown): one problem of a request body
Problem = tuple[str, str, bool]


def validation_problems(errors: list[ErrorDetails]) -> list[Problem]:
    problems = []
    for err in errors:
        loc = ".".join(str(p) for p in err["loc"] if p != "body")
        if err["type"] == "extra_forbidden":
            problems.append((loc, "unknown attribute", True))
        else:
            problems.append((loc, err["msg"], False))
    return problems


def _describe(problems: list[Problem]) -> tuple[int, str]:
    status = 400 if all(unknown for _, _, unknown in problems) else 422
    return status, "; ".join(f"{loc}: {msg}" if loc else msg for loc, msg, _ in problems)


def problems_error(problems: list[Problem]) -> TmfError:
    """One error for every problem: 400 when all are unknown attributes, else 422."""
    return TmfError(*_describe(problems))


def validation_error(exc: ValidationError) -> TmfError:
    return problems_error(validation_problems(exc.errors(include_url=False, include_context=False)))


def install(app: FastAPI) -> None:
    @app.exception_handler(TmfError)
    def _tmf(request: Request, exc: TmfError) -> TmfJSONResponse:
        return error_response(exc.status, exc.message, exc.headers, exc.code)

    @app.exception_handler(StarletteHTTPException)
    def _http(request: Request, exc: StarletteHTTPException) -> TmfJSONResponse:
        if exc.status_code == 404:
            message = f"no resource at {request.url.path}"
        elif exc.status_code == 405:
            message = f"{request.method} is not supported on {request.url.path}"
        else:
            message = str(exc.detail)
        return error_response(exc.status_code, message, dict(exc.headers or {}))

    @app.exception_handler(RequestValidationError)
    def _request_validation(request: Request, exc: RequestValidationError) -> TmfJSONResponse:
        # path and query parameters FastAPI parsed itself; bodies are validated in handlers
        parts = [f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()]
        return error_response(400, "; ".join(parts))

    @app.exception_handler(psycopg.errors.ProgramLimitExceeded)
    @app.exception_handler(psycopg.errors.NumericValueOutOfRange)
    def _database_limit(request: Request, exc: psycopg.Error) -> TmfJSONResponse:
        route = getattr(request.scope.get("route"), "path", None) or "unmatched"
        log.warning("database limit %s on %s (route %s)", type(exc).__name__, request.method, route)
        return error_response(400, "a value exceeds the database limit")

    @app.exception_handler(psycopg.errors.QueryCanceled)
    def _statement_timeout(request: Request, exc: psycopg.errors.QueryCanceled) -> TmfJSONResponse:
        # postgres cancelled a statement at DB_STATEMENT_TIMEOUT_MS (#679); the transaction
        # was rolled back and the connection is back in the pool. Answered inside the
        # middleware, so the request log and X-Request-Id carry it like any other response.
        from app import metrics  # here: app.metrics imports app.api, which imports this

        route = getattr(request.scope.get("route"), "path", None) or "unmatched"
        log.warning(
            "statement timeout on %s %s (route %s): %s",
            request.method,
            request.url.path,
            route,
            str(exc).strip(),
        )
        metrics.STATEMENT_TIMEOUT.labels(route).inc()
        return error_response(
            503,
            f"the request ran a database statement longer than {settings.db_statement_timeout_ms}"
            " ms and was cancelled; nothing was changed. Narrow the request or retry later",
            code="statementTimeout",
            reason="Request took too long",
        )

    @app.exception_handler(psycopg.OperationalError)
    @app.exception_handler(psycopg_pool.PoolTimeout)
    def _database_unavailable(request: Request, exc: Exception) -> TmfJSONResponse:
        # The database cannot be reached: no connection within DB_CONNECT_TIMEOUT, or one
        # broken under the request (a failover, a cut network, #790). 503 with Retry-After,
        # as the api's readiness answers then; other operational errors stay 500.
        if not database_unavailable(exc):
            return _unhandled(request, exc)
        route = getattr(request.scope.get("route"), "path", None) or "unmatched"
        log.warning(
            "database unavailable on %s %s (route %s): %s",
            request.method,
            request.url.path,
            route,
            type(exc).__name__,
        )
        return error_response(
            503,
            "the database is unavailable; retry later",
            {"Retry-After": DATABASE_RETRY_AFTER},
            code="databaseUnavailable",
        )

    @app.exception_handler(Exception)
    def _unhandled(request: Request, exc: Exception) -> TmfJSONResponse:
        # exc_info explicitly: Starlette calls a sync handler in a threadpool thread, where
        # sys.exc_info() is empty and log.exception() alone logs "NoneType: None"
        log.error("unhandled error on %s %s", request.method, request.url.path, exc_info=exc)
        rid = request.scope.get("state", {}).get("request_id")
        # this response bypasses the request middleware (Starlette sends it from outside)
        return error_response(500, "internal error", {"X-Request-Id": rid} if rid else None)

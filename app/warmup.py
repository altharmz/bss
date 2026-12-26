"""What an app process builds before it takes its first request (#825; docs/decisions/infra.md,
"Warm start").

Two things were built lazily, by the first requests that needed them, and made a new
process answer in seconds until it had them: FastAPI's context of every included route
(about a second, on the event loop), and the vendored TMF specs (`specschema.schemas`,
about three seconds of CPU for all of them, several threads parsing the same file at once).
Requests kept arriving meanwhile and met the in-flight bound (app/overload.py) as 503s. A
readiness probe does not warm a pod of several processes: it reaches one of them.

The lifespan calls `run` before uvicorn accepts a connection in this process, so a process
that is not warm never holds a request."""

import logging
import time

from fastapi import FastAPI

from app.api import specschema

log = logging.getLogger("app.warmup")


def routes(app: FastAPI) -> None:
    """Every route of every included router, built by matching a path none of them has."""
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/-/warmup",
        "root_path": "",
        "headers": [],
        "query_string": b"",
    }
    for route in app.router.routes:
        route.matches(scope)


def specs() -> None:
    for api in specschema.SPEC_FILES:
        specschema.schemas(api)


def run(app: FastAPI) -> None:
    started = time.perf_counter()
    routes(app)
    specs()
    log.info("warm in %.1f s", time.perf_counter() - started)

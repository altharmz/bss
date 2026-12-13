"""Bound request bytes before buffering, including requests without Content-Length."""

from starlette.datastructures import Headers
from starlette.routing import Match
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api import catalog_jobs
from app.api.errors import TmfError, error_response
from app.config import settings
from app.internal import wholesale
from app.routes import routes


def body_limit(scope: Scope) -> tuple[int, str]:
    limit = settings.bss_max_body_bytes
    if scope["method"] == "POST":
        if scope["path"] == wholesale.BASE + "/invoice":
            limit = wholesale.MAX_BYTES
            return limit, f"the invoice file is larger than {limit // (1024 * 1024)} MB"
        if scope["path"] == catalog_jobs.BASE + "/importJob":
            # Base64 rounds up to groups of four. Leave 4 KiB for the job envelope.
            limit = 4 * ((catalog_jobs.MAX_DOCUMENT_BYTES + 2) // 3) + 4096
    return limit, f"the request body exceeds {limit} bytes"


class BodyLimitMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        limit, message = body_limit(scope)
        declared = Headers(scope=scope).get("content-length")
        # Compare decimal digits directly so an arbitrarily long header cannot
        # exceed Python's integer conversion limit.
        digits = (declared or "").lstrip("0")
        if digits.isdecimal() and (len(digits), digits) > (len(str(limit)), str(limit)):
            # Only early rejections need a separate lookup for the log and metric label.
            for route, _ in routes(scope["app"]):
                if route.matches(scope)[0] == Match.FULL:
                    scope["route"] = route
                    break
            await error_response(413, message, code="bodyTooLarge")(scope, receive, send)
            return

        # Let authentication finish before the first read. The usual TMF exception
        # handler handles overflow while a dependency reads the body.
        remaining = limit

        async def bounded_receive() -> Message:
            nonlocal remaining
            event = await receive()
            remaining -= len(event.get("body", b""))
            if remaining < 0:
                raise TmfError(413, message, code="bodyTooLarge")
            return event

        await self.app(scope, bounded_receive, send)

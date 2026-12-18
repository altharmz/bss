"""The database schema against the code's migrations (issue #722; docs/decisions/infra.md,
"Schema version check").

The image carries `alembic/`, so the code knows its head revision. A database **behind** it
(a start after a failed or timed-out migration, a restored older dump) would answer 500s on
missing columns: the worker refuses to run (exit 2) and the app answers 503 until the
migration has run. A database **ahead** of it is the deploy window (the new release's
migration ran, the old release still serves) or a downgrade that did not finish: a warning
only. Migrations are linear, so any revision the code knows other than its head is behind,
and one it does not know is ahead. BSS_SCHEMA_CHECK=off turns the check off.
"""

import logging
import threading
import time
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Literal

import anyio
import psycopg
from alembic.script import ScriptDirectory
from alembic.util import CommandError
from starlette.types import ASGIApp, Receive, Scope, Send

from app import db
from app.api.errors import error_response
from app.config import settings

log = logging.getLogger("app.schema")

SCRIPTS = Path(__file__).resolve().parents[1] / "alembic"
# while behind (or unread), the app reads the version again at most this often
RECHECK_SECONDS = 10.0

Status = Literal["current", "behind", "ahead", "off"]


@dataclass(frozen=True)
class Schema:
    status: Status
    database: str | None  # the database's revision; None = no alembic_version row
    code: str

    def describe(self) -> str:
        where = {"current": "at", "behind": "behind", "ahead": "ahead of"}.get(self.status, "?")
        return f"schema {self.database or 'none'} is {where} the code's {self.code}"


@cache
def _scripts() -> ScriptDirectory:
    return ScriptDirectory(str(SCRIPTS))


def code_head() -> str:
    head = _scripts().get_current_head()
    assert head is not None, "alembic/versions has no head"
    return head


def database_revision(conn: psycopg.Connection) -> str | None:
    exists = conn.execute("SELECT to_regclass('alembic_version') IS NOT NULL").fetchone()
    if not exists or not exists[0]:
        return None
    row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
    return row[0] if row else None


def compare(database: str | None, code: str | None = None) -> Schema:
    code = code or code_head()
    if database == code:
        return Schema("current", database, code)
    if database is None:
        return Schema("behind", database, code)
    try:
        known = _scripts().get_revision(database) is not None
    except CommandError:  # a revision this code has no script for: a later release's
        known = False
    return Schema("behind" if known else "ahead", database, code)


def check(conn: psycopg.Connection) -> Schema:
    """The database's schema against the code; logs ahead (warning) and behind (error)."""
    if settings.bss_schema_check == "off":
        return Schema("off", None, "")
    schema = compare(database_revision(conn))
    if schema.status == "ahead":
        log.warning("%s: an older release runs against a newer schema", schema.describe())
    elif schema.status == "behind":
        log.error("%s: run the migration", schema.describe())
    return schema


class Gate:
    """The app's reading of the schema: read at startup, then again (at most every
    RECHECK_SECONDS) while it is behind or could not be read, so the app serves once the
    migration has run, without a restart. Current, ahead and off are final for the process."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.schema: Schema | None = None
        self._read_at = float("-inf")

    def reset(self) -> None:
        with self._lock:
            self.schema = None
            self._read_at = float("-inf")

    def stale(self) -> bool:
        if self.schema is not None and self.schema.status != "behind":
            return False
        return time.monotonic() - self._read_at >= RECHECK_SECONDS

    def refresh(self) -> Schema | None:
        """Read the version again if due; None while the database cannot be read."""
        with self._lock:
            if not self.stale():
                return self.schema
            self._read_at = time.monotonic()
            try:
                with db.connection() as conn:
                    self.schema = check(conn)
            except Exception as exc:  # noqa: BLE001 - unreadable: /healthz reports the database
                log.warning("schema version: database unreadable: %s", exc)
                self.schema = None
            return self.schema

    def behind(self) -> bool:
        return self.schema is not None and self.schema.status == "behind"


GATE = Gate()


UNGATED = {"/healthz", "/livez"}
MESSAGE = "the database schema is older than this release; the migration has not run"


class SchemaGateMiddleware:
    """Pure ASGI: every route but /healthz (which reports the reason itself) and /livez
    (the process alone, no database) answers 503
    `schemaBehind` while the database is behind. The version is read again off the event
    loop, at most every RECHECK_SECONDS; a current schema costs one attribute read."""

    def __init__(self, app: ASGIApp, gate: Gate = GATE) -> None:
        self.app = app
        self.gate = gate

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] not in UNGATED:
            if self.gate.stale():
                await anyio.to_thread.run_sync(self.gate.refresh)
            if self.gate.behind():
                await error_response(503, MESSAGE, code="schemaBehind")(scope, receive, send)
                return
        await self.app(scope, receive, send)

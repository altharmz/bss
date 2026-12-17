"""The connector's own state: SQLite on the mcp_data volume - never the bss database.
Losing the file only means clients re-authorize and static tokens are issued again.

Tokens are stored as SHA-256 hashes only; a token is shown once, when it is created.
"""

import hashlib
import re
import secrets
import sqlite3
import threading
from dataclasses import dataclass, replace
from typing import Literal

from bss_mcp.clock import Clock

Scope = Literal["read", "write"]
SCOPES: tuple[Scope, ...] = ("read", "write")

# The principal is "mcp:<name>" and goes to the app as X-Remote-User, whose operator
# pattern is ^[A-Za-z0-9._@:-]{1,64}$ (app/api/common.py): keep names well inside it.
NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,47}$")
STATIC_PREFIX = "bss_st_"

DAY = 86400.0
# Housekeeping (Store.prune, docs/mcp.md#what-the-store-keeps): an OAuth token expired or
# revoked longer ago than this is deleted - the window keeps it for `make mcp-tokens` and
# the audit trail; a dynamically registered client older than CLIENT_KEEP without a live
# token is deleted with its rows. Static tokens are never deleted.
TOKEN_KEEP = 7 * DAY
CLIENT_KEEP = 30 * DAY
# A static token's last_used_at is rewritten at most this often (issue #701), like the app's
# session last_seen_at (#287): `make mcp-tokens` needs to see a stale token, not every call.
LAST_USED_EVERY = 60.0

SCHEMA = """
CREATE TABLE IF NOT EXISTS static_token (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    scope       TEXT NOT NULL CHECK (scope IN ('read', 'write')),
    token_hash  TEXT NOT NULL UNIQUE,
    created_at  REAL NOT NULL,
    revoked_at  REAL,
    -- optional (--days); an expired token is refused like a revoked one (issue #701)
    expires_at  REAL,
    last_used_at REAL
);

-- OAuth 2.1 (bss_mcp/oauth.py). Clients from dynamic registration, kept as the SDK's
-- OAuthClientInformationFull JSON.
CREATE TABLE IF NOT EXISTS oauth_client (
    client_id   TEXT PRIMARY KEY,
    info        TEXT NOT NULL,
    created_at  REAL NOT NULL
);
-- An /authorize request waiting for the login page: the request id is the page's only
-- handle (unguessable, single use) and therefore also its CSRF token.
CREATE TABLE IF NOT EXISTS oauth_pending (
    id_hash     TEXT PRIMARY KEY,
    client_id   TEXT NOT NULL,
    params      TEXT NOT NULL,
    expires_at  REAL NOT NULL,
    attempts    INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS oauth_code (
    code_hash   TEXT PRIMARY KEY,
    client_id   TEXT NOT NULL,
    data        TEXT NOT NULL,
    expires_at  REAL NOT NULL
);
-- Access and refresh tokens. A grant is one login; refreshing keeps the grant, and
-- revoking a refresh token revokes the whole grant.
CREATE TABLE IF NOT EXISTS oauth_token (
    token_hash  TEXT PRIMARY KEY,
    kind        TEXT NOT NULL CHECK (kind IN ('access', 'refresh')),
    grant_id    TEXT NOT NULL,
    client_id   TEXT NOT NULL,
    subject     TEXT NOT NULL,
    scopes      TEXT NOT NULL,
    resource    TEXT,
    created_at  REAL NOT NULL,
    expires_at  REAL NOT NULL,
    revoked_at  REAL,
    -- the app user's credential_version this grant was issued for (docs/mcp.md)
    credential_version INTEGER
);
CREATE INDEX IF NOT EXISTS oauth_token_grant ON oauth_token (grant_id);
"""


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True)
class StaticToken:
    id: str
    name: str
    scope: Scope
    created_at: float
    revoked_at: float | None
    expires_at: float | None = None
    last_used_at: float | None = None


class Store:
    def __init__(self, path: str, clock: Clock) -> None:
        self.clock = clock
        # one connection, serialised: the service is one process and the store is tiny
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript(SCHEMA)
            self._migrate()

    def _migrate(self) -> None:
        """OAuth grants from before the app's users (no credential_version) are dropped:
        the clients authorize once more. Static tokens are kept; a store from before issue
        #701 gains their expiry and last-used columns (empty: no expiry, never seen)."""
        static = {row["name"] for row in self._db.execute("PRAGMA table_info(static_token)")}
        for column in ("expires_at", "last_used_at"):
            if column not in static:
                self._db.execute(f"ALTER TABLE static_token ADD COLUMN {column} REAL")
        columns = {row["name"] for row in self._db.execute("PRAGMA table_info(oauth_token)")}
        if "credential_version" not in columns:
            self._db.execute("ALTER TABLE oauth_token ADD COLUMN credential_version INTEGER")
        self._db.execute("DELETE FROM oauth_token WHERE credential_version IS NULL")
        self._db.execute("DELETE FROM oauth_code WHERE data NOT LIKE '%credential_version%'")

    def ping(self) -> None:
        with self._lock:
            self._db.execute("SELECT 1").fetchone()

    # --- static tokens ---

    def create_static_token(
        self, name: str, scope: Scope, days: int | None = None
    ) -> tuple[StaticToken, str]:
        """The new token's record and the token itself - the only time it exists in clear.
        Without `days` it lives until revoked."""
        if not NAME.match(name):
            raise ValueError(f"token name must match {NAME.pattern}")
        if scope not in SCOPES:
            raise ValueError(f"scope must be one of {', '.join(SCOPES)}")
        if days is not None and days < 1:
            raise ValueError("days must be at least 1")
        token = STATIC_PREFIX + secrets.token_urlsafe(32)
        now = self.clock.now()
        record = StaticToken(
            id=secrets.token_hex(8),
            name=name,
            scope=scope,
            created_at=now,
            revoked_at=None,
            expires_at=None if days is None else now + days * DAY,
        )
        with self._lock:
            try:
                self._db.execute(
                    "INSERT INTO static_token (id, name, scope, token_hash, created_at,"
                    " expires_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (record.id, name, scope, token_hash(token), now, record.expires_at),
                )
            except sqlite3.IntegrityError:
                raise ValueError(f"a token named {name} already exists") from None
        return record, token

    def static_tokens(self) -> list[StaticToken]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, name, scope, created_at, revoked_at, expires_at, last_used_at"
                " FROM static_token ORDER BY name"
            ).fetchall()
        return [StaticToken(**dict(row)) for row in rows]

    def revoke_static_token(self, token_id: str) -> bool:
        with self._lock:
            cursor = self._db.execute(
                "UPDATE static_token SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                (self.clock.now(), token_id),
            )
        return cursor.rowcount == 1

    def find_static_token(self, token: str) -> StaticToken | None:
        """The live token with this value, or None (unknown, revoked or expired; expiring
        exactly now is still live, as for OAuth tokens). Records the use: last_used_at is
        rewritten only when older than LAST_USED_EVERY, so a busy token costs one write a
        minute, not one per request."""
        now = self.clock.now()
        with self._lock:
            row = self._db.execute(
                "SELECT id, name, scope, created_at, revoked_at, expires_at, last_used_at"
                " FROM static_token"
                " WHERE token_hash = ? AND revoked_at IS NULL"
                " AND (expires_at IS NULL OR expires_at >= ?)",
                (token_hash(token), now),
            ).fetchone()
            if row is None:
                return None
            record = StaticToken(**dict(row))
            if record.last_used_at is None or record.last_used_at <= now - LAST_USED_EVERY:
                self._db.execute(
                    "UPDATE static_token SET last_used_at = ? WHERE id = ?", (now, record.id)
                )
                record = replace(record, last_used_at=now)
        return record

    # --- OAuth: clients ---

    def count_clients(self) -> int:
        with self._lock:
            return self._db.execute("SELECT count(*) FROM oauth_client").fetchone()[0]

    def save_client(self, client_id: str, info: str) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO oauth_client (client_id, info, created_at) VALUES (?, ?, ?)",
                (client_id, info, self.clock.now()),
            )

    def client(self, client_id: str) -> str | None:
        with self._lock:
            row = self._db.execute(
                "SELECT info FROM oauth_client WHERE client_id = ?", (client_id,)
            ).fetchone()
        return row["info"] if row else None

    # --- OAuth: authorization requests waiting for the login page ---

    def save_pending(self, request_id: str, client_id: str, params: str, ttl: float) -> None:
        with self._lock:
            self._db.execute("DELETE FROM oauth_pending WHERE expires_at < ?", (self.clock.now(),))
            self._db.execute(
                "INSERT INTO oauth_pending (id_hash, client_id, params, expires_at)"
                " VALUES (?, ?, ?, ?)",
                (token_hash(request_id), client_id, params, self.clock.now() + ttl),
            )

    def pending(self, request_id: str) -> sqlite3.Row | None:
        """The live request (client_id, params, attempts), or None."""
        with self._lock:
            return self._db.execute(
                "SELECT client_id, params, attempts FROM oauth_pending"
                " WHERE id_hash = ? AND expires_at >= ?",
                (token_hash(request_id), self.clock.now()),
            ).fetchone()

    def fail_pending(self, request_id: str, max_attempts: int) -> None:
        """One more failed login on this request; it is dropped at `max_attempts`."""
        with self._lock:
            self._db.execute(
                "UPDATE oauth_pending SET attempts = attempts + 1 WHERE id_hash = ?",
                (token_hash(request_id),),
            )
            self._db.execute(
                "DELETE FROM oauth_pending WHERE id_hash = ? AND attempts >= ?",
                (token_hash(request_id), max_attempts),
            )

    def drop_pending(self, request_id: str) -> bool:
        with self._lock:
            cursor = self._db.execute(
                "DELETE FROM oauth_pending WHERE id_hash = ?", (token_hash(request_id),)
            )
        return cursor.rowcount == 1

    # --- OAuth: authorization codes (single use) ---

    def save_code(self, code: str, client_id: str, data: str, ttl: float) -> None:
        with self._lock:
            self._db.execute("DELETE FROM oauth_code WHERE expires_at < ?", (self.clock.now(),))
            self._db.execute(
                "INSERT INTO oauth_code (code_hash, client_id, data, expires_at)"
                " VALUES (?, ?, ?, ?)",
                (token_hash(code), client_id, data, self.clock.now() + ttl),
            )

    def code(self, code: str) -> sqlite3.Row | None:
        """The live code (client_id, data), or None (unknown, used or expired)."""
        with self._lock:
            return self._db.execute(
                "SELECT client_id, data FROM oauth_code WHERE code_hash = ? AND expires_at >= ?",
                (token_hash(code), self.clock.now()),
            ).fetchone()

    def use_code(self, code: str) -> bool:
        """Consume the code; False if it was already used (or never existed)."""
        with self._lock:
            cursor = self._db.execute(
                "DELETE FROM oauth_code WHERE code_hash = ?", (token_hash(code),)
            )
        return cursor.rowcount == 1

    # --- OAuth: access and refresh tokens ---

    def save_token(
        self,
        token: str,
        *,
        kind: str,
        grant_id: str,
        client_id: str,
        subject: str,
        scopes: list[str],
        resource: str | None,
        credential_version: int,
        ttl: float,
    ) -> float:
        """Stores the token's hash; returns its expiry (epoch seconds)."""
        now = self.clock.now()
        with self._lock:
            self._db.execute(
                "INSERT INTO oauth_token (token_hash, kind, grant_id, client_id, subject, scopes,"
                " resource, credential_version, created_at, expires_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    token_hash(token),
                    kind,
                    grant_id,
                    client_id,
                    subject,
                    " ".join(scopes),
                    resource,
                    credential_version,
                    now,
                    now + ttl,
                ),
            )
        return now + ttl

    def token(self, token: str, kind: str) -> sqlite3.Row | None:
        """The live token of this kind (not revoked, not expired), or None."""
        with self._lock:
            return self._db.execute(
                "SELECT grant_id, client_id, subject, scopes, resource, credential_version,"
                " expires_at"
                " FROM oauth_token WHERE token_hash = ? AND kind = ? AND revoked_at IS NULL"
                " AND expires_at >= ?",
                (token_hash(token), kind, self.clock.now()),
            ).fetchone()

    def revoke_token(self, token: str) -> sqlite3.Row | None:
        """Revoke one token; its row (kind, grant_id) if it was live."""
        with self._lock:
            row = self._db.execute(
                "SELECT kind, grant_id FROM oauth_token"
                " WHERE token_hash = ? AND revoked_at IS NULL",
                (token_hash(token),),
            ).fetchone()
            self._db.execute(
                "UPDATE oauth_token SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
                (self.clock.now(), token_hash(token)),
            )
        return row

    def revoke_grant(self, grant_id: str) -> int:
        """Revoke every token of a grant (one login); how many were live."""
        with self._lock:
            cursor = self._db.execute(
                "UPDATE oauth_token SET revoked_at = ? WHERE grant_id = ? AND revoked_at IS NULL",
                (self.clock.now(), grant_id),
            )
        return cursor.rowcount

    def prune_clients(self, client_name: str) -> int:
        """Delete the registrations named exactly `client_name` without a live (unrevoked,
        unexpired) token, with their rows: a parked login link or an unused code of such a
        client dies with it ("no longer valid"). How many were deleted."""
        with self._lock:
            return self._delete_clients("json_extract(info, '$.client_name') = ?", (client_name,))

    def prune(self) -> tuple[int, int]:
        """Housekeeping at token issue and `prune-smoke-clients`: delete the OAuth tokens
        expired or revoked more than TOKEN_KEEP ago, then the client registrations older
        than CLIENT_KEEP without a live token, with their rows. (tokens, clients) deleted."""
        cutoff = self.clock.now() - TOKEN_KEEP
        with self._lock:
            tokens = self._db.execute(
                "DELETE FROM oauth_token WHERE expires_at < ? OR revoked_at < ?",
                (cutoff, cutoff),
            ).rowcount
            clients = self._delete_clients("created_at < ?", (self.clock.now() - CLIENT_KEEP,))
        return tokens, clients

    def _delete_clients(self, where: str, params: tuple) -> int:
        """Delete the clients matching `where` that hold no live token, with their tokens,
        parked requests and codes. The caller holds the lock."""
        now = self.clock.now()
        self._db.execute("BEGIN IMMEDIATE")
        try:
            ids = [
                row[0]
                for row in self._db.execute(
                    f"SELECT client_id FROM oauth_client c WHERE {where}"  # noqa: S608 - fixed
                    " AND NOT EXISTS (SELECT 1 FROM oauth_token t WHERE t.client_id ="
                    "  c.client_id AND t.revoked_at IS NULL AND t.expires_at >= ?)",
                    (*params, now),
                )
            ]
            for table in ("oauth_token", "oauth_pending", "oauth_code", "oauth_client"):
                self._db.executemany(
                    f"DELETE FROM {table} WHERE client_id = ?",  # noqa: S608 - fixed names
                    [(client_id,) for client_id in ids],
                )
            self._db.execute("COMMIT")
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        return len(ids)

    def grants(self) -> list[sqlite3.Row]:
        """Live grants (a live refresh or access token), for the token tooling."""
        with self._lock:
            return self._db.execute(
                "SELECT grant_id, client_id, subject, scopes, min(created_at) AS created_at,"
                " max(expires_at) AS expires_at FROM oauth_token"
                " WHERE revoked_at IS NULL AND expires_at >= ?"
                " GROUP BY grant_id ORDER BY created_at",
                (self.clock.now(),),
            ).fetchall()

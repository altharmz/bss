"""The worker's database connection (W1) and the ownership lock that lives on it.

One dedicated, long-lived connection per worker process, autocommit, with explicit
transactions for each unit of work. The session advisory lock that says "this process
owns billing" is taken on it and all the work runs on it, so the lock and the work fail
together: a dead connection frees the lock and stops the work at the same moment. That
is what makes a takeover safe (docs/archive/stage4-design.md, section 2; docs/decisions/infra.md,
"Decided (stage 4 planning)").
"""

from typing import Any

import psycopg

from app import tracing
from app.config import settings
from app.db import configure_json_loader
from app.repository._sql import present

# The one advisory lock key of the billing worker ('bss' + 1). Advisory locks are scoped
# to a database, so every database (each test's clone included) has its own.
OWNERSHIP_KEY = 0x62737301

# W1: fail fast on a stalled connect, notice a half-open connection within ~60 s instead of
# hanging on it forever, and never wait more than 30 s for a row lock.
CONNECTION: dict[str, Any] = {
    "connect_timeout": settings.db_connect_timeout,
    "keepalives": 1,
    "keepalives_idle": 30,
    "keepalives_interval": 10,
    "keepalives_count": 3,
    "application_name": "bss-worker",
}
LOCK_TIMEOUT = "30s"

# A billing worker of the pool (python -m app.worker --role pool, #782): its own name, and
# a session the server ends when it stays idle inside an account's transaction for a
# minute - a vanished client (a lost node) then releases its claim, which rolls back into
# the queue. Nothing in an account's transaction waits that long on anything but the
# database (docs/decisions/worker.md "Parallel billing run and prepaid review").
POOL_APPLICATION = "bss-billing-worker"
POOL_IDLE_IN_TRANSACTION = "60s"


def connect(
    url: str | None = None,
    *,
    lock_timeout: str = LOCK_TIMEOUT,
    application_name: str | None = None,
    idle_in_transaction: str | None = None,
) -> psycopg.Connection:
    """The worker's connection: autocommit, so nothing stays idle in a transaction. A row
    lock held longer than `lock_timeout` raises LockNotAvailable - a whole-run failure
    (app/worker/process.py); tests pass a short one to reach it quickly. The pool's
    connection passes its `application_name` and `idle_in_transaction` timeout."""
    options = f"-c lock_timeout={lock_timeout}"
    if idle_in_transaction is not None:
        options += f" -c idle_in_transaction_session_timeout={idle_in_transaction}"
    parameters = dict(CONNECTION)
    if application_name is not None:
        parameters["application_name"] = application_name
    conn = psycopg.connect(
        url or settings.database_url,
        autocommit=True,
        options=options,
        **parameters,
    )
    configure_json_loader(conn)
    tracing.trace_connection(conn)
    return conn


def acquire_ownership(conn: psycopg.Connection) -> bool:
    """Try to own billing; False if another live session does. Never waits."""
    return present(conn.execute("SELECT pg_try_advisory_lock(%s)", (OWNERSHIP_KEY,)).fetchone())[0]


def holds_ownership(conn: psycopg.Connection) -> bool:
    """Whether this very session holds the ownership lock (a bigint key shows up in
    pg_locks as classid = high 32 bits, objid = low 32 bits, objsubid = 1)."""
    return present(
        conn.execute(
            """
        SELECT EXISTS (
            SELECT 1 FROM pg_locks
             WHERE locktype = 'advisory' AND pid = pg_backend_pid() AND granted
               AND classid = %s AND objid = %s AND objsubid = 1)
        """,
            (OWNERSHIP_KEY >> 32, OWNERSHIP_KEY & 0xFFFFFFFF),
        ).fetchone()
    )[0]


def release_ownership(conn: psycopg.Connection) -> None:
    conn.execute("SELECT pg_advisory_unlock(%s)", (OWNERSHIP_KEY,))

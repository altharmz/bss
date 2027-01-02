import atexit
import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from functools import partial

import psycopg
from psycopg import sql
from psycopg.pq import TransactionStatus
from psycopg.types.json import set_json_loads
from psycopg_pool import ConnectionPool

from app import tracing
from app.config import settings

# One pool per database URL (docs/decisions/infra.md, "DB connection pool"): the
# app has one; tests point settings.database_url at a database per test, and
# conftest closes that database's pool before dropping it (`close`).
_pools: dict[str, ConnectionPool] = {}
_lock = threading.Lock()
_OPEN = (TransactionStatus.INTRANS, TransactionStatus.INERROR)
_loads = partial(json.loads, parse_float=Decimal)


def configure_json_loader(conn: psycopg.Connection) -> None:
    """Read JSON and JSONB fractions as Decimal on this connection."""
    set_json_loads(_loads, conn)


def _configure(conn: psycopg.Connection) -> None:
    configure_json_loader(conn)
    tracing.trace_connection(conn)


def _pool(url: str) -> ConnectionPool:
    with _lock:
        pool = _pools.get(url)
        if pool is None:
            pool = ConnectionPool(
                url,
                kwargs={
                    "connect_timeout": settings.db_connect_timeout,
                    # every statement of a request is bounded (#679); 0 = none
                    "options": f"-c statement_timeout={settings.db_statement_timeout_ms}",
                },
                min_size=1,
                max_size=settings.db_pool_size,
                # waiting for a free connection is bounded like a connect
                timeout=settings.db_connect_timeout,
                configure=_configure,
                # a connection broken by a database restart is replaced, not handed out
                check=ConnectionPool.check_connection,
                # a failed connect is retried with a doubling delay (1, 2, 4 ... 64 s)
                # until this gives up; meanwhile no other attempt starts. Given up, the
                # next request connects at once: back within a second of the database
                # rather than up to a minute after it (#790)
                reconnect_timeout=settings.db_connect_timeout,
                open=True,
            )
            _pools[url] = pool
        return pool


@contextmanager
def connection(*, autocommit: bool = False) -> Iterator[psycopg.Connection]:
    """A pooled connection. Whatever the caller left uncommitted is rolled back, as
    closing a connection did. With `autocommit` each statement is a transaction of its own,
    without a BEGIN and a COMMIT sent around them."""
    pool = _pool(settings.database_url)
    with tracing.pool_wait():
        conn = pool.getconn()
    try:
        if autocommit:
            conn.autocommit = True  # the client's own switch: nothing is sent
        yield conn
    finally:
        try:
            if conn.info.transaction_status in _OPEN:
                conn.rollback()
            if autocommit:
                conn.autocommit = False
        except psycopg.Error:
            pass  # a broken connection: putconn discards it
        pool.putconn(conn)


def allow_statements_up_to(conn: psycopg.Connection, ms: int) -> None:
    """Let this transaction's statements run up to `ms` (SET LOCAL), for a request that
    legitimately runs one longer than DB_STATEMENT_TIMEOUT_MS. Never shortens the bound,
    and adds none where the setting turned it off (0)."""
    bound = settings.db_statement_timeout_ms
    if 0 < bound < ms:
        conn.execute(sql.SQL("SET LOCAL statement_timeout = {}").format(sql.Literal(ms)))


def close(url: str | None = None) -> None:
    """Close the pool of `url`, or every pool."""
    with _lock:
        if url is None:
            pools = list(_pools.values())
            _pools.clear()
        else:
            pools = [_pools.pop(url)] if url in _pools else []
    for pool in pools:
        pool.close()


atexit.register(close)


def ping() -> bool:
    """Cheap liveness probe for the database. Used by /healthz."""
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1")
        return cur.fetchone() == (1,)

"""The API's connection pool (app/db.py): a connection comes back as a fresh one would."""

import socket
import threading
import time

import psycopg
import psycopg_pool
import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from app import db
from app.config import settings


@pytest.fixture
def pooled(migrated_db_url, monkeypatch):
    monkeypatch.setattr(settings, "database_url", migrated_db_url)
    monkeypatch.setattr(settings, "db_pool_size", 1)  # every checkout gets the same one
    yield migrated_db_url


def _backend(conn: psycopg.Connection) -> int:
    return conn.execute("SELECT pg_backend_pid()").fetchone()[0]


def test_a_connection_is_reused(pooled):
    with db.connection() as conn:
        first = _backend(conn)
    with db.connection() as conn:
        assert _backend(conn) == first


def test_uncommitted_work_does_not_reach_the_next_request(pooled):
    with db.connection() as conn:
        conn.execute("CREATE TABLE left_open (id int)")  # never committed
    with db.connection() as conn:
        assert conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE
        assert conn.execute("SELECT to_regclass('left_open')").fetchone() == (None,)


def test_a_failed_transaction_does_not_reach_the_next_request(pooled):
    with pytest.raises(psycopg.errors.DivisionByZero), db.connection() as conn:
        conn.execute("SELECT 1 / 0")
    with db.connection() as conn:
        assert conn.execute("SELECT 1").fetchone() == (1,)


def test_a_reading_connection_comes_back_as_a_transactional_one(pooled):
    with db.connection(autocommit=True) as conn:
        first = _backend(conn)
        assert conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE
    with pytest.raises(psycopg.errors.DivisionByZero), db.connection(autocommit=True) as conn:
        conn.execute("SELECT 1 / 0")
    with db.connection() as conn:
        assert _backend(conn) == first
        assert conn.info.transaction_status == psycopg.pq.TransactionStatus.INTRANS


def test_a_connection_the_server_ended_is_replaced(pooled):
    # a database restart (the nightly reboot) ends every pooled connection
    with db.connection() as conn:
        first = _backend(conn)
    with psycopg.connect(pooled, autocommit=True) as admin:
        admin.execute("SELECT pg_terminate_backend(%s)", (first,))
    with db.connection() as conn:
        assert _backend(conn) != first
    assert db.ping()


def test_a_connection_ended_inside_a_transaction_is_given_back_and_replaced(pooled):
    """The rollback on the way out fails on the broken connection; the pool discards it."""
    with db.connection() as conn:
        first = _backend(conn)  # a transaction is open
        with psycopg.connect(pooled, autocommit=True) as admin:
            admin.execute("SELECT pg_terminate_backend(%s)", (first,))
    with db.connection() as conn:
        assert _backend(conn) != first


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class _Forwarder:
    """A TCP relay on a local port to the database: the database "comes back" when it
    starts listening."""

    def __init__(self, port: int, target: tuple[str, int]):
        self.target = target
        self.server = socket.create_server(("127.0.0.1", port))
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                client, _ = self.server.accept()
            except OSError:
                return
            upstream = socket.create_connection(self.target)
            for a, b in ((client, upstream), (upstream, client)):
                threading.Thread(target=self._pipe, args=(a, b), daemon=True).start()

    @staticmethod
    def _pipe(source, sink):
        try:
            while data := source.recv(65536):
                sink.sendall(data)
        except OSError:
            pass
        finally:
            for sock in (source, sink):
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def close(self):
        self.server.close()


def test_the_pool_connects_as_soon_as_the_database_is_back(migrated_db_url, monkeypatch):
    """#790: while the database was gone, psycopg_pool retried with a doubling delay (1,
    2, 4 ... 64 s) and started no other attempt, so the api stayed unready up to a minute
    after the database was back. Given up after DB_CONNECT_TIMEOUT, the next request
    connects at once."""
    monkeypatch.setattr(settings, "db_connect_timeout", 1)
    port = _free_port()
    real = conninfo_to_dict(migrated_db_url)
    url = make_conninfo(migrated_db_url, host="127.0.0.1", port=str(port))
    pool = db._pool(url)
    try:
        # the database is gone: requests fail, the pool's attempts back off (at 1, 3 s;
        # the next not before 7 s)
        with pytest.raises(psycopg_pool.PoolTimeout):
            pool.getconn()
        time.sleep(3.5)
        forwarder = _Forwarder(
            port, (real.get("host") or "localhost", int(real.get("port") or 5432))
        )
        try:
            started = time.monotonic()
            conn = pool.getconn(timeout=2)  # the database is back
            assert conn.execute("SELECT 1").fetchone() == (1,)
            pool.putconn(conn)
            assert time.monotonic() - started < 2
        finally:
            forwarder.close()
    finally:
        db.close(url)

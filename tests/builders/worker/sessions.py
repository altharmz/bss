"""Waiting for a closed connection's session to end (#814). Closing a psycopg connection
only sends Terminate: the server backend stays in pg_stat_activity until its process exits,
a moment later. A check that reads pg_stat_activity right after a close (worker_memory's
report and its metrics series) can still see the session alive."""

import time

import psycopg
import pytest


def wait_until_gone(url: str, pid: int, timeout: float = 10.0) -> None:
    """Return once backend `pid` has left pg_stat_activity; fail the test after `timeout`."""
    deadline = time.monotonic() + timeout
    with psycopg.connect(url, autocommit=True) as conn:  # each query sees a new snapshot
        while conn.execute("SELECT 1 FROM pg_stat_activity WHERE pid = %s", (pid,)).fetchone():
            if time.monotonic() > deadline:
                pytest.fail(f"backend {pid} still in pg_stat_activity after {timeout}s")
            time.sleep(0.01)

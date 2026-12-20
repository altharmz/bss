"""Builders other test modules share, from tests/worker/test_worker_signals.py (#423): the
real worker process (python -m app.worker) on a pinned clock, and waiting until it holds an
account."""

import os
import subprocess
import sys
import time
from datetime import date

import psycopg
import pytest

from app.repository import billing

PINNED = "2026-12-01T00:30:00+03:00"  # the run of Dec 1 is due


def start(url: str, tmp_path, *args: str, **env: str) -> subprocess.Popen:
    environment = {
        **os.environ,
        "DATABASE_URL": url,
        "APP_ENV": "test",
        "WORKER_FAKE_NOW": PINNED,
        "WORKER_LIVENESS_FILE": str(tmp_path / "alive"),
        "LOG_LEVEL": "info",
        **env,
    }
    return subprocess.Popen(  # noqa: S603 - our own interpreter and module, no outside input
        [sys.executable, "-m", "app.worker", *args],
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def finish(process: subprocess.Popen, timeout: float = 60) -> tuple[int, str]:
    output, _ = process.communicate(timeout=timeout)
    return process.returncode, output


WORKER_BLOCK_DEADLINE = 60  # seconds, the same as finish's timeout

WORKER_SESSIONS = (
    "SELECT state, wait_event_type, wait_event, left(query, 200) AS query"
    " FROM pg_stat_activity WHERE datname = current_database()"
    " AND application_name = %s"
)


def wait_until_blocked(
    url: str,
    process: subprocess.Popen,
    deadline: float = WORKER_BLOCK_DEADLINE,
    application: str = "bss-worker",
) -> None:
    """Until the worker's session waits for a row lock (it is inside an account).

    Ends as soon as the worker blocks; a loaded host (other slots' test runs) can take
    well over 10 s to start the process (#270). On timeout the message tells start-up
    (no session) from ordering (a session doing something else).
    """
    ends = time.monotonic() + deadline
    with psycopg.connect(url, autocommit=True) as admin:
        while True:
            sessions = admin.execute(WORKER_SESSIONS, (application,)).fetchall()
            if any(wait_event_type == "Lock" for _, wait_event_type, _, _ in sessions):
                return
            assert process.poll() is None, finish(process)[1]
            if time.monotonic() >= ends:
                break
            time.sleep(0.1)
    state = "alive" if process.poll() is None else f"exited with {process.returncode}"
    process.kill()  # to read its output so far
    output = finish(process, timeout=10)[1]
    pytest.fail(
        f"the worker never waited for the held account within {deadline} s"
        f"\nprocess: {state}\n{application} sessions: {sessions or 'none'}"
        f"\noutput so far:\n{output}"
    )


def outcomes(url: str, day: date) -> tuple[dict, str]:
    with psycopg.connect(url, autocommit=True) as conn:
        run = billing.get_run(conn, day)
        return billing.outcomes(conn, run["id"]), run["status"]

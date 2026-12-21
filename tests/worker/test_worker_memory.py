"""The worker's memory reading and its report (app/worker/memory.py, #683): the resident set
from statm, the container's limit from the cgroup, the row each worker session upserts over
the log level poller's connection, and the heap trim after a wake-up and after a billing
worker's burst."""

import logging
import os
import signal
import threading
from types import SimpleNamespace

import psycopg
import pytest

from app import logsetup
from app.worker import __main__ as worker_main
from app.worker import memory, pool
from tests.builders.worker.sessions import wait_until_gone

PAGE = os.sysconf("SC_PAGE_SIZE")


def test_rss_is_the_resident_pages_of_statm(tmp_path):
    statm = tmp_path / "statm"
    statm.write_text("51234 25600 3000 700 0 30000 0\n")
    assert memory.rss_bytes(statm) == 25600 * PAGE
    assert memory.rss_bytes() > 0  # this process's own


@pytest.mark.parametrize(
    ("contents", "expected"),
    [
        (["268435456\n"], 268435456),
        (["max\n"], None),
        ([None, "536870912\n"], 536870912),  # no cgroup v2 file: the v1 one
        ([None, "9223372036854771712\n"], None),  # v1's "no limit"
        ([None, None], None),  # no cgroup to read
    ],
)
def test_the_limit_is_the_cgroups_or_none(tmp_path, contents, expected):
    paths = []
    for number, text in enumerate(contents):
        path = tmp_path / f"limit{number}"
        if text is not None:
            path.write_text(text)
        paths.append(path)
    assert memory.limit_bytes(tuple(paths)) == expected


def test_an_unknown_role_is_refused():
    with pytest.raises(ValueError, match="unknown worker role"):
        memory.Reporter("api")


def rows(url: str) -> list[tuple]:
    with psycopg.connect(url) as conn:
        return conn.execute(
            "SELECT backend_pid, role, host, rss_bytes, limit_bytes FROM worker_memory"
            " ORDER BY backend_pid"
        ).fetchall()


def test_each_session_upserts_its_row_and_drops_ended_sessions_rows(migrated_db_url):
    readings = iter([100, 120, 130])
    reporter = memory.Reporter(
        "coordinator", "worker-0", rss=lambda: next(readings), limit=lambda: 256 << 20
    )
    with psycopg.connect(migrated_db_url, autocommit=True) as conn:
        pid = conn.info.backend_pid
        # a worker that ended (or a session of another database with this pid)
        conn.execute(
            "INSERT INTO worker_memory (backend_pid, role, host, rss_bytes)"
            " VALUES (%s, 'pool', 'gone', 1)",
            (pid + 100000,),
        )
        reporter(conn)
        assert rows(migrated_db_url) == [(pid, "coordinator", "worker-0", 100, 256 << 20)]
        reporter(conn)
        assert rows(migrated_db_url) == [(pid, "coordinator", "worker-0", 120, 256 << 20)]
        with psycopg.connect(migrated_db_url, autocommit=True) as other:
            memory.Reporter("pool", "billing-worker-a", rss=lambda: 7, limit=lambda: None)(other)
            other_pid = other.info.backend_pid
        wait_until_gone(migrated_db_url, other_pid)  # its backend lingers a moment (#814)
        reporter(conn)  # the billing worker's session ended: its row goes
        assert rows(migrated_db_url) == [(pid, "coordinator", "worker-0", 130, 256 << 20)]
        assert other_pid != pid


def test_a_failing_report_is_logged_once_and_never_stops_the_poller(
    migrated_db_url, monkeypatch, caplog
):
    caplog.set_level(logging.WARNING, logger="app.worker.memory")
    reporter = memory.Reporter("pool", "billing-worker-a", rss=lambda: 1, limit=lambda: None)
    with psycopg.connect(migrated_db_url, autocommit=True) as conn:
        monkeypatch.setattr(memory, "REPORT", "INSERT INTO no_such_table VALUES (1)")
        reporter(conn)
        reporter(conn)
        assert [r.message for r in caplog.records] == [
            'worker memory report failed: relation "no_such_table" does not exist\n'
            "LINE 1: INSERT INTO no_such_table VALUES (1)\n"
            "                    ^"
        ]
        monkeypatch.undo()
        caplog.clear()
        reporter(conn)
        assert [r.message for r in caplog.records] == ["worker memory report written again"]
        assert rows(migrated_db_url) == [
            (conn.info.backend_pid, "pool", "billing-worker-a", 1, None)
        ]


def test_the_poller_reports_after_reading_the_level(migrated_db_url):
    seen: list[psycopg.Connection] = []
    source = logsetup.DbLevelSource(migrated_db_url, report=seen.append)
    try:
        assert source() == (None, None)
        assert source() == (None, None)
        assert len(seen) == 2 and seen[0] is seen[1] is source.conn
    finally:
        source.close()


def test_the_worker_trims_unless_turned_off(monkeypatch):
    """The soak's choice (#683): the heap trim is on unless WORKER_MALLOC_TRIM=false."""
    from app.config import Settings

    monkeypatch.delenv("WORKER_MALLOC_TRIM", raising=False)
    assert Settings().worker_malloc_trim is True
    monkeypatch.setenv("WORKER_MALLOC_TRIM", "false")
    assert Settings().worker_malloc_trim is False


def test_trim_runs_only_when_enabled():
    assert memory.trim(False) is False
    assert memory.MALLOC_TRIM is not None  # the image's libc is glibc (python:3.12-slim)
    assert memory.trim(True) is True


@pytest.fixture
def trims(monkeypatch):
    calls: list[bool] = []
    monkeypatch.setattr(memory, "trim", lambda enabled: calls.append(enabled) or enabled)
    return calls


def test_the_coordinator_trims_after_each_wake_up(monkeypatch, tmp_path, trims):
    handlers = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    wake_ups: list[int] = []

    def tick(conn, **kwargs):
        wake_ups.append(len(trims))  # the trims done before this wake-up
        if len(wake_ups) == 3:
            signal.raise_signal(signal.SIGTERM)
        return "ok"

    monkeypatch.setattr(
        worker_main.db, "connect", lambda: SimpleNamespace(closed=False, close=lambda: None)
    )
    monkeypatch.setattr(
        worker_main.schema_version, "check", lambda conn: SimpleNamespace(status="ok")
    )
    monkeypatch.setattr(worker_main, "check_run_at", lambda value: None)
    monkeypatch.setattr(
        worker_main, "clock_from_environment", lambda: SimpleNamespace(now=lambda: None)
    )
    monkeypatch.setattr(worker_main.logsetup, "configure", lambda name: None)
    monkeypatch.setattr(worker_main.logsetup, "start_db_poller", lambda now, report=None: None)
    monkeypatch.setattr(worker_main, "tick", tick)
    monkeypatch.setattr(worker_main, "WAKE_SECONDS", 0)
    monkeypatch.setattr(worker_main.settings, "worker_malloc_trim", True)
    monkeypatch.setenv(worker_main.LIVENESS, str(tmp_path / "alive"))
    try:
        worker_main.main([])
    finally:
        for number, handler in handlers.items():
            signal.signal(number, handler)
        worker_main.logsetup.request_id.set(None)
    assert wake_ups == [0, 1, 2]
    assert trims == [True, True, True]


def test_a_billing_worker_trims_once_each_burst_of_work_ends(monkeypatch, tmp_path, trims):
    stop = threading.Event()
    steps = iter([True, True, False, False, True, False])
    trims_at: list[int] = []

    class FakePool:
        def __init__(self, conn, **kwargs) -> None:
            pass

        def step(self) -> bool:
            trims_at.append(len(trims))
            worked = next(steps, None)
            if worked is None:
                stop.set()
                return False
            return worked

        def finish(self) -> None:
            pass

        def finish_review(self) -> None:
            pass

    monkeypatch.setattr(pool, "Pool", FakePool)
    monkeypatch.setattr(pool.schema_version, "check", lambda conn: SimpleNamespace(status="ok"))
    monkeypatch.setattr(pool, "IDLE_SECONDS", 0)
    connection = SimpleNamespace(closed=False, broken=False, close=lambda: None)
    assert (
        pool.run(
            clock=None,
            tz=None,
            stop=stop,
            liveness=tmp_path / "alive",
            connect=lambda: connection,
            trim=True,
        )
        == 0
    )
    # trimmed after the third step (the first idle one after two that worked) and after the
    # sixth; never between idle steps
    assert trims_at == [0, 0, 0, 1, 1, 1, 2]
    assert trims == [True, True]

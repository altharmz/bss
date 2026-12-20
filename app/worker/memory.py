"""The worker's memory: its resident set, its container's limit and the database report (#683).

The worker has no endpoint (#692), so each worker process writes its reading to
`worker_memory` over the log level poller's own connection (`logsetup.DbLevelSource`,
every LOG_POLL_SECONDS), independent of the wake-up: a 30-minute wake-up still reports.
The app's scrape exports the rows of live sessions as `bss_worker_memory_rss_bytes` and
`bss_worker_memory_limit_bytes` (app/metrics.py); `BssWorkerMemoryHigh` fires at 80 % of
the limit (ops/monitoring/).

`trim` gives the C heap's free pages back to the kernel after a wake-up (glibc's
`malloc_trim(0)`), the mitigation chosen by the soak (docs/decisions/worker.md
"Worker memory").
"""

import ctypes
import ctypes.util
import logging
import os
import socket
from collections.abc import Callable
from pathlib import Path

import psycopg

log = logging.getLogger("app.worker.memory")

STATM = Path("/proc/self/statm")
# cgroup v2 (Docker, k3s), then v1; "max" or a huge v1 value means no limit
CGROUP_LIMITS = (
    Path("/sys/fs/cgroup/memory.max"),
    Path("/sys/fs/cgroup/memory/memory.limit_in_bytes"),
)
UNLIMITED = 1 << 60
ROLES = ("coordinator", "pool")

# Rows of sessions that no longer exist (a restarted worker) are dropped by the next
# report of any worker; the scrape exports only the rows of live sessions anyway.
REPORT = """
WITH gone AS (
  DELETE FROM worker_memory w
   WHERE NOT EXISTS (
     SELECT FROM pg_stat_activity a
      WHERE a.pid = w.backend_pid AND a.datname = current_database()))
INSERT INTO worker_memory AS m (backend_pid, role, instance, rss_bytes, limit_bytes)
VALUES (pg_backend_pid(), %(role)s, %(instance)s, %(rss)s, %(limit)s)
ON CONFLICT (backend_pid) DO UPDATE
   SET role = excluded.role, instance = excluded.instance, rss_bytes = excluded.rss_bytes,
       limit_bytes = excluded.limit_bytes, reported_at = now()
"""


def rss_bytes(statm: Path = STATM) -> int:
    """The process's resident set: the second field of statm, in pages."""
    return int(statm.read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE")


def limit_bytes(paths: tuple[Path, ...] = CGROUP_LIMITS) -> int | None:
    """The container's memory limit, or None when there is none (or no cgroup to read)."""
    for path in paths:
        try:
            text = path.read_text().strip()
        except OSError:
            continue
        if text == "max":
            return None
        value = int(text)
        return None if value >= UNLIMITED else value
    return None


class Reporter:
    """Writes this process's reading on a connection it is handed (the poller's)."""

    def __init__(
        self,
        role: str,
        instance: str | None = None,
        rss: Callable[[], int] = rss_bytes,
        limit: Callable[[], int | None] = limit_bytes,
    ) -> None:
        if role not in ROLES:
            raise ValueError(f"unknown worker role {role!r}")
        self.role = role
        self.instance = instance or socket.gethostname()
        self.rss = rss
        self.limit = limit
        self.failing = False

    def __call__(self, conn: psycopg.Connection) -> None:
        """One report. A failure is logged once until a report succeeds again and never
        reaches the poller: the log level must keep working without this table."""
        try:
            conn.execute(
                REPORT,
                {
                    "role": self.role,
                    "instance": self.instance,
                    "rss": self.rss(),
                    "limit": self.limit(),
                },
            )
        except psycopg.OperationalError:
            raise  # the poller's connection is gone: it reconnects
        except Exception as exc:  # noqa: BLE001 - a missing table must not stop the poller
            if not self.failing:
                log.warning("worker memory report failed: %s", exc)
            self.failing = True
            return
        if self.failing:
            log.warning("worker memory report written again")
        self.failing = False


def _malloc_trim() -> Callable[[int], int] | None:
    name = ctypes.util.find_library("c")
    if name is None:
        return None
    function = getattr(ctypes.CDLL(name), "malloc_trim", None)
    if function is None:  # not glibc (musl has none)
        return None
    function.argtypes = [ctypes.c_size_t]
    function.restype = ctypes.c_int
    return function


MALLOC_TRIM = _malloc_trim()


def trim(enabled: bool) -> bool:
    """glibc's malloc_trim(0) when enabled and available; True when it ran."""
    if not enabled or MALLOC_TRIM is None:
        return False
    MALLOC_TRIM(0)
    return True

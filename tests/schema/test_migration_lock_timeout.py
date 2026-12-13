"""alembic/env.py bounds how long a migration waits for a lock (MIGRATION_LOCK_TIMEOUT,
default 5s, issue #693): a deploy's ALTER queued behind a long statement would otherwise
block every later read and write of its table while the old release serves."""

import threading
import time

import psycopg
import pytest
from alembic.config import Config
from alembic.runtime.environment import EnvironmentContext

from alembic import command

# Without the bound the migration waits until the test lets the lock go after this long, and
# then succeeds: the test fails instead of hanging.
RELEASE_AFTER_SECONDS = 10


def _lock_timeout_seen_by_the_migrations(monkeypatch) -> list[str]:
    seen = []
    run_migrations = EnvironmentContext.run_migrations

    def spy(self, **kw):
        seen.append(self.get_bind().exec_driver_sql("SHOW lock_timeout").scalar_one())
        return run_migrations(self, **kw)

    monkeypatch.setattr(EnvironmentContext, "run_migrations", spy)
    return seen


@pytest.mark.parametrize(("setting", "shown"), [(None, "5s"), ("250ms", "250ms"), ("0", "0")])
def test_the_migration_connection_has_a_lock_timeout(temp_db_url, monkeypatch, setting, shown):
    if setting is None:
        monkeypatch.delenv("MIGRATION_LOCK_TIMEOUT", raising=False)
    else:
        monkeypatch.setenv("MIGRATION_LOCK_TIMEOUT", setting)
    seen = _lock_timeout_seen_by_the_migrations(monkeypatch)
    command.upgrade(Config("alembic.ini"), "0001")
    assert seen == [shown]


def test_a_migration_behind_a_row_lock_fails_fast_and_changes_nothing(temp_db_url, monkeypatch):
    """0002 alters `customer`; another session holds a row of it FOR UPDATE (a request's
    transaction). The ALTER gives up after the lock timeout instead of queueing every later
    statement on the table behind it, the schema stays at 0001 and a retry succeeds."""
    monkeypatch.setenv("MIGRATION_LOCK_TIMEOUT", "300ms")
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "0001")
    with psycopg.connect(temp_db_url) as holder:
        holder.execute("INSERT INTO party (party_type, family_name) VALUES ('Individual', 'I')")
        holder.execute("INSERT INTO customer (party_id, status) SELECT id, 'Created' FROM party")
        holder.commit()
        holder.execute("SELECT * FROM customer FOR UPDATE").fetchall()
        release = threading.Timer(RELEASE_AFTER_SECONDS, holder.rollback)
        release.start()
        try:
            started = time.monotonic()
            with pytest.raises(Exception, match="lock timeout"):
                command.upgrade(cfg, "0002")
            assert time.monotonic() - started < RELEASE_AFTER_SECONDS / 2
        finally:
            release.cancel()
            holder.rollback()
    with psycopg.connect(temp_db_url) as conn:
        assert conn.execute("SELECT version_num FROM alembic_version").fetchone() == ("0001",)
        conn.execute("DELETE FROM customer")  # 0002 adds a NOT NULL column without a default
    command.upgrade(cfg, "0002")  # the retry once the lock is gone

"""Static API tokens: optional expiry and last-used time (issue #701,
docs/mcp.md#static-api-tokens). An expired token is refused like a revoked one; one without
expiry lives until revoked; the use is recorded at most once a minute; `list` shows both; an
older store gains the columns."""

import io
import sqlite3

import pytest

from bss_mcp.clock import FixedClock
from bss_mcp.store import DAY, Store
from bss_mcp.tokens import run


def tool(mcp, *argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = run(list(argv), mcp.store, mcp.clock, out, err)
    return code, out.getvalue(), err.getvalue()


def create(mcp, name: str, *extra: str) -> str:
    code, out, err = tool(mcp, "create", name, "--scope", "read", *extra)
    assert code == 0, err
    return out.strip()


def status(mcp, token: str) -> int:
    return mcp.rpc("tools/list", None, token).status_code


def test_an_expired_token_is_refused_with_401_and_one_without_expiry_still_works(mcp):
    short = create(mcp, "short", "--days", "2")
    forever = create(mcp, "forever")
    assert status(mcp, short) == 200 and status(mcp, forever) == 200

    mcp.clock.advance(2 * DAY)  # expires exactly now: still live, as an OAuth token
    assert status(mcp, short) == 200
    mcp.clock.advance(1)
    response = mcp.rpc("tools/list", None, short)
    assert response.status_code == 401
    assert "invalid_token" in response.headers["www-authenticate"]
    assert status(mcp, forever) == 200
    mcp.clock.advance(3650 * DAY)
    assert status(mcp, forever) == 200
    # an expired token can still be revoked, so the list shows it ended on purpose
    (expired,) = [t for t in mcp.store.static_tokens() if t.name == "short"]
    assert tool(mcp, "revoke", expired.id)[0] == 0


@pytest.mark.parametrize("days", ["0", "-1", "1.5", "x"])
def test_create_refuses_a_days_value_that_is_not_a_positive_whole_number(mcp, days):
    with pytest.raises(SystemExit):
        tool(mcp, "create", "ci", "--scope", "read", "--days", days)
    assert mcp.store.static_tokens() == []


def test_the_store_refuses_a_non_positive_expiry(tmp_path):
    store = Store(str(tmp_path / "mcp.sqlite"), FixedClock())
    for days in (0, -3):
        with pytest.raises(ValueError, match="days must be at least 1"):
            store.create_static_token("ci", "read", days=days)
    assert store.static_tokens() == []


def test_last_used_is_written_at_most_once_a_minute(mcp):
    token = create(mcp, "ci")
    start = mcp.clock.now()

    def last_used() -> float | None:
        (record,) = mcp.store.static_tokens()
        return record.last_used_at

    assert last_used() is None  # never used yet
    writes = []
    mcp.store._db.set_trace_callback(
        lambda sql: writes.append(sql) if sql.startswith("UPDATE static_token") else None
    )
    assert status(mcp, token) == 200
    assert last_used() == start
    mcp.clock.advance(59)
    assert status(mcp, token) == 200
    assert last_used() == start  # not rewritten within the minute
    mcp.clock.advance(1)
    assert status(mcp, token) == 200
    assert last_used() == start + 60
    mcp.clock.advance(30)
    assert status(mcp, token) == 200
    assert last_used() == start + 60
    mcp.store._db.set_trace_callback(None)
    # three requests within the same minute wrote nothing: two writes in 90 s of use
    assert len(writes) == 2


def test_a_refused_token_records_no_use(mcp):
    token = create(mcp, "ci", "--days", "1")
    mcp.clock.advance(DAY + 1)
    assert status(mcp, token) == 401
    (record,) = mcp.store.static_tokens()
    assert record.last_used_at is None


def test_list_shows_expiry_and_last_use(mcp):
    token = create(mcp, "expiring", "--days", "30")
    create(mcp, "unused")
    assert status(mcp, token) == 200
    code, out, _ = tool(mcp, "list")
    assert code == 0
    header = next(line for line in out.splitlines() if "created" in line)
    assert "expires" in header and "last used" in header and "revoked" in header
    rows = {line.split()[1]: line.split() for line in out.splitlines() if line.startswith("  ")}
    # the clock starts at 2027-01-15 08:00:00Z: created and used then, expiring 30 days later
    assert rows["expiring"][3:] == [
        "2027-01-15", "08:00:00Z", "2027-02-14", "08:00:00Z", "2027-01-15", "08:00:00Z", "-",
    ]  # fmt: skip
    # no expiry, never used, not revoked
    assert rows["unused"][3:] == ["2027-01-15", "08:00:00Z", "-", "-", "-"]


def test_an_existing_store_without_the_columns_gets_them_on_startup(tmp_path):
    path = str(tmp_path / "old.sqlite")
    old = sqlite3.connect(path)
    old.execute(
        "CREATE TABLE static_token (id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE,"
        " scope TEXT NOT NULL CHECK (scope IN ('read', 'write')),"
        " token_hash TEXT NOT NULL UNIQUE, created_at REAL NOT NULL, revoked_at REAL)"
    )
    old.commit()
    old.close()
    clock = FixedClock()
    store = Store(path, clock)
    columns = {row["name"] for row in store._db.execute("PRAGMA table_info(static_token)")}
    assert {"expires_at", "last_used_at"} <= columns
    # and the startup step is repeatable
    Store(path, clock)
    record, token = store.create_static_token("ci", "read", days=1)
    assert record.expires_at == clock.now() + DAY
    assert store.find_static_token(token) is not None


def test_a_token_from_before_the_columns_keeps_working_without_expiry(tmp_path):
    path = str(tmp_path / "old.sqlite")
    clock = FixedClock()
    first = Store(path, clock)
    _, token = first.create_static_token("kept", "write")
    first._db.close()
    db = sqlite3.connect(path)
    db.execute("ALTER TABLE static_token DROP COLUMN expires_at")
    db.execute("ALTER TABLE static_token DROP COLUMN last_used_at")
    db.commit()
    db.close()
    second = Store(path, clock)
    clock.advance(3650 * DAY)
    found = second.find_static_token(token)
    assert found is not None and found.expires_at is None and found.last_used_at == clock.now()

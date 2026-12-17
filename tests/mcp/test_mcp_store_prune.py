"""The connector store stays bounded (issue #700, docs/mcp.md#what-the-store-keeps): OAuth
tokens expired or revoked more than 7 days ago and client registrations older than 30 days
without a live token are deleted; static tokens are kept. Boundaries with the injected clock."""

import pytest

from bss_mcp.clock import FixedClock
from bss_mcp.store import CLIENT_KEEP, DAY, TOKEN_KEEP, Store


@pytest.fixture
def store(tmp_path):
    return Store(str(tmp_path / "mcp.sqlite"), FixedClock())


def issue(store, token, *, client_id="c1", ttl=3600.0, grant_id="g1") -> None:
    store.save_token(
        token,
        kind="refresh",
        grant_id=grant_id,
        client_id=client_id,
        subject="mcp:demo",
        scopes=["read"],
        resource=None,
        credential_version=1,
        ttl=ttl,
    )


def rows(store) -> int:
    return store._db.execute("SELECT count(*) FROM oauth_token").fetchone()[0]


def test_the_windows_are_seven_and_thirty_days():
    assert (TOKEN_KEEP, CLIENT_KEEP) == (7 * DAY, 30 * DAY)


@pytest.mark.parametrize(("since", "kept"), [(TOKEN_KEEP, True), (TOKEN_KEEP + 1, False)])
def test_an_expired_token_is_kept_for_seven_days(store, since, kept):
    issue(store, "t", ttl=60)
    store.clock.advance(60 + since)
    assert store.prune() == (int(not kept), 0)
    assert rows(store) == int(kept)


@pytest.mark.parametrize(("since", "kept"), [(TOKEN_KEEP, True), (TOKEN_KEEP + 1, False)])
def test_a_revoked_token_is_kept_for_seven_days_whatever_its_expiry(store, since, kept):
    issue(store, "t", ttl=365 * DAY)
    store.revoke_token("t")
    store.clock.advance(since)
    store.prune()
    assert rows(store) == int(kept)


def test_a_live_token_is_kept(store):
    issue(store, "t", ttl=30 * DAY)
    store.clock.advance(30 * DAY)  # expires exactly now: still live
    assert store.prune() == (0, 0)
    assert store.token("t", "refresh") is not None


def test_static_tokens_are_kept_revoked_or_not(store):
    record, _ = store.create_static_token("ci", "read")
    store.revoke_static_token(record.id)
    store.clock.advance(365 * DAY)
    store.prune()
    assert [t.name for t in store.static_tokens()] == ["ci"]


def client_with_rows(store, client_id: str) -> None:
    store.save_client(client_id, '{"client_name": "Claude"}')
    store.save_pending(f"req-{client_id}", client_id, "{}", ttl=365 * DAY)
    store.save_code(f"code-{client_id}", client_id, "{}", ttl=365 * DAY)


@pytest.mark.parametrize(("age", "kept"), [(CLIENT_KEEP, True), (CLIENT_KEEP + 1, False)])
def test_a_client_without_a_token_is_kept_for_thirty_days(store, age, kept):
    client_with_rows(store, "c1")
    store.clock.advance(age)
    assert store.prune() == (0, int(not kept))
    assert (store.client("c1") is not None) is kept
    assert (store.pending("req-c1") is not None) is kept
    assert (store.code("code-c1") is not None) is kept


def test_an_old_client_with_a_live_grant_is_kept(store):
    client_with_rows(store, "c1")
    store.clock.advance(CLIENT_KEEP)
    issue(store, "t", client_id="c1", ttl=30 * DAY)
    store.clock.advance(30 * DAY)  # 60 days old, its refresh token live until now
    assert store.prune() == (0, 0)
    assert store.client("c1") is not None and store.token("t", "refresh") is not None


def test_an_old_client_whose_grant_ended_goes_with_its_recent_tokens(store):
    client_with_rows(store, "c1")
    issue(store, "t", client_id="c1", ttl=30 * DAY)
    store.clock.advance(CLIENT_KEEP + 1)  # expired 1 s ago: inside the token window
    assert store.prune() == (0, 1)
    assert store.client("c1") is None and rows(store) == 0


def test_only_the_clients_past_the_window_go(store):
    client_with_rows(store, "old")
    store.clock.advance(CLIENT_KEEP + 1)
    client_with_rows(store, "new")
    assert store.prune() == (0, 1)
    assert store.client("old") is None and store.client("new") is not None

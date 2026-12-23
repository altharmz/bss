"""Time-ordered ids (#818): the UUIDv7 helper for usage record ids."""

import pytest

from app import ids
from app.ids import uuid7

pytestmark = pytest.mark.smoke


def test_uuid7_has_version_7_and_the_rfc_9562_variant():
    for uid in (uuid7() for _ in range(100)):
        assert uid.version == 7
        assert uid.int >> 62 & 0b11 == 0b10  # the variant bits (RFC 9562 4.1)


def test_uuid7_made_in_order_sort_in_order_and_carry_their_time(monkeypatch):
    made = [uuid7() for _ in range(5000)]  # many share a millisecond
    assert sorted(made) == made and sorted(str(u) for u in made) == [str(u) for u in made]
    assert len(set(made)) == len(made)
    monkeypatch.setattr(ids, "wall_ms", lambda: 1_766_000_000_123)
    monkeypatch.setattr(ids, "_last_ms", -1)
    assert uuid7().int >> 80 == 1_766_000_000_123  # the first 48 bits: Unix milliseconds


def test_uuid7_stays_unique_and_ordered_within_one_millisecond(monkeypatch):
    monkeypatch.setattr(ids, "wall_ms", lambda: 1_766_000_000_000)
    monkeypatch.setattr(ids, "_last_ms", -1)
    same_ms = [uuid7() for _ in range(10_000)]  # more than the 12-bit counter holds
    assert len(set(same_ms)) == len(same_ms) and sorted(same_ms) == same_ms
    assert same_ms[0].int >> 80 == 1_766_000_000_000
    # the counter ran out: the ids moved on to the next milliseconds, never back
    assert same_ms[-1].int >> 80 > 1_766_000_000_000


def test_uuid7_never_goes_back_when_the_clock_does(monkeypatch):
    monkeypatch.setattr(ids, "wall_ms", lambda: 1_766_000_000_500)
    monkeypatch.setattr(ids, "_last_ms", -1)
    first = uuid7()
    monkeypatch.setattr(ids, "wall_ms", lambda: 1_766_000_000_100)  # a clock step back
    assert uuid7() > first

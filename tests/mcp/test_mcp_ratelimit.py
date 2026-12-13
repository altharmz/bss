"""The in-memory rate limiter drops state it no longer needs (#698)."""

from bss_mcp.clock import FixedClock
from bss_mcp.ratelimit import MAX_KEYS, SWEEP_SECONDS, RateLimit


def test_refilled_buckets_are_dropped_on_the_next_sweep():
    clock = FixedClock()
    limit = RateLimit(clock, per_minute=10)
    for i in range(10_000):
        assert limit.take(f"10.0.{i // 256}.{i % 256}") is None
    assert len(limit._buckets) == 10_000

    clock.advance(max(SWEEP_SECONDS, 60 / 10) + 1)
    assert limit.take("live") is None

    assert list(limit._buckets) == ["live"]


def test_a_bucket_still_refilling_survives_the_sweep():
    clock = FixedClock()
    limit = RateLimit(clock, per_minute=120)  # 2 tokens a second
    assert limit.take("idle") is None
    clock.advance(SWEEP_SECONDS - 10)
    for _ in range(120):
        assert limit.take("busy") is None
    assert limit.take("busy") == 0.5

    clock.advance(10)  # sweep due: idle is full, busy has 20 of 120 back
    assert limit.take("other") is None

    assert set(limit._buckets) == {"busy", "other"}
    for _ in range(20):
        assert limit.take("busy") is None
    assert limit.take("busy") == 0.5


def test_the_key_count_is_capped_dropping_the_oldest_touched_first():
    clock = FixedClock()
    limit = RateLimit(clock, per_minute=10)
    for i in range(MAX_KEYS):
        limit.take(f"k{i}")
    limit.take("k0")  # touched again: now the newest
    limit.take("new")

    assert len(limit._buckets) == MAX_KEYS
    assert "k1" not in limit._buckets
    assert "k0" in limit._buckets and "new" in limit._buckets


def test_an_empty_bucket_still_refuses_until_it_refills():
    clock = FixedClock()
    limit = RateLimit(clock, per_minute=2)
    assert limit.take("ip") is None
    assert limit.take("ip") is None
    assert limit.take("ip") == 30.0
    clock.advance(30)
    assert limit.take("ip") is None

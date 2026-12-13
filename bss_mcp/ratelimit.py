"""Token bucket per key (a principal, or a client IP on the auth endpoints), in memory:
one process, and a restart only refills the buckets.

A bucket refilled to capacity is the same as no bucket, so at most every SWEEP_SECONDS a
take drops those; MAX_KEYS bounds the rest (least recently touched dropped first), so
distinct client IPs cannot grow the process without limit."""

from bss_mcp.clock import Clock

SWEEP_SECONDS = 60.0
MAX_KEYS = 50_000


class RateLimit:
    def __init__(self, clock: Clock, per_minute: int) -> None:
        self.clock = clock
        self.capacity = float(per_minute)
        self.rate = per_minute / 60.0
        # key -> (tokens, at), least recently touched first
        self._buckets: dict[str, tuple[float, float]] = {}
        self._swept_at = clock.monotonic()

    def take(self, key: str) -> float | None:
        """None if allowed (one token taken); otherwise the seconds until the next one."""
        now = self.clock.monotonic()
        if now - self._swept_at >= SWEEP_SECONDS:
            self._sweep(now)
        tokens, at = self._buckets.pop(key, (self.capacity, now))
        tokens = min(self.capacity, tokens + (now - at) * self.rate)
        wait = None if tokens >= 1 else (1 - tokens) / self.rate
        self._buckets[key] = (tokens - 1 if wait is None else tokens, now)
        while len(self._buckets) > MAX_KEYS:
            del self._buckets[next(iter(self._buckets))]
        return wait

    def _sweep(self, now: float) -> None:
        self._buckets = {
            key: (tokens, at)
            for key, (tokens, at) in self._buckets.items()
            if tokens + (now - at) * self.rate < self.capacity
        }
        self._swept_at = now

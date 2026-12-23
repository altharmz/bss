"""Time-ordered ids (UUIDv7, RFC 9562) for rows written at a high rate (#818).

Python 3.12 has no `uuid.uuid7`. The layout: 48 bits of Unix time in milliseconds, the
version (7), a 12-bit counter (RFC 9562 6.2 method 1, seeded at random each millisecond
with its top bit clear), the variant (0b10) and 62 random bits. Ids one process makes
sort in the order it made them, also within a millisecond; ids of different processes
stay unique through the random bits. The time is the wall clock (`app.clock.wall_ms`), never
the injected business clock. The time is never set back: a clock that steps back,
or a counter that runs out, continues from the last id's millisecond.
"""

import os
import threading
from uuid import UUID

from app.clock import wall_ms

_lock = threading.Lock()
_last_ms = -1
_counter = 0
_COUNTER_MAX = 0xFFF


def uuid7() -> UUID:
    global _last_ms, _counter
    with _lock:
        ms = wall_ms()
        if ms > _last_ms:
            _last_ms, _counter = ms, int.from_bytes(os.urandom(2)) & 0x7FF
        elif _counter < _COUNTER_MAX:
            _counter += 1
        else:  # 4096 ids in one millisecond: borrow the next one
            _last_ms, _counter = _last_ms + 1, int.from_bytes(os.urandom(2)) & 0x7FF
        ms, counter = _last_ms, _counter
    rand = int.from_bytes(os.urandom(8)) & ((1 << 62) - 1)
    return UUID(int=(ms << 80) | (0x7 << 76) | (counter << 64) | (0b10 << 62) | rand)

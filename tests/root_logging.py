"""The root logger's handlers and level, put back after a block that changes them (#687).

logsetup.configure (the app's and the worker's main) and alembic/env.py's fileConfig both
replace the root handlers, and with them the app's JSON handler, whose RequestIdFilter puts
request_id on a record and whose RedactFilter hides secrets. A test that left them changed
changed every later test in the same xdist worker, so a test's result depended on how xdist
split the suite."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager


@contextmanager
def kept() -> Iterator[None]:
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    try:
        yield
    finally:
        root.handlers[:] = handlers
        root.setLevel(level)

"""Changes to the root logging do not outlive the test that made them (#687): the conftest
fixture runs every test inside tests/root_logging.kept()."""

import io
import logging
from logging.config import fileConfig

from app import logsetup
from tests import root_logging


def app_handlers() -> list[logging.Handler]:
    return [h for h in logging.getLogger().handlers if getattr(h, "_bss_json_handler", False)]


def request_id_of_a_record() -> str | None:
    """What the app's handler puts on a record logged during a request."""
    record = logging.LogRecord("app.api", logging.WARNING, __file__, 1, "x", None, None)
    token = logsetup.request_id.set("rid-687")
    try:
        for handler in app_handlers():
            handler.filter(record)
    finally:
        logsetup.request_id.reset(token)
    return getattr(record, "request_id", None)


def test_the_app_handler_comes_back_after_configure_and_alembic():
    root = logging.getLogger()
    before, level = list(root.handlers), root.level
    assert request_id_of_a_record() == "rid-687"  # app.main configured the app's handler

    with root_logging.kept():
        logsetup.configure("worker", io.StringIO())  # what the worker's main does
        fileConfig("alembic.ini", disable_existing_loggers=False)  # what alembic/env.py does
        assert app_handlers() == []

    assert root.handlers == before
    assert root.level == level
    assert request_id_of_a_record() == "rid-687"

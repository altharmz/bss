"""make test-changed (`pytest -n auto --testmon`) passes on a change that adds a test file (#666).

pytest-testmon 2.2.0 counted an xdist worker only once it reported ready: a fast worker that
finished collecting before a slow one was ready let the controller record the new file's tests
(`sync_db_fs_tests`), the slow worker then read them as unchanged and skipped the file, and
xdist stopped with "Different tests were collected". The project below runs in its own
directory; its conftest holds gw1 back so the race happens on every run.
"""

import os
import subprocess
import sys
import textwrap

CONFTEST = """
import os
import time

import pytest


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    if os.environ.get("PYTEST_XDIST_WORKER") == "gw1" and os.environ.get("HOLD_BACK_GW1"):
        time.sleep(3)
"""


def run_pytest(project, **env):
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-n", "2", "--testmon"],
        cwd=project,
        env={key: value for key, value in os.environ.items() if not key.startswith("PYTEST_")}
        | env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_a_new_test_file_is_collected_by_every_worker(tmp_path):
    (tmp_path / "pytest.ini").write_text("[pytest]\naddopts = -q\n")
    (tmp_path / "conftest.py").write_text(textwrap.dedent(CONFTEST))
    (tmp_path / "test_old.py").write_text("def test_old():\n    assert True\n")
    recorded = run_pytest(tmp_path)
    assert recorded.returncode == 0, recorded.stdout + recorded.stderr

    (tmp_path / "test_new.py").write_text("def test_new():\n    assert True\n")
    changed = run_pytest(tmp_path, HOLD_BACK_GW1="1")

    assert "Different tests were collected" not in changed.stdout, changed.stdout
    assert changed.returncode == 0, changed.stdout + changed.stderr
    assert "1 passed" in changed.stdout, changed.stdout

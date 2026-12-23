"""The Makefile's test order (#730): make test, test-smoke and test-files run shuffled by
pytest-randomly and take SEED=<n> to repeat a run's order; the testmon targets run in
collected order (-p no:randomly). The plugin's own side is tests/harness/test_test_order.py."""

import os
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHUFFLED = {
    "test": [],
    "test-smoke": [],
    "test-files": ["TESTS=tests/a.py"],
}
# a make that runs this suite (make test SEED=...) passes its variables on through these
MAKE_ENV = {"MAKEFLAGS", "MFLAGS", "MAKELEVEL", "MAKEOVERRIDES", "SEED"}
TESTMON = {
    "test-changed": [],
    "test-recorded": [],
    "test-marked": ["MARKS=slow"],
}


def pytest_commands(target, *variables):
    """The pytest command lines `make -n` prints for the target (nothing runs)."""
    result = subprocess.run(  # noqa: S603 - fixed make invocation in the repository
        ["make", "-n", "--no-print-directory", "-C", str(ROOT), target, *variables],  # noqa: S607
        env={key: value for key, value in os.environ.items() if key not in MAKE_ENV},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return [line for line in result.stdout.splitlines() if re.search(r"\bpytest -n auto\b", line)]


class TestOrderTests(unittest.TestCase):
    def test_the_shuffled_targets_take_a_seed(self):
        for target, variables in SHUFFLED.items():
            with self.subTest(target=target):
                (default,) = pytest_commands(target, *variables)
                self.assertNotIn("randomly", default)
                (seeded,) = pytest_commands(target, *variables, "SEED=4242")
                self.assertIn("pytest -n auto --randomly-seed=4242 ", seeded)

    def test_the_testmon_targets_keep_the_collected_order(self):
        for target, variables in TESTMON.items():
            with self.subTest(target=target):
                (command,) = pytest_commands(target, *variables, "SEED=4242")
                self.assertIn("pytest -n auto -p no:randomly --testmon", command)
                self.assertNotIn("--randomly-seed", command)

    def test_the_plugin_is_pinned_in_both_files(self):
        for name in ("requirements-dev.txt", "constraints-dev.txt"):
            with self.subTest(file=name):
                pins = re.findall(r"^pytest-randomly==\S+$", (ROOT / name).read_text(), re.M)
                self.assertEqual(len(pins), 1)


if __name__ == "__main__":
    unittest.main()

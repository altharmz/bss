"""The suite runs in shuffled order (#730): pytest-randomly is installed, so an order-dependent
test fails on a pull request instead of in the nightly run, and the run names its seed at
the end, where -q (addopts) still prints it. The Makefile side (SEED=, testmon in collected
order) is scripts/test_test_order.py."""

from types import SimpleNamespace

import pytest

from tests.conftest import order_line, pytest_terminal_summary

pytestmark = pytest.mark.smoke


def test_this_run_is_shuffled_with_a_seed(pytestconfig):
    if pytestconfig.pluginmanager.is_blocked("randomly"):
        # the testmon targets (test-recorded: the hook's full run) keep the collected order
        # on purpose with -p no:randomly; installed-but-missing still fails below
        pytest.skip("-p no:randomly: a collected-order run")
    assert pytestconfig.pluginmanager.hasplugin("randomly")
    assert pytestconfig.getoption("randomly_reorganize")
    assert isinstance(pytestconfig.getoption("randomly_seed"), int)


def config(plugin=True, reorganize=True, seed=1234):
    options = {"randomly_reorganize": reorganize, "randomly_seed": seed}
    return SimpleNamespace(
        pluginmanager=SimpleNamespace(hasplugin=lambda name: plugin and name == "randomly"),
        getoption=options.__getitem__,
    )


def test_the_summary_names_the_seed_and_how_to_repeat_it():
    written = []
    reporter = SimpleNamespace(write_line=written.append)

    pytest_terminal_summary(reporter, 0, config(seed=1234))

    assert written == [
        "test order: shuffled with --randomly-seed=1234 (make test SEED=1234 repeats it)"
    ]


@pytest.mark.parametrize(
    "settings",
    [{"plugin": False}, {"reorganize": False}],
    ids=["-p no:randomly", "--randomly-dont-reorganize"],
)
def test_a_run_in_collected_order_names_no_seed(settings):
    written = []

    pytest_terminal_summary(SimpleNamespace(write_line=written.append), 0, config(**settings))

    assert order_line(config(**settings)) is None
    assert written == []

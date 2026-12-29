"""A long billing run does not hold up the usage feed and prepaid work (#911,
app/worker/loop.py, `RunPause`): between two accounts the coordinator does the other steps
of a wake-up and goes on billing, and the run's bills are those of a run without a pause.

Time is virtual, as in test_worker_step_durations.py: the loop's monotonic clock moves only
when an account is billed or a stubbed step says so, so no test waits and
host load cannot add or drop a pause.
"""
# ruff: noqa: F811

import logging
from datetime import timedelta
from types import SimpleNamespace
from uuid import UUID

import psycopg
import pytest

from app import db as app_db
from app.clock import FixedClock
from app.repository import billing
from app.worker import db as worker_db
from app.worker import loop, process
from loadtest import reconcile
from tests import scratch_db
from tests.builders.prepaid.usage import MSISDN, line_on
from tests.builders.resources.network_provisioning import stub, world  # noqa: F401 - fixtures
from tests.builders.worker.logs import worker_lines
from tests.builders.worker.worker_failures import accounts_with_products
from tests.builders.worker.worker_process import DEC1, at
from tests.builders.worker.worker_schedule import RUN_AT
from tests.conftest import _create_database, _drop_database
from tests.timeline import TZ

POSTPAID = 4
DUE = at(DEC1, 0, 30)
pytestmark = pytest.mark.capability("worker.runPause")


class VirtualTime:
    now = 0.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def long_run(api, db_conn, world, stub, monkeypatch, migrated_db_url):
    """POSTPAID accounts with a product and one prepaid account whose plan ended unrenewed,
    all to bill on Dec 1, and an sms record waiting in the usage feed. Each account takes
    `seconds` (a pause's worth) to bill; `seen` holds what was done when it started."""
    line_on(api, db_conn, world.off, world.acc)
    postpaid = accounts_with_products(api, POSTPAID)
    db_conn.close()  # its ownership lock goes with it
    monkeypatch.setattr(loop, "scheduled", lambda *args: SimpleNamespace(gap=None, dates=[DEC1]))
    clock = VirtualTime()
    monkeypatch.setattr(loop, "monotonic", clock)
    run = SimpleNamespace(
        time=clock,
        seconds=loop.PAUSE_SECONDS,
        seen=[],
        postpaid=postpaid,
        prepaid=UUID(world.acc["id"]),
        url=migrated_db_url,
    )
    real = process.bill_account

    def bill(conn, account_id, current, **kwargs):
        run.seen.append(done(conn))
        clock.now += run.seconds
        return real(conn, account_id, current, **kwargs)

    monkeypatch.setattr(process, "bill_account", bill)
    feed(stub)
    return run


def feed(stub) -> None:
    stub.inject_usage("during-the-run", "sms", 1, DUE - timedelta(minutes=5), msisdn=MSISDN)


def done(conn) -> dict:
    row = conn.execute(
        "SELECT (SELECT count(*) FROM usage_record),"
        " (SELECT count(*) FROM prepaid_command WHERE kind = 'renewal' AND state = 'completed'),"
        " (SELECT count(*) FROM billing_run_account),"
        " (SELECT status::text FROM billing_run WHERE kind = 'daily' AND run_date = %s)",
        (DEC1,),
    ).fetchone()
    return dict(zip(("usage", "renewals", "outcomes", "run"), row, strict=True))


def wake(url, **kwargs) -> loop.Tick:
    conn = worker_db.connect(url)
    try:
        return loop.tick(conn, clock=FixedClock(DUE), tz=TZ, run_at=RUN_AT, **kwargs)
    finally:
        conn.close()


def outcomes(url) -> tuple[dict, str]:
    with psycopg.connect(url, autocommit=True) as conn:
        run = billing.get_run(conn, DEC1)
        return billing.outcomes(conn, run["id"]), run["status"]


def assert_billed_once(run) -> None:
    rows, status = outcomes(run.url)
    assert status == "completed"
    assert set(rows) == {*run.postpaid, run.prepaid}
    assert {(o["status"], o["attempts"]) for o in rows.values()} == {("ok", 1)}


def test_usage_and_a_due_renewal_are_processed_while_the_run_goes_on(long_run):
    result = wake(long_run.url)
    assert result.billed == [DEC1]
    assert long_run.seen[0] == {"usage": 0, "renewals": 0, "outcomes": 0, "run": "running"}
    # done in the first pause, after one account, with the others still to bill
    assert long_run.seen[1] == {"usage": 1, "renewals": 1, "outcomes": 1, "run": "running"}
    assert len(long_run.seen) == POSTPAID + 1
    assert result.pauses == POSTPAID + 1
    assert_billed_once(long_run)


def test_a_run_shorter_than_a_pause_is_not_interrupted(long_run):
    long_run.seconds = loop.PAUSE_SECONDS / (POSTPAID + 2)
    result = wake(long_run.url)
    assert result.pauses == 0
    assert {(seen["usage"], seen["renewals"]) for seen in long_run.seen} == {(0, 0)}
    with psycopg.connect(long_run.url, autocommit=True) as conn:  # the wake-up did them after
        assert (done(conn)["usage"], done(conn)["renewals"]) == (1, 1)


def test_the_bills_are_those_of_a_run_without_a_pause(long_run, stub):
    app_db.close(long_run.url)
    names = [scratch_db.name("test") for _ in range(2)]
    source = long_run.url.rsplit("/", 1)[1]
    digests, pauses = [], []
    try:
        for name, seconds in zip(names, (0.0, loop.PAUSE_SECONDS), strict=True):
            url = _create_database(name, template=source)
            stub.reset()  # the network of each copy: the same record waits in its feed
            feed(stub)
            long_run.seconds = seconds
            pauses.append(wake(url).pauses)
            report = reconcile.run(url, day=DEC1)
            assert [c["name"] for c in report["checks"] if c["status"] != "pass"] == []
            digests.append(report["digest"]["parts"])
    finally:
        for name in names:
            _drop_database(name)
    assert pauses == [0, POSTPAID + 1]
    assert digests[0] == digests[1]


def test_the_next_pause_waits_as_long_as_the_last_one_took(long_run, monkeypatch):
    real = loop.process_notifications

    def slow(*args, **kwargs):
        long_run.time.now += 2 * loop.PAUSE_SECONDS
        return real(*args, **kwargs)

    monkeypatch.setattr(loop, "process_notifications", slow)
    assert wake(long_run.url).pauses == 3  # after accounts 1, 3 and 5, not after each
    assert [seen["usage"] for seen in long_run.seen] == [0, 1, 1, 1, 1]


def test_the_full_review_waits_for_the_end_of_the_run(long_run, monkeypatch):
    calls = []
    real = loop.process_dunning

    def dunning(conn, **kwargs):
        swept = conn.execute(
            "SELECT count(*) FROM account_review_sweep WHERE swept_on = %s", (DEC1,)
        ).fetchone()[0]
        calls.append((kwargs["full"], swept))
        return real(conn, **kwargs)

    monkeypatch.setattr(loop, "process_dunning", dunning)
    result = wake(long_run.url)
    # each pause: the marked accounts only and no sweep recorded; then the wake-up's own
    assert calls == [(False, 0)] * (POSTPAID + 1) + [(True, 0)]
    assert result.reviewed is None


def test_an_error_in_a_pause_does_not_fail_the_run(long_run, monkeypatch, caplog):
    real = loop.process_dunning

    def broken(conn, **kwargs):
        if not kwargs["full"]:
            raise RuntimeError("injected bug")
        return real(conn, **kwargs)

    monkeypatch.setattr(loop, "process_dunning", broken)
    with caplog.at_level(logging.ERROR, logger="app.worker"):
        result = wake(long_run.url)
    assert result.billed == [DEC1]
    assert (
        worker_lines(caplog, logging.ERROR)
        == ["the other work during a billing run failed; the run goes on"] * result.pauses
    )
    assert_billed_once(long_run)


def test_a_stop_during_a_pause_bills_no_further_account(long_run, monkeypatch):
    stop = []
    real = loop.process_commands

    def stopping(*args, **kwargs):
        stop.append(True)
        return real(*args, **kwargs)

    monkeypatch.setattr(loop, "process_commands", stopping)
    result = wake(long_run.url, checkpoint=lambda: bool(stop))
    assert result.stopped and result.billed == []
    rows, status = outcomes(long_run.url)
    assert (len(rows), status) == (1, "running")
    stop.clear()
    monkeypatch.setattr(loop, "process_commands", real)
    assert wake(long_run.url).billed == [DEC1]  # the next worker takes the run over
    assert_billed_once(long_run)


def test_a_worker_lost_in_a_pause_loses_no_usage_and_bills_nobody_twice(
    long_run, stub, monkeypatch
):
    """The connection dies between storing a usage batch and acknowledging it: the run
    stays running for a takeover, and the batch the network sends again is stored once."""
    conn = worker_db.connect(long_run.url)

    def lost(ids):
        conn.close()
        raise OSError("the worker is gone")

    with monkeypatch.context() as dying:
        dying.setattr(stub, "ack_usage", lost)
        with pytest.raises(psycopg.OperationalError):
            loop.tick(conn, clock=FixedClock(DUE), tz=TZ, run_at=RUN_AT)
    rows, status = outcomes(long_run.url)
    assert (len(rows), status) == (1, "running")
    assert len(stub.usage_queue) == 1  # not acknowledged
    assert wake(long_run.url).billed == [DEC1]
    assert_billed_once(long_run)
    with psycopg.connect(long_run.url, autocommit=True) as after:
        assert (done(after)["usage"], done(after)["renewals"]) == (1, 1)
    assert stub.usage_queue == []

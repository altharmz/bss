"""The parallel billing run with real processes (#782): the coordinator
(`python -m app.worker`) and billing workers of the pool (`--role pool`) on one database,
on a pinned clock, as in tests/worker/test_worker_signals.py.

One dataset is built and its run of Dec 2 started (its accounts queued, one of them
deleted before any claim), then the database is cloned once per case, so every case bills
exactly the same accounts and the billing digest (loadtest/billing-digest.sql, ids
included) must be the same: the coordinator alone, with 1 and 3 billing workers, with a
billing worker killed inside an account, and with the coordinator killed mid-run. The
run's members: healthy accounts, one blocked (it failed on Dec 1), one that fails
(BillingError) on Dec 2, and a deleted one. After every case the financial
reconciliation (`make reconcile`'s checks) passes.

The run of Dec 2 was started by a worker that is gone, so each case begins with a
takeover (attempt 2), the same in every case.
"""

import re
import signal
import subprocess
import threading
import time
import uuid
from types import SimpleNamespace

import psycopg
import pytest

from app import db as app_db
from app.repository import billing
from app.worker import db as worker_db
from app.worker import pool as pool_loop
from app.worker.runs import start_run
from loadtest import reconcile
from tests import apidata, scratch_db, timeline
from tests.builders.worker.worker_failures import accounts_with_products
from tests.builders.worker.worker_process import DEC1, DEC2, NOV20, add, at, run, set_currency
from tests.builders.worker.worker_signals import finish, start, wait_until_blocked
from tests.collector import attributes, collector
from tests.conftest import _create_database, _drop_database
from tests.timeline import TZ

DEC2_DUE = "2026-12-02T00:30:00+03:00"  # the run of Dec 2 is due
HEALTHY = 12
POOL = worker_db.POOL_APPLICATION
BILLED = re.compile(r"this billing worker billed (\d+) accounts")


@pytest.fixture
def dataset(api, db_conn, migrated_db_url):
    """The source database: Dec 1 billed (x1 failed), the run of Dec 2 started by a worker
    that is gone, with d deleted after its accounts were queued. Nothing stays connected,
    so it can be cloned. Its account ids by role."""
    api.clock.set(timeline.NOW)
    healthy = apidata.sellable_offering(api, value=300)
    fragile1 = apidata.sellable_offering(api, value=500)
    fragile2 = apidata.sellable_offering(api, value=700)
    api.clock.set(at(NOV20, 9))
    accounts = [apidata.account(api) for _ in range(HEALTHY)]
    for acc in accounts:
        add(api, acc, healthy, DEC1, on=at(NOV20))
    x1, x2 = apidata.account(api), apidata.account(api)
    add(api, x1, fragile1, DEC1, on=at(NOV20))
    add(api, x2, fragile2, DEC1, on=at(NOV20))
    worker = worker_db.connect(migrated_db_url)
    try:
        set_currency(worker, fragile1["id"], "EUR")  # x1 fails on Dec 1, is blocked on Dec 2
        assert run(worker, api.clock, DEC1)["status"] == "failed"
        set_currency(worker, fragile2["id"], "EUR")  # x2 fails on Dec 2
        api.clock.set(at(DEC1, 10))
        doomed = apidata.account(api)  # opened Dec 1: a member of Dec 2 only, no history
        api.clock.set(at(DEC2, 0, 30))
        started = start_run(worker, DEC2, now=api.clock.now(), trigger="scheduled", tz=TZ.key)
        assert started.run["member_count"] == HEALTHY + 3
        assert len(billing.queued_accounts(worker, started.run["id"])) == HEALTHY + 3
        assert api.delete(doomed["href"]).status_code == 204  # queued, not claimed
    finally:
        worker.close()  # the worker that started Dec 2 is gone
    db_conn.close()
    app_db.close(migrated_db_url)
    ids = {
        "healthy": sorted(uuid.UUID(acc["id"]) for acc in accounts),
        "x1": uuid.UUID(x1["id"]),
        "x2": uuid.UUID(x2["id"]),
        "doomed": uuid.UUID(doomed["id"]),
    }
    return migrated_db_url, ids


@pytest.fixture
def clone(dataset):
    """Clones of the dataset, dropped at the end: clone() -> its URL."""
    source, _ = dataset
    made: list[str] = []

    def make() -> str:
        name = scratch_db.name("test")
        for _ in range(50):  # a closed session can take a moment to leave the source
            try:
                url = _create_database(name, template=source.rsplit("/", 1)[1])
                break
            except psycopg.errors.ObjectInUse:
                time.sleep(0.1)
        else:
            raise AssertionError("the dataset stayed in use")
        made.append(name)
        return url

    yield make
    for name in made:
        _drop_database(name)


def coordinator(url, tmp_path, *args):
    return start(url, tmp_path, *args, WORKER_FAKE_NOW=DEC2_DUE)


def pool(url, tmp_path, n, *args):
    return start(
        url,
        tmp_path,
        "--role",
        "pool",
        *args,
        WORKER_FAKE_NOW=DEC2_DUE,
        WORKER_LIVENESS_FILE=str(tmp_path / f"pool-{n}-alive"),
    )


def queue_size(url) -> int:
    with psycopg.connect(url, autocommit=True) as conn:
        return conn.execute("SELECT count(*) FROM billing_run_queue").fetchone()[0]


def sessions(url, application) -> int:
    with psycopg.connect(url, autocommit=True) as conn:
        return conn.execute(
            "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"
            " AND application_name = %s",
            (application,),
        ).fetchone()[0]


def until(check, what: str, seconds: float = 60) -> None:
    ends = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < ends, f"timed out waiting for {what}"
        time.sleep(0.1)


def kill(process: subprocess.Popen) -> str:
    process.kill()
    assert process.wait(timeout=10) == -signal.SIGKILL
    return finish(process, timeout=10)[1]


def result(url, ids) -> dict:
    """The run of Dec 2 after a case: its row, outcomes, digest and reconciliation."""
    report = reconcile.run(url, day=DEC2)
    with psycopg.connect(url, autocommit=True) as conn:
        dec2 = billing.get_run(conn, DEC2)
        outcomes = billing.outcomes(conn, dec2["id"])
        repeated = conn.execute(
            "SELECT count(*) FROM (SELECT 1 FROM applied_customer_billing_rate"
            " GROUP BY billing_account_id, product_id, charge_type, period HAVING count(*) > 1) d"
        ).fetchone()[0]
        queue = conn.execute("SELECT count(*) FROM billing_run_queue").fetchone()[0]
    assert [c["name"] for c in report["checks"] if c["status"] != "pass"] == []
    assert repeated == 0  # nobody billed twice for one period
    assert queue == 0
    assert ids["doomed"] not in outcomes
    statuses = {a: o["status"] for a, o in outcomes.items()}
    assert statuses == {
        **dict.fromkeys(ids["healthy"], "ok"),
        ids["x1"]: "blocked",
        ids["x2"]: "failed",
    }
    # an ok account is never processed again (a takeover queues only the others again)
    assert {o["attempts"] for o in outcomes.values() if o["status"] == "ok"} == {1}
    assert (dec2["status"], dec2["failure_kind"]) == ("failed", "accounts")
    assert (dec2["member_count"], dec2["ok_count"], dec2["failed_count"]) == (
        HEALTHY + 2,
        HEALTHY,
        1,
    )
    return {"digest": report["digest"]["parts"], "run": dec2}


def run_with_pool(url, tmp_path, workers: int) -> int:
    """The coordinator with workers - 1 billing workers; the accounts the pool billed."""
    pools = [pool(url, tmp_path, n, "--once") for n in range(workers - 1)]
    try:
        if pools:  # the pool has started on the queue before the coordinator comes
            until(lambda: queue_size(url) < HEALTHY + 3, "the pool's first account")
        code, output = finish(coordinator(url, tmp_path, "--once"))
        assert code == 0, output
        billed = 0
        for process in pools:
            code, output = finish(process)
            assert code == 0, output
            billed += sum(int(n) for n in BILLED.findall(output))
    finally:
        for process in pools:
            if process.poll() is None:
                process.kill()
    return billed


@pytest.mark.capability("worker.parallelBilling")
def test_the_digest_is_equal_with_1_2_and_4_workers(dataset, clone, tmp_path):
    _, ids = dataset
    results = {}
    for workers in (1, 2, 4):
        url = clone()
        billed = run_with_pool(url, tmp_path, workers)
        results[workers] = result(url, ids)
        assert results[workers]["run"]["attempt"] == 2  # the takeover
        assert (billed > 0) == (workers > 1), (workers, billed)
    assert results[2]["digest"] == results[1]["digest"]
    assert results[4]["digest"] == results[1]["digest"]


@pytest.mark.capability("worker.parallelBilling")
def test_the_digest_is_equal_with_tracing_on_and_with_a_dead_collector(
    dataset, clone, tmp_path, monkeypatch
):
    """#936. One trace per account, no value of a customer in any, and a billing run that
    does not care whether anybody listens."""
    _, ids = dataset
    baseline = clone()
    run_with_pool(baseline, tmp_path, 1)
    expected = result(baseline, ids)["digest"]

    monkeypatch.setenv("BSS_TRACING_SAMPLE", "1")
    traced = clone()
    with collector() as kept:
        monkeypatch.setenv("BSS_TRACING_URL", kept.url)
        run_with_pool(traced, tmp_path, 2)  # the coordinator and one worker of the pool
    assert result(traced, ids)["digest"] == expected

    spans = kept.spans()
    accounts = [s for s in spans if s.name == "bill account"]
    (wake,) = [s for s in spans if s.name == "wake-up"]
    assert len({s.trace_id for s in accounts} | {wake.trace_id}) == len(accounts) + 1
    assert not any(s.parent_span_id for s in [*accounts, wake])
    of_dec2 = [s for s in accounts if attributes(s)["bss.run_date"] == DEC2.isoformat()]
    assert len(of_dec2) >= HEALTHY + 2  # the others: the retry of Dec 1's failed account
    failed = [s for s in of_dec2 if attributes(s).get("bss.outcome") == "failed"]
    assert failed and all(s.status.code == 2 and not s.status.message for s in failed)
    assert attributes(wake)["bss.request_id"].startswith("wake-")
    for account in accounts:
        inside = [s for s in spans if s.parent_span_id == account.span_id]
        assert inside and {s.trace_id for s in inside} == {account.trace_id}
    with psycopg.connect(traced) as conn:
        names = conn.execute(
            "SELECT given_name FROM party UNION SELECT family_name FROM party"
            " UNION SELECT name FROM customer UNION SELECT name FROM billing_account"
        ).fetchall()
    assert names
    text = kept.text()
    for value in [*(n for (n,) in names if n), *map(str, ids["healthy"]), str(ids["x2"])]:
        assert value not in text, value

    dead = clone()
    monkeypatch.setenv("BSS_TRACING_URL", "http://127.0.0.1:9/v1/traces")  # nobody listens
    run_with_pool(dead, tmp_path, 2)
    assert result(dead, ids)["digest"] == expected


@pytest.mark.capability("worker.parallelBilling")
def test_a_billing_worker_killed_inside_an_account_bills_nobody_twice(dataset, clone, tmp_path):
    _, ids = dataset
    baseline = clone()
    run_with_pool(baseline, tmp_path, 1)
    expected = result(baseline, ids)["digest"]

    url = clone()
    held = ids["healthy"][2]  # the pool bills the accounts before it first, in id order
    holder = psycopg.connect(url)
    holder.execute("SELECT id FROM billing_account WHERE id = %s FOR UPDATE", (held,))
    worker = pool(url, tmp_path, 0)  # the loop, alone: no coordinator yet
    try:
        wait_until_blocked(url, worker, application=POOL)
        output = kill(worker)  # inside held's transaction, after its claim
        holder.rollback()
    finally:
        holder.close()
        if worker.poll() is None:
            worker.kill()
    until(lambda: sessions(url, POOL) == 0, "the killed session to end")
    with psycopg.connect(url, autocommit=True) as conn:
        dec2 = billing.get_run(conn, DEC2)
        assert held in billing.queued_accounts(conn, dec2["id"]), output  # back in the queue
        assert held not in billing.outcomes(conn, dec2["id"])
        members = sorted([*ids["healthy"], ids["x1"], ids["x2"]])
        before = {a for a in members if a < held}
        assert set(billing.outcomes(conn, dec2["id"])) == before  # the accounts before it

    code, output = finish(coordinator(url, tmp_path, "--once"))
    assert code == 0, output
    assert result(url, ids)["digest"] == expected


@pytest.mark.capability("worker.parallelBilling")
def test_the_standby_takes_over_a_killed_coordinator_and_the_digest_is_equal(
    dataset, clone, tmp_path
):
    _, ids = dataset
    baseline = clone()
    run_with_pool(baseline, tmp_path, 1)
    expected = result(baseline, ids)["digest"]

    url = clone()
    held = ids["healthy"][2]  # the coordinator bills the accounts before it, in id order
    holder = psycopg.connect(url)
    holder.execute("SELECT id FROM billing_account WHERE id = %s FOR UPDATE", (held,))
    first = coordinator(url, tmp_path)  # the loop
    worker = None
    try:
        wait_until_blocked(url, first)
        worker = pool(url, tmp_path, 0)  # the pool drains beside it
        until(lambda: queue_size(url) <= HEALTHY - 2, "the pool's accounts")
        kill(first)  # mid-run, inside held's transaction
        holder.rollback()
        until(lambda: queue_size(url) == 0, "the pool to drain the run without a coordinator")
        with psycopg.connect(url, autocommit=True) as conn:
            assert billing.get_run(conn, DEC2)["status"] == "running"  # nobody closed it
        code, output = finish(coordinator(url, tmp_path, "--once"))  # the standby
        assert code == 0, output
        worker.send_signal(signal.SIGTERM)
        code, output = finish(worker)
        assert code == 0, output
        assert sum(int(n) for n in BILLED.findall(output)) > 0
    finally:
        holder.close()
        for process in (first, worker):
            if process is not None and process.poll() is None:
                process.kill()
    done = result(url, ids)
    assert done["run"]["attempt"] == 3  # the killed coordinator's takeover, then the standby's
    assert done["digest"] == expected


@pytest.mark.capability("worker.signals")
def test_sigterm_lets_a_billing_worker_finish_the_account_in_hand(api, migrated_db_url, tmp_path):
    first, held, last = accounts_with_products(api)
    owner = worker_db.connect(migrated_db_url)  # holds the ownership: no coordinator drains
    holder = psycopg.connect(migrated_db_url)
    api.clock.set(at(DEC1, 0, 30))
    started = start_run(owner, DEC1, now=api.clock.now(), trigger="scheduled", tz=TZ.key)
    holder.execute("SELECT id FROM billing_account WHERE id = %s FOR UPDATE", (held,))
    worker = start(migrated_db_url, tmp_path, "--role", "pool")
    try:
        wait_until_blocked(migrated_db_url, worker, application=POOL)
        worker.send_signal(signal.SIGTERM)
        time.sleep(0.5)  # the signal is in; the account is still blocked
        holder.rollback()  # release: the billing worker finishes the account in hand
        code, output = finish(worker)
    finally:
        holder.close()
        if worker.poll() is None:
            worker.kill()
    try:
        assert code == 0, output
        outcomes = billing.outcomes(owner, started.run["id"])
        assert (outcomes[first]["status"], outcomes[held]["status"]) == ("ok", "ok")
        assert last not in outcomes  # no claim after the signal
        assert billing.queued_accounts(owner, started.run["id"]) == [last]
        assert billing.get_run(owner, DEC1)["status"] == "running"  # the coordinator closes it
    finally:
        owner.close()


def test_the_pool_refuses_an_unknown_role(migrated_db_url, tmp_path):
    code, output = finish(start(migrated_db_url, tmp_path, "--role", "other"))
    assert code == 2
    assert "invalid choice" in output


def test_a_schema_check_that_failed_is_repeated_on_the_open_connection(monkeypatch, tmp_path):
    """The check can fail (a lock timeout) while its connection stays open: the worker checks
    again and works, rather than step a pool it never built."""
    stop = threading.Event()
    checked, stepped = [], []

    def check(conn):
        checked.append(conn)
        if len(checked) == 1:
            raise psycopg.errors.LockNotAvailable("locked")
        return SimpleNamespace(status="ok")

    class FakePool:
        def __init__(self, conn, **kwargs) -> None:
            self.conn = conn

        def step(self) -> bool:
            stepped.append(self.conn)
            stop.set()
            return False

        def finish(self) -> None:
            pass

        def finish_review(self) -> None:
            pass

    ticks = iter(range(5))

    def wait(timeout=None) -> bool:
        return stop.is_set() or next(ticks, None) is None  # the bug would loop for ever

    monkeypatch.setattr(stop, "wait", wait)
    monkeypatch.setattr(pool_loop, "Pool", FakePool)
    monkeypatch.setattr(pool_loop.schema_version, "check", check)
    opened = []

    def connect():
        opened.append(SimpleNamespace(closed=False, broken=False, close=lambda: None))
        return opened[-1]

    alive = tmp_path / "alive"
    assert pool_loop.run(clock=None, tz=None, stop=stop, liveness=alive, connect=connect) == 0
    assert len(opened) == 1 and checked == opened * 2 and stepped == opened

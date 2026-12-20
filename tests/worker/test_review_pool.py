"""The parallel full prepaid review with real processes (#783): the coordinator
(`python -m app.worker`) and billing workers of the pool (`--role pool`) on one database,
on a pinned clock, as in tests/worker/test_billing_pool.py.

One dataset is built and cloned once per case, so every case reviews exactly the same
accounts on the same business date and the review digest (loadtest/review-digest.sql:
product statuses, lifecycle attempts, zero-balance dates, events and messages, ids
included) must be the same: the coordinator alone, with 1 and 3 billing workers, and with
a coordinator and then a billing worker killed inside an account. On the date, the
lines of group A have their suspension due (the lifecycle pass), and the plans of group B
end (the entitlement pass turns them suspended). Billing has nothing to do: the date is
billed in the dataset.

To show the pool taking part, not only an equal result, each case holds the row lock of
the first account of the lifecycle queue until the billing workers have reviewed the
others: the coordinator waits on it, inside that account's transaction.
"""

import re
import signal
import subprocess
import time
import uuid
from datetime import timedelta
from pathlib import Path

import psycopg
import pytest

from app import db as app_db
from app.clock import FixedClock
from app.repository import lifecycle as lifecycle_repo
from app.worker import db as worker_db
from app.worker.process import bill_date
from loadtest import reconcile
from tests import scratch_db, timeline
from tests.builders.prepaid.prepaid_lifecycle import SimpleNamespaceWorld, at, go
from tests.builders.prepaid.prepaid_orders import shop
from tests.builders.prepaid.prepaid_renewal_producer import tick
from tests.builders.resources.network_provisioning import buy as buy_line
from tests.builders.resources.network_provisioning import (
    make_line,
    stub,  # noqa: F401 - fixture
)
from tests.builders.worker.worker_signals import finish, start, wait_until_blocked
from tests.conftest import _create_database, _drop_database
from tests.timeline import TZ

GROUP_A = 6  # lines whose suspension is due on the date
GROUP_B = 4  # plans that end on the date
POOL = worker_db.POOL_APPLICATION
REVIEWED = re.compile(r"this billing worker reviewed (\d+) accounts of the (\w+) pass")
DIGEST = Path("loadtest/review-digest.sql").read_text()


def line(api, db_conn, n, day=None):
    """A prepaid account with one numbered line, paid for one month and nothing left."""
    api.clock.set(timeline.NOW)  # the offering's price starts at the next midnight
    off, acc = shop(api, db_conn, funds="12", amount=10, numbers=True)
    if day is not None:
        api.clock.set(at(day))
    make_line(api, off)
    order = buy_line(api, SimpleNamespaceWorld(off, acc), f"12125551{n:03d}")
    tick(db_conn, api.clock.now())
    placed = api.get(order["href"]).json()
    assert placed["state"] == "completed", str(placed)
    return uuid.UUID(acc["id"])


def due_of(db_conn, account_id):
    return db_conn.execute(
        "SELECT upper(period) FROM funded_interval WHERE billing_account_id = %s",
        (account_id,),
    ).fetchone()[0]


@pytest.fixture
def dataset(api, db_conn, migrated_db_url):
    """The source database before the full review of `day`, with nothing connected, so it
    can be cloned; its account ids by group and the date."""
    grace = lifecycle_repo.settings(db_conn).grace_days
    db_conn.commit()
    group_a = [line(api, db_conn, n) for n in range(GROUP_A)]
    due = due_of(db_conn, group_a[0])
    day = due + timedelta(days=grace)  # A's suspension is due, B's plan ends
    length = due - api.clock.now().astimezone(TZ).date()
    group_b = [line(api, db_conn, 500 + n, day - length) for n in range(GROUP_B)]
    assert {due_of(db_conn, a) for a in group_a} == {due}
    assert {due_of(db_conn, b) for b in group_b} == {day}
    go(api, db_conn, due)  # A's plans end: suspended, renewal produced, in grace
    go(api, db_conn, day - timedelta(days=1))  # the last full review before the date
    # the date is billed (on the connection the ticks own billing with), so the review is
    # all the coordinator has to do with these accounts on it
    clock = FixedClock(at(day, 0))
    assert bill_date(db_conn, day, clock=clock, tz=TZ, trigger="scheduled")["status"] == (
        "completed"
    )
    db_conn.commit()
    db_conn.close()
    app_db.close(migrated_db_url)
    return migrated_db_url, {"a": sorted(group_a), "b": sorted(group_b), "day": day}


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


def pinned(day) -> str:
    return at(day).isoformat()


def coordinator(url, tmp_path, day, *args):
    return start(url, tmp_path, *args, WORKER_FAKE_NOW=pinned(day))


def pool(url, tmp_path, day, n, *args):
    return start(
        url,
        tmp_path,
        "--role",
        "pool",
        *args,
        WORKER_FAKE_NOW=pinned(day),
        WORKER_LIVENESS_FILE=str(tmp_path / f"pool-{n}-alive"),
    )


def review_queue_size(url) -> int:
    with psycopg.connect(url, autocommit=True) as conn:
        return conn.execute("SELECT count(*) FROM review_queue").fetchone()[0]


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


def hold(url, account_id) -> psycopg.Connection:
    holder = psycopg.connect(url)
    holder.execute("SELECT id FROM billing_account WHERE id = %s FOR UPDATE", (account_id,))
    return holder


def result(url, ids) -> dict:
    """The review of the date after a case: its digest, checked against what it must
    contain, and the reconciliation."""
    day = ids["day"]
    report = reconcile.run(url, day=day)
    assert [c["name"] for c in report["checks"] if c["status"] != "pass"] == []
    sql = DIGEST.replace(":'day'", f"'{day}'").replace(":'tz'", f"'{TZ.key}'")
    with psycopg.connect(url, autocommit=True) as conn:
        digest = {name: (count, md5) for name, count, md5 in conn.execute(sql)}
        attempts = conn.execute(
            "SELECT billing_account_id, action, outcome, count(*) FROM prepaid_lifecycle_event"
            " WHERE business_date = %s GROUP BY 1, 2, 3",
            (day,),
        ).fetchall()
        statuses = dict(
            conn.execute(
                "SELECT billing_account_id, status::text FROM product WHERE billing_account_id"
                " = ANY(%s)",
                (ids["b"],),
            ).fetchall()
        )
        queue = conn.execute("SELECT count(*) FROM review_queue").fetchone()[0]
        sweep = conn.execute("SELECT swept_on FROM account_review_sweep").fetchone()[0]
    # every line of A evaluated once: one suspension attempt each, none skipped or repeated
    assert sorted(attempts) == sorted((a, "suspend", "placed", 1) for a in ids["a"])
    assert statuses == dict.fromkeys(ids["b"], "suspended")  # the entitlement pass
    assert queue == 0
    assert sweep == day
    return digest


def review_with_pool(url, tmp_path, ids, workers: int) -> dict[str, int]:
    """The coordinator's wake-up with workers - 1 billing workers; the accounts the pool
    reviewed, per pass."""
    holder = hold(url, ids["a"][0])  # the first account of the lifecycle queue
    first = coordinator(url, tmp_path, ids["day"], "--once")
    pools: list[subprocess.Popen] = []
    reviewed: dict[str, int] = {}
    try:
        wait_until_blocked(url, first)  # inside the review of A's first account
        assert review_queue_size(url) == GROUP_A
        pools = [pool(url, tmp_path, ids["day"], n) for n in range(workers - 1)]
        if pools:  # the billing workers review the rest of A meanwhile
            until(lambda: review_queue_size(url) == 1, "the pool's accounts")
        holder.rollback()
        code, output = finish(first)
        assert code == 0, output
        for process in pools:
            process.send_signal(signal.SIGTERM)
            code, output = finish(process)
            assert code == 0, output
            for n, name in REVIEWED.findall(output):
                reviewed[name] = reviewed.get(name, 0) + int(n)
    finally:
        holder.close()
        for process in (first, *pools):
            if process.poll() is None:
                process.kill()
    return reviewed


@pytest.mark.capability("worker.parallelReview")
def test_the_review_digest_is_equal_with_1_2_and_4_workers(dataset, clone, tmp_path):
    _, ids = dataset
    digests = {}
    for workers in (1, 2, 4):
        url = clone()
        reviewed = review_with_pool(url, tmp_path, ids, workers)
        digests[workers] = result(url, ids)
        if workers == 1:
            assert reviewed == {}
        else:  # the pool reviewed every account of A but the held one
            assert reviewed.get("lifecycle") == GROUP_A - 1, reviewed
    assert digests[1]["attempts"][0] == GROUP_A
    assert digests[2] == digests[1]
    assert digests[4] == digests[1]


@pytest.mark.capability("worker.parallelReview")
def test_a_drainer_killed_inside_an_account_reviews_nobody_twice_and_skips_nobody(
    dataset, clone, tmp_path
):
    """The coordinator is killed inside the held account's review, then the billing
    worker that claimed it next: the account is back in the queue both times, unreviewed,
    and the next coordinator's wake-up reviews it once, with the uninterrupted digest."""
    _, ids = dataset
    baseline = clone()
    review_with_pool(baseline, tmp_path, ids, 1)
    expected = result(baseline, ids)

    url = clone()
    day, held = ids["day"], ids["a"][0]
    holder = hold(url, held)
    first = coordinator(url, tmp_path, day)  # the loop
    worker = None
    try:
        wait_until_blocked(url, first)
        worker = pool(url, tmp_path, day, 0)
        until(lambda: review_queue_size(url) == 1, "the pool's accounts")
        kill(first)  # inside the held account's transaction, after its claim
        wait_until_blocked(url, worker, application=POOL)  # it claimed the account
        kill(worker)
    finally:
        holder.rollback()
        holder.close()
        for process in (first, worker):
            if process is not None and process.poll() is None:
                process.kill()
    until(lambda: sessions(url, POOL) + sessions(url, "bss-worker") == 0, "the sessions to end")
    with psycopg.connect(url, autocommit=True) as conn:
        queued = conn.execute("SELECT pass::text, billing_account_id FROM review_queue").fetchall()
        assert queued == [("lifecycle", held)]  # back in the queue
        reviewed = conn.execute(
            "SELECT billing_account_id FROM prepaid_lifecycle_event WHERE business_date = %s",
            (day,),
        ).fetchall()
        assert sorted(r[0] for r in reviewed) == ids["a"][1:]  # all but the held one
        assert conn.execute("SELECT swept_on FROM account_review_sweep").fetchone()[0] < day

    code, output = finish(coordinator(url, tmp_path, day, "--once"))
    assert code == 0, output
    assert result(url, ids) == expected

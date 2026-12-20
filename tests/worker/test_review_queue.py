"""The queue of the full prepaid review and its claims (#783, docs/decisions/worker.md
"Parallel billing run and prepaid review"): on the full sweep of a business date the
coordinator queues the accounts each pass found, and every drainer claims one with a
DELETE ... FOR UPDATE SKIP LOCKED inside the account's own transaction, as the billing run
does (#782). A drainer that dies rolls its account back into the queue.

Several connections on one test database play the drainers. Most cases queue made-up
account ids (the queue has no foreign key) and run a recording pass on them; the
lifecycle and entitlement passes themselves are tested through the queue by
tests/prepaid/ (every full pass goes through it) and with real processes by
tests/worker/test_review_pool.py.
"""
# ruff: noqa: F811

import threading
import time
import uuid
from datetime import time as clock_time
from datetime import timedelta

import psycopg
import pytest

from app.clock import FixedClock
from app.repository import lifecycle as lifecycle_repo
from app.repository import review_queue
from app.worker import db as worker_db
from app.worker import lifecycle, loop, pool, prepaid, review
from app.worker.review import Pass, ReviewDrain, full_pass
from app.worker.runs import start_run
from tests.builders.prepaid.prepaid_lifecycle import at as at_nine
from tests.builders.prepaid.prepaid_lifecycle import numbered  # noqa: F401 - fixture
from tests.builders.prepaid.prepaid_orders import shop
from tests.builders.prepaid.prepaid_renewal_producer import tick
from tests.builders.resources.network_provisioning import stub  # noqa: F401 - fixture
from tests.builders.worker.worker_failures import accounts_with_products
from tests.builders.worker.worker_process import DEC1, at
from tests.timeline import TZ


@pytest.fixture
def connect(migrated_db_url):
    """Drainers' connections (autocommit, the worker's settings), closed at the end."""
    opened: list[psycopg.Connection] = []

    def open_one(**kw) -> psycopg.Connection:
        conn = worker_db.connect(migrated_db_url, **kw)
        opened.append(conn)
        return conn

    yield open_one
    for conn in opened:
        if not conn.closed:
            conn.close()


class Recorder:
    """A pass that records the accounts it evaluates and its settings reads."""

    def __init__(self, name: str = "lifecycle") -> None:
        self.seen: list[uuid.UUID] = []
        self.reads = 0
        self.lock = threading.Lock()
        self.review_pass = Pass(name, self.account, self.settings)

    def account(self, conn, account_id, settings, clock, tz) -> list[uuid.UUID]:
        with self.lock:
            self.seen.append(account_id)
        return [account_id]

    def settings(self, conn) -> str:
        self.reads += 1
        return f"settings {self.reads}"


def ids(n: int) -> list[uuid.UUID]:
    return sorted(uuid.uuid4() for _ in range(n))


def queue(conn, accounts, name="lifecycle") -> int:
    with conn.transaction():
        return review_queue.enqueue(conn, name, accounts)


def test_one_drainer_claims_in_id_order_and_reads_the_settings_once_per_generation(api, connect):
    conn = connect()
    accounts = ids(4)
    recorder = Recorder()
    queue(conn, accounts[:2])
    drain = ReviewDrain(conn, recorder.review_pass, clock=api.clock, tz=TZ)
    assert drain.step() and drain.step()
    assert not drain.step()
    queue(conn, accounts[2:])  # a new generation
    while drain.step():
        pass
    assert recorder.seen == accounts
    assert drain.acted == accounts
    assert recorder.reads == 2  # once per generation, not per account
    assert review_queue.queued(conn, "lifecycle") == []


def test_a_claim_skips_an_account_another_drainer_holds(api, connect):
    holder, other = connect(), connect()
    first, second = ids(2)
    queue(holder, [first, second])
    with holder.transaction():
        assert review_queue.claim(holder, "lifecycle", None)[0] == first
        recorder = Recorder()
        drain = ReviewDrain(other, recorder.review_pass, clock=api.clock, tz=TZ)
        assert drain.step()
        assert not drain.step()  # the held one is skipped, not waited for
        assert recorder.seen == [second]
        assert review_queue.left(other, "lifecycle")  # in flight still counts
    assert not review_queue.left(other, "lifecycle")


def test_a_claim_after_the_last_account_starts_again_from_the_first(api, connect):
    conn = connect()
    first, second = ids(2)
    queue(conn, [first, second])
    with conn.transaction():
        assert review_queue.claim(conn, "lifecycle", second)[0] == first  # wraparound
        assert review_queue.claim(conn, "lifecycle", first)[0] == second
        assert review_queue.claim(conn, "lifecycle", second) is None
    assert review_queue.queued(conn, "lifecycle") == []


def test_the_passes_have_their_own_queues(api, connect):
    conn = connect()
    account = ids(1)
    queue(conn, account, "entitlements")
    assert review_queue.pass_with_queue(conn) == "entitlements"
    queue(conn, account, "lifecycle")
    assert review_queue.pass_with_queue(conn) == "lifecycle"  # in the wake-up's order
    with conn.transaction():
        assert review_queue.claim(conn, "lifecycle", None)[0] == account[0]
        assert review_queue.claim(conn, "lifecycle", None) is None
    assert review_queue.queued(conn, "entitlements") == account


@pytest.mark.parametrize("how", ["terminated", "idle in its transaction"])
def test_the_claim_of_a_drainer_whose_session_ends_comes_back_unreviewed(
    api, connect, migrated_db_url, how
):
    conn = connect()
    accounts = ids(3)
    queue(conn, accounts)
    drainer = connect(
        application_name=worker_db.POOL_APPLICATION,
        idle_in_transaction="500ms" if how == "idle in its transaction" else None,
    )
    with pytest.raises(psycopg.Error):
        with drainer.transaction():
            assert review_queue.claim(drainer, "lifecycle", None)[0] == accounts[0]
            if how == "terminated":
                with psycopg.connect(migrated_db_url, autocommit=True) as admin:
                    admin.execute(
                        "SELECT pg_terminate_backend(%s, 5000)", (drainer.info.backend_pid,)
                    )
            else:
                time.sleep(1.5)  # past idle_in_transaction_session_timeout
            drainer.execute("SELECT 1")
    assert review_queue.queued(conn, "lifecycle") == accounts  # back, unclaimed
    recorder = Recorder()
    drain = ReviewDrain(conn, recorder.review_pass, clock=api.clock, tz=TZ)
    while drain.step():
        pass
    assert recorder.seen == accounts  # each once


def test_the_coordinator_waits_for_the_account_in_flight_and_reviews_the_rest(api, connect):
    conn, other = connect(), connect()
    accounts = ids(3)
    recorder = Recorder()
    sleeps: list[float] = []
    held: list[uuid.UUID] = []
    claimed, release = threading.Event(), threading.Event()

    def pool_drainer() -> None:
        until = time.monotonic() + 10
        while not review_queue.left(other, "lifecycle"):  # the coordinator's enqueue
            assert time.monotonic() < until
            time.sleep(0.01)
        with other.transaction():
            account_id, _ = review_queue.claim(other, "lifecycle", None)
            recorder.account(other, account_id, None, api.clock, TZ)
            held.append(account_id)
            claimed.set()
            release.wait(10)

    def after_the_pools_claim(conn_, account_id, settings, clock, tz):
        claimed.wait(10)
        return recorder.account(conn_, account_id, settings, clock, tz)

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        release.set()  # the pool commits while the coordinator waits

    helper = threading.Thread(target=pool_drainer)
    helper.start()
    acted = full_pass(
        conn,
        Pass("lifecycle", after_the_pools_claim, recorder.settings),
        accounts,
        settings="read by the finding query",
        clock=api.clock,
        tz=TZ,
        sleep=sleep,
    )
    helper.join(10)
    assert sorted(recorder.seen) == accounts  # each account once
    assert sorted(acted) == sorted(set(accounts) - set(held))  # the coordinator's share
    assert sleeps and set(sleeps) == {review.IDLE_SECONDS}  # it waited for the pool's
    assert recorder.reads == 0  # the coordinator's settings came with its generation
    assert review_queue.queued(conn, "lifecycle") == []


def test_a_stopped_full_pass_leaves_the_rest_queued_for_the_next(api, connect):
    conn = connect()
    accounts = ids(3)
    recorder = Recorder()
    stops = iter([False, True])
    first = full_pass(
        conn,
        recorder.review_pass,
        accounts,
        settings=None,
        clock=api.clock,
        tz=TZ,
        checkpoint=lambda: next(stops),
    )
    assert first == accounts[:1]
    assert review_queue.queued(conn, "lifecycle") == accounts[1:]
    # the next full pass queues what it finds again; the rows left take its generation
    again = full_pass(
        conn, recorder.review_pass, accounts[2:], settings=None, clock=api.clock, tz=TZ
    )
    assert again == accounts[1:]
    assert recorder.seen == accounts


def test_an_account_deleted_after_it_was_queued_is_dropped(api, connect):
    conn = connect()
    gone = ids(1)
    queue(conn, gone, "lifecycle")
    queue(conn, gone, "entitlements")
    for review_pass in (lifecycle.PASS, prepaid.ENTITLEMENTS):
        drain = ReviewDrain(conn, review_pass, clock=api.clock, tz=TZ)
        assert drain.step()  # claimed: no account, nothing to do
        assert drain.acted == []
    assert review_queue.pass_with_queue(conn) is None


def test_a_billing_worker_bills_before_it_reviews(api, connect):
    """The pool's order of work: the running run's accounts first, then the review's."""
    owner, conn = connect(), connect(application_name=worker_db.POOL_APPLICATION)
    accounts = accounts_with_products(api, 2)
    queue(owner, ids(1))
    api.clock.set(at(DEC1, 0, 30))
    run = start_run(owner, DEC1, now=api.clock.now(), trigger="scheduled", tz=TZ.key).run
    drainer = pool.Pool(conn, clock=api.clock, tz=TZ)
    assert drainer.step() and drainer.step()
    assert review_queue.pass_with_queue(conn) == "lifecycle"  # not reviewed yet
    assert {
        r[0]
        for r in conn.execute(
            "SELECT billing_account_id FROM billing_run_account WHERE run_id = %s", (run["id"],)
        )
    } == set(accounts)
    assert drainer.step()  # now the review
    assert review_queue.pass_with_queue(conn) is None
    assert not drainer.step()


def test_a_failing_review_account_stays_queued_and_the_billing_worker_goes_on(
    api, connect, monkeypatch, caplog
):
    conn = connect(application_name=worker_db.POOL_APPLICATION)
    account = ids(1)
    queue(conn, account)

    def broken(conn_, account_id, settings, clock, tz):
        raise RuntimeError("injected bug")

    monkeypatch.setitem(
        pool.REVIEW_PASSES, "lifecycle", Pass("lifecycle", broken, lambda conn_: None)
    )
    drainer = pool.Pool(conn, clock=api.clock, tz=TZ)
    assert not drainer.step()
    assert "the lifecycle review of an account failed" in caplog.text
    assert review_queue.queued(conn, "lifecycle") == account


def test_a_marked_only_tick_reviews_in_process_and_a_full_one_through_the_queue(
    api, db_conn, monkeypatch
):
    """The first tick of a date is a full review: its passes queue what they found. A
    later tick of the same date looks only at the marked accounts, in process."""
    shop(api, db_conn, funds="0")
    enqueued: list[str] = []
    real = review_queue.enqueue

    def spy(conn, name, accounts):
        enqueued.append(name)
        return real(conn, name, accounts)

    monkeypatch.setattr(review_queue, "enqueue", spy)
    now = api.clock.now()
    tick(db_conn, now)
    assert enqueued == ["lifecycle", "entitlements"]
    tick(db_conn, now)
    assert enqueued == ["lifecycle", "entitlements"]  # marked only: no queue


def test_a_stopped_full_review_records_no_sweep_and_the_next_tick_reviews_again(
    api, db_conn, numbered
):
    day = numbered.due + timedelta(days=lifecycle_repo.settings(db_conn).grace_days)
    db_conn.commit()
    api.clock.set(at_nine(day))

    def stop_once_queued() -> bool:  # SIGTERM right after the lifecycle pass queued
        return bool(review_queue.queued(db_conn, "lifecycle"))

    loop.tick(
        db_conn,
        clock=FixedClock(at_nine(day)),
        tz=TZ,
        run_at=clock_time(0, 30),
        checkpoint=stop_once_queued,
    )
    db_conn.commit()
    assert review_queue.queued(db_conn, "lifecycle") == [uuid.UUID(numbered.acc["id"])]
    assert db_conn.execute("SELECT swept_on FROM account_review_sweep").fetchone()[0] < day
    tick(db_conn, at_nine(day))  # a full review again: the queued account is reviewed
    assert review_queue.pass_with_queue(db_conn) is None
    assert db_conn.execute("SELECT swept_on FROM account_review_sweep").fetchone()[0] == day
    attempts = db_conn.execute(
        "SELECT action, outcome FROM prepaid_lifecycle_event WHERE business_date = %s", (day,)
    ).fetchall()
    assert attempts == [("suspend", "placed")]

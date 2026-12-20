"""The queue of a billing run and its claims (#782, docs/decisions/worker.md "Parallel
billing run and prepaid review"): start_run queues the accounts under the run's lock, and
every drainer claims one with a DELETE ... FOR UPDATE SKIP LOCKED inside the account's own
transaction. The claim is the transaction, so there is no lease: a drainer that dies, or
whose session the server ends, rolls its account back into the queue.

Several connections on one test database play the drainers. A connection that is "in
flight" holds an open transaction after its claim, exactly where a real drainer is while
it bills the account.
"""

import threading
import time
from collections.abc import Callable
from typing import Any

import psycopg
import pytest
from psycopg import errors

from app.repository import billing
from app.worker import db as worker_db
from app.worker.process import DateRun, close_run, mark_failed
from app.worker.runs import start_run
from tests import apidata
from tests.builders.worker.worker_failures import accounts_with_products
from tests.builders.worker.worker_process import DEC1, at
from tests.run_counts import assert_consistent
from tests.timeline import TZ


@pytest.fixture
def worker(migrated_db_url):
    conn = worker_db.connect(migrated_db_url)
    try:
        yield conn
    finally:
        if not conn.closed:
            conn.close()


@pytest.fixture
def connect(migrated_db_url):
    """More drainers' connections (autocommit, the worker's settings), closed at the end."""
    opened: list[psycopg.Connection] = []

    def open_one(**kw) -> psycopg.Connection:
        conn = worker_db.connect(migrated_db_url, **kw)
        opened.append(conn)
        return conn

    yield open_one
    for conn in opened:
        if not conn.closed:
            conn.close()


def started(api, worker, n: int = 3):
    """n accounts with a product from Dec 1 and the started run of Dec 1: (run, ids)."""
    ids = accounts_with_products(api, n)
    api.clock.set(at(DEC1, 0, 30))
    run = start_run(worker, DEC1, now=api.clock.now(), trigger="scheduled", tz=TZ.key).run
    return run, ids


def queued(conn, run) -> list:
    return billing.queued_accounts(conn, run["id"])


def charges(conn, account_id) -> int:
    return conn.execute(
        "SELECT count(*) FROM applied_customer_billing_rate WHERE billing_account_id = %s",
        (account_id,),
    ).fetchone()[0]


class InFlight:
    """A drainer inside an account's transaction: the run held FOR KEY SHARE and one queued
    account claimed (deleted, not committed). finish() bills it ok and commits."""

    def __init__(self, conn: psycopg.Connection, run, clock, after=None) -> None:
        self.conn, self.run, self.clock = conn, run, clock
        self.tx = conn.transaction()
        self.tx.__enter__()
        assert billing.guard_running(conn, run["id"]) is not None
        self.account = billing.claim_queued(conn, run["id"], after)

    def finish(self) -> None:
        date_run = DateRun(self.conn, self.run, clock=self.clock, tz=TZ)
        date_run._account(self.account)
        self.tx.__exit__(None, None, None)

    def abandon(self) -> None:
        self.tx.__exit__(RuntimeError, RuntimeError("abandoned"), None)


class Background:
    """A call on another thread; `blocked()` tells whether it is still waiting."""

    def __init__(self, call: Callable[[], Any]) -> None:
        self.result: Any = None
        self.error: BaseException | None = None

        def target() -> None:
            try:
                self.result = call()
            except BaseException as error:  # noqa: BLE001 - reported to the test
                self.error = error

        self.thread = threading.Thread(target=target, daemon=True)
        self.thread.start()

    def blocked(self, seconds: float = 0.5) -> bool:
        self.thread.join(seconds)
        return self.thread.is_alive()

    def join(self, seconds: float = 30) -> Any:
        self.thread.join(seconds)
        assert not self.thread.is_alive(), "still waiting"
        if self.error is not None:
            raise self.error
        return self.result


def waits_for_lock(admin, pid: int, seconds: float = 10) -> bool:
    """Whether the session `pid` is waiting for a lock within `seconds`."""
    ends = time.monotonic() + seconds
    while time.monotonic() < ends:
        row = admin.execute(
            "SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s", (pid,)
        ).fetchone()
        if row and row[0] == "Lock":
            return True
        time.sleep(0.05)
    return False


# --- claiming ---


def test_one_drainer_claims_in_member_order(api, worker):
    run, ids = started(api, worker, 4)
    assert queued(worker, run) == billing.run_members(worker, DEC1, TZ.key) == ids
    date_run = DateRun(worker, run, clock=api.clock, tz=TZ)
    order = []
    while date_run.step():
        order.append(date_run.last)
    assert order == ids
    assert queued(worker, run) == []
    assert date_run.close()["status"] == "completed"


def test_a_claim_skips_an_account_another_drainer_holds(api, worker, connect):
    run, (first, second, third) = started(api, worker)
    holder = InFlight(connect(), run, api.clock)
    assert holder.account == first
    other = connect()
    with other.transaction():
        assert billing.claim_queued(other, run["id"], None) == second  # first skipped
        assert billing.claim_queued(other, run["id"], second) == third
        assert billing.claim_queued(other, run["id"], third) is None  # first still held
    assert queued(worker, run) == [first]  # deleted only by the open transaction
    holder.abandon()
    assert queued(worker, run) == [first]


def test_a_claim_after_the_last_account_starts_again_from_the_first(api, worker, connect):
    run, (first, second, third) = started(api, worker)
    conn = connect()
    with conn.transaction():
        assert billing.claim_queued(conn, run["id"], third) == first
        assert billing.claim_queued(conn, run["id"], third) == second


# --- the lease expiry: a dead drainer's claim comes back ---


@pytest.mark.parametrize("how", ["terminated", "idle in its transaction"])
def test_the_claim_of_a_drainer_whose_session_ends_comes_back_unbilled(
    api, worker, connect, migrated_db_url, how
):
    run, (first, second, third) = started(api, worker)
    drainer = connect(
        application_name=worker_db.POOL_APPLICATION,
        idle_in_transaction="500ms" if how == "idle in its transaction" else None,
    )
    # OperationalError when terminated, IdleInTransactionSessionTimeout (an InternalError)
    with pytest.raises(psycopg.Error):
        with drainer.transaction():
            assert billing.guard_running(drainer, run["id"]) is not None
            claimed = billing.claim_queued(drainer, run["id"], None)
            assert billing.lock_account(drainer, claimed) is not None
            if how == "terminated":
                with psycopg.connect(migrated_db_url, autocommit=True) as admin:
                    admin.execute(
                        "SELECT pg_terminate_backend(%s, 5000)", (drainer.info.backend_pid,)
                    )
            else:
                time.sleep(1.5)  # past idle_in_transaction_session_timeout
            drainer.execute("SELECT 1")
    assert claimed == first
    assert queued(worker, run) == [first, second, third]  # back, unclaimed
    assert billing.outcomes(worker, run["id"]) == {}
    date_run = DateRun(worker, run, clock=api.clock, tz=TZ)
    date_run.run_all()
    assert date_run.close()["status"] == "completed"
    assert [charges(worker, a) for a in (first, second, third)] == [1, 1, 1]


# --- the enqueue under the run's lock ---


def test_a_takeover_waits_for_the_account_in_flight_and_queues_only_what_is_not_ok(
    api, worker, connect, migrated_db_url
):
    run, (first, second, third, fourth) = started(api, worker, 4)
    date_run = DateRun(worker, run, clock=api.clock, tz=TZ)
    assert date_run.step()  # first: ok
    worker.close()  # the coordinator is gone, its run stays running
    pool = connect()
    flight = InFlight(pool, run, api.clock, after=first)
    assert flight.account == second
    successor = connect()
    takeover = Background(
        lambda: start_run(successor, DEC1, now=api.clock.now(), trigger="scheduled", tz=TZ.key)
    )
    with psycopg.connect(migrated_db_url, autocommit=True) as admin:
        assert waits_for_lock(admin, successor.info.backend_pid)  # the run's FOR UPDATE
    flight.finish()  # second: ok, committed
    taken = takeover.join()
    assert (taken.how, taken.run["attempt"]) == ("takenOver", 2)
    assert queued(successor, run) == [third, fourth]  # neither ok account again


def test_a_retry_reopen_queues_only_the_retried_accounts(api, worker):
    run, (first, second, third) = started(api, worker)
    date_run = DateRun(worker, run, clock=api.clock, tz=TZ)
    date_run.run_all()
    worker.execute(
        "UPDATE billing_run_account SET status = 'failed', error = 'X: test'"
        " WHERE run_id = %s AND billing_account_id = %s",
        (run["id"], second),
    )
    assert date_run.close()["status"] == "failed"
    reopened = start_run(
        worker,
        DEC1,
        now=api.clock.now(),
        trigger="retry",
        tz=TZ.key,
        only=[second, first],  # first is ok: never queued again
    )
    assert reopened.how == "reopened"
    assert queued(worker, run) == [second]


def test_a_retry_of_a_run_that_failed_as_a_whole_keeps_its_queued_accounts(api, worker):
    """The accounts left in the queue are processed with the retried ones, never left
    without an outcome."""
    run, (first, second, third) = started(api, worker)
    assert DateRun(worker, run, clock=api.clock, tz=TZ).step()
    assert mark_failed(worker, run, RuntimeError("test"), api.clock)
    reopened = start_run(
        worker, DEC1, now=api.clock.now(), trigger="retry", tz=TZ.key, only=[first, third]
    )
    assert (reopened.how, queued(worker, run)) == ("reopened", [second, third])


def test_a_retry_that_takes_over_a_running_run_queues_every_account_not_ok(api, worker, connect):
    """A retry that finds the run running (its owner gone) takes it over: every member
    not ok is queued, not only the retried ones, so none closes without an outcome."""
    run, (first, second, third) = started(api, worker)
    assert DateRun(worker, run, clock=api.clock, tz=TZ).step()
    worker.close()
    taken = start_run(
        connect(), DEC1, now=api.clock.now(), trigger="retry", tz=TZ.key, only=[second]
    )
    assert taken.how == "takenOver"
    assert queued(connect(), run) == [second, third]


def test_the_reopen_of_a_run_that_failed_as_a_whole_keeps_its_queued_accounts(api, worker):
    run, (first, second, third) = started(api, worker)
    assert DateRun(worker, run, clock=api.clock, tz=TZ).step()
    assert mark_failed(worker, run, RuntimeError("test"), api.clock)
    assert queued(worker, run) == [second, third]  # waiting for the retry
    reopened = start_run(worker, DEC1, now=api.clock.now(), trigger="retry", tz=TZ.key)
    assert (reopened.how, queued(worker, run)) == ("reopened", [second, third])


# --- closing waits for the accounts in flight ---


def test_finish_run_waits_for_the_account_in_flight(api, worker, connect, migrated_db_url):
    run, (first, second, third) = started(api, worker)
    date_run = DateRun(worker, run, clock=api.clock, tz=TZ)
    assert date_run.step() and date_run.step()
    flight = InFlight(connect(), run, api.clock)
    assert flight.account == third
    closing = Background(lambda: close_run(worker, run, clock=api.clock, tz=TZ))
    with psycopg.connect(migrated_db_url, autocommit=True) as admin:
        assert waits_for_lock(admin, worker.info.backend_pid)
    flight.finish()
    closed = closing.join()
    assert (closed["status"], closed["ok_count"]) == ("completed", 3)  # third counted
    assert assert_consistent(worker) == {DEC1: (3, 3, 0, 0)}


def test_fail_run_waits_for_the_account_in_flight_and_drainers_then_stop(
    api, worker, connect, migrated_db_url
):
    run, (first, second, third) = started(api, worker)
    flight = InFlight(connect(), run, api.clock)
    failing = Background(lambda: mark_failed(worker, run, RuntimeError("bug"), api.clock))
    with psycopg.connect(migrated_db_url, autocommit=True) as admin:
        assert waits_for_lock(admin, worker.info.backend_pid)
    flight.finish()  # first: ok, written into a run that was still running
    assert failing.join() is True
    failed = billing.get_run(worker, DEC1)
    assert (failed["status"], failed["failure_kind"], failed["ok_count"]) == ("failed", "run", 1)
    late = DateRun(connect(), run, clock=api.clock, tz=TZ)
    assert late.step() is False and late.ended is True  # claims nothing from it
    assert queued(worker, run) == [second, third]


# --- no deadlock between drainers (and the negative proof) ---

OLD_GUARD = "SELECT id FROM billing_run WHERE id = %s FOR SHARE"
OLD_OUTCOME_RUN_WRITE = "UPDATE billing_run SET heartbeat_at = now() WHERE id = %s"


def interleave(api, run, a, b, recount, *, old: bool) -> None:
    """Two drainers in their accounts' transactions at once, each writing its outcome
    while the other still holds the run: today's statements, or (old) #284's FOR SHARE
    guard with the outcome write that also updated the run. A third connection recounts
    in between, as the coordinator does every 5 s."""

    def begin(conn):
        tx = conn.transaction()
        tx.__enter__()
        if old:
            conn.execute(OLD_GUARD, (run["id"],))
        else:
            assert billing.guard_running(conn, run["id"]) is not None
        account = billing.claim_queued(conn, run["id"], None)
        assert billing.lock_account(conn, account) is not None
        return tx, account

    def outcome(conn, account):
        billing.record_outcome(conn, run["id"], account, "ok", now=api.clock.now())
        if old:
            conn.execute(OLD_OUTCOME_RUN_WRITE, (run["id"],))

    tx_a, account_a = begin(a)
    tx_b, account_b = begin(b)
    if not old:
        billing.refresh_counts(recount, run["id"], now=api.clock.now())  # never waits
    first = Background(lambda: outcome(a, account_a))
    try:
        outcome(b, account_b)
        tx_b.__exit__(None, None, None)
    except BaseException as error:
        tx_b.__exit__(type(error), error, None)
        first.thread.join(30)
        raise
    first.join()
    tx_a.__exit__(None, None, None)


def test_two_drainers_on_one_run_do_not_deadlock(api, worker, connect):
    run, ids = started(api, worker, 2)
    interleave(
        api,
        run,
        connect(lock_timeout="5s"),
        connect(lock_timeout="5s"),
        connect(lock_timeout="5s"),
        old=False,
    )
    assert queued(worker, run) == []
    assert set(billing.outcomes(worker, run["id"])) == set(ids)


def test_the_old_for_share_guard_with_the_outcome_run_write_deadlocks(api, worker, connect):
    """The negative proof of the FOR KEY SHARE guard and of moving the counts off the
    outcome write: both drainers hold the run FOR SHARE, and each one's UPDATE of the run
    waits for the other's."""
    run, _ = started(api, worker, 2)
    a, b = connect(lock_timeout="20s"), connect(lock_timeout="20s")
    with pytest.raises(errors.DeadlockDetected):
        interleave(api, run, a, b, connect(), old=True)


# --- a queued account deleted before its claim ---


def test_a_queued_account_deleted_before_its_claim_leaves_no_outcome_and_no_row(api, worker):
    ids = accounts_with_products(api, 2)
    doomed = apidata.account(api)  # nothing ordered: deletable
    api.clock.set(at(DEC1, 0, 30))
    run = start_run(worker, DEC1, now=api.clock.now(), trigger="scheduled", tz=TZ.key).run
    assert len(queued(worker, run)) == 3
    assert api.delete(doomed["href"]).status_code == 204
    date_run = DateRun(worker, run, clock=api.clock, tz=TZ)
    date_run.run_all()
    assert queued(worker, run) == []
    assert set(billing.outcomes(worker, run["id"])) == set(ids)
    assert date_run.close()["status"] == "completed"

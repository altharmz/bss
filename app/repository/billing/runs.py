"""Billing runs and their per-account outcomes (billing_run, billing_run_account).

The rows only: whether a run is started, reopened, taken over or left alone is decided
by the worker (app/worker/runs.py), which holds the ownership lock."""

from datetime import date, datetime
from uuid import UUID

import psycopg

from app.config import settings
from app.repository._sql import Row, fetch_all, fetch_one, returning


class RunNotComplete(Exception):
    """A run cannot be completed: some member account has no ok outcome. `gaps` counts
    them by 'failed', 'blocked' and 'missing' (outcome_gaps)."""

    def __init__(self, message: str, gaps: dict[str, int]) -> None:
        super().__init__(message)
        self.gaps = gaps


# --- billing runs: the rows only. Whether a run is started, reopened, taken over or left
# alone is decided by the worker (app/worker/runs.py), which holds the ownership lock. ---


def insert_run(conn: psycopg.Connection, run_date: date, *, now: datetime, trigger: str) -> Row:
    """A new running run for `run_date` (UNIQUE: UniqueViolation if one exists)."""
    return returning(
        conn,
        """
        INSERT INTO billing_run (run_date, status, started_at, trigger)
        VALUES (%s, 'running', %s, %s) RETURNING *
        """,
        (run_date, now, trigger),
    )


def lock_run(conn: psycopg.Connection, run_date: date) -> Row | None:
    """The run of `run_date`, locked until the transaction ends, or None."""
    return fetch_one(
        conn,
        "SELECT * FROM billing_run WHERE kind = 'daily' AND run_date = %s FOR UPDATE",
        (run_date,),
    )


def reopen_run(conn: psycopg.Connection, run_id: UUID, *, now: datetime, trigger: str) -> Row:
    """A failed run running again: attempt + 1, the failure cleared."""
    run = fetch_one(
        conn,
        """
        UPDATE billing_run
           SET status = 'running', attempt = attempt + 1, trigger = %s, started_at = %s,
               finished_at = NULL, error = NULL, failure_kind = NULL, updated_at = now()
         WHERE kind = 'daily' AND id = %s AND status = 'failed'
        RETURNING *
        """,
        (trigger, now, run_id),
    )
    if run is None:
        raise LookupError(f"no failed billing run {run_id}")
    return run


def take_over_run(conn: psycopg.Connection, run_id: UUID, *, now: datetime) -> Row:
    """A running run whose owner is gone, continued by a new one: attempt + 1, its trigger
    kept, started_at = now - the start of this attempt, as on a reopen, so /billing-status
    counts the 2 h grace from the takeover (doc-findings #7)."""
    run = fetch_one(
        conn,
        """
        UPDATE billing_run SET attempt = attempt + 1, started_at = %s, heartbeat_at = %s,
               updated_at = now()
         WHERE kind = 'daily' AND id = %s AND status = 'running'
        RETURNING *
        """,
        (now, now, run_id),
    )
    if run is None:
        raise LookupError(f"no running billing run {run_id}")
    return run


def count_members(conn: psycopg.Connection, run_id: UUID, tz: str | None = None) -> Row:
    """Store a daily run's member count: the accounts opened before 00:00 of its date in
    BILLING_TZ (opened_at is the injected clock's, migration 0004). start_run calls it in
    the transaction that creates, reopens or takes over the run (#284)."""
    return returning(
        conn,
        """
        UPDATE billing_run SET member_count =
               (SELECT count(*) FROM billing_account a
                 WHERE a.opened_at < (billing_run.run_date::timestamp AT TIME ZONE %(tz)s))
         WHERE kind = 'daily' AND id = %(id)s
        RETURNING *
        """,
        {"id": run_id, "tz": tz or settings.billing_tz},
    )


def _end_run(
    conn: psycopg.Connection,
    run_id: UUID,
    status: str,
    now: datetime,
    error: str | None,
    failure_kind: str | None,
) -> Row:
    """Close a running run. The run is locked FOR UPDATE first: the status UPDATE alone
    takes FOR NO KEY UPDATE, which does not wait for the drainers' FOR KEY SHARE, so it
    would close the run under an account in flight. Once the lock is held no account
    transaction is open, and the stored counts are recounted from the outcome rows: exact
    once the run is closed (#782; while it runs they are the coordinator's recount)."""
    fetch_one(conn, "SELECT id FROM billing_run WHERE id = %s FOR UPDATE", (run_id,))
    run = fetch_one(
        conn,
        """
        UPDATE billing_run r SET status = %(status)s, finished_at = %(now)s, error = %(error)s,
               failure_kind = %(kind)s, heartbeat_at = %(now)s,
               ok_count = c.ok, failed_count = c.failed, blocked_count = c.blocked
          FROM (SELECT count(*) FILTER (WHERE status = 'ok') AS ok,
                       count(*) FILTER (WHERE status = 'failed') AS failed,
                       count(*) FILTER (WHERE status = 'blocked') AS blocked
                  FROM billing_run_account WHERE run_id = %(id)s) c
         WHERE r.kind = 'daily' AND r.id = %(id)s AND r.status = 'running' RETURNING r.*
        """,
        {"status": status, "now": now, "error": error, "kind": failure_kind, "id": run_id},
    )
    if run is None:
        raise LookupError(f"no running billing run {run_id}")
    return run


def refresh_counts(conn: psycopg.Connection, run_id: UUID, *, now: datetime) -> Row | None:
    """The coordinator's recount of a running run (every 5 s while it runs, #782): the
    stored ok, failed and blocked counts from the outcome rows, and the heartbeat. The
    outcome writes no longer touch billing_run (they would all queue on its one row), so
    while a run runs its counts may be up to a recount behind. FOR NO KEY UPDATE on the
    run: never waits for the drainers' FOR KEY SHARE. None when the run is not running."""
    return fetch_one(
        conn,
        """
        UPDATE billing_run r SET heartbeat_at = %(now)s,
               ok_count = c.ok, failed_count = c.failed, blocked_count = c.blocked
          FROM (SELECT count(*) FILTER (WHERE status = 'ok') AS ok,
                       count(*) FILTER (WHERE status = 'failed') AS failed,
                       count(*) FILTER (WHERE status = 'blocked') AS blocked
                  FROM billing_run_account WHERE run_id = %(id)s) c
         WHERE r.kind = 'daily' AND r.id = %(id)s AND r.status = 'running' RETURNING r.*
        """,
        {"now": now, "id": run_id},
    )


def finish_run(
    conn: psycopg.Connection, run_id: UUID, *, now: datetime, tz: str | None = None
) -> Row:
    """Mark a running run completed - only when every member account has an ok outcome.
    The check reads the outcome rows, not the stored counts (#284): it is the "completed
    means every member is ok" rule, and RunNotComplete says what is missing."""
    run = fetch_one(conn, "SELECT * FROM billing_run WHERE id = %s FOR UPDATE", (run_id,))
    if run is None or run["kind"] != "daily" or run["status"] != "running":
        raise LookupError(f"no running billing run {run_id}")
    gaps = outcome_gaps(conn, run_id, run["run_date"], tz)
    if gaps:
        detail = ", ".join(f"{n} {status}" for status, n in sorted(gaps.items()))
        raise RunNotComplete(f"billing run {run['run_date']} has accounts not ok: {detail}", gaps)
    return _end_run(conn, run_id, "completed", now, None, None)


def fail_run(
    conn: psycopg.Connection,
    run_id: UUID,
    *,
    now: datetime,
    error: str,
    failure_kind: str = "run",
) -> Row:
    """'run': the run itself failed, the worker does not move past its date; 'accounts':
    some account failed or is blocked, later dates go ahead (migration 0004)."""
    return _end_run(conn, run_id, "failed", now, error, failure_kind)


def get_run(conn: psycopg.Connection, run_date: date) -> Row | None:
    return fetch_one(
        conn, "SELECT * FROM billing_run WHERE kind = 'daily' AND run_date = %s", (run_date,)
    )


def get_run_by_id(conn: psycopg.Connection, run_id: UUID) -> Row | None:
    return fetch_one(conn, "SELECT * FROM billing_run WHERE id = %s", (run_id,))


def get_daily_run_by_id(conn: psycopg.Connection, run_id: UUID) -> Row | None:
    return fetch_one(conn, "SELECT * FROM billing_run WHERE kind = 'daily' AND id = %s", (run_id,))


def run_payment_due_dates(conn: psycopg.Connection, run_ids: list[UUID]) -> dict[UUID, date]:
    """Stored terms of the bills issued on each run's own date, for a page of cycles. The
    runs are named on both sides of the join: with the bills' side alone the planner hashed
    every billing_run row, prepaid command runs included (#333, 145 -> 43 ms for 20 runs
    of 100k accounts; what is left is reading their bills)."""
    if not run_ids:
        return {}
    rows = fetch_all(
        conn,
        "SELECT b.billing_run_id, max(b.payment_due_date) AS due FROM customer_bill b"
        " JOIN billing_run r ON r.id = b.billing_run_id"
        " WHERE b.billing_run_id = ANY(%(ids)s) AND r.id = ANY(%(ids)s)"
        " AND b.bill_date = r.run_date"
        " GROUP BY b.billing_run_id",
        {"ids": run_ids},
    )
    return {row["billing_run_id"]: row["due"] for row in rows}


def held_back_by(conn: psycopg.Connection) -> Row | None:
    """The earliest run that failed as a whole (failure_kind 'run'), or None. No later
    date is billed until it succeeds."""
    return fetch_one(
        conn,
        "SELECT * FROM billing_run WHERE kind = 'daily' AND status = 'failed'"
        " AND failure_kind = 'run'"
        " ORDER BY run_date LIMIT 1",
    )


def unfinished_run(conn: psycopg.Connection) -> Row | None:
    """The earliest run still running - left by a worker that was killed or stopped; its
    new owner takes it over."""
    return fetch_one(
        conn,
        "SELECT * FROM billing_run WHERE kind = 'daily' AND status = 'running'"
        " ORDER BY run_date LIMIT 1",
    )


def failed_account_runs(conn: psycopg.Connection) -> list[Row]:
    """Runs that failed because of accounts (failure_kind 'accounts'), oldest first."""
    return fetch_all(
        conn,
        "SELECT * FROM billing_run WHERE kind = 'daily' AND status = 'failed'"
        " AND failure_kind = 'accounts'"
        " ORDER BY run_date",
    )


def latest_run_date(conn: psycopg.Connection) -> date | None:
    row = fetch_one(conn, "SELECT max(run_date) AS latest FROM billing_run WHERE kind = 'daily'")
    return row["latest"] if row else None


# The stored counts only (#284): reading the runs costs the same at 1k or 100k accounts.
_RUN_VIEW = """
    SELECT r.*, r.member_count AS total, r.ok_count AS ok, r.failed_count AS failed,
           r.blocked_count AS blocked, r.run_date = l.latest AS is_latest
      FROM billing_run r
     CROSS JOIN (SELECT max(run_date) AS latest FROM billing_run WHERE kind = 'daily') l
"""


def page_runs(conn: psycopg.Connection, *, offset: int, limit: int) -> tuple[list[Row], bool]:
    """Runs newest first, each with its stored member and outcome counts and whether it is
    the latest."""
    rows = fetch_all(
        conn,
        _RUN_VIEW
        + " WHERE r.kind = 'daily' ORDER BY r.run_date DESC OFFSET %(offset)s LIMIT %(limit)s",
        {"offset": offset, "limit": limit + 1},
    )
    return rows[:limit], len(rows) > limit


def run_view(conn: psycopg.Connection, run_id: UUID) -> Row | None:
    return fetch_one(conn, _RUN_VIEW + " WHERE r.kind = 'daily' AND r.id = %(id)s", {"id": run_id})


def forget_member(conn: psycopg.Connection, account_id: UUID, tz: str | None = None) -> None:
    """A billing account is being deleted (only one without history, so no completed run
    covers it): one member less in every daily run it is a member of. In the deleting
    transaction, which holds the account FOR UPDATE - the same order (account, then run)
    as the worker's outcome writes; a start_run counting concurrently either sees the
    delete committed or is followed by this decrement (#284)."""
    conn.execute(
        """
        UPDATE billing_run r SET member_count = member_count - 1
          FROM billing_account a
         WHERE a.id = %(account)s AND r.kind = 'daily'
           AND a.opened_at < (r.run_date::timestamp AT TIME ZONE %(tz)s)
        """,
        {"account": account_id, "tz": tz or settings.billing_tz},
    )


def run_charges(conn: psycopg.Connection, run_ids: list[UUID]) -> dict[UUID, list[Row]]:
    """The ABRs each run wrote: count and sum with taxes per currency (refunds are
    negative)."""
    rows = fetch_all(
        conn,
        """
        SELECT billing_run_id, currency, count(*) AS n, sum(amount + tax_amount) AS amount
          FROM applied_customer_billing_rate WHERE billing_run_id = ANY(%s)
         GROUP BY 1, 2 ORDER BY 1, 2
        """,
        (run_ids,),
    )
    result: dict[UUID, list[Row]] = {run_id: [] for run_id in run_ids}
    for row in rows:
        result[row["billing_run_id"]].append(row)
    return result


_OUTCOMES = """
    SELECT o.*, a.name AS account_name, w.run_date AS waits_for_date
      FROM billing_run_account o
      JOIN billing_account a ON a.id = o.billing_account_id
      LEFT JOIN billing_run w ON w.id = o.waits_for_run_id
     WHERE o.run_id = %(run)s
     ORDER BY o.billing_account_id OFFSET %(offset)s LIMIT %(limit)s
"""
# The status compared as the enum, in its own statement: a failed/blocked page then reads
# the partial index billing_run_account_unresolved, not every outcome of the run through
# the primary key (#333: a failed page 31-75 -> 1-2 ms on a 100k-account run, an ok page
# at offset 5000 684 -> 31 ms).
_OUTCOMES_OF_STATUS = """
    SELECT o.*, a.name AS account_name, w.run_date AS waits_for_date
      FROM billing_run_account o
      JOIN billing_account a ON a.id = o.billing_account_id
      LEFT JOIN billing_run w ON w.id = o.waits_for_run_id
     WHERE o.run_id = %(run)s AND o.status = %(status)s::billing_run_account_status
     ORDER BY o.billing_account_id OFFSET %(offset)s LIMIT %(limit)s
"""


def page_run_outcomes(
    conn: psycopg.Connection, run_id: UUID, *, status: str | None, offset: int, limit: int
) -> tuple[list[Row], bool]:
    """A run's per-account outcomes (optionally of one status), with the account's name
    and the date a blocked row waits for; in account id order."""
    params = {"run": run_id, "status": status, "offset": offset, "limit": limit + 1}
    rows = fetch_all(conn, _OUTCOMES_OF_STATUS if status else _OUTCOMES, params)
    return rows[:limit], len(rows) > limit


# --- per-(run, account) outcomes (billing_run_account, migration 0004) ---


def run_members(conn: psycopg.Connection, run_date: date, tz: str | None = None) -> list[UUID]:
    """The accounts a run covers: opened before 00:00 of its date in BILLING_TZ (opened_at
    is the injected clock's, migration 0004), any state, in id order."""
    rows = fetch_all(
        conn,
        """
        SELECT id FROM billing_account
         WHERE opened_at < (%(day)s::date::timestamp AT TIME ZONE %(tz)s)
         ORDER BY id
        """,
        {"day": run_date, "tz": tz or settings.billing_tz},
    )
    return [row["id"] for row in rows]


def run_member_total(conn: psycopg.Connection, run_date: date, tz: str | None = None) -> int:
    """How many accounts run_members lists, counted in the database (#333)."""
    row = fetch_one(
        conn,
        """
        SELECT count(*) AS n FROM billing_account
         WHERE opened_at < (%(day)s::date::timestamp AT TIME ZONE %(tz)s)
        """,
        {"day": run_date, "tz": tz or settings.billing_tz},
    )
    return row["n"] if row else 0


def outcome_gaps(
    conn: psycopg.Connection, run_id: UUID, run_date: date, tz: str | None = None
) -> dict[str, int]:
    """Member accounts of the run without an ok outcome, counted by 'failed', 'blocked' and
    'missing' (no row). Empty: every member is ok."""
    rows = fetch_all(
        conn,
        """
        SELECT coalesce(o.status::text, 'missing') AS status, count(*) AS n
          FROM billing_account a
          LEFT JOIN billing_run_account o
                 ON o.run_id = %(run)s AND o.billing_account_id = a.id
         WHERE a.opened_at < (%(day)s::date::timestamp AT TIME ZONE %(tz)s)
           AND (o.status IS NULL OR o.status <> 'ok')
         GROUP BY 1
        """,
        {"run": run_id, "day": run_date, "tz": tz or settings.billing_tz},
    )
    return {row["status"]: row["n"] for row in rows}


def outcomes(conn: psycopg.Connection, run_id: UUID) -> dict[UUID, Row]:
    rows = fetch_all(conn, "SELECT * FROM billing_run_account WHERE run_id = %s", (run_id,))
    return {row["billing_account_id"]: row for row in rows}


def record_outcome(
    conn: psycopg.Connection,
    run_id: UUID,
    account_id: UUID,
    status: str,
    *,
    now: datetime,
    error: str | None = None,
    waits_for: UUID | None = None,
) -> Row:
    """The account's outcome in this run; a second outcome replaces the first and counts an
    attempt. It does not write billing_run: with several drainers every account would
    queue on the run's one row, so the stored counts and the heartbeat are the
    coordinator's recount (refresh_counts, and exactly when the run closes; #782)."""
    return returning(
        conn,
        """
        INSERT INTO billing_run_account
            (run_id, billing_account_id, status, error, waits_for_run_id, finished_at)
        VALUES (%(run)s, %(account)s, %(status)s, %(error)s, %(waits)s, %(now)s)
        ON CONFLICT (run_id, billing_account_id) DO UPDATE
            SET status = EXCLUDED.status, error = EXCLUDED.error,
                waits_for_run_id = EXCLUDED.waits_for_run_id,
                attempts = billing_run_account.attempts + 1,
                finished_at = EXCLUDED.finished_at, updated_at = now()
        RETURNING *
        """,
        {
            "run": run_id,
            "account": account_id,
            "status": status,
            "error": error,
            "waits": waits_for,
            "now": now,
        },
    )


def earliest_failures_before(conn: psycopg.Connection, run_date: date) -> dict[UUID, Row]:
    """Each account's earliest failed run before `run_date` (its unresolved failure), for
    every account that has one: one query per run, not one per account (#283). A blocked
    row always waits for it. Only the worker writes outcomes, one run at a time, so the
    answer holds for the whole run (its own outcomes are on `run_date`, never before)."""
    rows = fetch_all(
        conn,
        """
        SELECT DISTINCT ON (o.billing_account_id) o.billing_account_id, o.run_id, r.run_date
          FROM billing_run_account o JOIN billing_run r ON r.id = o.run_id
         WHERE r.kind = 'daily' AND o.status = 'failed' AND r.run_date < %s
         ORDER BY o.billing_account_id, r.run_date
        """,
        (run_date,),
    )
    return {row["billing_account_id"]: row for row in rows}


def failed_accounts(conn: psycopg.Connection, run_id: UUID) -> list[UUID]:
    rows = fetch_all(
        conn,
        "SELECT billing_account_id FROM billing_run_account"
        " WHERE run_id = %s AND status = 'failed' ORDER BY billing_account_id",
        (run_id,),
    )
    return [row["billing_account_id"] for row in rows]


def blocked_dates_after(conn: psycopg.Connection, account_id: UUID, run_date: date) -> list[date]:
    """The later run dates on which the account is blocked, in order."""
    rows = fetch_all(
        conn,
        """
        SELECT r.run_date FROM billing_run_account o JOIN billing_run r ON r.id = o.run_id
         WHERE r.kind = 'daily' AND o.billing_account_id = %s
           AND o.status = 'blocked' AND r.run_date > %s
         ORDER BY r.run_date
        """,
        (account_id, run_date),
    )
    return [row["run_date"] for row in rows]


def retarget_blocked(
    conn: psycopg.Connection, account_id: UUID, after: date, waits_for: UUID
) -> None:
    """The account's blocked rows after `after` now wait for `waits_for` (a catch-up that
    stopped at a later failure)."""
    conn.execute(
        """
        UPDATE billing_run_account o SET waits_for_run_id = %s, updated_at = now()
          FROM billing_run r
         WHERE r.kind = 'daily' AND r.id = o.run_id AND o.billing_account_id = %s
           AND o.status = 'blocked' AND r.run_date > %s
        """,
        (waits_for, account_id, after),
    )


def running_run(conn: psycopg.Connection, run_id: UUID) -> Row:
    """A run that is still `running` (run date, the attempt's start), locked against a
    concurrent finish, failure, reopen or takeover (all FOR UPDATE). FOR KEY SHARE, not
    FOR SHARE: several drainers hold it at once, and FOR SHARE also conflicts with the
    FOR NO KEY UPDATE of any write to the run's row (the coordinator's recount), which
    deadlocked two drainers when the outcome write still updated the run (#782)."""
    row = fetch_one(
        conn,
        "SELECT run_date, started_at, status FROM billing_run WHERE kind = 'daily'"
        " AND id = %s FOR KEY SHARE",
        (run_id,),
    )
    if row is None or row["status"] != "running":
        raise LookupError(f"billing run {run_id} is not running")
    return row


# --- the queue of a running run (billing_run_queue, #782) ---


def guard_running(conn: psycopg.Connection, run_id: UUID) -> Row | None:
    """Step 1 of an account: the run, if it is still running, held FOR KEY SHARE until the
    account's transaction ends, so the run's lock always comes before the account's.
    None: it is no longer running; claim nothing more from it."""
    return fetch_one(
        conn,
        "SELECT id, run_date, attempt, started_at FROM billing_run"
        " WHERE kind = 'daily' AND id = %s AND status = 'running' FOR KEY SHARE",
        (run_id,),
    )


def enqueue_members(
    conn: psycopg.Connection, run_id: UUID, run_date: date, tz: str | None = None
) -> int:
    """Queue the run's members without an ok outcome (a new run, a takeover, the reopen of
    a run that failed as a whole); rows still queued stay. The caller holds the run FOR
    UPDATE, so no account transaction is in flight and an account committed ok is never
    queued again. How many rows were added."""
    return conn.execute(
        """
        INSERT INTO billing_run_queue (run_id, billing_account_id)
        SELECT %(run)s, a.id FROM billing_account a
         WHERE a.opened_at < (%(day)s::date::timestamp AT TIME ZONE %(tz)s)
           AND NOT EXISTS (SELECT 1 FROM billing_run_account o
                            WHERE o.run_id = %(run)s AND o.billing_account_id = a.id
                              AND o.status = 'ok')
        ON CONFLICT DO NOTHING
        """,
        {"run": run_id, "day": run_date, "tz": tz or settings.billing_tz},
    ).rowcount


def enqueue_accounts(conn: psycopg.Connection, run_id: UUID, accounts: list[UUID]) -> int:
    """Queue `accounts` (a retry's reopen) less those already ok in the run. Rows still
    queued stay: a run that failed because of accounts has none, and the unprocessed
    accounts of a run that failed as a whole are processed with the retried ones rather
    than left without an outcome. Under the run's lock."""
    return conn.execute(
        """
        INSERT INTO billing_run_queue (run_id, billing_account_id)
        SELECT %(run)s, a FROM unnest(%(accounts)s::uuid[]) a
         WHERE NOT EXISTS (SELECT 1 FROM billing_run_account o
                            WHERE o.run_id = %(run)s AND o.billing_account_id = a
                              AND o.status = 'ok')
        ON CONFLICT DO NOTHING
        """,
        {"run": run_id, "accounts": accounts},
    ).rowcount


_CLAIM = """
    DELETE FROM billing_run_queue q
     WHERE q.run_id = %(run)s AND q.billing_account_id = (
           SELECT billing_account_id FROM billing_run_queue
            WHERE run_id = %(run)s{after}
            ORDER BY billing_account_id LIMIT 1 FOR UPDATE SKIP LOCKED)
    RETURNING q.billing_account_id
"""
_CLAIM_FIRST = _CLAIM.format(after="")
_CLAIM_AFTER = _CLAIM.format(after=" AND billing_account_id > %(after)s")


def claim_queued(conn: psycopg.Connection, run_id: UUID, after: UUID | None) -> UUID | None:
    """Claim the next queued account of the run after `after` (the drainer's previous
    claim), else the first one: its row is deleted in the caller's transaction and stays
    locked until it ends, so other drainers skip it and a rollback puts it back. The
    keyset keeps a claim from walking the index entries of rows already gone, and one
    drainer alone claims in id order. None: nothing claimable now (a claimed row whose
    transaction is open is skipped, not waited for)."""
    if after is not None:
        row = fetch_one(conn, _CLAIM_AFTER, {"run": run_id, "after": after})
        if row is not None:
            return row["billing_account_id"]
    row = fetch_one(conn, _CLAIM_FIRST, {"run": run_id})
    return row["billing_account_id"] if row else None


def queued_accounts(conn: psycopg.Connection, run_id: UUID) -> list[UUID]:
    """The run's queued accounts in id order, claimed ones included until they commit."""
    rows = fetch_all(
        conn,
        "SELECT billing_account_id FROM billing_run_queue WHERE run_id = %s"
        " ORDER BY billing_account_id",
        (run_id,),
    )
    return [row["billing_account_id"] for row in rows]


def queue_left(conn: psycopg.Connection, run_id: UUID) -> bool:
    """Whether the run still has queued accounts, those claimed by an open transaction
    included (their delete is not committed yet)."""
    row = fetch_one(
        conn, "SELECT EXISTS (SELECT 1 FROM billing_run_queue WHERE run_id = %s) AS left", (run_id,)
    )
    return bool(row and row["left"])


def run_with_queue(conn: psycopg.Connection) -> Row | None:
    """The running daily run that has queued accounts, earliest first: what a pool worker
    drains. Two index reads, nothing locked."""
    return fetch_one(
        conn,
        "SELECT * FROM billing_run r WHERE r.kind = 'daily' AND r.status = 'running'"
        " AND EXISTS (SELECT 1 FROM billing_run_queue q WHERE q.run_id = r.id)"
        " ORDER BY r.run_date LIMIT 1",
    )


# bss_billing_accounts_due (app/metrics.py): the queued accounts of running runs,
# unclaimed plus claimed but not committed (a claim's delete counts only at commit).
ACCOUNTS_DUE = (
    "SELECT count(*) FROM billing_run_queue q JOIN billing_run r ON r.id = q.run_id"
    " WHERE r.status = 'running'"
)

# bss_billing_accounts_unbilled and bss_billing_oldest_unbilled_age_seconds (app/metrics.py,
# #877): the distinct accounts failed, those blocked, and the earliest run date with an
# outcome that is not ok, over every run. The outcomes come from the partial index
# billing_run_account_unresolved (the condition must stay the index's own), so the read costs
# what is unresolved, not what was billed. A retry replaces the outcome in place, so the date
# does not move until the account is ok.
ACCOUNTS_UNBILLED = """
SELECT count(*) FILTER (WHERE u.status = 'failed'),
       count(*) FILTER (WHERE u.status = 'blocked'), min(u.since)
  FROM (SELECT o.billing_account_id, o.status, min(r.run_date) AS since
          FROM billing_run_account o JOIN billing_run r ON r.id = o.run_id
         WHERE r.kind = 'daily' AND o.status <> 'ok'
         GROUP BY o.billing_account_id, o.status) u
"""

# bss_billing_runs_failed (app/metrics.py, #877): the daily runs that are failed now, those
# with accounts left unbilled and those that failed as a whole (failure_kind).
RUNS_FAILED = (
    "SELECT count(*) FILTER (WHERE failure_kind = 'accounts'),"
    " count(*) FILTER (WHERE failure_kind = 'run')"
    " FROM billing_run WHERE kind = 'daily' AND status = 'failed'"
)

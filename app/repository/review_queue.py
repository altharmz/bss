"""The queue of the full prepaid review (review_queue, #783).

On the full sweep of a business date the coordinator enqueues the accounts a pass's
finding query found (`enqueue`), and every drainer - the coordinator and the pool's
billing workers - claims one at a time inside the account's own transaction (`claim`), as
the billing run does with billing_run_queue (#782): the claim is a DELETE whose row stays
locked until the transaction ends, so a crashed drainer's account comes back to the queue
with nothing of it written. docs/decisions/worker.md "Parallel billing run and prepaid
review".
"""

from uuid import UUID

import psycopg

from app.repository._sql import fetch_one, present

PASSES = ("lifecycle", "entitlements")  # the enum review_pass, in the wake-up's order


def enqueue(conn: psycopg.Connection, pass_: str, accounts: list[UUID]) -> int:
    """Queue `accounts` for `pass_` under a new generation; the generation. A row still
    queued (a stopped review's) takes the new generation. A row claimed by an open
    transaction is waited for, then queued again: evaluating an account once more
    changes nothing (each pass decides under the account lock from current data)."""
    generation = present(conn.execute("SELECT nextval('review_generation')").fetchone())[0]
    conn.execute(
        "INSERT INTO review_queue (pass, billing_account_id, generation)"
        " SELECT %s::review_pass, a, %s FROM unnest(%s::uuid[]) a"
        " ON CONFLICT (pass, billing_account_id) DO UPDATE SET generation = EXCLUDED.generation",
        (pass_, generation, accounts),
    )
    return generation


_CLAIM = """
    DELETE FROM review_queue q
     WHERE q.pass = %(pass)s::review_pass AND q.billing_account_id = (
           SELECT billing_account_id FROM review_queue
            WHERE pass = %(pass)s::review_pass{after}
            ORDER BY billing_account_id LIMIT 1 FOR UPDATE SKIP LOCKED)
    RETURNING q.billing_account_id, q.generation
"""
_CLAIM_FIRST = _CLAIM.format(after="")
_CLAIM_AFTER = _CLAIM.format(after=" AND billing_account_id > %(after)s")


def claim(conn: psycopg.Connection, pass_: str, after: UUID | None) -> tuple[UUID, int] | None:
    """Claim the next queued account of `pass_` after `after` (the drainer's previous
    claim), else the first one: (account, generation). Its row is deleted in the caller's
    transaction and stays locked until it ends, so other drainers skip it and a rollback
    puts it back. None: nothing claimable now (a claimed row is skipped, not waited for)."""
    if after is not None:
        row = fetch_one(conn, _CLAIM_AFTER, {"pass": pass_, "after": after})
        if row is not None:
            return row["billing_account_id"], row["generation"]
    row = fetch_one(conn, _CLAIM_FIRST, {"pass": pass_})
    return (row["billing_account_id"], row["generation"]) if row else None


def left(conn: psycopg.Connection, pass_: str) -> bool:
    """Whether `pass_` still has queued accounts, those claimed by an open transaction
    included (their delete is not committed yet)."""
    row = fetch_one(
        conn,
        "SELECT EXISTS (SELECT 1 FROM review_queue WHERE pass = %s::review_pass) AS left",
        (pass_,),
    )
    return bool(row and row["left"])


def pass_with_queue(conn: psycopg.Connection) -> str | None:
    """The first pass, in the wake-up's order, with queued accounts: what a pool worker
    drains once no billing account is claimable. One index read per pass, nothing locked."""
    for pass_ in PASSES:
        if left(conn, pass_):
            return pass_
    return None


def queued(conn: psycopg.Connection, pass_: str) -> list[UUID]:
    """The pass's queued accounts in id order, claimed ones included until they commit."""
    rows = conn.execute(
        "SELECT billing_account_id FROM review_queue WHERE pass = %s::review_pass"
        " ORDER BY billing_account_id",
        (pass_,),
    ).fetchall()
    return [row[0] for row in rows]


# bss_review_accounts_due (app/metrics.py): the accounts the full review must still
# evaluate, unclaimed plus claimed but not committed (a claim's delete counts at commit).
ACCOUNTS_DUE = "SELECT count(*) FROM review_queue"

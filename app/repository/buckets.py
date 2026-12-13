"""TMF654 bucket and accumulatedBalance reads: views of the funding ledger, no stored balance.

One bucket per prepaid account and currency (prepaid_bucket). The figures come from one
statement, so ledger L and holds H are read from the same snapshot without locking the
account; reads never write and never create a bucket.
"""

from datetime import date
from typing import Any
from uuid import UUID

import psycopg
from psycopg import sql

from app.repository import billing
from app.repository._sql import Row, fetch_all, fetch_one

# Bucket status from the owning account's state (TMF654 BucketStatusType).
STATUS = sql.SQL(
    "CASE a.state WHEN 'Active' THEN 'active' WHEN 'Suspended' THEN 'suspended' ELSE 'expired' END"
)
_BUCKETS = sql.SQL(
    """WITH bucket AS (
        SELECT b.id, b.accumulated_balance_id, b.billing_account_id, b.currency,
               b.created_at, a.name AS account_name, a.description AS account_description,
               a.state::text AS account_state, a.customer_id, c.name AS customer_name,
               {status} AS status, 'monetary' AS usage_type
        FROM prepaid_bucket b
        JOIN billing_account a ON a.id = b.billing_account_id
        JOIN customer c ON c.id = a.customer_id
    ) """
).format(status=STATUS)
_FIGURES = sql.SQL(
    """SELECT ({}) + ({}) AS ledger,
        (SELECT coalesce(sum(s.amount), 0) FROM funding_hold_source s
         JOIN funding_hold h ON h.id = s.hold_id
         WHERE h.billing_account_id = %(id)s AND h.released_at IS NULL) AS reserved"""
).format(sql.SQL(billing.PAYMENTS_LESS_CHARGES), sql.SQL(billing.BALANCE_ACTION_LEDGER))


def page(
    conn: psycopg.Connection, where: dict[str, Any], offset: int, limit: int
) -> tuple[list[Row], bool]:
    # typed comparisons (the filters convert their values: uuid or text), so the account
    # and id filters use their indexes instead of casting every row to text (#292)
    conditions = sql.SQL(" AND ").join(
        sql.SQL("{} = %s").format(sql.Identifier(key)) for key in where
    )
    clause = sql.SQL(" WHERE ") + conditions if where else sql.SQL("")
    params = list(where.values())
    rows = fetch_all(
        conn,
        _BUCKETS
        + sql.SQL("SELECT * FROM bucket")
        + clause
        + sql.SQL(" ORDER BY created_at, id OFFSET %s LIMIT %s"),
        [*params, offset, limit + 1],
    )
    return rows[:limit], len(rows) > limit


def get(conn: psycopg.Connection, column: str, uid: UUID) -> Row | None:
    """The bucket whose `id` or `accumulated_balance_id` is `uid`."""
    return fetch_one(
        conn,
        _BUCKETS + sql.SQL("SELECT * FROM bucket WHERE {} = %s").format(sql.Identifier(column)),
        (uid,),
    )


def figures(conn: psycopg.Connection, account_id: UUID) -> Row:
    """Ledger L (TMF666 currentBalance) and outstanding holds H (reservedValue)."""
    row = fetch_one(conn, _FIGURES, {"id": account_id})
    assert row is not None
    return row


def live_products(conn: psycopg.Connection, account_id: UUID, today: date) -> list[Row]:
    """Products not yet ended on `today` (the prepaid close guard's predicate)."""
    return fetch_all(
        conn,
        "SELECT id, name FROM product WHERE billing_account_id = %(id)s"
        " AND status NOT IN ('terminated', 'cancelled', 'aborted')"
        " AND (termination_date IS NULL OR termination_date > %(today)s)"
        " ORDER BY created_at, id",
        {"id": account_id, "today": today},
    )


def numbers(conn: psycopg.Connection, product_ids: list[UUID], today: date) -> list[Row]:
    """The number each live product holds: today's assignment, else its next accepted
    claim (a pending start). One per product; a scheduled number change does not count."""
    return fetch_all(
        conn,
        """SELECT DISTINCT ON (a.product_id) n.id, n.name, a.product_id
        FROM number_assignment a JOIN subscriber_number n ON n.id = a.subscriber_number_id
        WHERE a.product_id = ANY(%(ids)s) AND a.cancelled_at IS NULL
          AND a.resource_specification_id = 'msisdn' AND NOT isempty(a.valid_for)
          AND (a.released_on IS NULL OR a.released_on > %(today)s)
        ORDER BY a.product_id, a.effective_from""",
        {"ids": product_ids, "today": today},
    )


def offset_after_monetary(conn, where, offset):
    """The page starts beyond the monetary rows. Find their end with single-row probes."""
    low, high = 0, offset
    while low < high:
        middle = (low + high) // 2
        rows, _ = page(conn, where, middle, 1)
        if rows:
            low = middle + 1
        else:
            high = middle
    return offset - low


# --- allowance bucket keys (#714; app/billing/bucket_keys.py) ---


def insert_keys(conn: psycopg.Connection, keys: list[tuple]) -> None:
    """Store the keys (bucket_id, billing_account_id, product_id, period_start, period_end)
    in one statement. A key stored before keeps the later of the two ends."""
    if not keys:
        return
    # one row per id (lines of one account share their pool's): ON CONFLICT DO UPDATE may
    # not touch a row twice in one statement
    latest: dict = {}
    for key in keys:
        if key[0] not in latest or key[4] > latest[key[0]][4]:
            latest[key[0]] = key
    columns = list(zip(*latest.values(), strict=True))
    conn.execute(
        "INSERT INTO allowance_bucket_key"
        " (bucket_id, billing_account_id, product_id, period_start, period_end)"
        " SELECT * FROM unnest(%s::uuid[], %s::uuid[], %s::uuid[], %s::date[], %s::date[])"
        " ON CONFLICT (bucket_id) DO UPDATE"
        " SET period_end = greatest(allowance_bucket_key.period_end, EXCLUDED.period_end)",
        [list(column) for column in columns],
    )


def key_account(conn: psycopg.Connection, bucket_id: UUID, day: date) -> UUID | None:
    """The account of the derived bucket `bucket_id` if its period covers `day`: one
    primary-key lookup."""
    row = fetch_one(
        conn,
        "SELECT billing_account_id FROM allowance_bucket_key"
        " WHERE bucket_id = %s AND period_start <= %s AND period_end > %s",
        (bucket_id, day, day),
    )
    return None if row is None else row["billing_account_id"]

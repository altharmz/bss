"""Number inventory and clock-derived assignment state (orders own the history)."""

from psycopg import sql

from app.repository._sql import (
    conditions,
    fetch_all,
    fetch_one,
    present,
    returning,
    select_by_id,
    update_by_id,
)


def get(conn, uid, *, lock=False):
    return select_by_id(conn, "subscriber_number", uid, lock="update" if lock else None)


def lock_msisdn_value(conn, value):
    """Serialize checks and writes of the same MSISDN across inventory, pool and port-in."""
    conn.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"subscriber_number:value:msisdn:{value}",),
    )


def pick_pool_number(conn, start, quarantine_days, *, exclude=()):
    """Lock the oldest eligible MSISDN from the pool, skipping locked rows."""
    return fetch_one(
        conn,
        """SELECT n.* FROM subscriber_number n
        WHERE n.resource_specification_id = 'msisdn' AND n.origin = 'pool'
          AND n.administrative_state = 'unlocked' AND NOT (n.id = ANY(%(exclude)s))
          AND NOT EXISTS (
            SELECT 1 FROM number_assignment a
            WHERE a.subscriber_number_id = n.id AND a.cancelled_at IS NULL
              AND NOT isempty(a.valid_for)
              AND (upper_inf(a.valid_for) OR upper(a.valid_for) > %(start)s
                OR a.released_on + GREATEST(%(days)s, a.aging_days) > %(start)s))
        ORDER BY n.created_at, n.value, n.id LIMIT 1 FOR UPDATE SKIP LOCKED""",
        {"start": start, "days": quarantine_days, "exclude": list(exclude)},
    )


def states(conn, resource, today, quarantine_days):
    if resource["value"] is None:
        return {"usageState": "idle", "allocationStatus": "unavailable"}
    row = present(
        fetch_one(
            conn,
            """SELECT
          coalesce(bool_or(valid_for @> %(today)s::date), false) AS busy,
          coalesce(bool_or(effective_from > %(today)s::date AND NOT isempty(valid_for)),
                   false) AS reserved,
          coalesce(bool_or(released_on <= %(today)s::date
            AND released_on + GREATEST(%(days)s, aging_days) > %(today)s::date
            AND NOT isempty(valid_for)), false) AS quarantined
        FROM number_assignment
        WHERE subscriber_number_id = %(uid)s AND cancelled_at IS NULL""",
            {"uid": resource["id"], "today": today, "days": quarantine_days},
        )
    )
    allocation = (
        "allocated"
        if row["busy"]
        else "reserved"
        if row["reserved"]
        else "quarantined"
        if row["quarantined"]
        else "available"
    )
    return {"usageState": "busy" if row["busy"] else "idle", "allocationStatus": allocation}


def create(conn, values):
    return returning(
        conn,
        sql.SQL("INSERT INTO subscriber_number ({}) VALUES ({}) RETURNING *").format(
            sql.SQL(", ").join(map(sql.Identifier, values)),
            sql.SQL(", ").join(sql.Placeholder() for _ in values),
        ),
        list(values.values()),
    )


def update(conn, uid, values):
    return update_by_id(conn, "subscriber_number", uid, values)


def page(conn, where, offset, limit, today, quarantine_days):
    # Derive state before filtering/paging: state filters must also count future claims.
    source = sql.SQL("""WITH inventory AS (
        SELECT n.*, CASE WHEN a.busy THEN 'busy' ELSE 'idle' END AS usage_state,
          CASE WHEN n.value IS NULL THEN 'unavailable'
               WHEN a.busy THEN 'allocated' WHEN a.reserved THEN 'reserved'
               WHEN a.quarantined THEN 'quarantined' ELSE 'available' END AS allocation_status
        FROM subscriber_number n LEFT JOIN LATERAL (
          SELECT bool_or(valid_for @> %s::date) AS busy,
            bool_or(effective_from > %s::date AND NOT isempty(valid_for)) AS reserved,
            bool_or(released_on <= %s::date AND released_on + GREATEST(%s, aging_days) > %s::date
                    AND NOT isempty(valid_for)) AS quarantined
          FROM number_assignment WHERE subscriber_number_id = n.id AND cancelled_at IS NULL
        ) a ON true
    ) """)
    # Typed comparisons, so a filter on a subscriber_number column reaches its index
    # through the inlined CTE (#311); the derived states are text.
    filters = conditions(conn, "subscriber_number", where)
    if filters is None:
        return [], False
    conds, values = filters
    clause = sql.SQL(" WHERE ") + sql.SQL(" AND ").join(conds) if conds else sql.SQL("")
    params = [today, today, today, quarantine_days, today, *values]
    rows = fetch_all(
        conn,
        source
        + sql.SQL("SELECT * FROM inventory")
        + clause
        + sql.SQL(" ORDER BY created_at, id OFFSET %s LIMIT %s"),
        [*params, offset, limit + 1],
    )
    return rows[:limit], len(rows) > limit


def owner(conn, msisdn, today):
    """The customer whose live line holds the MSISDN today (a line that has not started:
    on its first day); None for none, or for two (a number changing hands)."""
    rows = conn.execute(
        """
        SELECT DISTINCT b.customer_id
        FROM subscriber_number n
        JOIN number_assignment a ON a.subscriber_number_id = n.id AND a.cancelled_at IS NULL
        JOIN product p ON p.id = a.product_id
        JOIN billing_account b ON b.id = p.billing_account_id
        WHERE n.resource_specification_id = 'msisdn' AND n.value = %(msisdn)s
          AND a.valid_for @> greatest(%(today)s::date, p.start_date)
          AND p.status NOT IN ('terminated', 'cancelled', 'aborted')
          AND (p.termination_date IS NULL OR p.termination_date > %(today)s)
        """,
        {"msisdn": msisdn, "today": today},
    ).fetchall()
    return rows[0][0] if len(rows) == 1 else None

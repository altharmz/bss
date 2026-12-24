"""Events and deliveries (migration 0018): the outbox the worker sends from."""

from collections.abc import Collection
from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from app.repository._sql import Row, fetch_all, returning


def wanted_by(conn: psycopg.Connection, api: str, event_types: list[str]) -> set[str]:
    """Which of these event types at least one live hub of `api` wants."""
    rows = fetch_all(
        conn,
        """
        SELECT DISTINCT t AS event_type FROM unnest(%s::text[]) t
         WHERE EXISTS (SELECT 1 FROM event_subscription s
                        WHERE s.api = %s AND s.deleted_at IS NULL
                          AND (s.event_types IS NULL OR t = ANY(s.event_types)))
        """,
        (event_types, api),
    )
    return {row["event_type"] for row in rows}


def store(
    conn: psycopg.Connection,
    *,
    event_id: UUID,
    api: str,
    event_type: str,
    resource: str,
    resource_id: str,
    occurred_at: datetime,
    payload: dict[str, Any],
    operator: str | None = None,
    request_id: str | None = None,
    audit: bool = False,
) -> int:
    """Store the event with a pending delivery for every live hub that wants it, due at
    once. Returns the number of deliveries. With no such hub nothing is stored, unless
    `audit` (a change made in a request, #731): then the event is stored without
    deliveries, as the record of who made the change."""
    subscribers = fetch_all(
        conn,
        """
        SELECT id FROM event_subscription
         WHERE api = %s AND deleted_at IS NULL
           AND (event_types IS NULL OR %s = ANY(event_types))
         ORDER BY created_at, id
        """,
        (api, event_type),
    )
    if not subscribers and not audit:
        return 0
    from app.api import tmfjson  # lazily: importing app.api loads every API module

    conn.execute(
        """
        INSERT INTO event (id, api, event_type, resource, resource_id, occurred_at, payload,
                           operator, request_id)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        # tmfjson: money stays an exact decimal number, never a float
        (
            event_id,
            api,
            event_type,
            resource,
            resource_id,
            occurred_at,
            Jsonb(payload, dumps=tmfjson.dumps),
            operator,
            request_id,
        ),
    )
    for row in subscribers:
        conn.execute(
            "INSERT INTO event_delivery (event_id, subscription_id, next_attempt_at)"
            " VALUES (%s, %s, %s)",
            (event_id, row["id"], occurred_at),
        )
    return len(subscribers)


def changes_page(
    conn: psycopg.Connection, resource: str, resource_id: str, offset: int, limit: int
) -> tuple[list[Row], bool]:
    """One resource's recorded changes, newest first (GET /internal/v1/changes, #731)."""
    rows = fetch_all(
        conn,
        """
        SELECT id, api, event_type, resource, resource_id, occurred_at, operator, request_id
          FROM event
         WHERE resource = %s AND resource_id = %s
         ORDER BY occurred_at DESC, seq DESC
         OFFSET %s LIMIT %s
        """,
        (resource, resource_id, offset, limit + 1),
    )
    return rows[:limit], len(rows) > limit


def drop_pending(conn: psycopg.Connection, subscription_id: UUID, at: datetime) -> int:
    """A deleted hub receives nothing more: its pending deliveries are dropped."""
    rows = fetch_all(
        conn,
        """
        UPDATE event_delivery
           SET state = 'dropped', next_attempt_at = NULL, finished_at = %s
         WHERE subscription_id = %s AND state = 'pending' RETURNING id
        """,
        (at, subscription_id),
    )
    return len(rows)


def due(
    conn: psycopg.Connection,
    now: datetime,
    limit: int,
    *,
    skip_hubs: Collection[UUID] = (),
) -> list[Row]:
    """Pending deliveries due by `now`, oldest first, locked (SKIP LOCKED: a second sender
    never takes the same one), with their callback and the event as JSON text (`body`:
    sent as is - parsing jsonb would turn money into floats). Deliveries to the hubs in
    `skip_hubs` are left out (the sender's round-robin across hubs)."""
    return fetch_all(
        conn,
        """
        SELECT d.id, d.attempts, d.event_id, e.payload::text AS body, e.event_type,
               s.callback, s.id AS hub_id
          FROM event_delivery d
          JOIN event e ON e.id = d.event_id
          JOIN event_subscription s ON s.id = d.subscription_id
         WHERE d.state = 'pending' AND d.next_attempt_at <= %s
           AND d.subscription_id <> ALL(%s::uuid[])
         ORDER BY d.next_attempt_at, e.seq, d.id
         LIMIT %s
         FOR UPDATE OF d SKIP LOCKED
        """,
        (now, list(skip_hubs), limit),
    )


def delivered(conn: psycopg.Connection, delivery_id: UUID, at: datetime) -> Row:
    return returning(
        conn,
        """
        UPDATE event_delivery
           SET state = 'delivered', attempts = attempts + 1, next_attempt_at = NULL,
               last_attempt_at = %s, last_error = NULL, finished_at = %s
         WHERE id = %s RETURNING *
        """,
        (at, at, delivery_id),
    )


def attempt_failed(
    conn: psycopg.Connection,
    delivery_id: UUID,
    *,
    at: datetime,
    error: str,
    retry_at: datetime | None,
) -> Row:
    """Record a failed POST: due again at `retry_at`, or failed for good (None)."""
    return returning(
        conn,
        """
        UPDATE event_delivery
           SET attempts = attempts + 1, last_attempt_at = %(at)s, last_error = %(error)s,
               state = CASE WHEN %(retry)s::timestamptz IS NULL THEN 'failed'
                            ELSE 'pending' END::event_delivery_state,
               next_attempt_at = %(retry)s,
               finished_at = CASE WHEN %(retry)s::timestamptz IS NULL THEN %(at)s END
         WHERE id = %(id)s RETURNING *
        """,
        {"at": at, "error": error[:1000], "retry": retry_at, "id": delivery_id},
    )

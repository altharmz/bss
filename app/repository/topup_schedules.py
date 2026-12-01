"""Durable TMF654 instructions. Writers hold the balance action's account lock."""

from calendar import monthrange
from datetime import UTC, datetime, timedelta
from uuid import UUID

import psycopg

from app.repository._sql import Row, fetch_all, fetch_one, jsonb, returning

RECURRENCE_FIELDS = ("recurringPeriod", "numberOfPeriods")


def insert(conn: psycopg.Connection, bucket: Row, method: Row, **action) -> Row:
    row = returning(
        conn,
        "INSERT INTO balance_action (kind, status, billing_account_id, currency, bucket_id,"
        " request, amount, reason, description, operator, requested_at)"
        " VALUES ('topup_schedule', 'created', %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
        (
            bucket["billing_account_id"],
            bucket["currency"],
            bucket["id"],
            jsonb(action["request"]),
            action["amount"],
            action["reason"],
            action["description"],
            action["operator"],
            action["now"],
        ),
    )
    conn.execute(
        "INSERT INTO prepaid_topup_schedule (action_id, payment_method_id, next_due_at)"
        " VALUES (%s, %s, %s)",
        (row["id"], method["id"], action["now"]),
    )
    return row


def due(conn: psycopg.Connection, now: datetime) -> list[Row]:
    return fetch_all(
        conn,
        "SELECT a.id, a.billing_account_id FROM prepaid_topup_schedule s"
        " JOIN balance_action a ON a.id = s.action_id"
        " WHERE s.next_due_at <= %s AND a.status = 'created' ORDER BY s.next_due_at, a.id",
        (now,),
    )


def get(conn: psycopg.Connection, action_id: UUID) -> Row | None:
    return fetch_one(
        conn, "SELECT * FROM prepaid_topup_schedule WHERE action_id = %s", (action_id,)
    )


def queued(conn: psycopg.Connection, action_id: UUID) -> None:
    conn.execute(
        "UPDATE prepaid_topup_schedule SET next_due_at = NULL WHERE action_id = %s", (action_id,)
    )


def finish(
    conn: psycopg.Connection,
    action: Row,
    now: datetime,
    *,
    failure: str | None = None,
    cancelled: bool = False,
) -> Row:
    queued(conn, action["id"])
    status = "cancelled" if cancelled else "failed" if failure else "completed"
    return returning(
        conn,
        "UPDATE balance_action SET status = %s, confirmed_at = %s, cancelled_at = %s,"
        " failure_reason = %s WHERE id = %s RETURNING *",
        (status, None if cancelled else now, now if cancelled else None, failure, action["id"]),
    )


def _due_at(anchor: datetime, period: str, offset: int) -> datetime:
    anchor = anchor.astimezone(UTC)
    if period != "monthly":
        return anchor + timedelta(weeks=offset * (2 if period == "fortnightly" else 1))
    year, month = divmod(anchor.year * 12 + anchor.month - 1 + offset, 12)
    month += 1
    return anchor.replace(year=year, month=month, day=min(anchor.day, monthrange(year, month)[1]))


def advance(conn: psycopg.Connection, action: Row, installment: int, now: datetime) -> None:
    if action["status"] != "created":
        return  # the customer stopped the schedule while the gateway had a charge
    request = action["request"]
    if request.get("numberOfPeriods") == installment:
        finish(conn, action, now)
        return
    next_due = _due_at(action["requested_at"], request["recurringPeriod"], installment)
    conn.execute(
        "UPDATE prepaid_topup_schedule SET installment = %s, next_due_at = %s WHERE action_id = %s",
        (installment + 1, next_due, action["id"]),
    )

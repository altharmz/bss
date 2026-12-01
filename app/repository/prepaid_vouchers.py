"""Single-use prepaid voucher inventory."""

from uuid import UUID

import psycopg

from app.repository._sql import Row, fetch_one


def lock(conn: psycopg.Connection, code: str) -> Row | None:
    return fetch_one(conn, "SELECT * FROM prepaid_voucher WHERE code = %s FOR UPDATE", (code,))


def redeem(conn: psycopg.Connection, code: str, action_id: UUID) -> None:
    conn.execute(
        "UPDATE prepaid_voucher SET redeemed_action_id = %s WHERE code = %s", (action_id, code)
    )

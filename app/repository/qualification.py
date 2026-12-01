"""Product offering qualifications (TMF679), stored as answered (migrations 0092, 0102,
docs/decisions/qualification.md). POST writes a row answered (`done`), or `acknowledged` when
it has no question yet; a PATCH that sends the question answers it again (`update`); DELETE
removes it, and so does the worker's housekeeping 30 days after its creation
(app/repository/housekeeping.py)."""

from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid4

import psycopg
from psycopg.types.json import Jsonb

from app.repository._sql import (
    Row,
    delete_by_id,
    fetch_all,
    jsonb,
    returning,
    select_by_id,
    select_page,
    update_by_id,
)

TABLE = "product_offering_qualification"
KINDS = ("check", "query")


def _items(items: list[dict[str, Any]]) -> Jsonb:
    """The items as a jsonb array, written as the API answers them (tmfjson)."""
    from app.api import tmfjson  # lazily, as _sql.jsonb

    return Jsonb(items, dumps=tmfjson.dumps)


def insert(
    conn: psycopg.Connection,
    *,
    uid: UUID | None,
    kind: str,
    state: str,
    billing_account_id: UUID | None,
    qualification_result: str | None,
    qualification_date: date | None,
    now: datetime,
    expires_at: datetime,
    items: list[dict[str, Any]],
    details: dict[str, Any],
) -> Row:
    return returning(
        conn,
        """
        INSERT INTO product_offering_qualification (id, kind, billing_account_id, state,
            qualification_result, qualification_date, created_at, answered_at, expires_at,
            updated_at, items, details)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (
            uid or uuid4(),
            kind,
            billing_account_id,
            state,
            qualification_result,
            qualification_date,
            now,
            now if state == "done" else None,
            expires_at,
            now,
            _items(items),
            jsonb(details),
        ),
    )


def get(conn: psycopg.Connection, kind: str, uid: UUID, *, lock: bool = False) -> Row | None:
    row = select_by_id(conn, TABLE, uid, "update" if lock else None)
    return row if row is not None and row["kind"] == kind else None


def page(
    conn: psycopg.Connection, kind: str, where: dict[str, Any], offset: int, limit: int
) -> tuple[list[Row], bool]:
    """Newest first."""
    return select_page(
        conn, TABLE, where={"kind": kind, **where}, offset=offset, limit=limit, newest_first=True
    )


def update(conn: psycopg.Connection, uid: UUID, changes: dict[str, Any]) -> Row:
    if "details" in changes:
        changes = changes | {"details": jsonb(changes["details"])}
    if "items" in changes:
        changes = changes | {"items": _items(changes["items"])}
    return update_by_id(conn, TABLE, uid, changes)


def delete(conn: psycopg.Connection, uid: UUID) -> bool:
    return delete_by_id(conn, TABLE, uid)


def sellable_offerings(conn: psycopg.Connection, limit: int) -> list[UUID]:
    """The offerings a query qualifies: Active and sellable (any other is refused by the
    order engine anyway), by name. At most `limit`."""
    rows = fetch_all(
        conn,
        "SELECT id FROM product_offering WHERE is_sellable AND lifecycle_status = 'Active'"
        " ORDER BY name, id LIMIT %s",
        (limit,),
    )
    return [row["id"] for row in rows]


# An offering is in a category when it is a member of it or of one of its subcategories:
# `tree` is the category tree below (and including) each category of a uuid[].
_IN_TREE = """
    WITH RECURSIVE tree AS (
        SELECT id FROM category WHERE id = ANY(%s)
        UNION SELECT c.id FROM category c JOIN tree t ON c.parent_id = t.id
    )
    SELECT 1 FROM offering_category m JOIN tree t ON t.id = m.category_id
    WHERE m.offering_id = %s LIMIT 1
"""
_SELLABLE_IN_TREE = """
    WITH RECURSIVE tree AS (
        SELECT id FROM category WHERE id = ANY(%s)
        UNION SELECT c.id FROM category c JOIN tree t ON c.parent_id = t.id
    )
    SELECT o.id FROM product_offering o
    WHERE o.is_sellable AND o.lifecycle_status = 'Active' AND EXISTS (
        SELECT 1 FROM offering_category m JOIN tree t ON t.id = m.category_id
        WHERE m.offering_id = o.id)
    ORDER BY o.name, o.id LIMIT %s
"""


def in_category(conn: psycopg.Connection, category_id: UUID, offering_id: UUID) -> bool:
    """Whether the offering is in the category or one of its subcategories."""
    return bool(fetch_all(conn, _IN_TREE, ([category_id], offering_id)))


def offering_categories(conn: psycopg.Connection, offering_id: UUID) -> list[UUID]:
    """The categories the offering is a direct member of."""
    rows = fetch_all(
        conn,
        "SELECT category_id FROM offering_category WHERE offering_id = %s ORDER BY category_id",
        (offering_id,),
    )
    return [row["category_id"] for row in rows]


def sellable_in_categories(
    conn: psycopg.Connection, category_ids: list[UUID], limit: int
) -> list[UUID]:
    """`sellable_offerings` limited to the categories' trees, by name. At most `limit`."""
    rows = fetch_all(conn, _SELLABLE_IN_TREE, (category_ids, limit))
    return [row["id"] for row in rows]

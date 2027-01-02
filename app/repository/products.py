"""Product inventory (TMF637). Products are only ever created or terminated by an order
item - hence the mandatory `created_by_item_id` / `terminated_by_item_id`."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

import psycopg
from psycopg import sql

from app.repository._sql import Row, conditions, fetch_all, fetch_one, jsonb, returning


@dataclass(frozen=True)
class NewProduct:
    """What a client chose for a product its POST /product creates: its id, TMF meta
    attributes, name (None: the offering's) and documents."""

    id: UUID | None = None
    base_type: str | None = None
    schema_location: str | None = None
    name: str | None = None
    details: dict[str, Any] | None = None


def create_product(
    conn: psycopg.Connection,
    *,
    billing_account_id: UUID,
    product_offering_id: UUID,
    created_by_item_id: UUID,
    start_date: date,
    status: str = "active",
    new: NewProduct | None = None,
    parent_product_id: UUID | None = None,
    grantless: bool = False,
    termination_date: date | None = None,
    bundle_product_id: UUID | None = None,
) -> Row:
    """A bundle member (`bundle_product_id`, from 0095) is created with its bundle.
    An add-on (`parent_product_id`) or pay-as-you-go product (`grantless`) has no funded
    interval; an add-on is created with its end date (the plan's paid-through date).
    Without a `name`, the product is named after its offering at creation (the
    database's `product_default_name`); the name is its own from then on. Name and
    documents are written only when given: tests create products on schemas before
    0028."""
    new = new or NewProduct()
    columns: dict[str, Any] = {
        "id": new.id,
        "billing_account_id": billing_account_id,
        "product_offering_id": product_offering_id,
        "status": status,
        "start_date": start_date,
        "created_by_item_id": created_by_item_id,
        "base_type": new.base_type,
        "schema_location": new.schema_location,
    }
    if parent_product_id is not None or grantless:  # from 0055: tests insert into older schemas
        columns["parent_product_id"] = parent_product_id
        columns["grantless"] = grantless
        columns["termination_date"] = termination_date
    if bundle_product_id is not None:
        columns["bundle_product_id"] = bundle_product_id
    row = returning(
        conn,
        sql.SQL("INSERT INTO product ({}) VALUES ({}) RETURNING *").format(
            sql.SQL(", ").join(map(sql.Identifier, columns)),
            sql.SQL(", ").join(
                sql.SQL("COALESCE(%s::uuid, gen_random_uuid())")
                if name == "id"
                else sql.Placeholder()
                for name in columns
            ),
        ),
        tuple(columns.values()),
    )
    if new.name is None and not new.details:
        return row
    return describe(conn, row["id"], name=new.name or row["name"], details=new.details or {})


def bundle_members(conn: psycopg.Connection, product_ids: list[UUID]) -> dict[UUID, list[Row]]:
    """The members of each of `product_ids` that is a bundle (others are absent), oldest
    first. Members are created with their bundle and never move, so no lock is needed to
    read them."""
    if not product_ids:
        return {}
    members: dict[UUID, list[Row]] = {}
    for row in fetch_all(
        conn,
        "SELECT * FROM product WHERE bundle_product_id = ANY(%s) ORDER BY created_at, id",
        (list(product_ids),),
    ):
        members.setdefault(row["bundle_product_id"], []).append(row)
    return members


def relations_of(conn: psycopg.Connection, product_ids: list[UUID]) -> dict[UUID, Row]:
    """What a product's body needs of the product's own tables, one row per product (#958):
    `has_network_service`; the current device (`imei` NULL: none); the commitment term
    (`commitment` NULL: none); its offering changes (`change_dates`, `change_offering_ids`,
    `change_item_ids`) and `status_item_ids`, the order items of its status changes, both by
    change day. A product has at most one current device, one term and one change of a kind
    a day (unique constraints), so the joins repeat no row."""
    if not product_ids:
        return {}
    rows = fetch_all(
        conn,
        """
        SELECT p.id,
               EXISTS (SELECT FROM network_command n WHERE n.product_id = p.id)
                 AS has_network_service,
               d.imei, d.compatibility, d.reasons,
               t.name, t.description, t.duration_amount, t.duration_units, t.commitment,
               c.change_dates, c.change_offering_ids, c.change_item_ids,
               ARRAY(SELECT s.changed_by_item_id FROM product_status_change s
                     WHERE s.product_id = p.id ORDER BY s.change_date) AS status_item_ids
        FROM product p
        LEFT JOIN product_device d ON d.product_id = p.id AND d.ended_at IS NULL
        LEFT JOIN product_term t ON t.product_id = p.id
        LEFT JOIN LATERAL (
            SELECT coalesce(array_agg(o.change_date ORDER BY o.change_date), '{}')
                     AS change_dates,
                   coalesce(array_agg(o.product_offering_id ORDER BY o.change_date), '{}')
                     AS change_offering_ids,
                   coalesce(array_agg(o.changed_by_item_id ORDER BY o.change_date), '{}')
                     AS change_item_ids
            FROM product_offering_change o WHERE o.product_id = p.id
        ) c ON true
        WHERE p.id = ANY(%s)
        """,
        (list(product_ids),),
    )
    return {row["id"]: row for row in rows}


def describe(
    conn: psycopg.Connection, product_id: UUID, *, name: str, details: dict[str, Any]
) -> Row:
    """A product's name and documents (PATCH: they neither create nor end it)."""
    return returning(
        conn,
        "UPDATE product SET name = %s, details = %s WHERE id = %s RETURNING *",
        (name, jsonb(details), product_id),
    )


def get_product(conn: psycopg.Connection, product_id: UUID) -> Row | None:
    return fetch_one(conn, "SELECT * FROM product WHERE id = %s", (product_id,))


def set_e911_address(conn: psycopg.Connection, product_id: UUID, address: dict[str, Any]) -> None:
    """The line's registered E911 address (docs/decisions/network.md#e911-address)."""
    conn.execute("UPDATE product SET e911_address = %s WHERE id = %s", (jsonb(address), product_id))


def set_product_status(conn: psycopg.Connection, product_id: UUID, status: str) -> Row:
    return returning(
        conn, "UPDATE product SET status = %s WHERE id = %s RETURNING *", (status, product_id)
    )


def terminate_product(
    conn: psycopg.Connection,
    product_id: UUID,
    *,
    termination_date: date,
    terminated_by_item_id: UUID,
    status: str = "terminated",
) -> Row:
    """`termination_date` is exclusive: the product is no longer billable on that day."""
    return returning(
        conn,
        """
        UPDATE product
        SET status = %s, termination_date = %s, terminated_by_item_id = %s
        WHERE id = %s RETURNING *
        """,
        (status, termination_date, terminated_by_item_id, product_id),
    )


def cancel_unstarted(
    conn: psycopg.Connection,
    product_id: UUID,
    *,
    status: Literal["cancelled", "aborted"] = "cancelled",
) -> Row:
    """Undo an add item: the product never starts (zero billable days, as a delete of a
    product that has not started). No terminating item - its creating order is cancelled.

    `cancelled` when the customer or operator withdrew it (cancelProductOrder); `aborted`
    when the network refused its activation (TMF637: provisioning failed, #426)."""
    return returning(
        conn,
        "UPDATE product SET status = %s, termination_date = start_date WHERE id = %s RETURNING *",
        (status, product_id),
    )


def restore(conn: psycopg.Connection, product_id: UUID, status: str) -> Row:
    """Undo a delete item: the product is open-ended again, in `status`."""
    return returning(
        conn,
        """
        UPDATE product SET status = %s, termination_date = NULL, terminated_by_item_id = NULL
        WHERE id = %s RETURNING *
        """,
        (status, product_id),
    )


def charged_from(conn: psycopg.Connection, product_id: UUID, day: date) -> bool:
    """Whether billing wrote any ABR of the product for a period starting on `day` or
    later (a charge's or refund's range starts inside its cycle period)."""
    row = fetch_one(
        conn,
        "SELECT EXISTS (SELECT 1 FROM applied_customer_billing_rate"
        " WHERE product_id = %s AND lower(period) >= %s) AS charged",
        (product_id, day),
    )
    assert row is not None
    return row["charged"]


def list_active_products(conn: psycopg.Connection, billing_account_id: UUID, on: date) -> list[Row]:
    """Products of the account that are billable on `on`.

    Driven by dates, not by lifecycle status: a future-dated product is billable from its
    start day whether or not activation has run yet. Only products that never came into
    being (cancelled, aborted) are excluded by status.
    """
    return fetch_all(
        conn,
        """
        SELECT * FROM product
        WHERE billing_account_id = %s
          AND start_date <= %s
          AND (termination_date IS NULL OR %s < termination_date)
          AND status NOT IN ('cancelled', 'aborted')
        ORDER BY start_date, id
        """,
        (billing_account_id, on, on),
    )


def list_products(
    conn: psycopg.Connection,
    *,
    where: dict[str, Any],
    offset: int,
    limit: int,
    today: date | None = None,
) -> tuple[list[Row], bool]:
    where = dict(where)
    number_id = where.pop("realizingResource.id", None)
    if number_id is None:
        return _page_with_inventory(conn, where=where, offset=offset, limit=limit)
    conditions: list[sql.Composable] = [
        sql.SQL(
            """EXISTS (SELECT 1 FROM number_assignment a WHERE a.product_id = product.id
            AND a.subscriber_number_id = %s AND a.cancelled_at IS NULL
            AND a.valid_for @> greatest(%s::date, product.start_date))"""
        )
    ]
    params = [number_id, today]
    for key, value in where.items():
        conditions.append(sql.SQL("{}::text = %s").format(sql.Identifier(key)))
        params.append(str(value))
    clause = sql.SQL(" WHERE ") + sql.SQL(" AND ").join(conditions)
    rows = fetch_all(
        conn,
        sql.SQL("SELECT * FROM product")
        + clause
        + sql.SQL(" ORDER BY created_at, id OFFSET %s LIMIT %s"),
        [*params, offset, limit + 1],
    )
    return rows[:limit], len(rows) > limit


def lock_products(conn: psycopg.Connection, product_ids: list[UUID]) -> dict[UUID, Row]:
    """Lock these product rows until the transaction ends (SELECT ... FOR UPDATE), in id
    order so two orders locking overlapping sets cannot deadlock. A concurrent order that
    wants the same products waits here, then sees their committed state."""
    rows = fetch_all(
        conn,
        "SELECT * FROM product WHERE id = ANY(%s) ORDER BY id FOR UPDATE",
        (sorted(set(product_ids)),),
    )
    return {row["id"]: row for row in rows}


def flip_statuses(
    conn: psycopg.Connection,
    run_date: date,
    *,
    visible_before: datetime,
    flipped: list[UUID] | None = None,
) -> dict[str, int]:
    """The status flips of the billing run of `run_date` (docs/archive/stage4-design.md section
    5): created / pendingActive -> active once start_date <= run_date, pendingTerminate ->
    terminated once termination_date <= run_date - only for products whose order (the one
    that created them, resp. the one that terminates them) completed before
    `visible_before` (00:00 of the run date): what the run sees, so a replay flips the same
    products the daily run did. Statuses follow dates, not billing: an account blocked by
    a failure is flipped too. cancelled / aborted are never touched.

    The due products are locked in id order first, like lock_products (an order deleting
    several products locks them the same way), so the flips and an order cannot deadlock
    (Q8). Idempotent: a second call flips nothing. Returns the count per new status;
    `flipped`, if given, receives the ids of the products flipped (for their events)."""
    params = {"day": run_date, "before": visible_before}
    due = fetch_all(
        conn,
        """
        SELECT id FROM product WHERE id IN (
            SELECT p.id FROM product p
              JOIN product_order_item ci ON ci.id = p.created_by_item_id
              JOIN product_order c ON c.id = ci.product_order_id
             WHERE p.status IN ('created', 'pendingActive') AND p.start_date <= %(day)s
               AND c.completion_date < %(before)s
               AND NOT EXISTS (SELECT FROM billing_account a
                   WHERE a.id = p.billing_account_id AND a.rating_type = 'prepaid')
            UNION
            SELECT p.id FROM product p
              JOIN product_order_item ti ON ti.id = p.terminated_by_item_id
              JOIN product_order t ON t.id = ti.product_order_id
             WHERE p.status = 'pendingTerminate' AND p.termination_date <= %(day)s
               AND t.completion_date < %(before)s)
         ORDER BY id FOR UPDATE
        """,
        params,
    )
    if not due:
        return {}
    rows = fetch_all(
        conn,
        """
        UPDATE product SET status = CASE
            WHEN termination_date IS NOT NULL AND EXISTS (
                SELECT 1 FROM product_order_item ti
                  JOIN product_order t ON t.id = ti.product_order_id
                 WHERE ti.id = product.terminated_by_item_id
                   AND t.completion_date < %(before)s)
            THEN CASE WHEN termination_date <= %(day)s
                      THEN 'terminated' ELSE 'pendingTerminate' END
            ELSE 'active' END::product_status_type
         WHERE id = ANY(%(ids)s)
           AND ((status IN ('created', 'pendingActive') AND start_date <= %(day)s)
                OR (status = 'pendingTerminate' AND termination_date <= %(day)s))
        RETURNING id, status
        """,
        {**params, "ids": [row["id"] for row in due]},
    )
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    if flipped is not None:
        flipped.extend(sorted(row["id"] for row in rows))
    return counts


# Products that are still to be billed or are being billed: not ended. What the admin
# UI lists as an account's products.
OPEN_STATUSES = ("created", "pendingActive", "active", "pendingTerminate", "suspended")

# The live claim on a day: not cancelled and its half-open range holds the day.
LIVE_CLAIM = "na.cancelled_at IS NULL AND na.valid_for @> %(on)s::date"
LIVE_IDENTITIES = (
    "SELECT na.product_id, n.resource_specification_id AS kind, n.value, n.iccid"  # noqa: S608 - LIVE_CLAIM is code
    " FROM number_assignment na JOIN subscriber_number n ON n.id = na.subscriber_number_id"
    f" WHERE na.product_id = ANY(%(ids)s) AND {LIVE_CLAIM}"
)


def live_identities(
    conn: psycopg.Connection, product_ids: list[UUID], on: date
) -> dict[UUID, dict[str, str | None]]:
    """{product id: {msisdn, imsi, iccid}} from the products' claims live on `on` (#456),
    one query for the page. A product without a live claim of a kind has None for it;
    one whose number starts later (a scheduled change) has today's value."""
    out: dict[UUID, dict[str, str | None]] = {
        pid: {"msisdn": None, "imsi": None, "iccid": None} for pid in product_ids
    }
    rows = fetch_all(conn, LIVE_IDENTITIES, {"ids": product_ids, "on": on})
    for row in rows:
        found = out[row["product_id"]]
        found[row["kind"]] = row["value"]
        if row["kind"] == "imsi":
            found["iccid"] = row["iccid"]
    return out


def list_open_products(conn: psycopg.Connection, billing_account_id: UUID, on: date) -> list[Row]:
    """The account's open products with their offering on `on` (on the start date for a
    product that starts later: `offering_id`, name, code) and its specification (name),
    oldest start first."""
    return fetch_all(
        conn,
        """
        SELECT p.*, o.id AS offering_id, o.name AS offering_name, o.code AS offering_code,
               o.details AS offering_details, s.id AS specification_id,
               s.name AS specification_name, s.details AS specification_details,
               EXISTS (SELECT FROM network_command n WHERE n.product_id = p.id)
                 AS has_network_service
        FROM product p
        JOIN product_offering o
          ON o.id = product_offering_on(p.id, greatest(p.start_date, %s::date))
        LEFT JOIN product_specification s ON s.id = o.product_specification_id
        WHERE p.billing_account_id = %s AND p.status = ANY(%s)
        ORDER BY p.start_date, p.created_at, p.id
        """,
        (on, billing_account_id, list(OPEN_STATUSES)),
    )


def changes_of(conn: psycopg.Connection, product_id: UUID) -> list[Row]:
    """The product's offering changes, by change day."""
    return fetch_all(
        conn,
        "SELECT * FROM product_offering_change WHERE product_id = %s ORDER BY change_date",
        (product_id,),
    )


def pending_changes(
    conn: psycopg.Connection, product_ids: list[UUID], today: date
) -> dict[UUID, list[Row]]:
    """The products' changes not yet in effect, by day: status changes after `today` (not
    applied), offering changes - postpaid after `today`, prepaid not yet announced (a
    change waiting for a funded renewal can be dated in the past), either kind of a postpaid
    order that waits for the network whatever its day (#733) - and E911 address changes
    the network has not confirmed (an update_e911 command pending, acknowledged or exhausted,
    #384, #660). Each
    row has `kind`, `product_id`, `date`, `status`, `offering_id`, `offering_name`,
    `order_id` and `details` (the order item's, for an E911 change; else None)."""
    rows = fetch_all(
        conn,
        """
        SELECT 'status' AS kind, c.product_id, c.change_date AS date, c.status::text AS status,
               NULL::uuid AS offering_id, NULL::text AS offering_name,
               i.product_order_id AS order_id, NULL::jsonb AS details
        FROM product_status_change c
        JOIN product_order_item i ON i.id = c.changed_by_item_id
        JOIN product_order w ON w.id = i.product_order_id
        WHERE c.product_id = ANY(%(ids)s) AND c.applied_at IS NULL
          AND (c.change_date > %(day)s
               OR (w.state = 'inProgress' AND NOT EXISTS (
                   SELECT FROM prepaid_command x WHERE x.id = w.id)))
        UNION ALL
        SELECT 'e911', c.product_id, c.due_date, NULL, NULL, NULL, c.product_order_id, i.details
        FROM network_command c
        JOIN product_order_item i ON i.id = c.product_order_item_id
        WHERE c.product_id = ANY(%(ids)s) AND c.kind = 'update_e911'
          AND c.state IN ('pending', 'acknowledged', 'exhausted')
        UNION ALL
        SELECT 'offering', c.product_id, c.change_date, NULL, o.id, o.name, i.product_order_id,
               NULL
        FROM product_offering_change c
        JOIN product_order_item i ON i.id = c.changed_by_item_id
        JOIN product p ON p.id = c.product_id
        JOIN billing_account a ON a.id = p.billing_account_id
        JOIN product_offering o ON o.id = c.product_offering_id
        JOIN product_order w ON w.id = i.product_order_id
        WHERE c.product_id = ANY(%(ids)s)
          AND CASE WHEN a.rating_type = 'prepaid' THEN c.effect_announced_at IS NULL
                   ELSE c.change_date > %(day)s OR w.state = 'inProgress' END
        ORDER BY 3, 1
        """,
        {"ids": product_ids, "day": today},
    )
    out: dict[UUID, list[Row]] = {}
    for row in rows:
        out.setdefault(row["product_id"], []).append(row)
    return out


def change_items(conn: psycopg.Connection, product_id: UUID) -> list[UUID]:
    """The modify items that changed the product's offering, by change day."""
    return [row["changed_by_item_id"] for row in changes_of(conn, product_id)]


def change_billed(
    conn: psycopg.Connection, product_id: UUID, day: date, *, mid_period: bool
) -> bool:
    """Whether billing reflects an offering change on `day`: an ABR of the product from
    that day on, or (`mid_period`: the day is not a cycle day) a charge ending on it."""
    row = fetch_one(
        conn,
        """
        SELECT EXISTS (
            SELECT 1 FROM applied_customer_billing_rate
            WHERE product_id = %(product)s
              AND (lower(period) >= %(day)s
                   OR (%(mid)s AND charge_type = 'recurring' AND upper(period) = %(day)s))
        ) AS billed
        """,
        {"product": product_id, "day": day, "mid": mid_period},
    )
    assert row is not None
    return row["billed"]


def pending_change(conn: psycopg.Connection, product_id: UUID, today: date) -> Row | None:
    """The product's offering change that has not taken effect (after `today`), if any."""
    return fetch_one(
        conn,
        "SELECT * FROM product_offering_change WHERE product_id = %s AND change_date > %s",
        (product_id, today),
    )


def last_change(conn: psycopg.Connection, product_id: UUID) -> Row | None:
    return fetch_one(
        conn,
        "SELECT * FROM product_offering_change WHERE product_id = %s"
        " ORDER BY change_date DESC LIMIT 1",
        (product_id,),
    )


def change_offering(
    conn: psycopg.Connection,
    product_id: UUID,
    *,
    change_date: date,
    product_offering_id: UUID,
    changed_by_item_id: UUID,
    announced_at: datetime | None = None,
) -> Row:
    """The product is on `product_offering_id` from `change_date` on (a modify item).
    `announced_at`: the change takes effect now and its event was emitted."""
    return returning(
        conn,
        """
        INSERT INTO product_offering_change
            (product_id, change_date, product_offering_id, changed_by_item_id,
             effect_announced_at)
        VALUES (%s, %s, %s, %s, %s) RETURNING *
        """,
        (product_id, change_date, product_offering_id, changed_by_item_id, announced_at),
    )


def announce_changes(
    conn: psycopg.Connection, run_date: date, *, visible_before: datetime, at: datetime
) -> list[UUID]:
    """Mark the offering changes in effect on `run_date` whose event is still due - those
    the run sees (their order completed before `visible_before`) - and return their
    products. Idempotent: a retried run marks nothing twice. A prepaid change is applied
    by its funded renewal instead. NOT EXISTS, not NOT IN: the plan starts from the few
    pending changes instead of scanning every order (#332, 84 -> 2 ms on 100k accounts)."""
    rows = fetch_all(
        conn,
        """
        UPDATE product_offering_change c SET effect_announced_at = %(at)s
        FROM product_order_item i JOIN product_order o ON o.id = i.product_order_id
        WHERE i.id = c.changed_by_item_id AND c.effect_announced_at IS NULL
          AND c.change_date <= %(day)s AND o.completion_date < %(before)s
          AND o.billing_account_id IS NOT NULL AND NOT EXISTS (
              SELECT FROM billing_account a
               WHERE a.id = o.billing_account_id AND a.rating_type = 'prepaid')
        RETURNING c.product_id
        """,
        {"at": at, "day": run_date, "before": visible_before},
    )
    return sorted({row["product_id"] for row in rows})


def announce_change(conn: psycopg.Connection, changed_by_item_id: UUID, at: datetime) -> None:
    """An offering change the network confirmed: its event is emitted now, not by a run."""
    conn.execute(
        "UPDATE product_offering_change SET effect_announced_at = %s WHERE changed_by_item_id = %s",
        (at, changed_by_item_id),
    )


def undo_change(conn: psycopg.Connection, changed_by_item_id: UUID) -> Row:
    """Undo a modify item's change (its order is cancelled before the change day)."""
    return returning(
        conn,
        "DELETE FROM product_offering_change WHERE changed_by_item_id = %s RETURNING *",
        (changed_by_item_id,),
    )


# --- status changes: suspension and resumption (TMF622 modify items with product.status;
# docs/decisions/tmf-api.md#suspension-2026-10-19). Billing does not read them. ---


def status_changes_of(conn: psycopg.Connection, product_id: UUID) -> list[Row]:
    """The product's status changes, by change day."""
    return fetch_all(
        conn,
        "SELECT * FROM product_status_change WHERE product_id = %s ORDER BY change_date",
        (product_id,),
    )


def changed_status_on(conn: psycopg.Connection, product_ids: list[UUID], day: date) -> list[Row]:
    """The applied status changes of these products on `day`, at most one of each."""
    return fetch_all(
        conn,
        "SELECT * FROM product_status_change WHERE product_id = ANY(%s) AND change_date = %s"
        " AND applied_at IS NOT NULL",
        (list(product_ids), day),
    )


def change_status(
    conn: psycopg.Connection,
    product_id: UUID,
    *,
    change_date: date,
    status: str,
    changed_by_item_id: UUID,
    applied_at: datetime | None = None,
    cause: str = "manual",
) -> Row:
    """The product is `status` (suspended or active) from `change_date` on. `cause`: an
    operator's order (`manual`), the prepaid lifecycle's (`lifecycle`: renewal stays open) or
    postpaid dunning's (`dunning`: restoration resumes only those).
    `applied_at`: the change takes effect now - the product's status is set here; else
    the worker's run of `change_date` sets it (`apply_status_changes`)."""
    change = returning(
        conn,
        """
        INSERT INTO product_status_change
            (product_id, change_date, status, changed_by_item_id, applied_at, cause)
        VALUES (%s, %s, %s, %s, %s, %s) RETURNING *
        """,
        (product_id, change_date, status, changed_by_item_id, applied_at, cause),
    )
    if applied_at is not None:
        conn.execute(
            "UPDATE product p SET manually_suspended = %s, lifecycle_suspended = %s"
            " FROM billing_account a"
            " WHERE a.id = p.billing_account_id AND a.rating_type = 'prepaid' AND p.id = %s",
            (status == "suspended", status == "suspended" and cause == "lifecycle", product_id),
        )
        conn.execute(
            "UPDATE product SET dunning_suspended = %s WHERE id = %s",
            (status == "suspended" and cause == "dunning", product_id),
        )
        set_product_status(conn, product_id, status)
    return change


def apply_prepaid_status_change(
    conn: psycopg.Connection, changed_by_item_id: UUID, applied_at: datetime
) -> Row:
    """A retained dated change of a prepaid product takes effect: marked applied and its
    manual cause set or lifted (the caller sets the effective status)."""
    change = returning(
        conn,
        "UPDATE product_status_change SET applied_at = %s WHERE changed_by_item_id = %s"
        " AND applied_at IS NULL RETURNING *",
        (applied_at, changed_by_item_id),
    )
    conn.execute(
        "UPDATE product SET manually_suspended = %s, lifecycle_suspended = %s WHERE id = %s",
        (
            change["status"] == "suspended",
            change["status"] == "suspended" and change["cause"] == "lifecycle",
            change["product_id"],
        ),
    )
    return change


def apply_status_change(
    conn: psycopg.Connection, changed_by_item_id: UUID, applied_at: datetime
) -> None:
    """A postpaid status change the network confirmed takes effect: marked applied, the
    product's status and dunning flag set (as `apply_status_changes` does for a run)."""
    change = returning(
        conn,
        "UPDATE product_status_change SET applied_at = %s WHERE changed_by_item_id = %s"
        " AND applied_at IS NULL RETURNING *",
        (applied_at, changed_by_item_id),
    )
    conn.execute(
        "UPDATE product SET status = %s, dunning_suspended = %s WHERE id = %s",
        (
            change["status"],
            change["status"] == "suspended" and change["cause"] == "dunning",
            change["product_id"],
        ),
    )


def pending_status_change(conn: psycopg.Connection, product_id: UUID) -> Row | None:
    """The product's status change that has not taken effect, if any."""
    return fetch_one(
        conn,
        "SELECT * FROM product_status_change WHERE product_id = %s AND applied_at IS NULL",
        (product_id,),
    )


def status_after_changes(conn: psycopg.Connection, product_id: UUID) -> str:
    """What the product's status changes leave it in: the latest one's status, else
    active (a product is active unless suspended)."""
    row = fetch_one(
        conn,
        "SELECT status FROM product_status_change WHERE product_id = %s"
        " ORDER BY change_date DESC LIMIT 1",
        (product_id,),
    )
    return row["status"] if row else "active"


def undo_status_change(conn: psycopg.Connection, changed_by_item_id: UUID) -> Row:
    """Undo a status change allowed by cancellation's date and dependency checks."""
    return returning(
        conn,
        "DELETE FROM product_status_change WHERE changed_by_item_id = %s RETURNING *",
        (changed_by_item_id,),
    )


def restore_applied_status(conn: psycopg.Connection, product_id: UUID) -> None:
    """Restore the latest effective status; future changes remain scheduled."""
    row = fetch_one(
        conn,
        "SELECT status, cause FROM product_status_change WHERE product_id = %s"
        " AND applied_at IS NOT NULL ORDER BY change_date DESC LIMIT 1",
        (product_id,),
    )
    conn.execute(
        "UPDATE product SET dunning_suspended = %s WHERE id = %s",
        (
            row is not None and row["status"] == "suspended" and row["cause"] == "dunning",
            product_id,
        ),
    )
    set_product_status(conn, product_id, row["status"] if row else "active")


def apply_status_changes(
    conn: psycopg.Connection, run_date: date, *, visible_before: datetime, at: datetime
) -> list[UUID]:
    """The status changes in effect on `run_date` that the run sees (their order
    completed before `visible_before`) and that have not taken effect: the product's
    status is set, the change marked applied. Products are locked in id order first, as
    `flip_statuses` does. Idempotent. Returns the products changed (for their events)."""
    params = {"day": run_date, "before": visible_before, "at": at}
    due = fetch_all(
        conn,
        """
        SELECT id FROM product WHERE id IN (
            SELECT c.product_id FROM product_status_change c
              JOIN product_order_item i ON i.id = c.changed_by_item_id
              JOIN product_order o ON o.id = i.product_order_id
             WHERE c.applied_at IS NULL AND c.change_date <= %(day)s
               AND o.completion_date < %(before)s)
         ORDER BY id FOR UPDATE
        """,
        params,
    )
    if not due:
        return []
    rows = fetch_all(
        conn,
        """
        WITH applied AS (
            UPDATE product_status_change c SET applied_at = %(at)s
             WHERE c.product_id = ANY(%(ids)s) AND c.applied_at IS NULL
               AND c.change_date <= %(day)s
            RETURNING c.product_id, c.status, c.cause)
        UPDATE product p SET status = a.status,
               dunning_suspended = (a.status = 'suspended' AND a.cause = 'dunning')
          FROM applied a
         WHERE p.id = a.product_id
        RETURNING p.id
        """,
        {**params, "ids": [row["id"] for row in due]},
    )
    return sorted(row["id"] for row in rows)


def offering_on(conn: psycopg.Connection, product_id: UUID, day: date) -> UUID:
    """The product's offering on `day` (the latest change on or before it, else the
    initial one)."""
    row = fetch_one(conn, "SELECT product_offering_on(%s, %s) AS id", (product_id, day))
    assert row is not None and row["id"] is not None
    return row["id"]


def live_add_ons(conn: psycopg.Connection, plan_id: UUID, day: date) -> list[Row]:
    """The add-ons of a plan product live on `day`, oldest first (docs/decisions/prepaid.md)."""
    return fetch_all(
        conn,
        "SELECT * FROM product WHERE parent_product_id = %s AND grantless"
        " AND start_date <= %s AND (termination_date IS NULL OR termination_date > %s)"
        " AND status NOT IN ('cancelled', 'aborted') ORDER BY start_date, created_at, id",
        (plan_id, day, day),
    )


def create_term(
    conn: psycopg.Connection,
    product_id: UUID,
    *,
    name: str | None,
    description: str | None,
    duration_amount: int,
    duration_units: str,
    commitment: tuple[date, date],
    penalty_price_id: UUID | None,
) -> Row:
    """The product's commitment (docs/decisions/catalog.md#commitment-terms-2026-11-28-issue-430):
    `commitment` is [start, end), half-open. Written once, with the product."""
    return returning(
        conn,
        """
        INSERT INTO product_term (product_id, name, description, duration_amount,
                                  duration_units, commitment, penalty_price_id)
        VALUES (%s, %s, %s, %s, %s, daterange(%s, %s, '[)'), %s) RETURNING *
        """,
        (
            product_id,
            name,
            description,
            duration_amount,
            duration_units,
            *commitment,
            penalty_price_id,
        ),
    )


def terms_of(conn: psycopg.Connection, product_ids: list[UUID]) -> dict[UUID, Row]:
    """The products' commitment terms by product id (a product without one is absent)."""
    rows = fetch_all(
        conn, "SELECT * FROM product_term WHERE product_id = ANY(%s)", (list(product_ids),)
    )
    return {row["product_id"]: row for row in rows}


# --- inventory-only products (#547): recorded without an account or an offering; billing,
# prepaid and provisioning never read inventory_product ---

INVENTORY_COLUMNS = (
    "id",
    "creation_date",
    "billing_account_id",
    "product_offering_id",
    "start_date",
    "termination_date",
    "name",
    "details",
    "base_type",
    "schema_location",
)


def is_inventory_only(row: Row) -> bool:
    """A row of inventory_product (only it has creation_date), not a billable product."""
    return "creation_date" in row


def create_inventory_product(conn: psycopg.Connection, **values: Any) -> Row:
    """`values`: INVENTORY_COLUMNS (id None: generated)."""
    columns = {name: values.get(name) for name in INVENTORY_COLUMNS}
    columns["details"] = jsonb(columns["details"] or {})
    return returning(
        conn,
        sql.SQL("INSERT INTO inventory_product ({}) VALUES ({}) RETURNING *").format(
            sql.SQL(", ").join(map(sql.Identifier, columns)),
            sql.SQL(", ").join(
                sql.SQL("COALESCE(%s::uuid, gen_random_uuid())")
                if name == "id"
                else sql.Placeholder()
                for name in columns
            ),
        ),
        tuple(columns.values()),
    )


def get_inventory_product(
    conn: psycopg.Connection, product_id: UUID, *, lock: bool = False
) -> Row | None:
    query = "SELECT * FROM inventory_product WHERE id = %s"
    if lock:
        query = "SELECT * FROM inventory_product WHERE id = %s FOR UPDATE"
    return fetch_one(conn, query, (product_id,))


def update_inventory_product(conn: psycopg.Connection, product_id: UUID, **values: Any) -> Row:
    """Change the given INVENTORY_COLUMNS (never id or creation_date)."""
    if "details" in values:
        values["details"] = jsonb(values["details"] or {})
    return returning(
        conn,
        sql.SQL("UPDATE inventory_product SET {} WHERE id = %s RETURNING *").format(
            sql.SQL(", ").join(sql.SQL("{} = %s").format(sql.Identifier(name)) for name in values)
        ),
        (*values.values(), product_id),
    )


def delete_inventory_product(conn: psycopg.Connection, product_id: UUID) -> None:
    conn.execute("DELETE FROM inventory_product WHERE id = %s", (product_id,))


def _page_with_inventory(
    conn: psycopg.Connection, *, where: dict[str, Any], offset: int, limit: int
) -> tuple[list[Row], bool]:
    """One page of products and inventory-only products together, in creation order (both
    tables carry billing_account_id and status, the filters TMF637 lists offer)."""
    filters = conditions(conn, "product", where)
    if filters is None:
        return [], False
    conds, params = filters
    clause = sql.SQL(" WHERE ") + sql.SQL(" AND ").join(conds) if conds else sql.SQL("")
    # one query for the page and its products (a list costs what it did before #547); the
    # inventory-only rows of the page, if any, are read by a second one
    page = fetch_all(
        conn,
        sql.SQL("WITH page AS (SELECT id, created_at, false AS inventory FROM product")
        + clause
        + sql.SQL(" UNION ALL SELECT id, created_at, true FROM inventory_product")
        + clause
        + sql.SQL(
            " ORDER BY created_at, id OFFSET %s LIMIT %s)"
            " SELECT page.id AS page_id, page.inventory AS page_inventory, product.*"
            " FROM page LEFT JOIN product ON NOT page.inventory AND product.id = page.id"
            " ORDER BY page.created_at, page.id"
        ),
        [*params, *params, offset, limit + 1],
    )
    more = len(page) > limit
    page = page[:limit]
    inventory_ids = [p["page_id"] for p in page if p["page_inventory"]]
    inventory = (
        {
            row["id"]: row
            for row in fetch_all(
                conn, "SELECT * FROM inventory_product WHERE id = ANY(%s)", (inventory_ids,)
            )
        }
        if inventory_ids
        else {}
    )
    return [
        inventory[p["page_id"]]
        if p["page_inventory"]
        else {k: v for k, v in p.items() if k not in ("page_id", "page_inventory")}
        for p in page
    ], more

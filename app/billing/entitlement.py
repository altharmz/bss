"""Prepaid effective state at an injected business date; reads never emit events."""

from collections.abc import Collection
from datetime import date
from typing import Any
from uuid import UUID

import psycopg

from app.repository._sql import Row, fetch_all, fetch_one


def effective_state(
    product: Row, account: Row, grant: Row | None, today: date
) -> tuple[str, str | None]:
    if product["status"] in {"terminated", "cancelled", "aborted"}:
        return product["status"], None
    if product["termination_date"] is not None and product["termination_date"] <= today:
        return "terminated", None
    if product["manually_suspended"]:
        return "suspended", "lifecycle" if product.get("lifecycle_suspended") else "manual"
    if product.get("bundle_product_id") and (
        product["start_date"] > today or product["status"] in {"created", "pendingActive"}
    ):
        return "pendingActive", None
    if account["state"] != "Active":
        return "suspended", "account"
    if product.get("grantless"):
        # an add-on or pay-as-you-go product has no funded interval: the order that
        # created it activates it, and it stays active until its end date
        pending = product["status"] in {"created", "pendingActive"}
        return ("pendingActive" if pending else "active"), None
    if grant is not None and grant["period"].lower <= today < grant["period"].upper:
        # an accepted termination keeps service until its date
        return ("active" if product["termination_date"] is None else "pendingTerminate"), None
    if grant is None:
        return "pendingActive", None
    return "suspended", "funding"


# `effective_state(...)[0]` in SQL, for a product `p` of the account `a` that is not ended,
# with `g` its latest grant (`LATEST_GRANT`, NULL columns when none) at the business date
# %(today)s. The same branches in the same order; tests/prepaid/test_full_review.py checks
# the two agree. It lets a full entitlement pass find the products to change in one
# statement (#404).
EFFECTIVE_STATUS = (
    "CASE WHEN p.termination_date IS NOT NULL AND p.termination_date <= %(today)s"
    " THEN 'terminated'"
    " WHEN p.manually_suspended THEN 'suspended'"
    " WHEN p.bundle_product_id IS NOT NULL AND"
    " (p.start_date > %(today)s OR p.status IN ('created', 'pendingActive')) THEN 'pendingActive'"
    " WHEN a.state IS DISTINCT FROM 'Active' THEN 'suspended'"
    " WHEN p.grantless THEN CASE WHEN p.status::text IN ('created', 'pendingActive')"
    " THEN 'pendingActive' ELSE 'active' END"
    " WHEN g.period IS NULL THEN 'pendingActive'"
    " WHEN lower(g.period) <= %(today)s AND %(today)s < upper(g.period)"
    " THEN CASE WHEN p.termination_date IS NULL THEN 'active' ELSE 'pendingTerminate' END"
    " ELSE 'suspended' END"
)

# The latest grant of the product `p` (`grant_of`: a bundle member's is its bundle's), as
# `LEFT JOIN LATERAL (...) g ON true`.
LATEST_GRANT = (
    "SELECT period FROM funded_interval WHERE product_id = CASE"
    " WHEN p.bundle_product_id IS NULL THEN p.id ELSE ("
    " WITH RECURSIVE tree AS ("
    " SELECT id, bundle_product_id FROM product WHERE id = p.bundle_product_id"
    " UNION ALL SELECT parent.id, parent.bundle_product_id FROM product parent"
    " JOIN tree t ON parent.id = t.bundle_product_id)"
    " SELECT id FROM tree WHERE bundle_product_id IS NULL) END"
    " ORDER BY lower(period) DESC, authorized_at DESC,"
    " supersedes_interval_id IS NULL, id DESC LIMIT 1"
)


def status(conn: psycopg.Connection, product: Row, account: Row, today: date) -> str:
    """The product's effective status alone: `view(...)["status"]` without its other reads."""
    return effective_state(product, account, grant_of(conn, product), today)[0]


def grant_of(conn: psycopg.Connection, product: Row) -> Row | None:
    """The grant the product's entitlement follows: its latest grant, or for a member of a
    prepaid bundle its bundle's (a member has no funded interval of its own: catalog.md
    bundles, #544)."""
    root = (
        root_ids(conn, [product["id"]])[product["id"]]
        if product.get("bundle_product_id")
        else product["id"]
    )
    return latest_grant(conn, root)


def root_ids(conn: psycopg.Connection, product_ids: Collection[UUID]) -> dict[UUID, UUID]:
    """Map each product to the root that owns its funded intervals, in one query."""
    if not product_ids:
        return {}
    rows = fetch_all(
        conn,
        "WITH RECURSIVE tree AS ("
        " SELECT id AS member_id, id, bundle_product_id FROM product WHERE id = ANY(%s)"
        " UNION ALL SELECT t.member_id, p.id, p.bundle_product_id FROM tree t"
        " JOIN product p ON p.id = t.bundle_product_id)"
        " SELECT member_id, id FROM tree WHERE bundle_product_id IS NULL",
        (list(product_ids),),
    )
    return {row["member_id"]: row["id"] for row in rows}


def latest_grant(conn: psycopg.Connection, product_id: UUID) -> Row | None:
    return fetch_one(
        conn,
        "SELECT * FROM funded_interval WHERE product_id = %s"
        " ORDER BY lower(period) DESC, authorized_at DESC,"
        " supersedes_interval_id IS NULL, id DESC LIMIT 1",
        (product_id,),
    )


# A grant of the same product after the grant `g`: the latest grant (`latest_grant`) is
# the one no such grant follows. Grants of a product overlap only when one supersedes the
# other, perhaps from the same first day, so the order is the first day, then the
# authorization, then the superseding grant before the one it supersedes (the two can
# share an authorization time, as under a test clock), then the id: the same total order
# as every `ORDER BY lower(period) DESC, authorized_at DESC, supersedes_interval_id IS
# NULL, id DESC`. For `NOT EXISTS (...)` on `funded_interval g`;
# funded_interval_latest_idx serves it.
LATER_GRANT = (
    "SELECT FROM funded_interval l WHERE l.product_id = g.product_id"
    " AND lower(l.period) >= lower(g.period)"
    " AND (lower(l.period), l.authorized_at, l.supersedes_interval_id IS NOT NULL, l.id)"
    " > (lower(g.period), g.authorized_at, g.supersedes_interval_id IS NOT NULL, g.id)"
)


def latest_grants(conn: psycopg.Connection, product_ids: Collection[UUID]) -> dict[UUID, Row]:
    """`latest_grant` of each product that has one, in one statement (#305)."""
    if not product_ids:
        return {}
    rows = fetch_all(
        conn,
        "SELECT DISTINCT ON (product_id) * FROM funded_interval WHERE product_id = ANY(%s)"
        " ORDER BY product_id, lower(period) DESC, authorized_at DESC,"
        " supersedes_interval_id IS NULL, id DESC",
        (sorted(set(product_ids)),),
    )
    return {row["product_id"]: row for row in rows}


def paid_through(product: Row, grant: Row | None) -> date | None:
    """The first day the product is no longer paid for (exclusive): its latest grant's end,
    or the end date of a grantless product; None when nothing is paid (#530)."""
    end: date | None = (
        grant["period"].upper
        if grant is not None
        else product.get("termination_date")
        if product.get("grantless")
        else None
    )
    return end


def grants_of(conn: psycopg.Connection, products: Collection[Row]) -> dict[UUID, Row]:
    """`grant_of` each of `products` that has one, by product, in at most two statements."""
    roots = {p["id"]: p["id"] for p in products}
    roots |= root_ids(conn, [p["id"] for p in products if p.get("bundle_product_id")])
    grants = latest_grants(conn, list(roots.values()))
    return {product_id: grants[root] for product_id, root in roots.items() if root in grants}


def view(conn: psycopg.Connection, product: Row, account: Row, today: date) -> dict[str, Any]:
    grants = grants_of(conn, [product])
    return views(conn, [product], account, grants, today)[product["id"]]


def views(
    conn: psycopg.Connection,
    products: Collection[Row],
    account: Row,
    grants: dict[UUID, Row],
    today: date,
) -> dict[UUID, dict[str, Any]]:
    """`view` of each of the account's `products`, with their `grants_of`, in one statement."""
    if not products:
        return {}
    rows = fetch_all(
        conn,
        "SELECT p.id AS for_product, f.* FROM unnest(%s::text[], %s::text[]) p (id, grant_id)"
        " CROSS JOIN LATERAL (SELECT s.required, s.available, s.observed_at"
        " FROM prepaid_funding_shortfall s JOIN prepaid_command c ON c.id = s.command_id"
        " WHERE c.state = 'pending' AND c.billing_account_id = %s AND ("
        " c.request->>'product_id' = p.id OR c.request->>'previous_interval_id' = p.grant_id"
        " OR EXISTS (SELECT FROM jsonb_array_elements(COALESCE(c.request->'intervals', '[]')) q"
        " WHERE q->>'product_id' = p.id) OR c.request->'products' ? p.id"
        " OR c.request->'members' ? p.id)"
        " ORDER BY s.observed_at DESC LIMIT 1) f",
        (
            [str(p["id"]) for p in products],
            [str(grants[p["id"]]["id"]) if p["id"] in grants else "" for p in products],
            account["id"],
        ),
    )
    shortfalls = {row["for_product"]: row for row in rows}
    return {
        p["id"]: _view(p, account, grants.get(p["id"]), shortfalls.get(str(p["id"])), today)
        for p in products
    }


def _view(
    product: Row, account: Row, grant: Row | None, shortfall: Row | None, today: date
) -> dict[str, Any]:
    status, cause = effective_state(product, account, grant, today)
    return {
        "status": status,
        "authorizedAt": grant["authorized_at"] if grant else None,
        "paidThrough": paid_through(product, grant),
        "suspensionCause": cause,
        "needs_topup": None
        if shortfall is None
        else {
            "required": shortfall["required"],
            "available": shortfall["available"],
            "shortfall": shortfall["required"] - shortfall["available"],
            "observedAt": shortfall["observed_at"],
        },
    }

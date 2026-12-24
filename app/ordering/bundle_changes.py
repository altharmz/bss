"""Prepaid membership changes retained by TMF622 and applied by the billing worker."""

from dataclasses import replace
from datetime import date, datetime

import psycopg

from app.billing import entitlement
from app.events import emit
from app.ordering import devices, e911, numbers
from app.ordering.states import item_transition, order_transition
from app.repository import orders, products
from app.repository._sql import Row, present


def problems(conn, request, account, start, today):
    from app.ordering import prepaid

    root = request.items[0]
    if any(item.parent_item_id is None for item in request.items[1:]) or any(
        not item.bundled for item in request.items[1:]
    ):
        return [(None, "bundleChangeAlone", "submit one prepaid bundle change per order")]
    product = present(products.get_product(conn, root.product_id), "product")
    grant = entitlement.grant_of(conn, product)
    if grant is None:
        return [(root.item_id, "productNotStarted", "the bundle has no funded grant yet")]
    if (
        root.product_offering_id is None
        and not grant["period"].lower <= start < grant["period"].upper
    ):
        return [
            (root.item_id, "bundleNotPaid", "a membership edit needs a paid bundle on its date")
        ]
    if product["manually_suspended"] and not product["lifecycle_suspended"]:
        return [(root.item_id, "bundleSuspended", "resume the bundle before changing its members")]
    adds = tuple(item for item in request.items if item.action == "add")
    address = prepaid._address_problems(replace(request, items=adds), account)
    if address or root.product_offering_id is None:
        return address
    return prepaid._offering_problems(conn, replace(request, items=(root,)), start, today)


def stage(conn, order, request, rows, start, now, today):
    """Reserve new member products and their numbers, retaining deletes as pending items."""
    orders.set_order_state(conn, order["id"], order_transition(order["state"], "inProgress"))
    resolved = {item.item_id: item.product_id for item in request.items if item.product_id}
    for item in request.items:
        row = rows[item.item_id]
        orders.set_order_item_state(conn, row["id"], item_transition(row["state"], "inProgress"))
        if item.action != "add":
            continue
        product = products.create_product(
            conn,
            billing_account_id=order["billing_account_id"],
            product_offering_id=item.product_offering_id,
            created_by_item_id=row["id"],
            start_date=start,
            status="pendingActive",
            new=item.new_product
            or products.NewProduct(details=(item.details or {}).get("product")),
            bundle_product_id=resolved[item.parent_item_id],
        )
        resolved[item.item_id] = product["id"]
        orders.set_order_item_product(conn, row["id"], product["id"])
        numbers.execute(conn, item, product["id"], row["id"], start, now)
        devices.execute(conn, item, product["id"], row["id"], now)
        e911.execute(conn, item, product["id"])
        emit.product(conn, product["id"], "Create", at=now, today=today)


def finish(
    conn: psycopg.Connection,
    order: Row,
    now: datetime,
    today: date,
    *,
    applied_date: date | None = None,
) -> None:
    """Apply member lifecycle and complete the order once its funding and network are ready."""
    from app.api.ordering import order_body
    from app.ordering.process import ItemRequest

    items = order["items"]
    locked = products.lock_products(conn, [item["product_id"] for item in items])
    number_rows = numbers.lock(conn, list(locked))
    old_numbers = numbers.before(conn, number_rows, today)
    day = applied_date or order["requested_start_date"]
    for item in items:
        product_id = item["product_id"]
        if item["action"] == "add":
            products.set_product_status(conn, product_id, "active")
            emit.product(conn, product_id, "StateChange", at=now, today=today)
        elif item["action"] == "delete":
            delete = ItemRequest(item_id=item["item_id"], action="delete")
            numbers.execute(conn, delete, product_id, item["id"], day, now)
            products.terminate_product(
                conn,
                product_id,
                termination_date=day,
                terminated_by_item_id=item["id"],
                status="terminated",
            )
            emit.product(conn, product_id, "StateChange", at=now, today=today)
        orders.set_order_item_state(conn, item["id"], item_transition(item["state"], "completed"))
    numbers.changed(conn, number_rows, old_numbers, now, today)
    for item in items:
        if item["action"] == "modify":
            emit.product(conn, item["product_id"], "AttributeValueChange", at=now, today=today)
    orders.set_order_state(
        conn, order["id"], order_transition(order["state"], "completed"), completion_date=now
    )
    emit.emit(
        conn,
        "TMF622",
        "productOrder",
        "StateChange",
        lambda: order_body(conn, present(orders.get_order(conn, order["id"]), "order")),
        at=now,
    )


def undo(conn, items, now, today, *, failed=False):
    """Discard staged adds and withdraw the root's retained offering change, if any."""
    for item in items:
        product_id = item["product_id"]
        if item["action"] == "add":
            products.cancel_unstarted(conn, product_id, status="aborted" if failed else "cancelled")
            emit.product(conn, product_id, "StateChange", at=now, today=today)
        elif item["action"] == "modify" and item["product_offering_id"] is not None:
            products.undo_change(conn, item["id"])
            emit.product(conn, product_id, "AttributeValueChange", at=now, today=today)

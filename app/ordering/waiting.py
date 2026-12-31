"""Undo a postpaid order that waits for the network (#733): refused by the network
(app/worker/postpaid.py) or cancelled before the network took it (app/ordering/cancel.py)."""

from datetime import date, datetime

import psycopg

from app.events import emit
from app.ordering import numbers as number_orders
from app.ordering.states import item_transition
from app.repository import network_commands as network
from app.repository import orders, products, sims
from app.repository._sql import Row


def undo(conn: psycopg.Connection, order: Row, *, state: str, now: datetime, today: date) -> None:
    """Take back what acceptance recorded, item by item, and leave every item `state`:
    `failed` (the network refused: a new line is `aborted`) or `cancelled` (the order was
    withdrawn before the network accepted it). Nothing took effect or was billed."""
    items = orders.items_of(conn, order["id"])
    locked = products.lock_products(conn, [i["product_id"] for i in items if i["product_id"]])
    numbers = number_orders.lock(conn, list(locked))
    old_numbers = number_orders.before(conn, numbers, today)
    number_orders.cancel(conn, items, now)
    swaps = {
        c["product_order_item_id"]
        for c in network.of_order(conn, order["id"])
        if c["kind"] == "swap_sim"
    }
    for item in items:
        product_id = item["product_id"]
        event = None
        if item["id"] in swaps:  # nothing moved: the reserved SIM goes back in stock
            reserved = sims.reserved_of(conn, product_id)
            if reserved is not None:
                sims.release_hold(conn, reserved["id"], now)
        elif item["action"] == "add":
            products.cancel_unstarted(
                conn, product_id, status="aborted" if state == "failed" else "cancelled"
            )
            event = "StateChange"
        elif item["action"] == "delete":
            started = locked[product_id]["start_date"] <= today
            products.restore(
                conn,
                product_id,
                products.status_after_changes(conn, product_id) if started else "created",
            )
            event = "StateChange"
        elif item["product_status"] is not None:
            products.undo_status_change(conn, item["id"])
        elif item["product_offering_id"] is not None:
            products.undo_change(conn, item["id"])
            event = "AttributeValueChange"
        if event is not None:
            emit.product(conn, product_id, event, at=now, today=today)
        orders.set_order_item_state(conn, item["id"], item_transition(item["state"], state))
    number_orders.changed(conn, numbers, old_numbers, now, today)

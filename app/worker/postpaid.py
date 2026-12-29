"""Complete or undo the postpaid orders that waited for the network (#733).

A postpaid order that sends network commands stays `inProgress` (app/ordering/process.py):
its products, changes and number claims are recorded at acceptance, as on prepaid, and take
effect here once every command is confirmed. A refusal undoes all of it and fails the
order. There is no order command as on prepaid (nothing is posted): the orders to settle
are read from the state of their network commands.

Billing needs no rule of its own: a run sees a product, its end or its offering change only
once the order that made it completed (app/repository/billing/inputs.py), so nothing is
charged or credited before the confirmation, and the next run bills from the ordered date.
See docs/decisions/network.md "Postpaid lines".
"""

import logging
from datetime import date, datetime
from uuid import UUID
from zoneinfo import ZoneInfo

import psycopg

from app.clock import Clock
from app.events import emit
from app.ordering import numbers as number_orders
from app.ordering.process import ItemRequest
from app.ordering.states import item_transition, order_transition
from app.ordering.waiting import undo
from app.repository import network_commands as network
from app.repository import orders, parties, products
from app.repository._sql import Row, present
from app.worker.network import _order_event
from app.worker.process import Checkpoint, Heartbeat
from app.worker.runs import ensure_ownership

log = logging.getLogger(__name__)


def settle_orders(
    conn: psycopg.Connection,
    *,
    clock: Clock,
    tz: ZoneInfo,
    checkpoint: Checkpoint | None = None,
    heartbeat: Heartbeat | None = None,
) -> list[UUID]:
    """Settle every waiting postpaid order the network has answered; returns their ids. An
    order that fails is logged and tried again by the next wake-up."""
    ensure_ownership(conn)
    now = clock.now()
    today = now.astimezone(tz).date()
    settled = []
    for order_id in network.answered_postpaid_orders(conn):
        if checkpoint is not None and checkpoint():
            break
        try:
            with conn.transaction():
                if _settle(conn, order_id, now, today):
                    settled.append(order_id)
        except Exception:  # noqa: BLE001 - one order never stops the others
            log.exception("postpaid order %s could not be settled", order_id)
        if heartbeat is not None:
            heartbeat()
    return settled


def _settle(conn: psycopg.Connection, order_id: UUID, now: datetime, today: date) -> bool:
    orders.lock_order(conn, order_id)
    order = present(orders.get_order(conn, order_id), "order")
    if order["state"] != "inProgress":
        return False  # cancelled since it was read
    parties.get_billing_account(conn, order["billing_account_id"], "update")
    commands = [c for c in network.of_order(conn, order_id) if c["state"] != "cancelled"]
    refused = next((c for c in commands if c["state"] == "refused"), None)
    if refused is not None:
        orders.add_error_message(
            conn,
            order_id=order_id,
            order_item_id=refused["product_order_item_id"],
            code="networkRefused",
            reason=refused["last_error"] or "the network refused the command",
            message=refused["refusal_code"],
            occurred_at=now,
        )
        undo(conn, order, state="failed", now=now, today=today)
        orders.set_order_state(
            conn, order_id, order_transition(order["state"], "failed"), completion_date=now
        )
        network.cancel_open(conn, order_id)
    elif all(c["state"] == "confirmed" for c in commands):
        _complete(conn, order, commands, now, today)
        orders.set_order_state(
            conn, order_id, order_transition(order["state"], "completed"), completion_date=now
        )
    else:
        return False
    _order_event(conn, order_id, now)
    return True


def _complete(
    conn: psycopg.Connection, order: Row, commands: list[Row], now: datetime, today: date
) -> None:
    """The network confirmed everything: what acceptance recorded takes effect. Every
    command was due on the order's date, so that date has come."""
    items = orders.items_of(conn, order["id"])
    swaps = {c["product_order_item_id"]: c for c in commands if c["kind"] == "swap_sim"}
    locked = products.lock_products(conn, [i["product_id"] for i in items if i["product_id"]])
    refs = [i["details"]["product"]["realizingResource"] for i in items if i["id"] in swaps]
    numbers = number_orders.lock(conn, list(locked), refs)
    old_numbers = number_orders.before(conn, numbers, today)
    for item in items:
        product_id = item["product_id"]
        if item["id"] in swaps:
            swap = ItemRequest(
                item_id=item["item_id"],
                action="modify",
                product_id=product_id,
                details=item["details"],
            )
            due = swaps[item["id"]]["due_date"]
            number_orders.execute(conn, swap, product_id, item["id"], due, now)
            event = "AttributeValueChange"
        elif item["action"] == "add":
            products.set_product_status(conn, product_id, "active")
            event = "StateChange"
        elif item["action"] == "delete":
            if locked[product_id]["status"] == "pendingTerminate":
                products.set_product_status(conn, product_id, "terminated")
                event = "StateChange"
            else:
                event = None  # its status was set, and announced, at acceptance
        elif item["product_status"] is not None:
            products.apply_status_change(conn, item["id"], now)
            event = "StateChange"
        elif item["product_offering_id"] is not None:
            products.announce_change(conn, item["id"], now)
            event = "AttributeValueChange"
        else:
            event = None  # noChange, or a number change made at acceptance
        if event is not None:
            emit.product(conn, product_id, event, at=now, today=today)
        orders.set_order_item_state(conn, item["id"], item_transition(item["state"], "completed"))
    number_orders.changed(conn, numbers, old_numbers, now, today)

"""Emitting TMF events: called by every write, inside its own transaction.

`created`, `changed` and `deleted` turn a write into the API's listener events and store
them with their deliveries (app/repository/events.py) - only when some live hub wants
them, so a write nobody listens to costs one cheap query and builds no extra body.
Bodies are what the API answers for the resource (a delete: its body just before the
delete), so an event is as complete as a GET.

`changed` compares the body before and after a change: the state attribute differing
gives a <Resource>StateChangeEvent, any other attribute (lastUpdate aside) an
<Resource>AttributeValueChangeEvent; both, or neither when nothing changed.

Attribution (#731): every event records who made the change and in which request
(`logsetup.attribution`), and a change made in a request is stored even when no hub wants
it - with no deliveries - so "who changed this?" is answered for 13 months. The worker's
changes are still stored only when some hub wants them (docs/decisions/events.md
"Attribution").
"""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import psycopg

from app import logsetup
from app.events.types import EVENT_TYPES, V4_APIS
from app.repository import events as repo
from app.repository._sql import present
from app.selfcare_principal import request_principal

# Nothing from app.api at import time: the API modules import this one, and importing
# the app.api package loads all of them (app/api/__init__.py).

Body = dict[str, Any]
Build = Callable[[], Body]
IGNORED = frozenset({"lastUpdate"})


def event_name(resource: str, kind: str) -> str:
    return f"{resource[0].upper()}{resource[1:]}{kind}Event"


def envelope(
    api: str, event_type: str, resource: str, body: Body, event_id: uuid.UUID, at: datetime
) -> Body:
    """The event as POSTed: TMF v5 Event (v4 APIs: their v4 notification structure)."""
    when = at.astimezone(UTC)  # as app.api.common.utc; tmfjson writes it as the API does
    if api in V4_APIS:
        return {
            "eventId": str(event_id),
            "eventTime": when,
            "eventType": event_type,
            "event": {resource: body},
        }
    return {
        "id": str(event_id),
        "eventId": str(event_id),
        "eventTime": when,
        "timeOccurred": when,
        "eventType": event_type,
        "event": {resource: body},
        "@type": event_type,
    }


def _store(conn: psycopg.Connection, api: str, event_type: str, resource: str, body: Body, at):
    if event_type not in EVENT_TYPES[api]:
        raise ValueError(f"{api} has no {event_type}")  # a typo, not a runtime condition
    event_id = uuid.uuid4()
    payload = envelope(api, event_type, resource, body, event_id, at)
    if principal := request_principal.get():
        if api in V4_APIS:
            payload["description"] = f"Requested by {principal}"
        else:
            payload["source"] = {"id": principal, "@type": "EntityRef"}
    operator, request_id = logsetup.attribution()
    repo.store(
        conn,
        event_id=event_id,
        operator=operator,
        request_id=request_id,
        audit=logsetup.in_request(),
        api=api,
        event_type=event_type,
        resource=resource,
        resource_id=str(body["id"]),
        occurred_at=at,
        payload=payload,
    )


# --- changes that happen below the handlers (orders, settlement, the worker) ---
# The API bodies are imported lazily: these are called from app/ordering, app/billing and
# app/repository, which the API modules themselves import.


def bill(conn: psycopg.Connection, bill_id: Any, kind: str, *, at: datetime) -> None:
    """CustomerBill Create (once issued) or StateChange."""

    def build() -> Body:
        from app.api.bill import bill_body
        from app.repository import billing

        return bill_body(conn, present(billing.get_bill(conn, bill_id), "bill"))

    emit(conn, "TMF678", "customerBill", kind, build, at=at)


def product(conn: psycopg.Connection, product_id: Any, kind: str, *, at: datetime, today) -> None:
    """Product Create, StateChange (orders, cancellations, the worker's flips) or
    AttributeValueChange (an offering change taking effect)."""

    def build() -> Body:
        from app.api.inventory import product_body
        from app.repository import products

        return product_body(conn, present(products.get_product(conn, product_id), "product"), today)

    emit(conn, "TMF637", "product", kind, build, at=at)


def bill_demand(conn: psycopg.Connection, demand_id: Any, *, at: datetime) -> None:
    """CustomerBillOnDemand StateChange (the worker finished it)."""

    def build() -> Body:
        from app.api.on_demand import demand_body
        from app.repository._sql import fetch_one

        row = fetch_one(conn, "SELECT * FROM customer_bill_on_demand WHERE id = %s", (demand_id,))
        return demand_body(conn, row)

    emit(conn, "TMF678", "customerBillOnDemand", "StateChange", build, at=at)


def _service_body(conn: psycopg.Connection, product_id: Any) -> Body | None:
    from app.api.service_inventory import get_body

    return get_body(conn, product_id)


def service_before(conn: psycopg.Connection, product_id: Any, command_kind: str) -> Body | None:
    """The TMF638 service before a confirmed network command is applied - only if a hub wants
    the events it can raise (an activation: Create; any other: StateChange or
    AttributeValueChange). An activation answers an empty body: there is nothing to compare."""
    if command_kind == "activate":
        return {} if wanted(conn, "TMF638", "service", "Create") else None
    return before(conn, "TMF638", "service", lambda: _service_body(conn, product_id) or {})


def service(
    conn: psycopg.Connection, product_id: Any, command_kind: str, old: Body | None, *, at: datetime
) -> None:
    """TMF638 events of a network command the network just confirmed, in its transaction:
    activate a ServiceCreateEvent; any other a StateChange and/or AttributeValueChange from
    comparing the service before and after (startDate and endDate only follow the state).
    Refused, failed or unanswered commands never get here (docs/decisions/events.md)."""
    if old is None:
        return
    new = _service_body(conn, product_id)
    if new is None:
        return
    if command_kind == "activate":
        _store(conn, "TMF638", event_name("service", "Create"), "service", new, at)
        return
    changed(
        conn,
        "TMF638",
        "service",
        old,
        new,
        at=at,
        state="state",
        derived=frozenset({"startDate", "endDate"}),
    )


def wanted(conn: psycopg.Connection, api: str, resource: str, *kinds: str) -> set[str]:
    """The event types of these kinds to store: in a request all of them (attribution:
    a change is recorded whether or not a hub wants it), otherwise those a live hub wants."""
    types = [event_name(resource, kind) for kind in kinds]
    if logsetup.in_request():
        return set(types)
    return repo.wanted_by(conn, api, types)


def emit(
    conn: psycopg.Connection, api: str, resource: str, kind: str, body: Body | Build, *, at
) -> None:
    """One event of `kind` (Create, Delete, StateChange, ...) about `resource`."""
    event_type = event_name(resource, kind)
    if not wanted(conn, api, resource, kind):
        return
    _store(conn, api, event_type, resource, body() if callable(body) else body, at)


def created(conn: psycopg.Connection, api: str, resource: str, body: Body | Build, *, at) -> None:
    emit(conn, api, resource, "Create", body, at=at)


def deleted(conn: psycopg.Connection, api: str, resource: str, body: Body | Build, *, at) -> None:
    emit(conn, api, resource, "Delete", body, at=at)


def before(
    conn: psycopg.Connection, api: str, resource: str, build: Build, *, kind: str = "StateChange"
) -> Body | None:
    """The body before a change - built only if a hub wants change events of it. `kind`:
    the name the API gives its state event (TMF683 and TMF621: StatusChange)."""
    if not wanted(conn, api, resource, "AttributeValueChange", kind):
        return None
    return build()


def changed(
    conn: psycopg.Connection,
    api: str,
    resource: str,
    old: Body | None,
    new: Body,
    *,
    at: datetime,
    state: str | None = None,
    kind: str = "StateChange",
    derived: frozenset[str] = frozenset(),
) -> None:
    """Events for a change from `old` (from `before`; None: nobody wanted them) to `new`.
    `kind` names the state event; `derived` are attributes that only follow the state (its
    change date, its history), so they alone make no AttributeValueChange."""
    if old is None:
        return
    from app.api.tmfjson import equal

    keys = (set(old) | set(new)) - IGNORED - derived - ({state} if state else set())
    events = []
    if state is not None and old.get(state) != new.get(state):
        events.append(kind)
    if any(not equal(old.get(k), new.get(k)) for k in keys):
        events.append("AttributeValueChange")
    wanted_now = wanted(conn, api, resource, *events) if events else set()
    for event in events:
        if event_name(resource, event) in wanted_now:
            _store(conn, api, event_name(resource, event), resource, new, at)

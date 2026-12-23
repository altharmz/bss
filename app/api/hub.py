"""TMF hub: event subscriptions of every API (POST /hub, DELETE /hub/{id}; TMF629, TMF639,
TMF621 and TMF679 also GET /hub/{id}). docs/decisions/events.md.

A hub names a `callback` and, optionally, a `query` choosing event types:
`eventType=A` or `eventType=A,B`, names of the API's own listener events (anything else
is a 400). Without a query it receives every event of its API. The callback is checked
by app/events/callbacks.py (422 if refused). A hub id belongs to the API that created
it: another API's /hub answers 404 for it, as it does for a deleted one. TMF676, TMF670 and
TMF654 are v4: their hub is an EventSubscription (no href, no @type).

Handlers are named <verb>_hub_<api> - the operationIds, and so the MCP tool names, are
the function names and must be unique.
"""

from typing import Any, TypedDict
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field

from app.api import listing
from app.api.common import (
    TmfModel,
    check_type,
    created,
    meta_body,
    parse,
    parse_id,
    with_meta,
)
from app.api.deps import ClockDep, JsonBody, Tx
from app.api.errors import bad_request, not_found, unprocessable
from app.api.roles import require_admin_or_service
from app.api.tmfjson import TmfJSONResponse
from app.events import callbacks
from app.events.types import BASES, EVENT_TYPES, V4_APIS
from app.repository import events, hubs
from app.repository._sql import Row

ATTRIBUTES = ("callback", "query")


class HubIn(TmfModel):
    callback: str = Field(min_length=1)
    query: str | None = Field(default=None, min_length=1)


def event_types(api: str, query: str | None) -> list[str] | None:
    """The event types a hub query names (None: every event of the API)."""
    if query is None:
        return None
    name, sep, value = query.partition("=")
    if name != "eventType" or not sep or not value or "&" in value:
        raise bad_request(
            "query: only eventType=<type>[,<type>...] is supported, for example"
            f" eventType={min(EVENT_TYPES[api])}"
        )
    names = value.split(",")
    unknown = sorted(set(names) - EVENT_TYPES[api])
    if unknown or len(set(names)) != len(names):
        problem = f"unknown to {api}: {', '.join(unknown)}" if unknown else "duplicate names"
        raise bad_request(f"query: eventType {problem}")
    return names


def hub_body(api: str, row: Row) -> dict[str, Any]:
    body: dict[str, Any] = {"id": str(row["id"])}
    if api not in V4_APIS:
        body["href"] = f"{BASES[api]}/hub/{row['id']}"
    body["callback"] = row["callback"]
    if row["query"] is not None:
        body["query"] = row["query"]
    if api not in V4_APIS:
        body["@type"] = "Hub"
    return body | meta_body(row)


def _checked(body: dict[str, Any], request: Request) -> None:
    listing.retrieve_fields(request, ATTRIBUTES)
    check_type(body, "Hub", "EventSubscriptionInput")


def _create(api: str, data: HubIn, tx: Tx, clock) -> TmfJSONResponse:
    types = event_types(api, data.query)
    try:
        callbacks.check(data.callback)
    except callbacks.CallbackRefused as exc:
        raise unprocessable(str(exc)) from None
    with tx() as conn:
        row = hubs.create(
            conn,
            api=api,
            callback=data.callback,
            query=data.query,
            event_types=types,
            at=clock.now(),
        )
        row = with_meta(conn, "event_subscription", row, data)
    hub = hub_body(api, row)
    if api in V4_APIS:  # no href to point a Location at
        return TmfJSONResponse(hub, status_code=201)
    return created(hub)


def _get(api: str, hub_id: str, request: Request, tx: Tx) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, ATTRIBUTES)
    with tx() as conn:
        row = hubs.get_live(conn, api, _hub_id(hub_id))
        if row is None:
            raise not_found("hub", hub_id)
    return TmfJSONResponse(listing.select_fields(hub_body(api, row), fields))


def _delete(api: str, hub_id: str, request: Request, tx: Tx, clock) -> Response:
    """Pending deliveries to it are dropped (they name a deleted subscription)."""
    listing.no_query(request)
    with tx() as conn:
        uid = _hub_id(hub_id)
        if hubs.get_live(conn, api, uid, lock=True) is None:
            raise not_found("hub", hub_id)
        now = clock.now()
        hubs.mark_deleted(conn, uid, now)
        events.drop_pending(conn, uid, now)
    return Response(status_code=204)


def _hub_id(raw: str) -> UUID:
    return parse_id("hub", raw)


# (api, short name in the handler names); the specs of TMF629, TMF639, TMF621 and TMF679
# have GET /hub/{id}
HUB_APIS = (
    ("TMF639", "resource"),
    ("TMF620", "catalog"),
    ("TMF622", "ordering"),
    ("TMF629", "customer"),
    ("TMF632", "party"),
    ("TMF637", "inventory"),
    ("TMF638", "service"),
    ("TMF644", "privacy"),
    ("TMF666", "account"),
    ("TMF669", "party_role"),
    ("TMF676", "payment"),
    ("TMF670", "payment_method"),
    ("TMF678", "bill"),
    ("TMF654", "balance"),
    ("TMF683", "interaction"),
    ("TMF621", "ticket"),
    ("TMF679", "qualification"),
)
# Registering a hub sends the API's events (customer data) to a callback of the caller's
# choice: admin-only, like the Integrations screen (#467, docs/decisions/users.md U4)
_routers = {
    api: APIRouter(prefix=BASES[api], dependencies=[Depends(require_admin_or_service)])
    for api, _ in HUB_APIS
}
ROUTERS = list(_routers.values())
READ_ONLY = ("id", "href")


class RouteOptions(TypedDict):
    """Keyword arguments shared by the routes below, typed so that the router's own
    signature checks them (a plain dict unpacks as `object` into every parameter)."""

    response_class: type[Response]
    status_code: int


HUB: RouteOptions = {"response_class": TmfJSONResponse, "status_code": 201}
GONE: RouteOptions = {"response_class": Response, "status_code": 204}


# --- one handler per API and operation (the function name is the operationId) ---


@_routers["TMF639"].post("/hub", **HUB)
def create_hub_resource(body: JsonBody, request: Request, tx: Tx, clock: ClockDep):
    _checked(body, request)
    return _create("TMF639", parse(HubIn, body, read_only=READ_ONLY), tx, clock)


@_routers["TMF639"].get("/hub/{hub_id}")
def get_hub_resource(hub_id: str, request: Request, tx: Tx) -> TmfJSONResponse:
    return _get("TMF639", hub_id, request, tx)


@_routers["TMF639"].delete("/hub/{hub_id}", **GONE)
def delete_hub_resource(hub_id: str, request: Request, tx: Tx, clock: ClockDep) -> Response:
    return _delete("TMF639", hub_id, request, tx, clock)


@_routers["TMF620"].post("/hub", **HUB)
def create_hub_catalog(body: JsonBody, request: Request, tx: Tx, clock: ClockDep):
    _checked(body, request)
    return _create("TMF620", parse(HubIn, body, read_only=READ_ONLY), tx, clock)


@_routers["TMF620"].delete("/hub/{hub_id}", **GONE)
def delete_hub_catalog(hub_id: str, request: Request, tx: Tx, clock: ClockDep) -> Response:
    return _delete("TMF620", hub_id, request, tx, clock)


@_routers["TMF622"].post("/hub", **HUB)
def create_hub_ordering(body: JsonBody, request: Request, tx: Tx, clock: ClockDep):
    _checked(body, request)
    return _create("TMF622", parse(HubIn, body, read_only=READ_ONLY), tx, clock)


@_routers["TMF622"].delete("/hub/{hub_id}", **GONE)
def delete_hub_ordering(hub_id: str, request: Request, tx: Tx, clock: ClockDep) -> Response:
    return _delete("TMF622", hub_id, request, tx, clock)


@_routers["TMF629"].post("/hub", **HUB)
def create_hub_customer(body: JsonBody, request: Request, tx: Tx, clock: ClockDep):
    _checked(body, request)
    return _create("TMF629", parse(HubIn, body, read_only=READ_ONLY), tx, clock)


@_routers["TMF629"].get("/hub/{hub_id}")
def get_hub_customer(hub_id: str, request: Request, tx: Tx) -> TmfJSONResponse:
    return _get("TMF629", hub_id, request, tx)


@_routers["TMF629"].delete("/hub/{hub_id}", **GONE)
def delete_hub_customer(hub_id: str, request: Request, tx: Tx, clock: ClockDep) -> Response:
    return _delete("TMF629", hub_id, request, tx, clock)


@_routers["TMF632"].post("/hub", **HUB)
def create_hub_party(body: JsonBody, request: Request, tx: Tx, clock: ClockDep):
    _checked(body, request)
    return _create("TMF632", parse(HubIn, body, read_only=READ_ONLY), tx, clock)


@_routers["TMF632"].delete("/hub/{hub_id}", **GONE)
def delete_hub_party(hub_id: str, request: Request, tx: Tx, clock: ClockDep) -> Response:
    return _delete("TMF632", hub_id, request, tx, clock)


@_routers["TMF637"].post("/hub", **HUB)
def create_hub_inventory(body: JsonBody, request: Request, tx: Tx, clock: ClockDep):
    _checked(body, request)
    return _create("TMF637", parse(HubIn, body, read_only=READ_ONLY), tx, clock)


@_routers["TMF637"].delete("/hub/{hub_id}", **GONE)
def delete_hub_inventory(hub_id: str, request: Request, tx: Tx, clock: ClockDep) -> Response:
    return _delete("TMF637", hub_id, request, tx, clock)


@_routers["TMF638"].post("/hub", **HUB)
def create_hub_service(body: JsonBody, request: Request, tx: Tx, clock: ClockDep):
    _checked(body, request)
    return _create("TMF638", parse(HubIn, body, read_only=READ_ONLY), tx, clock)


@_routers["TMF638"].delete("/hub/{hub_id}", **GONE)
def delete_hub_service(hub_id: str, request: Request, tx: Tx, clock: ClockDep) -> Response:
    return _delete("TMF638", hub_id, request, tx, clock)


@_routers["TMF644"].post("/hub", **HUB)
def create_hub_privacy(body: JsonBody, request: Request, tx: Tx, clock: ClockDep):
    _checked(body, request)
    return _create("TMF644", parse(HubIn, body, read_only=READ_ONLY), tx, clock)


@_routers["TMF644"].delete("/hub/{hub_id}", **GONE)
def delete_hub_privacy(hub_id: str, request: Request, tx: Tx, clock: ClockDep) -> Response:
    return _delete("TMF644", hub_id, request, tx, clock)


@_routers["TMF666"].post("/hub", **HUB)
def create_hub_account(body: JsonBody, request: Request, tx: Tx, clock: ClockDep):
    _checked(body, request)
    return _create("TMF666", parse(HubIn, body, read_only=READ_ONLY), tx, clock)


@_routers["TMF666"].delete("/hub/{hub_id}", **GONE)
def delete_hub_account(hub_id: str, request: Request, tx: Tx, clock: ClockDep) -> Response:
    return _delete("TMF666", hub_id, request, tx, clock)


@_routers["TMF669"].post("/hub", **HUB)
def create_hub_party_role(body: JsonBody, request: Request, tx: Tx, clock: ClockDep):
    _checked(body, request)
    return _create("TMF669", parse(HubIn, body, read_only=READ_ONLY), tx, clock)


@_routers["TMF669"].delete("/hub/{hub_id}", **GONE)
def delete_hub_party_role(hub_id: str, request: Request, tx: Tx, clock: ClockDep) -> Response:
    return _delete("TMF669", hub_id, request, tx, clock)


@_routers["TMF676"].post("/hub", **HUB)
def create_hub_payment(body: JsonBody, request: Request, tx: Tx, clock: ClockDep):
    _checked(body, request)
    return _create("TMF676", parse(HubIn, body, read_only=READ_ONLY), tx, clock)


@_routers["TMF676"].delete("/hub/{hub_id}", **GONE)
def delete_hub_payment(hub_id: str, request: Request, tx: Tx, clock: ClockDep) -> Response:
    return _delete("TMF676", hub_id, request, tx, clock)


@_routers["TMF678"].post("/hub", **HUB)
def create_hub_bill(body: JsonBody, request: Request, tx: Tx, clock: ClockDep):
    _checked(body, request)
    return _create("TMF678", parse(HubIn, body, read_only=READ_ONLY), tx, clock)


@_routers["TMF678"].delete("/hub/{hub_id}", **GONE)
def delete_hub_bill(hub_id: str, request: Request, tx: Tx, clock: ClockDep) -> Response:
    return _delete("TMF678", hub_id, request, tx, clock)


@_routers["TMF654"].post("/hub", **HUB)
def create_hub_balance(body: JsonBody, request: Request, tx: Tx, clock: ClockDep):
    _checked(body, request)
    return _create("TMF654", parse(HubIn, body, read_only=READ_ONLY), tx, clock)


@_routers["TMF654"].delete("/hub/{hub_id}", **GONE)
def delete_hub_balance(hub_id: str, request: Request, tx: Tx, clock: ClockDep) -> Response:
    return _delete("TMF654", hub_id, request, tx, clock)


@_routers["TMF670"].post("/hub", **HUB)
def create_hub_payment_method(body: JsonBody, request: Request, tx: Tx, clock: ClockDep):
    _checked(body, request)
    return _create("TMF670", parse(HubIn, body, read_only=READ_ONLY), tx, clock)


@_routers["TMF670"].delete("/hub/{hub_id}", **GONE)
def delete_hub_payment_method(hub_id: str, request: Request, tx: Tx, clock: ClockDep) -> Response:
    return _delete("TMF670", hub_id, request, tx, clock)


@_routers["TMF683"].post("/hub", **HUB)
def create_hub_interaction(body: JsonBody, request: Request, tx: Tx, clock: ClockDep):
    _checked(body, request)
    return _create("TMF683", parse(HubIn, body, read_only=READ_ONLY), tx, clock)


@_routers["TMF683"].delete("/hub/{hub_id}", **GONE)
def delete_hub_interaction(hub_id: str, request: Request, tx: Tx, clock: ClockDep) -> Response:
    return _delete("TMF683", hub_id, request, tx, clock)


@_routers["TMF621"].post("/hub", **HUB)
def create_hub_ticket(body: JsonBody, request: Request, tx: Tx, clock: ClockDep):
    _checked(body, request)
    return _create("TMF621", parse(HubIn, body, read_only=READ_ONLY), tx, clock)


@_routers["TMF621"].get("/hub/{hub_id}")
def get_hub_ticket(hub_id: str, request: Request, tx: Tx) -> TmfJSONResponse:
    return _get("TMF621", hub_id, request, tx)


@_routers["TMF621"].delete("/hub/{hub_id}", **GONE)
def delete_hub_ticket(hub_id: str, request: Request, tx: Tx, clock: ClockDep) -> Response:
    return _delete("TMF621", hub_id, request, tx, clock)


@_routers["TMF679"].post("/hub", **HUB)
def create_hub_qualification(body: JsonBody, request: Request, tx: Tx, clock: ClockDep):
    _checked(body, request)
    return _create("TMF679", parse(HubIn, body, read_only=READ_ONLY), tx, clock)


@_routers["TMF679"].get("/hub/{hub_id}")
def get_hub_qualification(hub_id: str, request: Request, tx: Tx) -> TmfJSONResponse:
    return _get("TMF679", hub_id, request, tx)


@_routers["TMF679"].delete("/hub/{hub_id}", **GONE)
def delete_hub_qualification(hub_id: str, request: Request, tx: Tx, clock: ClockDep) -> Response:
    return _delete("TMF679", hub_id, request, tx, clock)

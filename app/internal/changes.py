"""Who changed a resource, under /internal/v1/changes (#731). Ours, not TMF: TMF has no
audit API.

`GET ?resource=<name>&id=<id>` lists one resource's recorded changes, newest first: the
TMF event each change stored (app/events/emit.py) with when it happened, who made it (the
operator or service principal of the request, `worker` for the worker) and the request id
that finds its request log line. Every change a request makes is recorded, whether or not a
hub wants its event; the worker's only when some hub did. Kept 13 months
(docs/decisions/events.md "Attribution").
"""

import re

from fastapi import APIRouter, Depends, Request

from app.api.common import utc
from app.api.deps import Tx
from app.api.errors import bad_request
from app.api.listing import page_response, parse_page
from app.api.roles import require_admin_or_service
from app.api.tmfjson import TmfJSONResponse
from app.repository import events
from app.repository._sql import Row

# admin-only, like the System screens (#467)
router = APIRouter(prefix="/internal/v1/changes", dependencies=[Depends(require_admin_or_service)])

RESOURCE = re.compile(r"^[a-z][A-Za-z]{0,63}$")  # the event's resource: productOrder
MAX_ID = 128


def change_body(row: Row) -> dict:
    return {
        "id": str(row["id"]),
        "api": row["api"],
        "eventType": row["event_type"],
        "resource": row["resource"],
        "resourceId": row["resource_id"],
        "occurredAt": utc(row["occurred_at"]),
        "operator": row["operator"],
        "requestId": row["request_id"],
    }


def _one(request: Request, name: str) -> str:
    given = request.query_params.getlist(name)
    if len(given) > 1:
        raise bad_request(f"{name} given more than once")
    if not given or not given[0]:
        raise bad_request(f"{name} is required")
    return given[0]


@router.get("")
def list_changes(request: Request, tx: Tx) -> TmfJSONResponse:
    offset, limit = parse_page(request, extra=("resource", "id"))
    resource, resource_id = _one(request, "resource"), _one(request, "id")
    if not RESOURCE.match(resource):
        raise bad_request("resource must be a TMF resource name, e.g. customer or productOrder")
    if len(resource_id) > MAX_ID:
        raise bad_request(f"id must be at most {MAX_ID} characters")
    with tx() as conn:
        rows, more = events.changes_page(conn, resource, resource_id, offset, limit)
    return page_response(request, [change_body(row) for row in rows], more, offset, limit)

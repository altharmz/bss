"""TMF669 Party Role Management v5: partyRole, as records. See docs/decisions/tmf-api.md,
"TMF669 party roles and TMF672 permissions".

A party role is an `engagedParty` (a TMF632 individual or organization) in a role other than
customer: a supplier, a business partner, ... It gates nothing in orders, billing or access.
The customer stays TMF629's (TMF669's PartyRole discriminator has no Customer type). Its
`partyRoleSpecification` is resolved to a stored one (party_role_specification.py).

Every write emits its TMF669 event in its transaction (docs/decisions/events.md): Create,
Delete, and from a PATCH a StateChange (`status`) and/or AttributeValueChange.
"""

from typing import TYPE_CHECKING, Any
from uuid import uuid4

import psycopg
from fastapi import APIRouter, Request, Response
from pydantic import Field

from app.api import listing
from app.api.common import (
    DocumentsModel,
    Ref,
    check_referred_type,
    check_server_set,
    claim_id,
    created,
    documents_model,
    merge_documents,
    meta_body,
    meta_columns,
    not_null,
    parse_documented,
    parse_id,
    ref,
    take_id,
    take_server_set,
    without_nulls,
)
from app.api.deletes import delete_row
from app.api.deps import ClockDep, JsonBody, MergePatchBody, Tx
from app.api.errors import not_found, unprocessable
from app.api.party import party_href, party_name
from app.api.party_role_specification import (
    TABLE as SPECIFICATION_TABLE,
)
from app.api.party_role_specification import (
    PartyRoleSpecificationRef,
    reference_body,
    specification_id,
)
from app.api.tmfjson import TmfJSONResponse
from app.events import emit
from app.repository import parties
from app.repository._sql import (
    Lock,
    Row,
    jsonb,
    returning,
    rows_by_id,
    select_by_id,
    select_page,
    update_by_id,
)

API = "TMF669"
BASE = "/tmf-api/partyRoleManagement/v5"
RESOURCE = "partyRole"
TABLE = "party_role"
PATH = f"/{RESOURCE}"
ITEM = f"{PATH}/{{role_id}}"
router = APIRouter(prefix=BASE)

# The PartyRole discriminator's mapping; Customer is TMF629's
TYPES = ("PartyRole", "Supplier", "Producer", "Consumer", "BusinessPartner")
# Documents to us: stored as sent (checked against the spec), no behaviour.
# partyRoleSpecification is resolved (#639); one stored as sent before stays in details.
SPECIFICATION = "partyRoleSpecification"
DOCUMENTS = (
    "account",
    "agreement",
    "characteristic",
    "contactMedium",
    "creditProfile",
    "description",
    "paymentMethod",
    "relatedParty",
    "statusReason",
    "validFor",
)
ATTRIBUTES = ("name", "role", "status", "engagedParty", SPECIFICATION, *DOCUMENTS)
FILTERS = {
    "name": ("name", listing.as_str),
    "status": ("status", listing.as_str),
    "role": ("role", listing.as_str),
    "@type": ("role_type", listing.as_str),
    "engagedParty.id": ("engaged_party_id", listing.as_uuid),
    "partyRoleSpecification.id": ("specification_id", listing.as_uuid),
}

if TYPE_CHECKING:
    PartyRoleDocuments = DocumentsModel
else:
    PartyRoleDocuments = documents_model("PartyRoleDocuments", API, DOCUMENTS)


class PartyRoleCreate(PartyRoleDocuments):
    name: str = Field(min_length=1)
    engaged_party: Ref  # Individual or Organization: checked against the party
    role: str | None = None
    status: str | None = None  # free text: TMF669 defines no status values
    party_role_specification: PartyRoleSpecificationRef | None = None


class PartyRolePatch(PartyRoleDocuments):
    name: str | None = Field(default=None, min_length=1)
    engaged_party: Ref | None = None
    role: str | None = None
    status: str | None = None
    party_role_specification: PartyRoleSpecificationRef | None = None


def party_role_href(uid: Any) -> str:
    return f"{BASE}{PATH}/{uid}"


def _bodies(conn: psycopg.Connection, rows: list[Row]) -> list[dict[str, Any]]:
    """A page of party roles: their parties and specifications are read for the whole page
    at once."""
    party = rows_by_id(conn, "party", [row["engaged_party_id"] for row in rows])
    specification = rows_by_id(
        conn,
        SPECIFICATION_TABLE,
        [row["specification_id"] for row in rows if row["specification_id"] is not None],
    )
    return [
        _body(row, party[row["engaged_party_id"]], specification.get(row["specification_id"]))
        for row in rows
    ]


def _body(row: Row, party: Row, specification: Row | None) -> dict[str, Any]:
    return (
        without_nulls(
            {
                "id": str(row["id"]),
                "href": party_role_href(row["id"]),
                "@type": row["role_type"],
                "name": row["name"],
                "role": row["role"],
                "status": row["status"],
            }
        )
        | {
            "engagedParty": ref(
                party["party_type"],
                party_href(party),
                party["id"],
                party_name(party),
                ref_type="PartyRef",
            )
        }
        | row["details"]
        # a resolved reference; else one stored as sent before #639 is in details
        | ({} if specification is None else {SPECIFICATION: reference_body(specification)})
        | meta_body(row)
    )


def _role_type(body: dict[str, Any]) -> str | None:
    """The `@type` sent: one of TMF669's party role types. A Customer is TMF629's."""
    if "@type" not in body:
        return None
    sent = body["@type"]
    if sent in TYPES:
        return sent
    if sent == "Customer":
        raise unprocessable(
            "@type: a Customer is not a TMF669 party role here: customers are managed"
            " through TMF629 (/tmf-api/customer/v5/customer)"
        )
    raise unprocessable(f"@type: must be one of {', '.join(TYPES)} (customers are TMF629)")


def _engaged_party(conn: psycopg.Connection, reference: Ref) -> None:
    # FOR KEY SHARE until commit: a concurrent delete of the party waits for this
    party = parties.get_party(conn, reference.id, "key share")
    if party is None:
        raise unprocessable(f"engagedParty {reference.id} does not exist")
    check_referred_type(reference, party["party_type"], "engagedParty")


def _get(conn: psycopg.Connection, raw_id: str, lock: Lock = None) -> Row:
    row = select_by_id(conn, TABLE, parse_id(RESOURCE, raw_id), lock)
    if row is None:
        raise not_found(RESOURCE, raw_id)
    return row


@router.get(PATH)
def list_party_roles(request: Request, tx: Tx) -> TmfJSONResponse:
    query = listing.parse_list_query(request, filters=FILTERS, attributes=ATTRIBUTES)
    with tx() as conn:
        rows, more = select_page(
            conn,
            TABLE,
            where=query.where,
            offset=query.offset,
            limit=query.limit,
            newest_first=True,
        )
        items = _bodies(conn, rows)
    return listing.list_response(items, more, query)


@router.get(ITEM)
def get_party_role(role_id: str, request: Request, tx: Tx) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, ATTRIBUTES)
    with tx() as conn:
        body = _bodies(conn, [_get(conn, role_id)])[0]
    return TmfJSONResponse(listing.select_fields(body, fields))


@router.post(PATH, status_code=201)
def create_party_role(body: JsonBody, request: Request, tx: Tx, clock: ClockDep) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, ATTRIBUTES)
    role_type = _role_type(body) or "PartyRole"
    uid = take_id(body)
    server_set = take_server_set(body, ("href",))
    data, documents = parse_documented(PartyRoleCreate, body, DOCUMENTS, API, "PartyRole_FVO")
    now = clock.now()
    with tx() as conn:
        _engaged_party(conn, data.engaged_party)
        claim_id(conn, TABLE, uid)
        row = returning(
            conn,
            "INSERT INTO party_role"
            " (id, role_type, name, role, status, engaged_party_id, specification_id, details,"
            " base_type, schema_location, created_at, updated_at)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
            (
                uid or uuid4(),
                role_type,
                data.name,
                data.role,
                data.status,
                data.engaged_party.id,
                specification_id(conn, data.party_role_specification),
                jsonb(merge_documents({}, documents)),
                data.at_base_type,
                data.at_schema_location,
                now,
                now,
            ),
        )
        new = _bodies(conn, [row])[0]
        check_server_set(server_set, new)
        emit.created(conn, API, RESOURCE, new, at=now)
    return created(listing.select_fields(new, fields))


@router.patch(ITEM)
def patch_party_role(
    role_id: str, body: MergePatchBody, request: Request, tx: Tx, clock: ClockDep
) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, ATTRIBUTES)
    role_type = _role_type(body)
    server_set = take_server_set(body, ("id", "href"))
    data, documents = parse_documented(PartyRolePatch, body, DOCUMENTS, API, "PartyRole_MVO")
    not_null(data, "name", "engaged_party")
    now = clock.now()
    with tx() as conn:
        row = _get(conn, role_id, "update")
        before = _bodies(conn, [row])[0]
        check_server_set(server_set, before)
        old = emit.before(conn, API, RESOURCE, lambda: before)
        if role_type is not None and role_type != row["role_type"]:
            raise unprocessable(f"@type cannot change (this party role is a {row['role_type']})")
        changes: dict[str, Any] = {
            name: getattr(data, name)
            for name in ("name", "role", "status")
            if name in data.model_fields_set
        } | meta_columns(data)
        if data.engaged_party is not None:
            _engaged_party(conn, data.engaged_party)
            changes["engaged_party_id"] = data.engaged_party.id
        details = row["details"]
        if "party_role_specification" in data.model_fields_set:
            changes["specification_id"] = specification_id(conn, data.party_role_specification)
            # sent again: the reference stored as sent before #639 is replaced
            details = {k: v for k, v in details.items() if k != SPECIFICATION}
        if documents or details != row["details"]:
            changes["details"] = merge_documents(details, documents)
        changes = {key: value for key, value in changes.items() if row[key] != value}
        if "details" in changes:
            changes["details"] = jsonb(changes["details"])
        if changes:
            row = update_by_id(conn, TABLE, row["id"], changes | {"updated_at": now})
        patched = _bodies(conn, [row])[0]
        emit.changed(conn, API, RESOURCE, old, patched, at=now, state="status")
    return TmfJSONResponse(listing.select_fields(patched, fields))


@router.delete(ITEM, status_code=204, response_class=Response)
def delete_party_role(role_id: str, request: Request, tx: Tx, clock: ClockDep) -> Response:
    """Nothing in the BSS references a party role, so any one can go. Its Delete event
    carries the role as it was."""
    listing.no_query(request)
    with tx() as conn:
        row = _get(conn, role_id, "update")
        delete_row(conn, TABLE, row["id"])
        # built from the row read above; its party and specification are still there
        emit.deleted(conn, API, RESOURCE, lambda: _bodies(conn, [row])[0], at=clock.now())
    return Response(status_code=204)

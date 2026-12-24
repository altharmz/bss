"""TMF669 Party Role Management v5: partyRoleSpecification, as records. See
docs/decisions/tmf-api.md, "TMF669 party roles and TMF672 permissions".

A party role specification describes a type of party role (supplier, reseller, ...). Party
roles refer to one through `partyRoleSpecification`, resolved here; a specification a role
refers to cannot be deleted. Like the roles, it gates nothing: `permissionSpecificationSet`
refers to TMF672, which is not served, and is stored as sent.

Every write emits its TMF669 event in its transaction (docs/decisions/events.md): Create,
Delete, and from a PATCH a StateChange (`lifecycleStatus`) and/or AttributeValueChange.
"""

from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, Request, Response
from pydantic import Field

from app.api import listing
from app.api.common import (
    DocumentsModel,
    Ref,
    check_server_set,
    check_type,
    claim_id,
    columns,
    created,
    documents_field,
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
    utc,
    without_nulls,
)
from app.api.deletes import delete_row, refuse_if_referenced
from app.api.deps import ClockDep, JsonBody, MergePatchBody, Tx
from app.api.errors import not_found, unprocessable
from app.api.tmfjson import TmfJSONResponse
from app.events import emit
from app.repository._sql import (
    Lock,
    Row,
    count_references,
    jsonb,
    returning,
    select_by_id,
    select_page,
    update_by_id,
)

API = "TMF669"
BASE = "/tmf-api/partyRoleManagement/v5"
RESOURCE = "partyRoleSpecification"
TYPE = "PartyRoleSpecification"
TABLE = "party_role_specification"
PATH = f"/{RESOURCE}"
ITEM = f"{PATH}/{{specification_id}}"
router = APIRouter(prefix=BASE)

# Documents to us: stored as sent (checked against the spec), no behaviour
DOCUMENTS = (
    "agreementSpecification",
    "attachment",
    "constraint",
    "entitySpecRelationship",
    "isBundle",
    "permissionSpecificationSet",
    "relatedParty",
    "specCharacteristic",
    "targetEntitySchema",
    "validFor",
)
DOCUMENT_FIELDS = frozenset(map(documents_field, DOCUMENTS))
ATTRIBUTES = (
    "name",
    "description",
    "version",
    "lifecycleStatus",
    "status",
    "lastUpdate",
    *DOCUMENTS,
)
FILTERS = {
    "name": ("name", listing.as_str),
    "lifecycleStatus": ("lifecycle_status", listing.as_str),
    "status": ("status", listing.as_str),
    "version": ("version", listing.as_str),
}

if TYPE_CHECKING:
    SpecificationDocuments = DocumentsModel
else:
    SpecificationDocuments = documents_model("PartyRoleSpecificationDocuments", API, DOCUMENTS)


class PartyRoleSpecificationCreate(SpecificationDocuments):
    name: str = Field(min_length=1)
    description: str | None = None
    version: str | None = None
    lifecycle_status: str | None = None  # free text: TMF669 defines no values
    status: str | None = None  # free text: TMF669 defines no values


class PartyRoleSpecificationPatch(SpecificationDocuments):
    name: str | None = Field(default=None, min_length=1)
    description: str | None = None
    version: str | None = None
    lifecycle_status: str | None = None
    status: str | None = None


class PartyRoleSpecificationRef(Ref):
    """`partyRole.partyRoleSpecification`: resolved to a stored specification."""

    referred_type = TYPE
    at_type: Literal["PartyRoleSpecificationRef"] | None = Field(default=None, alias="@type")


def specification_href(uid: Any) -> str:
    return f"{BASE}{PATH}/{uid}"


def specification_id(
    conn: psycopg.Connection, reference: PartyRoleSpecificationRef | None
) -> UUID | None:
    """The specification a party role refers to, FOR KEY SHARE until commit (a concurrent
    delete waits); 422 if there is none."""
    if reference is None:
        return None
    if select_by_id(conn, TABLE, reference.id, "key share") is None:
        raise unprocessable(f"partyRoleSpecification {reference.id} does not exist")
    return reference.id


def reference_body(row: Row) -> dict[str, Any]:
    return ref(TYPE, specification_href(row["id"]), row["id"], row["name"])


def _body(row: Row) -> dict[str, Any]:
    return (
        without_nulls(
            {
                "id": str(row["id"]),
                "href": specification_href(row["id"]),
                "@type": TYPE,
                "name": row["name"],
                "description": row["description"],
                "version": row["version"],
                "lifecycleStatus": row["lifecycle_status"],
                "status": row["status"],
                "lastUpdate": utc(row["updated_at"]),
            }
        )
        | row["details"]
        | meta_body(row)
    )


def _get(conn: psycopg.Connection, raw_id: str, lock: Lock = None) -> Row:
    row = select_by_id(conn, TABLE, parse_id(RESOURCE, raw_id), lock)
    if row is None:
        raise not_found(RESOURCE, raw_id)
    return row


@router.get(PATH)
def list_party_role_specifications(request: Request, tx: Tx) -> TmfJSONResponse:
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
    return listing.list_response([_body(row) for row in rows], more, query)


@router.get(ITEM)
def get_party_role_specification(
    specification_id: str, request: Request, tx: Tx
) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, ATTRIBUTES)
    with tx() as conn:
        body = _body(_get(conn, specification_id))
    return TmfJSONResponse(listing.select_fields(body, fields))


@router.post(PATH, status_code=201)
def create_party_role_specification(
    body: JsonBody, request: Request, tx: Tx, clock: ClockDep
) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, ATTRIBUTES)
    check_type(body, TYPE)
    uid = take_id(body)
    server_set = take_server_set(body, ("href", "lastUpdate"))
    data, documents = parse_documented(
        PartyRoleSpecificationCreate, body, DOCUMENTS, API, f"{TYPE}_FVO"
    )
    now = clock.now()
    with tx() as conn:
        claim_id(conn, TABLE, uid)
        row = returning(
            conn,
            "INSERT INTO party_role_specification"
            " (id, name, description, version, lifecycle_status, status, details, base_type,"
            " schema_location, created_at, updated_at)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
            (
                uid or uuid4(),
                data.name,
                data.description,
                data.version,
                data.lifecycle_status,
                data.status,
                jsonb(merge_documents({}, documents)),
                data.at_base_type,
                data.at_schema_location,
                now,
                now,
            ),
        )
        new = _body(row)
        check_server_set(server_set, new)
        emit.created(conn, API, RESOURCE, new, at=now)
    return created(listing.select_fields(new, fields))


@router.patch(ITEM)
def patch_party_role_specification(
    specification_id: str, body: MergePatchBody, request: Request, tx: Tx, clock: ClockDep
) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, ATTRIBUTES)
    check_type(body, TYPE)
    server_set = take_server_set(body, ("id", "href", "lastUpdate"))
    data, documents = parse_documented(
        PartyRoleSpecificationPatch, body, DOCUMENTS, API, f"{TYPE}_MVO"
    )
    not_null(data, "name")
    now = clock.now()
    with tx() as conn:
        row = _get(conn, specification_id, "update")
        before = _body(row)
        check_server_set(server_set, before)
        old = emit.before(conn, API, RESOURCE, lambda: before)
        sent = columns(data, exclude=DOCUMENT_FIELDS) | meta_columns(data)
        changes = {key: value for key, value in sent.items() if row[key] != value}
        if documents:
            details = merge_documents(row["details"], documents)
            if details != row["details"]:
                changes["details"] = jsonb(details)
        if changes:
            row = update_by_id(conn, TABLE, row["id"], changes | {"updated_at": now})
        patched = _body(row)
        emit.changed(conn, API, RESOURCE, old, patched, at=now, state="lifecycleStatus")
    return TmfJSONResponse(listing.select_fields(patched, fields))


@router.delete(ITEM, status_code=204, response_class=Response)
def delete_party_role_specification(
    specification_id: str, request: Request, tx: Tx, clock: ClockDep
) -> Response:
    """Only a specification no party role refers to (references stored as sent before #639
    are not counted: they were never resolved)."""
    listing.no_query(request)
    with tx() as conn:
        row = _get(conn, specification_id, "update")
        counts = count_references(
            conn, row["id"], {"partyRole": ("party_role", "specification_id")}
        )
        refuse_if_referenced(
            RESOURCE, row["id"], counts, "change their partyRoleSpecification first"
        )
        delete_row(conn, TABLE, row["id"])
        emit.deleted(conn, API, RESOURCE, lambda: _body(row), at=clock.now())
    return Response(status_code=204)

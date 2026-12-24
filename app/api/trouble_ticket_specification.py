"""TMF621 trouble ticket specifications. See docs/decisions/care.md."""

from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, Depends, Request, Response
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
from app.api.roles import require_admin_or_service
from app.api.tmfjson import TmfJSONResponse
from app.events import emit
from app.events.types import BASES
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

API = "TMF621"
RESOURCE = "troubleTicketSpecification"
TYPE = "TroubleTicketSpecification"
TABLE = "trouble_ticket_specification"
PATH = f"/{RESOURCE}"
ITEM = f"{PATH}/{{specification_id}}"
router = APIRouter(prefix=BASES[API])
ADMIN = [Depends(require_admin_or_service)]
DOCUMENTS = ("specCharacteristic", "relatedParty", "validFor")
DOCUMENT_FIELDS = frozenset(map(documents_field, DOCUMENTS))
ATTRIBUTES = (
    "name",
    "description",
    "lifecycleStatus",
    "version",
    "creationDate",
    "lastUpdate",
    *DOCUMENTS,
)
FILTERS = {
    "id": ("id", listing.as_uuid),
    "name": ("name", listing.as_str),
    "lifecycleStatus": ("lifecycle_status", listing.as_str),
    "version": ("version", listing.as_str),
}
if TYPE_CHECKING:
    SpecificationDocuments = DocumentsModel
else:
    SpecificationDocuments = documents_model("SpecificationDocuments", API, DOCUMENTS)


class TroubleTicketSpecificationCreate(SpecificationDocuments):
    name: str
    description: str | None = None
    lifecycle_status: str | None = None
    version: str | None = None


class TroubleTicketSpecificationPatch(SpecificationDocuments):
    name: str | None = None
    description: str | None = None
    lifecycle_status: str | None = None
    version: str | None = None


class SpecificationRef(Ref):
    referred_type = TYPE
    at_type: Literal["TroubleTicketSpecificationRef"] | None = Field(default=None, alias="@type")
    version: str | None = None


def specification_id(conn: psycopg.Connection, reference: SpecificationRef | None) -> UUID | None:
    if reference is None:
        return None
    if select_by_id(conn, TABLE, reference.id, "key share") is None:
        raise unprocessable("troubleTicketSpecification.id: specification does not exist")
    return reference.id


def _href(uid: UUID) -> str:
    return f"{BASES[API]}{PATH}/{uid}"


def reference_body(row: Row) -> dict[str, Any]:
    return ref(TYPE, _href(row["id"]), row["id"], row["name"]) | without_nulls(
        {"version": row["version"]}
    )


def _body(row: Row) -> dict[str, Any]:
    return (
        without_nulls(
            {
                "id": str(row["id"]),
                "href": _href(row["id"]),
                "@type": TYPE,
                "name": row["name"],
                "description": row["description"],
                "lifecycleStatus": row["lifecycle_status"],
                "version": row["version"],
                "creationDate": utc(row["created_at"]),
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
def list_trouble_ticket_specifications(request: Request, tx: Tx) -> TmfJSONResponse:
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
def get_trouble_ticket_specification(
    specification_id: str, request: Request, tx: Tx
) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, ATTRIBUTES)
    with tx() as conn:
        body = _body(_get(conn, specification_id))
    return TmfJSONResponse(listing.select_fields(body, fields))


@router.post(PATH, status_code=201, dependencies=ADMIN)
def create_trouble_ticket_specification(
    body: JsonBody, request: Request, tx: Tx, clock: ClockDep
) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, ATTRIBUTES)
    check_type(body, TYPE)
    uid = take_id(body)
    server_set = take_server_set(body, ("href",))
    data, documents = parse_documented(
        TroubleTicketSpecificationCreate, body, DOCUMENTS, API, f"{TYPE}_FVO"
    )
    now = clock.now()
    with tx() as conn:
        claim_id(conn, TABLE, uid)
        row = returning(
            conn,
            "INSERT INTO trouble_ticket_specification"
            " (id, name, description, lifecycle_status, version, details, base_type,"
            " schema_location, created_at, updated_at)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
            (
                uid or uuid4(),
                data.name,
                data.description,
                data.lifecycle_status,
                data.version,
                jsonb(without_nulls(documents)),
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


@router.patch(ITEM, dependencies=ADMIN)
def patch_trouble_ticket_specification(
    specification_id: str, body: MergePatchBody, request: Request, tx: Tx, clock: ClockDep
) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, ATTRIBUTES)
    check_type(body, TYPE)
    server_set = take_server_set(body, ("id", "href"))
    data, documents = parse_documented(
        TroubleTicketSpecificationPatch, body, DOCUMENTS, API, f"{TYPE}_MVO"
    )
    not_null(data, "name")
    now = clock.now()
    with tx() as conn:
        row = _get(conn, specification_id, "update")
        before = _body(row)
        check_server_set(server_set, before)
        old = emit.before(conn, API, RESOURCE, lambda: before, kind="StatusChange")
        sent = columns(data, exclude=DOCUMENT_FIELDS) | meta_columns(data)
        changes = {key: value for key, value in sent.items() if row[key] != value}
        if documents:
            details = merge_documents(row["details"], documents)
            if details != row["details"]:
                changes["details"] = jsonb(details)
        if changes:
            row = update_by_id(conn, TABLE, row["id"], changes | {"updated_at": now})
        new = _body(row)
        emit.changed(
            conn, API, RESOURCE, old, new, at=now, state="lifecycleStatus", kind="StatusChange"
        )
    return TmfJSONResponse(listing.select_fields(new, fields))


@router.delete(ITEM, status_code=204, response_class=Response, dependencies=ADMIN)
def delete_trouble_ticket_specification(
    specification_id: str, request: Request, tx: Tx, clock: ClockDep
) -> Response:
    listing.no_query(request)
    with tx() as conn:
        row = _get(conn, specification_id, "update")
        counts = count_references(
            conn, row["id"], {"troubleTicket": ("trouble_ticket", "specification_id")}
        )
        refuse_if_referenced(
            RESOURCE, row["id"], counts, "clear their specification references first"
        )
        delete_row(conn, TABLE, row["id"])
        emit.deleted(conn, API, RESOURCE, lambda: reference_body(row), at=clock.now())
    return Response(status_code=204)

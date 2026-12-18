"""TMF620 productSpecification."""

from typing import Any
from uuid import UUID

import psycopg
from fastapi import APIRouter, Request, Response

from app.api import listing
from app.api.catalog.models import (
    API,
    BASE,
    SPEC_ATTRIBUTES,
    SPEC_DOCUMENTS,
    SpecificationCreate,
    SpecificationPatch,
    SpecificationRef,
    _check_lifecycle,
    _document_fields,
    _href,
    _read_only,
    check_version,
)
from app.api.catalog.price_rules import (
    _check_pool,
)
from app.api.common import (
    check_type,
    claim_id,
    columns,
    created,
    merge_documents,
    meta_body,
    not_null,
    parse_documented,
    parse_id,
    same,
    take_id,
    utc,
    with_meta,
    without_nulls,
)
from app.api.deletes import delete_row, refuse_if_referenced
from app.api.deps import ClockDep, JsonBody, MergePatchBody, Tx
from app.api.errors import (
    bad_request,
    conflict,
    not_found,
    unprocessable,
)
from app.api.tmfjson import TmfJSONResponse
from app.events import emit
from app.network import profile
from app.repository import catalog
from app.repository._sql import (
    Row,
    count_references,
)

router = APIRouter(prefix=BASE)


def specification_body(row: Row) -> dict[str, Any]:
    body = without_nulls(
        {
            "id": str(row["id"]),
            "href": _href("productSpecification", row["id"]),
            "name": row["name"],
            "description": row["description"],
            "lifecycleStatus": row["lifecycle_status"],
            "lastUpdate": utc(row["updated_at"]),
        }
    )
    return {**body, **row["details"], "@type": "ProductSpecification"} | meta_body(row)


@router.get("/productSpecification")
def list_specifications(request: Request, tx: Tx) -> TmfJSONResponse:
    query = listing.parse_list_query(
        request,
        filters={
            "name": ("name", listing.as_str),
            "lifecycleStatus": ("lifecycle_status", listing.as_str),
        },
        attributes=SPEC_ATTRIBUTES,
    )
    with tx() as conn:
        rows, more = catalog.list_product_specifications(
            conn, where=query.where, offset=query.offset, limit=query.limit
        )
    return listing.list_response([specification_body(row) for row in rows], more, query)


@router.get("/productSpecification/{spec_id}")
def get_specification(spec_id: str, request: Request, tx: Tx) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, SPEC_ATTRIBUTES)
    with tx() as conn:
        row = catalog.get_product_specification(conn, parse_id("productSpecification", spec_id))
    if row is None:
        raise not_found("productSpecification", spec_id)
    return TmfJSONResponse(listing.select_fields(specification_body(row), fields))


@router.post("/productSpecification")
def create_specification(
    body: JsonBody, request: Request, tx: Tx, clock: ClockDep
) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, SPEC_ATTRIBUTES)
    check_type(body, "ProductSpecification")
    uid = take_id(body)
    data, documents = parse_documented(
        SpecificationCreate, body, SPEC_DOCUMENTS, API, "ProductSpecification_FVO"
    )
    with tx() as conn:
        claim_id(conn, "product_specification", uid)
        new = specification_body(insert_specification(conn, data, documents, uid))
        emit.created(conn, API, "productSpecification", new, at=clock.now())
    return created(listing.select_fields(new, fields))


def insert_specification(
    conn: psycopg.Connection,
    data: SpecificationCreate,
    documents: dict[str, Any],
    new_id: UUID | None = None,
) -> Row:
    """POST's write; an import passes the source's id."""
    _network_spec(merge_documents({}, documents))
    row = catalog.create_product_specification(
        conn,
        name=data.name,
        lifecycle_status=data.lifecycle_status,
        description=data.description,
        details=merge_documents({}, documents),
        id=new_id,
    )
    return with_meta(conn, "product_specification", row, data)


@router.patch("/productSpecification/{spec_id}")
def patch_specification(
    spec_id: str, body: MergePatchBody, request: Request, tx: Tx, clock: ClockDep
) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, SPEC_ATTRIBUTES)
    check_type(body, "ProductSpecification")
    _read_only(body, "lastUpdate")
    data, documents = parse_documented(
        SpecificationPatch, body, SPEC_DOCUMENTS, API, "ProductSpecification_MVO"
    )
    not_null(data, "name", "lifecycle_status")
    changes = columns(data, exclude=_document_fields(SPEC_DOCUMENTS))
    with tx() as conn:
        uid = parse_id("productSpecification", spec_id)
        current = catalog.lock_product_specification(conn, uid)
        if current is None:
            raise not_found("productSpecification", spec_id)
        if data.lifecycle_status is not None:
            _check_lifecycle("specification", current["lifecycle_status"], data.lifecycle_status)
        if documents:
            changes["details"] = merge_documents(current["details"], documents)
            _network_spec(changes["details"])
            if profile.is_line(changes["details"]):
                for offering in conn.execute(
                    "SELECT id, details FROM product_offering WHERE product_specification_id = %s",
                    (uid,),
                ).fetchall():
                    written = profile.effective(changes["details"], offering[1])
                    _check_pool(
                        conn,
                        offering[0],
                        catalog.prices_of_offering(conn, offering[0]),
                        pooled=bool(written.get("dataPool")),
                    )
            from app.ordering.numbers import required

            if any(
                required(current["details"], kind) != required(changes["details"], kind)
                for kind in ("msisdn", "imsi")
            ):
                ordered = conn.execute(
                    """SELECT 1 FROM product_order_item i JOIN product_offering o
                    ON o.id = i.product_offering_id
                    WHERE o.product_specification_id = %s LIMIT 1""",
                    (uid,),
                ).fetchone()
                if ordered:
                    raise conflict(
                        "resourceSpecification: the msisdn or imsi requirement cannot change"
                        " after ordering"
                    )
        old = emit.before(conn, API, "productSpecification", lambda: specification_body(current))
        row = catalog.update_product_specification(conn, uid, changes)
        new = specification_body(with_meta(conn, "product_specification", row, data))
        emit.changed(
            conn, API, "productSpecification", old, new, at=clock.now(), state="lifecycleStatus"
        )
    return TmfJSONResponse(listing.select_fields(new, fields))


def _network_spec(details: dict[str, Any]) -> None:
    """The network profile characteristics (app/network/profile.py) take their own types."""
    found = profile.spec_problems(details)
    if found:
        raise bad_request("productSpecCharacteristic: " + "; ".join(found))


def _specification(conn: psycopg.Connection, reference: SpecificationRef) -> None:
    """An existing specification, the one referred to; taken FOR SHARE (a delete of it
    waits for this offering)."""
    spec = catalog.lock_product_specification(conn, reference.id, share=True)
    if spec is None:
        raise unprocessable(f"productSpecification {reference.id} does not exist")
    check_version(reference, spec, "productSpecification")
    schema = reference.target_product_schema
    if schema is not None and not same(schema, spec["details"].get("targetProductSchema")):
        raise unprocessable(
            "productSpecification.targetProductSchema: must be the specification's own"
        )


@router.delete("/productSpecification/{spec_id}", status_code=204, response_class=Response)
def delete_specification(spec_id: str, request: Request, tx: Tx, clock: ClockDep) -> Response:
    listing.no_query(request)
    with tx() as conn:
        uid = parse_id("productSpecification", spec_id)
        row = catalog.lock_product_specification(conn, uid)
        if row is None:
            raise not_found("productSpecification", spec_id)
        counts = count_references(
            conn, uid, {"productOffering": ("product_offering", "product_specification_id")}
        )
        refuse_if_referenced("productSpecification", uid, counts, "delete those offerings first")
        emit.deleted(conn, API, "productSpecification", specification_body(row), at=clock.now())
        delete_row(conn, "product_specification", uid)
    return Response(status_code=204)

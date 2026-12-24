"""TMF620 productOffering."""

from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg
from fastapi import APIRouter, Request, Response
from psycopg import errors as pg_errors
from psycopg.types.range import Range
from pydantic import ValidationError

from app.api import listing
from app.api.catalog.attach import (
    _attach_prices,
    price_entries,
)
from app.api.catalog.models import (
    API,
    BASE,
    CODE_TYPE,
    OFFERING_ATTRIBUTES,
    OFFERING_DOCUMENTS,
    CategoryRef,
    OfferingCode,
    OfferingCreate,
    OfferingPatch,
    PriceEntry,
    PriceRef,
    SpecificationRef,
    _check_lifecycle,
    _document_fields,
    _href,
    _prefixed,
    _read_only,
    category_ref,
    check_version,
    specification_ref,
    versioned,
)
from app.api.catalog.price_rules import (
    ORDERED,
    _check_pool,
    _ever_ordered,
)
from app.api.catalog.specification import (
    _specification,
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
    ref,
    take_id,
    time_period,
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
    problems_error,
    unprocessable,
    validation_problems,
)
from app.api.tmfjson import TmfJSONResponse
from app.events import emit
from app.network import kind, profile
from app.ordering import terms
from app.repository import catalog, classification
from app.repository._sql import (
    Row,
    count_references,
    rows_by_id,
    rows_grouped_by,
)

router = APIRouter(prefix=BASE)


def offering_bodies(conn: psycopg.Connection, rows: list[Row]) -> list[dict[str, Any]]:
    """The bodies of a page of offerings: specifications, prices and categories are read
    for the whole page at once, so a list costs the same queries for 1 or 100 rows (#303)."""
    ids = [row["id"] for row in rows]
    specs = rows_by_id(
        conn,
        "product_specification",
        [r["product_specification_id"] for r in rows if r["product_specification_id"]],
    )
    prices = rows_grouped_by(
        conn, "product_offering_price", "product_offering_id", ids, "created_at, id"
    )
    categories = classification.memberships_of(conn, "offering", ids)
    return [
        _offering_body(
            row,
            specs.get(row["product_specification_id"]),
            prices[row["id"]],
            categories[row["id"]],
        )
        for row in rows
    ]


def offering_body(conn: psycopg.Connection, row: Row) -> dict[str, Any]:
    return offering_bodies(conn, [row])[0]


def _offering_body(
    row: Row, spec: Row | None, prices: list[Row], categories: list[Row]
) -> dict[str, Any]:
    body = without_nulls(
        {
            "id": str(row["id"]),
            "href": _href("productOffering", row["id"]),
            "name": row["name"],
            "description": row["description"],
            "lifecycleStatus": row["lifecycle_status"],
            "isSellable": row["is_sellable"],
            "validFor": None if row["valid_for"] is None else time_period(row["valid_for"]),
            "productSpecification": None if spec is None else specification_ref(spec),
            "productOfferingPrice": [
                versioned(
                    ref(
                        "ProductOfferingPrice",
                        _href("productOfferingPrice", price["id"]),
                        price["id"],
                        price["name"],
                    ),
                    price,
                )  # fmt: skip
                for price in prices
            ],
            "category": [category_ref(c) for c in categories],
            "lastUpdate": utc(row["updated_at"]),
        }
    )
    return {**body, **row["details"], "@type": "ProductOffering"} | meta_body(row)


def _check_offering_period(old: Range | None, new: Range | None, now: datetime) -> None:
    """An offering's validFor decides which start dates new orders may have
    (offeringNotValid); changing it in the past would rewrite what was orderable then.
    The start may not move into the past and the end may not be set or moved into the
    past; repeating the current value is not a change. No validFor is a start and an end
    at infinity. Billing never reads it, so no change here can leave a product without a
    price (prices: D-W18, D-W20)."""
    old_start, old_end = (None, None) if old is None else (old.lower, old.upper)
    new_start, new_end = (None, None) if new is None else (new.lower, new.upper)
    if new_start != old_start and (new_start is None or new_start < now):
        raise conflict(
            "validFor.startDateTime cannot be moved into the past; only to the present or"
            " the future"
        )
    if new_end != old_end and new_end is not None and new_end < now:
        raise conflict(
            "validFor.endDateTime cannot be set into the past; only to the present or the future"
        )


def _offering_code(documents: dict[str, Any]) -> str | None:
    """The code: the id of the externalIdentifier entry of type offeringCode (at most
    one), whose owner is bss (filled in when absent). Changes `documents` in place."""
    entries = documents.get("externalIdentifier") or []
    coded = [i for i, e in enumerate(entries) if e.get("externalIdentifierType") == CODE_TYPE]
    if len(coded) > 1:
        raise unprocessable("externalIdentifier: at most one entry may be the offeringCode")
    if not coded:
        return None
    entry = entries[coded[0]]
    try:
        code = OfferingCode.model_validate(
            {k: v for k, v in entry.items() if k in ("id", "externalIdentifierType", "owner")}
        )
    except ValidationError as exc:
        found = validation_problems(exc.errors(include_url=False, include_context=False))
        raise problems_error(_prefixed(found, f"externalIdentifier.{coded[0]}")) from None
    entry["owner"] = code.owner
    return code.id


def _network_offering(conn: psycopg.Connection, spec_id: UUID | None, details: dict) -> None:
    """A narrowed profile value must be one the specification offers."""
    spec = None if spec_id is None else catalog.get_product_specification(conn, spec_id)
    found = profile.offering_problems(None if spec is None else spec["details"], details)
    if found:
        raise bad_request("prodSpecCharValueUse: " + "; ".join(found))
    found = kind.problems(details)
    if found:
        raise bad_request("productOfferingCharacteristic: " + "; ".join(found))
    found_terms = terms.offering_problems(details)
    if found_terms:
        raise problems_error([(where, message, False) for where, message in found_terms])


def _categories(conn: psycopg.Connection, refs: list[CategoryRef]) -> list[UUID]:
    """Existing categories, each once; under classification.lock."""
    ids = [r.id for r in refs]
    if len(set(ids)) != len(ids):
        raise unprocessable("category: duplicate references are not allowed")
    for reference in refs:
        row = classification.get(conn, "category", reference.id)
        if row is None:
            raise unprocessable(f"category {reference.id} does not exist")
        check_version(reference, row, "category")
    return ids


@router.get("/productOffering")
def list_offerings(request: Request, tx: Tx) -> TmfJSONResponse:
    query = listing.parse_list_query(
        request,
        filters={
            "name": ("name", listing.as_str),
            "lifecycleStatus": ("lifecycle_status", listing.as_str),
            "isSellable": ("is_sellable", listing.as_bool),
            "productSpecification.id": ("product_specification_id", listing.as_uuid),
            "externalIdentifier.id": ("code", listing.as_str),
        },
        attributes=OFFERING_ATTRIBUTES,
    )
    with tx() as conn:
        rows, more = catalog.list_product_offerings(
            conn, where=query.where, offset=query.offset, limit=query.limit
        )
        items = offering_bodies(conn, rows)
    return listing.list_response(items, more, query)


@router.get("/productOffering/{offering_id}")
def get_offering(offering_id: str, request: Request, tx: Tx) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, OFFERING_ATTRIBUTES)
    with tx() as conn:
        row = catalog.get_product_offering(conn, parse_id("productOffering", offering_id))
        if row is None:
            raise not_found("productOffering", offering_id)
        body = offering_body(conn, row)
    return TmfJSONResponse(listing.select_fields(body, fields))


@router.post("/productOffering")
def create_offering(body: JsonBody, request: Request, tx: Tx, clock: ClockDep) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, OFFERING_ATTRIBUTES)
    check_type(body, "ProductOffering")
    uid = take_id(body)
    entries, found = price_entries(body)
    data, documents = parse_documented(
        OfferingCreate, body, OFFERING_DOCUMENTS, API, "ProductOffering_FVO", found
    )
    with tx() as conn:
        claim_id(conn, "product_offering", uid)
        row = insert_offering(conn, data, documents, entries, clock.now(), uid)
        new = offering_body(conn, row)
        emit.created(conn, API, "productOffering", new, at=clock.now())
    return created(listing.select_fields(new, fields))


def insert_offering(
    conn: psycopg.Connection,
    data: OfferingCreate,
    documents: dict[str, Any],
    entries: list[PriceEntry],
    now: datetime,
    new_id: UUID | None = None,
    *,
    events: bool = True,
) -> Row:
    """POST's rules and write, prices attached; an import passes the source's id (and
    the categories in its own step: `data.category` empty)."""
    if data.product_specification is not None:
        _specification(conn, data.product_specification)
    _network_offering(
        conn,
        None if data.product_specification is None else data.product_specification.id,
        merge_documents({}, documents),
    )
    code = _offering_code(documents)
    if data.category:
        classification.lock(conn)  # category memberships are written under it
        category_ids = _categories(conn, data.category)
    try:
        with conn.transaction():
            row = catalog.create_product_offering(
                conn,
                product_specification_id=None
                if data.product_specification is None
                else data.product_specification.id,
                name=data.name,
                lifecycle_status=data.lifecycle_status,
                valid_for=None if data.valid_for is None else data.valid_for.to_range(),
                is_sellable=data.is_sellable,
                description=data.description,
                code=code,
                details=merge_documents({}, documents),
                id=new_id,
            )
    except pg_errors.UniqueViolation as exc:
        if exc.diag.constraint_name == "product_offering_pkey":  # an import's id, raced
            raise conflict(f"productOffering {new_id} already exists") from None
        raise conflict(f"offering code {code} is already in use") from None
    if data.category:
        classification.replace(conn, "offering", row["id"], category_ids)
    _attach_prices(conn, row["id"], entries, now, events=events)
    return with_meta(conn, "product_offering", row, data)


@router.patch("/productOffering/{offering_id}")
def patch_offering(
    offering_id: str, body: MergePatchBody, request: Request, tx: Tx, clock: ClockDep
) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, OFFERING_ATTRIBUTES)
    check_type(body, "ProductOffering")
    _read_only(body, "lastUpdate")
    entries, found = price_entries(body)
    data, documents = parse_documented(
        OfferingPatch, body, OFFERING_DOCUMENTS, API, "ProductOffering_MVO", found
    )
    not_null(data, "name", "lifecycle_status", "is_sellable", "product_offering_price", "category")
    sent = data.model_fields_set
    changes = columns(
        data,
        exclude=_document_fields(OFFERING_DOCUMENTS)
        | {"valid_for", "product_offering_price", "product_specification", "category"},
    )
    if "valid_for" in sent:
        changes["valid_for"] = None if data.valid_for is None else data.valid_for.to_range()
    with tx() as conn:
        uid = parse_id("productOffering", offering_id)
        if data.category is not None:
            classification.lock(conn)  # before the offering, as a delete takes them
        current = catalog.lock_offering(conn, uid)  # a concurrent delete goes first or waits
        if current is None:
            raise not_found("productOffering", offering_id)
        if data.lifecycle_status is not None:
            _check_lifecycle("offering", current["lifecycle_status"], data.lifecycle_status)
        old = emit.before(conn, API, "productOffering", lambda: offering_body(conn, current))
        if "valid_for" in changes:
            _check_offering_period(current["valid_for"], changes["valid_for"], clock.now())
        if "product_specification" in sent:
            _change_specification(conn, current, data.product_specification)
            spec_ref = data.product_specification
            changes["product_specification_id"] = None if spec_ref is None else spec_ref.id
        if documents:
            details = merge_documents(current["details"], documents)
            if "externalIdentifier" in documents:
                changes["code"] = _offering_code(details)
            changes["details"] = details
        if documents or "product_specification" in sent:
            _network_offering(
                conn,
                changes.get("product_specification_id", current["product_specification_id"]),
                changes.get("details", current["details"]),
            )
            new_kind = kind.kind_of(changes.get("details", current["details"]))
            if new_kind != kind.PLAN and any(
                p["price_type"] == "recurring" for p in catalog.prices_of_offering(conn, uid)
            ):
                raise unprocessable(f"a {new_kind} offering has no recurring price")
            if new_kind != kind.PAY_AS_YOU_GO and any(
                p["price_type"] == "usage" for p in catalog.prices_of_offering(conn, uid)
            ):
                raise unprocessable(f"a {new_kind} offering has no usage price")
            if new_kind != kind.PLAN and any(
                p["alteration_lines"] is not None for p in catalog.prices_of_offering(conn, uid)
            ):
                raise unprocessable(f"a {new_kind} offering has no multi-line discount")
            spec_id = changes.get("product_specification_id", current["product_specification_id"])
            spec = None if spec_id is None else catalog.get_product_specification(conn, spec_id)
            if spec is not None and profile.is_line(spec["details"]):
                written = profile.effective(
                    spec["details"], changes.get("details", current["details"])
                )
                _check_pool(
                    conn,
                    uid,
                    catalog.prices_of_offering(conn, uid),
                    pooled=bool(written.get("dataPool")),
                )
        category_ids = None if data.category is None else _categories(conn, data.category)
        if category_ids is not None and not changes:
            # membership is part of this resource: fire its lastUpdate trigger too
            changes["name"] = current["name"]
        if data.product_offering_price is not None:
            # merge patch replaces the whole array, so a missing entry would be a detach
            wanted = {e.id for e in entries if isinstance(e, PriceRef)}
            dropped = [p for p in catalog.prices_of_offering(conn, uid) if p["id"] not in wanted]
            if dropped:
                raise conflict(
                    "a price cannot be detached from an offering (end its validFor instead):"
                    f" {', '.join(str(p['id']) for p in dropped)}"
                )
            _attach_prices(conn, uid, entries, clock.now())
        try:
            with conn.transaction():
                row = catalog.update_product_offering(conn, uid, changes)
        except pg_errors.UniqueViolation:
            raise conflict(f"offering code {changes.get('code')} is already in use") from None
        if category_ids is not None:
            classification.replace(conn, "offering", uid, category_ids)
        patched = offering_body(conn, with_meta(conn, "product_offering", row, data))
        emit.changed(
            conn, API, "productOffering", old, patched, at=clock.now(), state="lifecycleStatus"
        )
    return TmfJSONResponse(listing.select_fields(patched, fields))


def _change_specification(
    conn: psycopg.Connection, current: Row, reference: SpecificationRef | None
) -> None:
    """A product's productSpecification is its offering's: once the offering was
    ordered, its specification stays (409). null removes it."""
    if reference is not None and reference.id == current["product_specification_id"]:
        _specification(conn, reference)  # the same one: check the version sent
        return
    if _ever_ordered(conn, current["id"]):
        raise conflict(
            "productSpecification cannot change: the offering was ordered, and its products'"
            " productSpecification is the offering's"
        )
    if reference is not None:
        _specification(conn, reference)


@router.delete("/productOffering/{offering_id}", status_code=204, response_class=Response)
def delete_offering(offering_id: str, request: Request, tx: Tx, clock: ClockDep) -> Response:
    listing.no_query(request)
    with tx() as conn:
        uid = parse_id("productOffering", offering_id)
        classification.lock(conn)  # category memberships are written under it
        row = catalog.lock_offering(conn, uid)
        if row is None:
            raise not_found("productOffering", offering_id)
        ordered = count_references(conn, uid, ORDERED)
        refuse_if_referenced(
            "productOffering", uid, ordered, "retire it instead (lifecycleStatus Retired)"
        )
        prices = count_references(
            conn, uid, {"productOfferingPrice": ("product_offering_price", "product_offering_id")}
        )
        refuse_if_referenced("productOffering", uid, prices, "delete its prices first")
        emit.deleted(conn, API, "productOffering", lambda: offering_body(conn, row), at=clock.now())
        classification.remove_memberships(conn, "offering", uid)
        delete_row(conn, "product_offering", uid)
    return Response(status_code=204)

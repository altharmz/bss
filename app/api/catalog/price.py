"""TMF620 productOfferingPrice."""

from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg
from fastapi import APIRouter, Request, Response
from psycopg import errors as pg_errors
from psycopg.types.range import Range

from app.api import listing
from app.api.catalog.models import (
    API,
    BASE,
    PRICE_ATTRIBUTES,
    PRICE_CHARGE,
    PRICE_DOCUMENTS,
    PriceCreate,
    PricePatch,
    _check_charge,
    _check_lifecycle,
    _document_fields,
    _href,
    _read_only,
)
from app.api.catalog.price_rules import (
    ORDERED,
    _check_cadence,
    _check_pool,
    _ever_ordered,
    _no_gap,
    _percentage_of,
    _sync_discounts,
    tax_problems,
)
from app.api.common import (
    Money,
    check_type,
    claim_id,
    columns,
    created,
    merge_documents,
    meta_body,
    money,
    not_null,
    parse_documented,
    parse_id,
    take_id,
    time_period,
    utc,
    with_meta,
    without_nulls,
)
from app.api.deletes import delete_row, refuse_if_referenced
from app.api.deps import ClockDep, JsonBody, MergePatchBody, Tx
from app.api.errors import (
    conflict,
    not_found,
    problems_error,
    unprocessable,
)
from app.api.tmfjson import TmfJSONResponse
from app.billing import multi_line
from app.events import emit
from app.network import usage_price
from app.repository import catalog
from app.repository._sql import (
    Row,
    count_references,
    present,
)

router = APIRouter(prefix=BASE)


def price_body(row: Row) -> dict[str, Any]:
    recurring = row["price_type"] == "recurring"
    body = without_nulls(
        {
            "id": str(row["id"]),
            "href": _href("productOfferingPrice", row["id"]),
            "name": row["name"],
            "lifecycleStatus": row["lifecycle_status"],
            "priceType": row["price_type"],
            "recurringChargePeriodType": row["recurring_period"],
            "recurringChargePeriodLength": row["recurring_period_length"] if recurring else None,
            "price": None if row["amount"] is None else money(row["amount"], row["currency"]),
            "validFor": time_period(row["valid_for"]),
            "lastUpdate": utc(row["updated_at"]),
        }
    )
    return {**body, **row["details"], "@type": "ProductOfferingPrice"} | meta_body(row)


@router.get("/productOfferingPrice")
def list_prices(request: Request, tx: Tx) -> TmfJSONResponse:
    query = listing.parse_list_query(
        request,
        filters={
            "name": ("name", listing.as_str),
            "priceType": ("price_type", listing.as_str),
            "lifecycleStatus": ("lifecycle_status", listing.as_str),
        },
        attributes=PRICE_ATTRIBUTES,
    )
    with tx() as conn:
        rows, more = catalog.list_product_offering_prices(
            conn, where=query.where, offset=query.offset, limit=query.limit
        )
    return listing.list_response([price_body(row) for row in rows], more, query)


@router.get("/productOfferingPrice/{price_id}")
def get_price(price_id: str, request: Request, tx: Tx) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, PRICE_ATTRIBUTES)
    with tx() as conn:
        row = catalog.get_product_offering_price(conn, parse_id("productOfferingPrice", price_id))
    if row is None:
        raise not_found("productOfferingPrice", price_id)
    return TmfJSONResponse(listing.select_fields(price_body(row), fields))


@router.post("/productOfferingPrice")
def create_price(body: JsonBody, request: Request, tx: Tx, clock: ClockDep) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, PRICE_ATTRIBUTES)
    check_type(body, "ProductOfferingPrice")
    uid = take_id(body)
    data, documents = parse_documented(
        PriceCreate, body, PRICE_DOCUMENTS, API, "ProductOfferingPrice_FVO"
    )
    with tx() as conn:
        claim_id(conn, "product_offering_price", uid)
        new = price_body(insert_price(conn, data, documents, clock.now(), uid))
        emit.created(conn, API, "productOfferingPrice", new, at=clock.now())
    return created(listing.select_fields(new, fields))


def insert_price(
    conn: psycopg.Connection,
    data: PriceCreate,
    documents: dict[str, Any],
    now: datetime,
    new_id: UUID | None = None,
) -> Row:
    """POST's rule and write; an import passes the source's id."""
    problems = tax_problems(documents.get("tax"), data.price)
    if problems:
        raise problems_error(problems)
    usage_kind = usage_block = lines = None
    try:
        zone = usage_price.zone_of(documents.get("prodSpecCharValueUse"))
        if zone is not None and data.price_type != "usage":
            raise ValueError(f"{usage_price.ZONE} is only for a usage price")
        if data.price_type == "usage":
            usage_kind, usage_block = usage_price.parse(documents.get("unitOfMeasure"))
        if data.price_type == "discount":
            lines = multi_line.lines_of(documents.get("unitOfMeasure"))
            _check_charge(
                data.price_type, data.recurring_charge_period_type, data.price, lines=lines
            )
        percentage = _percentage_of(data.price_type, documents, data.price, lines)
    except ValueError as error:
        raise unprocessable(str(error)) from None
    valid_for = Range(now, None, "[)") if data.valid_for is None else data.valid_for.to_range()
    if present(valid_for.lower, "validFor start") < now:
        raise conflict(
            "validFor.startDateTime is in the past; a price can only take effect from now on"
        )
    row = catalog.create_product_offering_price(
        conn,
        product_offering_id=None,
        name=data.name,
        lifecycle_status=data.lifecycle_status,
        price_type=data.price_type,
        recurring_period=data.recurring_charge_period_type,
        recurring_period_length=data.recurring_charge_period_length,
        amount=None if data.price is None else data.price.value,
        currency=None if data.price is None else data.price.unit,
        valid_for=valid_for,
        details=merge_documents({}, documents),
        id=new_id,
        usage_kind=usage_kind,
        usage_block=usage_block,
        alteration_lines=lines,
        usage_zone=zone or "domestic",
    )
    if percentage is not None:
        row = catalog.set_price_percentage(conn, row["id"], percentage)
    return with_meta(conn, "product_offering_price", row, data)


def _stored_money(row: Row) -> Money | None:
    return None if row["amount"] is None else Money(unit=row["currency"], value=row["amount"])


def _charge_changes(
    conn: psycopg.Connection, current: Row, data: PricePatch, documents: dict[str, Any]
) -> dict[str, Any]:
    """The columns a PATCH of the charge (price, priceType, recurring period, tax) sets.
    Only while the price has priced nothing - unattached, or its offering never ordered -
    the same condition as DELETE: billing needs the historical charge (409 otherwise). The
    tax itself is a document (written by the caller); here it only counts as a change."""
    sent = set(PRICE_CHARGE) & data.model_fields_set
    tax_changed = "tax" in documents and documents["tax"] != current["details"].get("tax")
    if "price" in sent or "tax" in documents:
        price = data.price if "price" in sent else _stored_money(current)
        tax = documents["tax"] if "tax" in documents else current["details"].get("tax")
        problems = tax_problems(tax, price)
        if problems:
            raise problems_error(problems)
    if not sent and not tax_changed:
        return {}
    not_null(data, "price_type")
    price_type = current["price_type"] if data.price_type is None else data.price_type
    period = (
        data.recurring_charge_period_type
        if "recurring_charge_period_type" in sent
        else current["recurring_period"]
    )
    if "recurring_charge_period_length" in sent and price_type != "recurring":
        raise unprocessable("recurringChargePeriodLength is only for a recurring price")
    changes: dict[str, Any] = {"price_type": price_type, "recurring_period": period}
    if "recurring_charge_period_length" in sent:
        not_null(data, "recurring_charge_period_length")
        changes["recurring_period_length"] = data.recurring_charge_period_length
    if "price" in sent:
        price = data.price
        changes["amount"] = None if price is None else price.value
        changes["currency"] = None if price is None else price.unit
    try:
        _check_charge(price_type, period, data.price, lines=current["alteration_lines"])
    except ValueError as exc:
        raise unprocessable(str(exc)) from None
    if not tax_changed and all(current[column] == value for column, value in changes.items()):
        return {}  # the current charge repeated (a merge patch may repeat values)
    offering_id = current["product_offering_id"]
    if offering_id is not None:
        catalog.lock_offering(conn, offering_id)  # orders hold it FOR SHARE
        if _ever_ordered(conn, offering_id):
            raise conflict(
                "the charge of a price whose offering was ordered cannot change (billing"
                " needs it): end its validFor and attach a new price"
            )
        if changes.get("amount", current["amount"]) is None:
            raise conflict("price cannot be removed from a price attached to an offering")
        _check_cadence(conn, offering_id, current | changes)
        _check_pool(conn, offering_id, [current | changes])
    return changes


def _percentage_changes(
    conn: psycopg.Connection, current: Row, changes: dict[str, Any]
) -> dict[str, Any]:
    """A PATCH that makes, changes or ends a percentage discount (422 for a bad one). Its
    percentage is part of its charge: fixed once a charge was priced with it (409)."""
    after = current | changes
    price = (
        None if after["amount"] is None else Money(unit=after["currency"], value=after["amount"])
    )
    try:
        percentage = _percentage_of(
            after["price_type"], after["details"], price, after["alteration_lines"]
        )
    except ValueError as error:
        raise unprocessable(str(error)) from None
    if percentage == current["alteration_percentage"]:
        return {}
    if catalog.discounts_that_priced(conn, [current["id"]]):
        raise conflict(
            "the percentage of a discount that priced charges cannot change: end its validFor"
            " and attach a new price"
        )
    return {"alteration_percentage": percentage}


def _lines_guard(current: Row, data: PricePatch, documents: dict[str, Any]) -> None:
    """A multi-line discount's tier (its N) is fixed when it is created: it never turns into
    another type, and its unitOfMeasure never changes or appears on another price."""
    if current["alteration_lines"] is None:
        if "unitOfMeasure" in documents and current["price_type"] == "discount":
            try:
                lines = multi_line.lines_of(documents["unitOfMeasure"])
            except ValueError as error:
                raise unprocessable(str(error)) from None
            if lines is not None:
                raise unprocessable("a multi-line discount is created as one: attach a new price")
        return
    if "price_type" in data.model_fields_set and data.price_type != "discount":
        raise unprocessable("priceType of a multi-line discount cannot change")
    if "unitOfMeasure" in documents and documents["unitOfMeasure"] != current["details"].get(
        "unitOfMeasure"
    ):
        raise conflict(
            "the unitOfMeasure of a multi-line discount cannot change: attach a new price"
        )


def _usage_guard(current: Row, data: PricePatch, documents: dict[str, Any]) -> None:
    """A usage price is what rated usage was charged at: it never turns into another type
    (or back), and its unit of measure (the rounding block) never changes."""
    if "price_type" in data.model_fields_set and (data.price_type == "usage") != (
        current["price_type"] == "usage"
    ):
        raise unprocessable("priceType cannot be changed to or from usage")
    if (
        current["price_type"] == "usage"
        and "unitOfMeasure" in documents
        and documents["unitOfMeasure"] != current["details"].get("unitOfMeasure")
    ):
        raise conflict("the unitOfMeasure of a usage price cannot change: attach a new price")
    if "prodSpecCharValueUse" in documents:
        try:
            zone = usage_price.zone_of(documents["prodSpecCharValueUse"])
        except ValueError as error:
            raise unprocessable(str(error)) from None
        if zone is not None and current["price_type"] != "usage":
            raise unprocessable(f"{usage_price.ZONE} is only for a usage price")
        if current["price_type"] == "usage" and (zone or "domestic") != current["usage_zone"]:
            raise conflict(
                f"the {usage_price.ZONE} of a usage price cannot change: attach a new price"
            )


@router.patch("/productOfferingPrice/{price_id}")
def patch_price(
    price_id: str, body: MergePatchBody, request: Request, tx: Tx, clock: ClockDep
) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, PRICE_ATTRIBUTES)
    check_type(body, "ProductOfferingPrice")
    _read_only(body, "lastUpdate")
    data, documents = parse_documented(
        PricePatch, body, PRICE_DOCUMENTS, API, "ProductOfferingPrice_MVO"
    )
    not_null(data, "name", "lifecycle_status", "valid_for")
    changes = columns(data, exclude=_document_fields(PRICE_DOCUMENTS) | set(PRICE_CHARGE))
    with tx() as conn:
        uid = parse_id("productOfferingPrice", price_id)
        current = catalog.get_product_offering_price(conn, uid)
        if current is None:
            raise not_found("productOfferingPrice", price_id)
        if data.lifecycle_status is not None:
            _check_lifecycle("price", current["lifecycle_status"], data.lifecycle_status)
        old = emit.before(conn, API, "productOfferingPrice", lambda: price_body(current))
        _usage_guard(current, data, documents)
        _lines_guard(current, data, documents)
        changes |= _charge_changes(conn, current, data, documents)
        if documents:
            changes["details"] = merge_documents(current["details"], documents)
        changes |= _percentage_changes(conn, current, changes)
        if data.valid_for is not None:
            new_range = data.valid_for.to_range()
            if new_range.lower != current["valid_for"].lower:
                # moving the start would rewrite which price applied in the past
                raise conflict("validFor.startDateTime cannot be changed; only the end can")
            old_end, new_end, now = current["valid_for"].upper, new_range.upper, clock.now()
            if new_end != old_end and any(
                end is not None and end < now for end in (old_end, new_end)
            ):
                # a retroactive end (or reopening a price that already ended) would change
                # which price applied to periods that may already be billed
                raise conflict(
                    "validFor.endDateTime can only be set or moved to the present or the"
                    " future, and only while the price has not ended yet"
                )
            if new_end is not None and new_end != old_end:
                _no_gap(conn, current, new_end)
            changes["valid_for"] = new_range
        try:
            with conn.transaction():
                row = catalog.update_product_offering_price(conn, uid, changes)
        except pg_errors.ExclusionViolation:
            raise conflict(
                "validFor overlaps another price of the same type and currency on the offering"
            ) from None
        if (
            row["product_offering_id"] is not None
            and {
                "details",
                "price_type",
                "alteration_percentage",
            }
            & changes.keys()
        ):
            _sync_discounts(conn, row["product_offering_id"])
        new = price_body(with_meta(conn, "product_offering_price", row, data))
        emit.changed(
            conn, API, "productOfferingPrice", old, new, at=clock.now(), state="lifecycleStatus"
        )
    return TmfJSONResponse(listing.select_fields(new, fields))


@router.delete("/productOfferingPrice/{price_id}", status_code=204, response_class=Response)
def delete_price(price_id: str, request: Request, tx: Tx, clock: ClockDep) -> Response:
    listing.no_query(request)
    with tx() as conn:
        uid = parse_id("productOfferingPrice", price_id)
        price = catalog.get_product_offering_price(conn, uid)
        if price is None:
            raise not_found("productOfferingPrice", price_id)
        offering_id = price["product_offering_id"]
        if offering_id is None:
            if not catalog.delete_unattached_price(conn, uid):
                raise conflict(f"productOfferingPrice {uid} was attached meanwhile; try again")
            emit.deleted(conn, API, "productOfferingPrice", price_body(price), at=clock.now())
            return Response(status_code=204)
        # An attached price never moves. Lock its offering first, as price changes do;
        # orders hold it FOR SHARE, so none is in flight.
        catalog.lock_offering(conn, offering_id)
        counts = count_references(conn, offering_id, ORDERED)
        refuse_if_referenced(
            "productOfferingPrice",
            uid,
            {f"{label} of its offering": n for label, n in counts.items()},
            "a price of an ordered offering stays; end its validFor instead",
        )
        if altered_by := catalog.discounts_of_price(conn, uid):
            raise conflict(
                f"productOfferingPrice {uid}: percentage discount {altered_by[0]} alters it;"
                " delete the discount first"
            )
        emit.deleted(conn, API, "productOfferingPrice", price_body(price), at=clock.now())
        catalog.unlink_discount(conn, uid)
        delete_row(conn, "product_offering_price", uid)
    return Response(status_code=204)

"""TMF620 catalog: an offering's productOfferingPrice[] - inline prices and attaching."""

from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg import errors as pg_errors
from pydantic import ValidationError

from app.api.catalog.models import (
    API,
    PRICE_DOCUMENTS,
    NewPrice,
    PriceCreate,
    PriceEntry,
    PriceRef,
    _prefixed,
    check_version,
)
from app.api.catalog.price import (
    insert_price,
    price_body,
)
from app.api.catalog.price_rules import (
    _check_cadence,
    _check_discount,
    _check_kind,
    _check_pool,
    _not_in_the_past,
    _sync_discounts,
    tax_problems,
)
from app.api.common import (
    check_documented,
    claim_id,
    take_id,
)
from app.api.errors import (
    Problem,
    TmfError,
    conflict,
    unprocessable,
    validation_problems,
)
from app.events import emit
from app.repository import catalog


def price_entries(body: dict[str, Any]) -> tuple[list[PriceEntry], list[Problem]]:
    """productOfferingPrice[] (ProductOfferingPriceRefOrValue): an entry with `@type`
    ProductOfferingPriceRef, or with an `id` and no `@type`, refers to a price; one with
    `@type` ProductOfferingPrice, or with neither, is a new price, under POST's rules.
    The problems are reported under productOfferingPrice.<index>."""
    raw = body.get("productOfferingPrice")
    if not isinstance(raw, list):
        return [], []  # absent, null or not an array: the model's to report
    entries: list[PriceEntry] = []
    problems: list[Problem] = []
    for index, item in enumerate(raw):
        path = f"productOfferingPrice.{index}"
        if not isinstance(item, dict):
            problems.append((path, "must be an object", False))
            continue
        kind = item.get("@type")
        if kind == "ProductOfferingPriceRef" or (kind is None and "id" in item):
            try:
                entries.append(PriceRef.model_validate(item))
            except ValidationError as exc:
                found = validation_problems(exc.errors(include_url=False, include_context=False))
                problems += _prefixed(found, path)
            continue
        if kind not in (None, "ProductOfferingPrice"):
            problems.append(
                (f"{path}.@type", "must be one of: ProductOfferingPrice, ProductOfferingPriceRef",
                 False)
            )  # fmt: skip
            continue
        item = dict(item)
        try:
            new_id = take_id(item)
        except TmfError:  # the 422 of take_id, as a problem of this entry
            problems.append((f"{path}.id", "must be a UUID (this server's ids are UUIDs)", False))
            continue
        data, documents, invalid, found = check_documented(
            PriceCreate, item, PRICE_DOCUMENTS, API, "ProductOfferingPrice_FVO", path
        )
        problems += invalid + found
        if data is not None and data.price is None:
            problems.append(
                (f"{path}.price", "required for a price attached to an offering", False)
            )
        if data is not None:
            problems += _prefixed(tax_problems(documents.get("tax"), data.price), path)
            entries.append(NewPrice(data, documents, new_id, path))
    return entries, problems


def _attach_prices(
    conn: psycopg.Connection,
    offering_id: UUID,
    entries: list[PriceEntry],
    now: datetime,
    *,
    events: bool = True,
) -> None:
    """Attach the prices referred to and create (then attach) the new ones. `events`:
    a Create event for each new price (an import emits only its job's)."""
    for entry in entries:
        if isinstance(entry, NewPrice):
            claim_id(conn, "product_offering_price", entry.id)
            row = insert_price(conn, entry.data, entry.documents, now, entry.id)
            if events:
                emit.created(conn, API, "productOfferingPrice", price_body(row), at=now)
            price_id = row["id"]
        else:
            price = catalog.get_product_offering_price(conn, entry.id)
            if price is None:
                raise unprocessable(f"productOfferingPrice {entry.id} does not exist")
            check_version(entry, price, "productOfferingPrice")
            if price["product_offering_id"] == offering_id:
                continue  # already attached: a merge patch repeats the whole list
            if price["product_offering_id"] is not None:
                raise conflict(
                    f"productOfferingPrice {entry.id} already belongs to another offering"
                )
            if price["amount"] is None and price["alteration_percentage"] is None:
                raise conflict(
                    f"productOfferingPrice {entry.id} has no price: it cannot price an offering"
                )
            _not_in_the_past(entry.id, price["valid_for"].lower, now)
            price_id = entry.id
        try:
            with conn.transaction():
                candidate = catalog.get_product_offering_price(conn, price_id)
                assert candidate is not None
                _check_kind(conn, offering_id, candidate["price_type"])
                _check_discount(conn, offering_id, candidate)
                _check_cadence(conn, offering_id, candidate)
                _check_pool(conn, offering_id, [candidate])
                attached = catalog.attach_price(conn, price_id, offering_id)
        except pg_errors.ExclusionViolation:
            raise conflict(
                f"productOfferingPrice {price_id} overlaps a price of the same type and"
                " currency already on this offering"
            ) from None
        except pg_errors.CheckViolation:  # its price was removed meanwhile
            raise conflict(
                f"productOfferingPrice {price_id} has no price: it cannot price an offering"
            ) from None
        if attached is None:  # attached elsewhere between our read and the update
            raise conflict(f"productOfferingPrice {price_id} already belongs to another offering")
    if entries:
        _sync_discounts(conn, offering_id)

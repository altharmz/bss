"""TMF634 v5 read-only resource catalog: the built-in msisdn and imsi specifications.

The BSS owns its two resource specifications, defined in code next to the TMF639 view that
applies them (app/api/resource_inventory.py; docs/decisions/tmf-api.md, "TMF634 resource
catalog"). No table; POST, PATCH and DELETE are 405, as for TMF633 serviceSpecification.
"""

from typing import Any

from fastapi import APIRouter, Request

from app.api import listing
from app.api.errors import not_found
from app.api.resource_inventory import SPECIFICATION_NAMES, specification_body
from app.api.tmfjson import TmfJSONResponse

BASE = "/tmf-api/resourceCatalog/v5"
router = APIRouter(prefix=BASE)
ATTRIBUTES = (
    "name",
    "description",
    "version",
    "lifecycleStatus",
    "isBundle",
    "resourceSpecCharacteristic",
)


def specifications() -> list[dict[str, Any]]:
    return [specification_body(kind) for kind in SPECIFICATION_NAMES]


def _matches(body: dict[str, Any], where: dict[str, Any]) -> bool:
    return all(body.get(key) == value for key, value in where.items())


@router.get("/resourceSpecification")
def list_resource_specifications(request: Request) -> TmfJSONResponse:
    query = listing.parse_list_query(
        request,
        filters={
            "id": ("id", listing.as_str),
            "name": ("name", listing.as_str),
            "lifecycleStatus": ("lifecycleStatus", listing.as_str),
        },
        attributes=ATTRIBUTES,
    )
    found = [body for body in specifications() if _matches(body, query.where)]
    page = found[query.offset : query.offset + query.limit + 1]
    items, more = listing.split_page(page, query.limit)
    return listing.list_response(items, more, query)


@router.get("/resourceSpecification/{specification_id}")
def get_resource_specification(specification_id: str, request: Request) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, ATTRIBUTES)
    if specification_id not in SPECIFICATION_NAMES:
        raise not_found("resourceSpecification", specification_id)
    return TmfJSONResponse(listing.select_fields(specification_body(specification_id), fields))

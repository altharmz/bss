"""TMF633 v4 read-only service catalog: the built-in mobileLine specification.

The BSS owns its one service specification, defined here in code next to the TMF638 view
that uses it (docs/decisions/tmf-api.md, "TMF633 service catalog"): what a mobileLine
service is follows from what the BSS sends the network and what TMF638 returns. No table;
POST, PATCH and DELETE are 405, as TMF638 service writes are.
"""

from typing import Any

from fastapi import APIRouter, Request

from app.api import listing
from app.api.errors import not_found
from app.api.resource_inventory import specification as resource_specification
from app.api.tmfjson import TmfJSONResponse
from app.network.profile import PROFILE

BASE = "/tmf-api/serviceCatalogManagement/v4"
router = APIRouter(prefix=BASE)
MOBILE_LINE = "mobileLine"
VERSION = "1.0"
ATTRIBUTES = (
    "name",
    "description",
    "version",
    "lifecycleStatus",
    "isBundle",
    "specCharacteristic",
    "resourceSpecification",
)
# What TMF638 reads from the retained network request besides the profile
# (app/api/service_inventory.py `_characteristics`), with its valueType there.
LINE_IDENTIFIERS: dict[str, tuple[str, str]] = {
    "msisdn": ("string", "The line's subscriber number (TMF639 msisdn resource)."),
    "imsi": ("string", "The SIM's IMSI (TMF639 imsi resource); after a SIM swap the new one."),
    "iccid": ("string", "The SIM card's ICCID; after a SIM swap the new one."),
    "e911Address": ("object", "The E911 address a Wi-Fi calling line is registered at."),
    "dataPoolId": ("string", "The account's shared data pool the line draws from."),
    "dataPoolMb": ("integer", "The size of that shared data pool in MB."),
}


def specification_href(spec_id: str = MOBILE_LINE) -> str:
    return f"{BASE}/serviceSpecification/{spec_id}"


def specification_ref() -> dict[str, Any]:
    """The TMF638 `serviceSpecification` reference of a mobileLine service."""
    return {
        "id": MOBILE_LINE,
        "href": specification_href(),
        "name": MOBILE_LINE,
        "version": VERSION,
        "@type": "ServiceSpecificationRef",
        "@referredType": "ServiceSpecification",
    }


def _flag_values() -> list[dict[str, Any]]:
    return [
        {"valueType": "integer", "value": value, "@type": "CharacteristicValueSpecification"}
        for value in (0, 1)
    ]


def _characteristic(name: str, value_type: str, description: str, **extra: Any) -> dict:
    return {
        "name": name,
        "description": description,
        "valueType": value_type,
        "configurable": False,
        "minCardinality": 0,
        "maxCardinality": 1,
        "@type": "CharacteristicSpecification",
        **extra,
    }


def spec_characteristics() -> list[dict[str, Any]]:
    """Every characteristic a TMF638 mobileLine service can return, by name."""
    profile = [
        _characteristic(
            name,
            "integer",
            "Network profile flag (0 or 1)." if kind == "flag" else "Network profile quantity.",
            **({"characteristicValueSpecification": _flag_values()} if kind == "flag" else {}),
        )
        for name, kind in PROFILE.items()
    ]
    identifiers = [
        _characteristic(name, value_type, description)
        for name, (value_type, description) in LINE_IDENTIFIERS.items()
    ]
    return sorted(profile + identifiers, key=lambda entry: entry["name"])


def mobile_line() -> dict[str, Any]:
    return {
        "id": MOBILE_LINE,
        "href": specification_href(),
        "@type": "ServiceSpecification",
        "name": MOBILE_LINE,
        "description": (
            "A customer-facing mobile line: the network profile and identifiers the BSS"
            " provisions on the network for a product (TMF638 service)."
        ),
        "version": VERSION,
        "lifecycleStatus": "Active",
        "isBundle": False,
        "specCharacteristic": spec_characteristics(),
        "resourceSpecification": [resource_specification(kind) for kind in ("msisdn", "imsi")],
    }


def specifications() -> list[dict[str, Any]]:
    return [mobile_line()]


def _matches(body: dict[str, Any], where: dict[str, Any]) -> bool:
    return all(body.get(key) == value for key, value in where.items())


@router.get("/serviceSpecification")
def list_service_specifications(request: Request) -> TmfJSONResponse:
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


@router.get("/serviceSpecification/{specification_id}")
def get_service_specification(specification_id: str, request: Request) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, ATTRIBUTES)
    body = next((b for b in specifications() if b["id"] == specification_id), None)
    if body is None:
        raise not_found("serviceSpecification", specification_id)
    return TmfJSONResponse(listing.select_fields(body, fields))

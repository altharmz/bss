"""TMF638 read-only mobile-line services derived from network commands."""

from fastapi import APIRouter, Request

from app.api import listing
from app.api.common import parse_id, ref, utc, without_nulls
from app.api.deps import Tx
from app.api.errors import not_found
from app.api.resource_inventory import BASE as RESOURCE_BASE
from app.api.tmfjson import TmfJSONResponse
from app.repository import services

BASE = "/tmf-api/serviceInventory/v5"
router = APIRouter(prefix=BASE)
SERVICE_TYPE = "mobileLine"
ATTRIBUTES = (
    "category",
    "serviceType",
    "state",
    "startDate",
    "endDate",
    "serviceCharacteristic",
    "supportingResource",
    "relatedParty",
    "serviceSpecification",
)


def service_href(uid):
    return f"{BASE}/service/{uid}"


def service_ref(uid):
    return ref("Service", service_href(uid), uid, SERVICE_TYPE)


def _characteristics(request):
    values = (request.get("profile") or {}) | {
        "msisdn": request.get("msisdn"),
        "imsi": request.get("newImsi", request.get("imsi")),
        "iccid": request.get("newIccid", request.get("iccid")),
        "e911Address": request.get("e911Address"),
        "dataPoolId": request.get("dataPoolId"),
        "dataPoolMb": request.get("dataPoolMb"),
    }
    types = {int: "integer", str: "string", dict: "object"}
    return [
        {"@type": f"{kind.title()}Characteristic", "name": name, "valueType": kind, "value": value}
        for name, value in sorted(values.items())
        if (kind := types.get(type(value))) is not None
    ]


def service_body(row):
    uid, customer_id = row["id"], row["customer_id"]
    return without_nulls(
        {
            "id": str(uid),
            "href": service_href(uid),
            "@type": "Service",
            "category": "CustomerFacingService",
            "serviceType": SERVICE_TYPE,
            "state": row["state"],
            "startDate": utc(row["start_date"]) if row["start_date"] else None,
            "endDate": utc(row["end_date"]) if row["end_date"] else None,
            "serviceCharacteristic": _characteristics(row["request"] or {}),
            "supportingResource": [
                ref(
                    "PhysicalResource" if resource["sim_type"] == "physical" else "LogicalResource",
                    f"{RESOURCE_BASE}/resource/{resource['id']}",
                    resource["id"],
                    ref_type="ResourceRef",
                )
                for resource in row["refs"] or []
            ],
            "relatedParty": [
                {
                    "role": "customer",
                    "@type": "RelatedPartyRefOrPartyRoleRef",
                    "partyOrPartyRole": ref(
                        "Customer",
                        f"/tmf-api/customer/v5/customer/{customer_id}",
                        customer_id,
                        row["customer_name"],
                        ref_type="PartyRoleRef",
                    ),
                }
            ],
            "serviceSpecification": {
                "id": SERVICE_TYPE,
                "name": SERVICE_TYPE,
                "@type": "ServiceSpecificationRef",
                "@referredType": "ServiceSpecification",
            },
        }
    )


def get_body(conn, uid):
    """The service as GET answers it, or None (a product with no network command)."""
    rows, _ = services.page(conn, {"id": uid}, 0, 1)
    return service_body(rows[0]) if rows else None


@router.get("/service")
def list_services(request: Request, tx: Tx) -> TmfJSONResponse:
    query = listing.parse_list_query(
        request,
        filters={
            "id": ("id", listing.as_uuid),
            "state": ("state", listing.as_str),
            "relatedParty.id": ("customer_id", listing.as_uuid),
            "supportingResource.id": ("resource_id", listing.as_uuid),
        },
        attributes=ATTRIBUTES,
    )
    with tx() as conn:
        rows, more = services.page(conn, query.where, query.offset, query.limit)
    return listing.list_response([service_body(row) for row in rows], more, query)


@router.get("/service/{service_id}")
def get_service(service_id: str, request: Request, tx: Tx) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, ATTRIBUTES)
    uid = parse_id("service", service_id)
    with tx() as conn:
        body = get_body(conn, uid)
    if body is None:
        raise not_found("service", service_id)
    return TmfJSONResponse(listing.select_fields(body, fields))

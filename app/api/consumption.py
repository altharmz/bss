"""TMF677 synchronous usage consumption reports."""

from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Request
from psycopg.errors import UniqueViolation
from pydantic import Field

from app.api import allowance_buckets, balance, listing, tmfjson
from app.api.common import (
    BillingAccountRef,
    DocumentsModel,
    ProductRef,
    Ref,
    check_server_set,
    claim_id,
    documents_model,
    from_billing_date,
    parse_documented,
    parse_id,
    take_id,
    take_server_set,
    without_nulls,
)
from app.api.deps import ClockDep, JsonBody, Tx
from app.api.errors import conflict, not_found, unprocessable
from app.repository import usage
from app.repository._sql import fetch_one

BASE = "/tmf-api/usageConsumption/v5"
router = APIRouter(prefix=BASE)
API = "TMF677"
# Stored as sent in the report body and returned; checked against the spec, never read.
DOCUMENTS = ("name", "description", "relatedParty", "validPeriod")
ATTRIBUTES = (
    "creationDate",
    *DOCUMENTS,
    "bucket",
    "product",
    "partyAccount",
    "logicalResource",
)


class LogicalResourceRef(Ref):
    referred_type = "LogicalResource"


if TYPE_CHECKING:
    UsageConsumptionReportDocuments = DocumentsModel
else:
    UsageConsumptionReportDocuments = documents_model(
        "UsageConsumptionReportDocuments", API, DOCUMENTS
    )


class ReportQuery(UsageConsumptionReportDocuments):
    at_type: Literal["UsageConsumptionReport"] = Field(
        default="UsageConsumptionReport", alias="@type"
    )
    product: list[ProductRef] = Field(default_factory=list)
    party_account: list[BillingAccountRef] = Field(default_factory=list)
    logical_resource: list[LogicalResourceRef] = Field(default_factory=list)


@router.post("/usageConsumptionReport", status_code=201)
def create_usage_consumption_report(
    body: JsonBody, request: Request, tx: Tx, clock: ClockDep
) -> tmfjson.TmfJSONResponse:
    fields = listing.retrieve_fields(request, ATTRIBUTES)
    chosen = take_id(body)
    server_set = take_server_set(body, ("creationDate",))
    query, documents = parse_documented(
        ReportQuery, body, DOCUMENTS, API, "UsageConsumptionReport_FVO"
    )
    if documents.get("validPeriod") is not None:
        check_current_period(documents["validPeriod"], clock.today())
    selectors = [
        (key, item)
        for key, refs in (
            ("product", query.product),
            ("partyAccount", query.party_account),
            ("logicalResource", query.logical_resource),
        )
        for item in refs
    ]
    if len(selectors) != 1:
        raise unprocessable(
            "UsageConsumptionReport requires exactly one product, account or logical resource"
            " reference"
        )
    key, selector = selectors[0]
    ref_type = {
        "product": "UsageConsumptionProductRef",
        "partyAccount": "PartyAccountRef",
        "logicalResource": "LogicalResourceRef",
    }[key]
    if selector.at_type is not None and selector.at_type != ref_type:
        raise unprocessable(f"{key}.@type must be {ref_type}")
    uid = chosen or uuid4()
    href = f"{BASE}/usageConsumptionReport/{uid}"
    report = {
        "id": str(uid),
        "href": href,
        "@type": "UsageConsumptionReport",
        # stored as sent, like every resource a client creates (docs/decisions/tmf-api.md)
        **without_nulls(
            {"@baseType": query.at_base_type, "@schemaLocation": query.at_schema_location}
        ),
        "creationDate": clock.now(),
        **without_nulls(documents),
        "bucket": [],
        key: [{"id": str(selector.id), "@type": ref_type}],
    }
    check_server_set(server_set, report)
    with tx() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        claim_id(conn, "usage_consumption_report", chosen)
        day = clock.today()
        if key == "product":
            owner = usage.product_row(conn, selector.id)
        elif key == "logicalResource":
            owner = fetch_one(
                conn,
                """SELECT p.billing_account_id FROM number_assignment a
                JOIN product p ON p.id = a.product_id WHERE a.subscriber_number_id = %s
                AND a.resource_specification_id = 'msisdn' AND a.cancelled_at IS NULL
                AND a.valid_for @> %s::date""",
                (selector.id, day),
            )
        else:
            owner = fetch_one(
                conn,
                "SELECT id AS billing_account_id FROM billing_account WHERE id = %s",
                (selector.id,),
            )
        buckets = (
            allowance_buckets.current(conn, day, balance.BASE, owner["billing_account_id"])
            if owner
            else ()
        )
        for bucket in buckets:
            refs = [bucket[key]] if key == "partyAccount" else bucket[key]
            if any(r["id"] == str(selector.id) for r in refs):
                report["bucket"].append(
                    {
                        k: bucket[k]
                        for k in (
                            "id",
                            "href",
                            "@type",
                            "name",
                            "usageType",
                            "isShared",
                            "product",
                            "logicalResource",
                            "partyAccount",
                        )
                    }
                    | {
                        "bucketCounter": [
                            {
                                "@type": "BucketCounter",
                                "counterType": "remaining",
                                "value": bucket["remainingValue"],
                                "consumptionPeriod": bucket["validFor"],
                            }
                        ]
                    }
                )
        try:
            conn.execute(
                "INSERT INTO usage_consumption_report (id, body) VALUES (%s, %s::jsonb)",
                (uid, tmfjson.dumps(report)),
            )
        except UniqueViolation:  # chosen at once by another request: our snapshot is older
            raise conflict(f"id {uid} is already in use") from None
    return tmfjson.TmfJSONResponse(
        listing.select_fields(report, fields), status_code=201, headers={"Location": href}
    )


def check_current_period(period: dict[str, Any], today: date) -> None:
    """A report is a snapshot of the buckets current today: its validPeriod, half-open,
    must include part of today (BILLING_TZ); an open end is unbounded."""
    start, end = (
        datetime.fromisoformat(period[key]) if period.get(key) else None
        for key in ("startDateTime", "endDateTime")
    )
    if start is not None and end is not None and end <= start:
        raise unprocessable("validPeriod.endDateTime must be after startDateTime")
    day_start, day_end = (from_billing_date(day) for day in (today, today + timedelta(days=1)))
    if (start is not None and start >= day_end) or (end is not None and end <= day_start):
        raise unprocessable("validPeriod: a report covers the current period only")


@router.get("/usageConsumptionReport/{report_id}")
def get_usage_consumption_report(
    report_id: str, request: Request, tx: Tx
) -> tmfjson.TmfJSONResponse:
    fields = listing.retrieve_fields(request, ATTRIBUTES)
    with tx() as conn:
        row = fetch_one(
            conn,
            "SELECT body::text AS body FROM usage_consumption_report WHERE id = %s",
            (parse_id("usageConsumptionReport", report_id),),
        )
    if row is None:
        raise not_found("usageConsumptionReport", report_id)
    return tmfjson.TmfJSONResponse(listing.select_fields(tmfjson.loads(row["body"]), fields))

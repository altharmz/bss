"""TMF678 Customer Bill Management v5: customerBill and appliedCustomerBillingRate.

Only the billing run creates bills and ABRs (stage 3/4), so both lists are empty until
then. `charge_type` maps to the spec's appliedBillingRateType: recurring, oneTime (a
transfer fee, which has no product, so `product` is omitted) and penalty (an early end of a
commitment, docs/decisions/catalog.md#commitment-terms-2026-11-28-issue-430) ->
appliedBillingCharge, refund -> appliedBillingCredit.

A bill's state moves with its settlement (docs/archive/bill-lifecycle-design.md, section 6):
the run issues it (new -> validated -> sent), allocations make it partiallyPaid or
settled, and PATCH lets the operator put it on hold or release it - nothing else.
remainingAmount and appliedPayment come from the allocations.
"""

import base64
import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

import psycopg
from fastapi import APIRouter, Request, Response

from app.api import listing
from app.api.account import (
    CYCLE_BASE,
    CYCLE_ID,
    _customer_party,
    account_ref,
    cycle_specification_body,
)
from app.api.accounts import financial_ref
from app.api.common import (
    TmfModel,
    check_server_set,
    check_type,
    date_period,
    from_billing_date,
    money,
    not_null,
    operator_of,
    parse,
    parse_id,
    ref,
    take_server_set,
    to_billing_date,
    utc,
    without_nulls,
)
from app.api.deps import ClockDep, MergePatchBody, ReadTx, Tx
from app.api.errors import conflict, not_found
from app.api.inventory import product_href
from app.api.tmfjson import TmfJSONResponse
from app.billing import multi_line, settlement
from app.billing.adapter import settle_account
from app.billing.bill_pdf import bill_no
from app.config import settings
from app.repository import accounts, bill_documents, billing
from app.repository._sql import IS_NULL, NOT_NULL, Row, present, rows_by_id, select_page

BASE = "/tmf-api/customerBillManagement/v5"
router = APIRouter(prefix=BASE)
DOCUMENT_BASE = "/tmf-api/document/v5"
document_router = APIRouter(prefix=DOCUMENT_BASE)
DOCUMENT_TYPES = {"pdf": "billPdf", "snapshot": "billSnapshot"}
DOCUMENT_ATTRIBUTES = (
    "name",
    "description",
    "documentType",
    "status",
    "validFor",
    "attachment",
    "relatedEntity",
)

# TMF676 lives in app/api/payment.py, which imports this module for its paymentItem.
PAYMENT_BASE = "/tmf-api/payment/v4"

RATE_TYPE = {
    "recurring": "appliedBillingCharge",
    "oneTime": "appliedBillingCharge",
    "penalty": "appliedBillingCharge",
    "refund": "appliedBillingCredit",
}

BILL_ATTRIBUTES = (
    "billDate",
    "billingPeriod",
    "amountDue",
    "remainingAmount",
    "paymentDueDate",
    "appliedPayment",
    "billNo",
    "runType",
    "category",
    "state",
    "billingAccount",
    "lastUpdate",
    "billCycle",
    "nextBillDate",
    "taxExcludedAmount",
    "taxIncludedAmount",
    "taxItem",
    "billDocument",
    "financialAccount",
    "paymentMethod",
    "relatedParty",
)
# Every other attribute of the spec's CustomerBill: present, but not changed by a PATCH.
BILL_READ_ONLY = tuple(a for a in BILL_ATTRIBUTES if a != "state")

BillState = Literal["new", "onHold", "validated", "sent", "settled", "partiallyPaid"]


class BillPatch(TmfModel):
    state: BillState | None = None


RATE_ATTRIBUTES = (
    "name",
    "description",
    "characteristic",
    "date",
    "appliedBillingRateType",
    "taxExcludedAmount",
    "taxIncludedAmount",
    "appliedTax",
    "periodCoverage",
    "isBilled",
    "bill",
    "billingAccount",
    "product",
)


def bill_href(bill_id: Any) -> str:
    return f"{BASE}/customerBill/{bill_id}"


def payment_href(payment_id: Any) -> str:
    return f"{PAYMENT_BASE}/payment/{payment_id}"


def bill_body(conn: psycopg.Connection, row: Row) -> dict[str, Any]:
    return bill_bodies(conn, [row])[0]


def bill_bodies(conn: psycopg.Connection, rows: list[Row]) -> list[dict[str, Any]]:
    """Load each related entity once for the whole page, including single-bill reads."""
    account_rows = rows_by_id(conn, "billing_account", [row["billing_account_id"] for row in rows])
    financials = rows_by_id(
        conn,
        accounts.FINANCIAL,
        [
            row["financial_account_id"]
            for row in account_rows.values()
            if row["financial_account_id"]
        ],
    )
    customers = rows_by_id(conn, "customer", [row["customer_id"] for row in account_rows.values()])
    runs = rows_by_id(conn, "billing_run", [row["billing_run_id"] for row in rows])
    ids = [row["id"] for row in rows]
    allocated, payments = billing.bill_allocations_by_bill(conn, ids)
    taxes = billing.bill_taxes_by_bill(conn, ids)
    # page_bills reads PDF metadata with the bill; other rows look it up in one batch
    pdfs = {row["id"]: row for row in rows if "pdf_size" in row}
    pdfs |= bill_documents.metadata(conn, [i for i in ids if i not in pdfs])
    return [
        _bill_body(
            row,
            account_rows[row["billing_account_id"]],
            financials.get(account_rows[row["billing_account_id"]]["financial_account_id"]),
            customers[account_rows[row["billing_account_id"]]["customer_id"]],
            runs[row["billing_run_id"]],
            allocated[row["id"]],
            taxes[row["id"]],
            payments[row["id"]],
            pdfs.get(row["id"]),
        )
        for row in rows
    ]


def _bill_body(
    row: Row,
    account: Row,
    financial: Row | None,
    customer: Row,
    run: Row,
    allocated: Decimal,
    taxes: tuple[Decimal, list[Row]],
    payments: list[Row],
    pdf: Row | None,
) -> dict[str, Any]:
    currency = row["currency"]
    net, tax_lines = taxes
    return {
        "id": str(row["id"]),
        "href": bill_href(row["id"]),
        "billNo": bill_no(row["id"]),
        "billDate": from_billing_date(row["bill_date"]),
        "billingPeriod": date_period(row["bill_period"]),
        "paymentDueDate": from_billing_date(row["payment_due_date"]),
        "amountDue": money(row["amount_due"], currency),
        "taxExcludedAmount": money(net, currency),
        "taxIncludedAmount": money(row["amount_due"], currency),
        "taxItem": [
            {
                "taxCategory": t["category"],
                "taxRate": t["rate"],
                "taxAmount": money(t["amount"], currency),
                "@type": "TaxItem",
            }
            for t in tax_lines
        ],
        **cycle_link(run),
        # the bill's own period ends on the next cycle day, whatever the account says today
        "nextBillDate": from_billing_date(row["bill_period"].upper),
        "remainingAmount": money(billing.remaining_amount(row, allocated), currency),
        "appliedPayment": [
            {
                "appliedAmount": money(a["amount"], currency),
                "payment": ref("Payment", payment_href(a["payment_id"]), a["payment_id"]),
            }
            for a in payments
        ],
        "category": row["category"],
        "runType": row["run_type"],
        "billDocument": _bill_attachments(row, pdf),
        "state": row["state"],
        "billingAccount": account_ref(account),
        **({} if financial is None else {"financialAccount": financial_ref(financial)}),
        **(
            {"paymentMethod": account["details"]["defaultPaymentMethod"]}
            if "defaultPaymentMethod" in account["details"]
            else {}
        ),
        "relatedParty": [_customer_party(customer)],
        "lastUpdate": utc(row["updated_at"]),
        "@type": "CustomerBill",
    }


def _snapshot_attachment(row: Row) -> dict[str, Any]:
    raw = base64.b64decode(row["bill_document"])
    snapshot = json.loads(raw)
    fmt = snapshot.get("format", {}).get("name", "JSON detailed")
    return {
        "@type": "Attachment",
        "id": f"{row['id']}-snapshot",
        "name": f"{bill_no(row['id'])}.json",
        "description": f"Bill {bill_no(row['id'])}, {fmt}",
        "attachmentType": "bill",
        "mimeType": "application/json",
        "content": row["bill_document"],
        "size": {"amount": len(raw), "units": "bytes"},
        "validFor": {"startDateTime": utc(datetime.fromisoformat(snapshot["issuedAt"]))},
    }


def pdf_href(bill_id: Any) -> str:
    return f"{bill_href(bill_id)}/document.pdf"


def _pdf_attachment(bill_id: UUID, pdf: Row) -> dict[str, Any]:
    return {
        "@type": "Attachment",
        "id": f"{bill_id}-pdf",
        "name": f"{bill_no(bill_id)}.pdf",
        "description": f"Bill {bill_no(bill_id)}, PDF",
        "attachmentType": "bill",
        "mimeType": "application/pdf",
        "url": pdf_href(bill_id),
        "size": {"amount": pdf["pdf_size"], "units": "bytes"},
        "validFor": {"startDateTime": utc(pdf["pdf_rendered_at"])},
    }


def document_href(document_id: str) -> str:
    return f"{DOCUMENT_BASE}/document/{document_id}"


def _bill_attachments(row: Row, pdf: Row | None) -> list[dict[str, Any]]:
    attachments = []
    if row["bill_document"]:
        attachments.append(_snapshot_attachment(row))
    if pdf is not None and pdf["pdf_size"] is not None:
        attachments.append(_pdf_attachment(row["id"], pdf))
    return [attachment | {"href": document_href(attachment["id"])} for attachment in attachments]


def _document_key(document_id: str) -> tuple[UUID, str] | None:
    bill_id, _, suffix = document_id.rpartition("-")
    kind = DOCUMENT_TYPES.get(suffix)
    if kind is None:
        return None
    try:
        uid = UUID(bill_id)
    except ValueError:
        return None
    return (uid, kind) if str(uid) == bill_id else None


def _document_body(row: Row) -> dict[str, Any]:
    bill_id = row["id"]
    attachment = (
        _pdf_attachment(bill_id, row) if row["kind"] == "billPdf" else _snapshot_attachment(row)
    )
    return {
        "@type": "Document",
        "id": attachment["id"],
        "href": document_href(attachment["id"]),
        "name": attachment["name"],
        "description": attachment["description"],
        "documentType": row["kind"],
        "status": "published",
        "validFor": attachment["validFor"],
        "relatedEntity": {
            "@type": "RelatedEntity",
            "role": "bill",
            "entity": ref("CustomerBill", bill_href(bill_id), bill_id, ref_type="EntityRef"),
        },
        "attachment": [attachment],
    }


@document_router.get("/document")
def list_bill_documents(request: Request, tx: Tx) -> TmfJSONResponse:
    """List the immutable documents of issued bills (PDFs and JSON snapshots)."""
    query = listing.parse_list_query(
        request,
        filters={
            "id": ("document_id", listing.as_str),
            "documentType": ("kind", listing.as_str),
            "relatedEntity.id": ("bill_id", listing.as_uuid),
            "relatedEntity.entity.id": ("bill_id", listing.as_uuid),
        },
        attributes=DOCUMENT_ATTRIBUTES,
    )
    bill_id = query.where.get("bill_id")
    kind = query.where.get("kind")
    if "document_id" in query.where:
        key = _document_key(query.where["document_id"])
        if key is None:
            return listing.list_response([], False, query)
        document_bill, document_kind = key
        if bill_id not in (None, document_bill) or kind not in (None, document_kind):
            return listing.list_response([], False, query)
        bill_id, kind = key
    with tx() as conn:
        rows = bill_documents.page(
            conn, bill_id=bill_id, kind=kind, offset=query.offset, limit=query.limit
        )
    rows, more = listing.split_page(rows, query.limit)
    return listing.list_response([_document_body(row) for row in rows], more, query)


@document_router.get("/document/{document_id}")
def get_bill_document(document_id: str, request: Request, tx: Tx) -> TmfJSONResponse:
    """Read an issued bill document, including its inline snapshot or PDF URL."""
    fields = listing.retrieve_fields(request, DOCUMENT_ATTRIBUTES)
    key = _document_key(document_id)
    if key is None:
        raise not_found("document", document_id)
    bill_id, kind = key
    with tx() as conn:
        rows = bill_documents.page(conn, bill_id=bill_id, kind=kind, offset=0, limit=1)
    if not rows:
        raise not_found("document", document_id)
    return TmfJSONResponse(listing.select_fields(_document_body(rows[0]), fields))


def rate_body(conn: psycopg.Connection, row: Row) -> dict[str, Any]:
    return rate_bodies(conn, [row])[0]


def rate_bodies(conn: psycopg.Connection, rows: list[Row]) -> list[dict[str, Any]]:
    account_rows = rows_by_id(conn, "billing_account", [row["billing_account_id"] for row in rows])
    offerings = rows_by_id(
        conn,
        "product_offering",
        [row["product_offering_id"] for row in rows if row["product_offering_id"]],
    )
    percents = rows_by_id(
        conn,
        "product_offering_price",
        [row["percent_discount_price_id"] for row in rows if row.get("percent_discount_price_id")],
    )
    rows = [
        row
        | {
            "percent_discount_percentage": percents[row["percent_discount_price_id"]][
                "alteration_percentage"
            ]
        }
        if row.get("percent_discount_price_id")
        else row
        for row in rows
    ]
    return [
        _rate_body(
            row,
            account_rows[row["billing_account_id"]],
            offerings[row["product_offering_id"]]
            if row["product_offering_id"]
            else {"name": billing.FEE_NAME},
        )
        for row in rows
    ]


def _rate_body(row: Row, account: Row, offering: Row) -> dict[str, Any]:
    name = row["charge_name"] or offering["name"]  # a product fee is shown under its price
    bill_id = row["customer_bill_id"]
    period = row["period"]
    covered = f"{name}, {period.lower} - {period.upper - timedelta(days=1)}"
    description = f"refund of {covered}" if row["charge_type"] == "refund" else covered
    if row["charge_type"] == "penalty":
        description = f"early termination of {name}, ended on {period.lower}"
    # TMF678 has no price alteration on a rate: the discounts are named in the description
    notes = multi_line.charge_notes(row)
    prices = [row.get("percent_discount_price_id"), row.get("discount_price_id")]
    for text, price_id in zip(notes, [p for p in prices if p is not None], strict=True):
        description += f"; {text} (productOfferingPrice {price_id})"
    href = f"{BASE}/appliedCustomerBillingRate/{row['id']}"
    return without_nulls(
        {
            "id": str(row["id"]),
            "href": href,
            "name": name,
            "description": description,
            "characteristic": [],  # billing sets none
            "date": utc(row["applied_at"]),
            "appliedBillingRateType": RATE_TYPE[row["charge_type"]],
            "taxExcludedAmount": money(row["amount"], row["currency"]),
            "taxIncludedAmount": money(billing.abr_total(row), row["currency"]),
            "appliedTax": [
                {
                    # no TMF678 resource of its own: the href is the rate's, the fragment the
                    # line's id (docs/decisions/taxes.md, "Tax line identity")
                    "id": (tax_id := billing.applied_tax_id(row["id"], i)),
                    "href": f"{href}#appliedTax/{tax_id}",
                    "taxCategory": t.category,
                    "taxRate": t.rate,
                    "taxAmount": money(t.amount, row["currency"]),
                    "@type": "AppliedBillingTaxRate",
                }
                | ({"jurisdiction": t.jurisdiction} if t.jurisdiction else {})
                for i, t in enumerate(billing.applied_taxes(row))
            ],
            "periodCoverage": date_period(row["period"]),
            "isBilled": bill_id is not None,
            "bill": ref("CustomerBill", bill_href(bill_id), bill_id, bill_no(bill_id))
            if bill_id
            else None,
            "billingAccount": account_ref(account),
            "product": ref(
                "Product", product_href(row["product_id"]), row["product_id"], offering["name"]
            )
            if row["product_id"]
            else None,
            "@type": "AppliedCustomerBillingRate",
        }
    )


def _is_billed(raw: str) -> object:
    return NOT_NULL if listing.as_bool(raw) else IS_NULL


@router.get("/customerBill")
def list_bills(request: Request, tx: ReadTx) -> TmfJSONResponse:
    query = listing.parse_list_query(
        request,
        filters={
            "billingAccount.id": ("billing_account_id", listing.as_uuid),
            "state": ("state", listing.as_str),
        },
        attributes=BILL_ATTRIBUTES,
    )
    with tx() as conn:
        rows, more = billing.page_bills(
            conn, where=query.where, offset=query.offset, limit=query.limit
        )
        items = bill_bodies(conn, rows)
    return listing.list_response(items, more, query)


@router.get("/customerBill/{bill_id}")
def get_bill(bill_id: str, request: Request, tx: ReadTx) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, BILL_ATTRIBUTES)
    with tx() as conn:
        row = billing.get_bill(conn, parse_id("customerBill", bill_id))
        if row is None:
            raise not_found("customerBill", bill_id)
        body = bill_body(conn, row)
    return TmfJSONResponse(listing.select_fields(body, fields))


@router.get("/customerBill/{bill_id}/document.pdf")
def get_bill_pdf(bill_id: str, tx: Tx) -> Response:
    """The PDF the run rendered when it issued the bill (its billDocument `url`). A bill
    issued before PDFs existed has none: 404, like a bill that does not exist."""
    with tx() as conn:
        uid = parse_id("customerBill", bill_id)
        if billing.get_bill(conn, uid) is None:
            raise not_found("customerBill", bill_id)
        content = bill_documents.pdf(conn, uid)
    if content is None:
        raise not_found("customerBill document", bill_id)
    return Response(
        content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{bill_no(uid)}.pdf"'},
    )


@router.patch("/customerBill/{bill_id}")
def patch_bill(
    bill_id: str, body: MergePatchBody, request: Request, tx: Tx, clock: ClockDep
) -> TmfJSONResponse:
    """Hold or release a bill (design 6.2): `onHold` from sent or partiallyPaid; from
    onHold only the state its allocations imply (sent if nothing was paid, else
    partiallyPaid). Repeating the current state is a 200 no-op; anything else is a 409
    with the reason. A release settles the account: credit may have waited for the bill."""
    fields = listing.retrieve_fields(request, BILL_ATTRIBUTES)
    check_type(body, "CustomerBill")
    # every attribute but state is the billing run's: repeated, never changed
    server_set = take_server_set(body, BILL_READ_ONLY)
    data = parse(BillPatch, body)
    not_null(data, "state")
    with tx() as conn:
        uid = parse_id("customerBill", bill_id)
        row = billing.get_bill(conn, uid)
        if row is None:
            raise not_found("customerBill", bill_id)
        check_server_set(server_set, bill_body(conn, row))
        if data.state is None:
            return TmfJSONResponse(listing.select_fields(bill_body(conn, row), fields))
        account = billing.load_account(conn, row["billing_account_id"])  # lock order
        row = billing.lock_bill(conn, uid)
        assert row is not None
        current = settlement.Bill(
            id=row["id"],
            bill_date=row["bill_date"],
            amount_due=row["amount_due"],
            state=row["state"],
            allocated=billing.bill_allocated(conn, uid),
        )
        try:
            change = settlement.operator_change(current, data.state)
        except settlement.TransitionRefused as exc:
            raise conflict(str(exc)) from None
        if change is not None:
            now = clock.now()
            billing.write_settlement(
                conn,
                account,
                settlement.Settlement((), (change,)),
                now=now,
                cause="operator",
                operator=operator_of(request),
            )
            if change.from_state == "onHold":
                settle_account(conn, account, now=now, cause="payment")
        patched = bill_body(conn, present(billing.get_bill(conn, uid), "bill"))
    return TmfJSONResponse(listing.select_fields(patched, fields))


CYCLE_ATTRIBUTES = (
    "name",
    "billingDate",
    "billingPeriod",
    "description",
    "validFor",
    "chargeDate",
    "creditDate",
    "mailingDate",
    "paymentDueDate",
    "BillCycleSpecification",
)


def cycle_href(cycle_id: Any) -> str:
    return f"{BASE}/billCycle/{cycle_id}"


def _cycle_name(day: Any) -> str:
    return f"Daily billing {day}"


def cycle_ref(run: Row) -> dict[str, Any]:
    return ref("BillCycle", cycle_href(run["id"]), run["id"], _cycle_name(run["run_date"]))


def cycle_link(run: Row) -> dict[str, Any]:
    """Command documents have no daily bill cycle to link to."""
    return {"billCycle": cycle_ref(run)} if run["kind"] == "daily" else {}


def cycle_body(conn: psycopg.Connection, row: Row) -> dict[str, Any]:
    return cycle_bodies(conn, [row])[0]


def cycle_bodies(conn: psycopg.Connection, rows: list[Row]) -> list[dict[str, Any]]:
    due_dates = billing.run_payment_due_dates(conn, [row["id"] for row in rows])
    return [_cycle_body(row, due_dates.get(row["id"])) for row in rows]


def _cycle_body(row: Row, due_date: date | None) -> dict[str, Any]:
    """A run charges, issues its bills and applies credit on its own date; its bills are
    due `BILL_PAYMENT_TERM_DAYS` later (the term they were issued with). Every run applies
    the one monthly policy, whatever an account's named specification calls it."""
    day = row["run_date"]
    on = from_billing_date(day)
    policy = cycle_specification_body()
    due = due_date or day + timedelta(days=settings.bill_payment_term_days)
    return {
        "id": str(row["id"]),
        "href": cycle_href(row["id"]),
        "@type": "BillCycle",
        "name": _cycle_name(day),
        "billingDate": on,
        "billingPeriod": day.isoformat(),
        "chargeDate": on,
        "creditDate": on,
        "mailingDate": on,
        "paymentDueDate": from_billing_date(due),
        "BillCycleSpecification": {
            **ref(
                "BillingCycleSpecification",
                f"{CYCLE_BASE}/{CYCLE_ID}",
                CYCLE_ID,
                policy["name"],
                ref_type="BillCycleSpecificationRef",
            ),
            "description": policy["description"],
        },
        "description": (
            "Daily billing run; account billing periods are carried by individual bills."
        ),
        "validFor": {
            "startDateTime": on,
            "endDateTime": from_billing_date(day + timedelta(days=1)),
        },
    }


def _billing_date(raw: str):
    value = datetime.fromisoformat(raw)
    if value.tzinfo is None:
        raise ValueError("billingDate needs an offset")
    return to_billing_date(value)


@router.get("/billCycle")
def list_bill_cycles(request: Request, tx: Tx) -> TmfJSONResponse:
    query = listing.parse_list_query(
        request,
        filters={"billingDate": ("run_date", _billing_date)},
        attributes=CYCLE_ATTRIBUTES,
    )
    with tx() as conn:
        rows, more = select_page(
            conn,
            "billing_run",
            where={**query.where, "kind": "daily"},
            offset=query.offset,
            limit=query.limit,
        )
        items = cycle_bodies(conn, rows)
    return listing.list_response(items, more, query)


@router.get("/billCycle/{cycle_id}")
def get_bill_cycle(cycle_id: str, request: Request, tx: Tx) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, CYCLE_ATTRIBUTES)
    with tx() as conn:
        row = billing.get_daily_run_by_id(conn, parse_id("billCycle", cycle_id))
        if row is None:
            raise not_found("billCycle", cycle_id)
        body = cycle_body(conn, row)
    return TmfJSONResponse(listing.select_fields(body, fields))


@router.get("/appliedCustomerBillingRate")
def list_rates(request: Request, tx: Tx) -> TmfJSONResponse:
    query = listing.parse_list_query(
        request,
        filters={
            "billingAccount.id": ("billing_account_id", listing.as_uuid),
            "product.id": ("product_id", listing.as_uuid),
            "bill.id": ("customer_bill_id", listing.as_uuid),
            "isBilled": ("customer_bill_id", _is_billed),
        },
        attributes=RATE_ATTRIBUTES,
    )
    with tx() as conn:
        rows, more = billing.page_abrs(
            conn, where=query.where, offset=query.offset, limit=query.limit
        )
        items = rate_bodies(conn, rows)
    return listing.list_response(items, more, query)


@router.get("/appliedCustomerBillingRate/{rate_id}")
def get_rate(rate_id: str, request: Request, tx: Tx) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, RATE_ATTRIBUTES)
    with tx() as conn:
        row = billing.get_abr(conn, parse_id("appliedCustomerBillingRate", rate_id))
        if row is None:
            raise not_found("appliedCustomerBillingRate", rate_id)
        body = rate_body(conn, row)
    return TmfJSONResponse(listing.select_fields(body, fields))

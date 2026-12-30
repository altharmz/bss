"""Versioned BSS operations for clients of the TMF APIs."""

import re

from fastapi import APIRouter, Depends, Request

from app.api.common import money, parse, parse_id
from app.api.deps import ClockDep, JsonBody, MergePatchBody, Tx
from app.api.errors import TmfError, bad_request, conflict, not_found, unprocessable
from app.api.guards import audit_selfcare_write
from app.api.listing import no_query, page_response, parse_page
from app.api.tmfjson import TmfJSONResponse
from app.auth import require_selfcare
from app.config import settings
from app.internal import accounts as views
from app.internal import payments
from app.repository import billing, catalog, numbers
from app.repository import payment_commands as commands
from app.repository._sql import Row
from app.selfcare_principal import BSS_ACCOUNT, NUMBER_OWNER

router = APIRouter(prefix=BSS_ACCOUNT, dependencies=[Depends(require_selfcare)])
lookup = APIRouter(dependencies=[Depends(require_selfcare)])
MSISDN = re.compile(r"[1-9][0-9]{7,14}")


@lookup.get(NUMBER_OWNER)
def get_bss_number_owner(request: Request, tx: Tx, clock: ClockDep) -> TmfJSONResponse:
    """The customer whose live line holds the number: sign-in by phone number (#732). The
    same 404 for a number that is unknown, free, or on an ended line."""
    if [name for name, _ in request.query_params.multi_items()] != ["msisdn"]:
        raise bad_request("the query is msisdn=<number>")
    msisdn = request.query_params["msisdn"]
    if not MSISDN.fullmatch(msisdn):
        raise bad_request("msisdn must be E.164 digits without formatting")
    with tx() as conn:
        owner = numbers.owner(conn, msisdn, clock.today())
    if owner is None:
        raise TmfError(404, "no customer has this number on a live line")
    return TmfJSONResponse({"customer": {"id": str(owner)}})


def _card_topup_body(account_id: str, row: Row) -> dict:
    return {
        "id": str(row["id"]),
        "href": f"{BSS_ACCOUNT.format(account_id=account_id)}/cardTopup/{row['id']}",
        "state": row["state"],
        "amount": money(row["amount"], row["currency"]),
        "paymentMethod": {"id": str(row["payment_method_id"])},
        "declineReason": row["decline_reason"],
    }


@router.post("/cardTopup", status_code=202)
def create_bss_card_topup(
    account_id: str, body: JsonBody, request: Request, tx: Tx, clock: ClockDep
) -> TmfJSONResponse:
    no_query(request)
    data = parse(payments.CardTopup, body)
    method_id = None if data.payment_method is None else data.payment_method.id
    now = clock.now()
    with tx() as conn:
        account = payments.get_account(conn, account_id, lock=True)
        row, created = payments.queue_card_topup(
            conn, account, data.amount, method_id, data.idempotency_key, now
        )
        if created:
            audit_selfcare_write(
                conn, request, str(row["id"]), now,
                customer_id=account["customer_id"], billing_account_id=account["id"],
            )  # fmt: skip
    result = _card_topup_body(str(account["id"]), row)
    return TmfJSONResponse(
        result, status_code=202 if created else 200, headers={"Location": result["href"]}
    )


@router.get("/cardTopup/{command_id}")
def get_bss_card_topup(
    account_id: str, command_id: str, request: Request, tx: Tx
) -> TmfJSONResponse:
    no_query(request)
    account_uid = parse_id("billingAccount", account_id)
    with tx() as conn:
        row = commands.get(conn, parse_id("cardTopup", command_id))
    if row is None or row["billing_account_id"] != account_uid or row["purpose"] != "topup":
        raise not_found("cardTopup", command_id)
    return TmfJSONResponse(_card_topup_body(str(account_uid), row))


@router.get("/autoTopup")
def get_bss_auto_topup(account_id: str, request: Request, tx: Tx) -> TmfJSONResponse:
    no_query(request)
    with tx() as conn:
        account = payments.get_account(conn, account_id)
        if account["rating_type"] != "prepaid":
            raise conflict("auto top-up is for prepaid accounts only")
        return TmfJSONResponse(payments.auto_body(conn, account))


@router.patch("/autoTopup")
def patch_bss_auto_topup(
    account_id: str, body: MergePatchBody, request: Request, tx: Tx, clock: ClockDep
) -> TmfJSONResponse:
    no_query(request)
    data = parse(payments.AutoTopup, body)
    now = clock.now()
    with tx() as conn:
        account = payments.get_account(conn, account_id, lock=True)
        payments.set_auto_topup(conn, account, data, now)
        audit_selfcare_write(
            conn, request, str(account["id"]), now,
            customer_id=account["customer_id"], billing_account_id=account["id"],
        )  # fmt: skip
        return TmfJSONResponse(payments.auto_body(conn, payments.get_account(conn, account_id)))


@router.get("/firstCharge")
def get_bss_first_charge(
    account_id: str, request: Request, tx: Tx, clock: ClockDep
) -> TmfJSONResponse:
    _, offering_id, start = views.first_charge_inputs(request)
    with tx() as conn:
        account = payments.get_account(conn, account_id)
        if account["rating_type"] != "prepaid":
            raise conflict("this first-charge quote is for prepaid accounts only")
        offering = catalog.get_product_offering(conn, offering_id)
        if offering is None:
            raise unprocessable(f"productOffering {offering_id} does not exist")
        result = views.quote(conn, account, offering, start, clock.today())
    return TmfJSONResponse(
        {
            key: result[key]
            for key in (
                "billingAccount",
                "productOffering",
                "startDate",
                "period",
                "amount",
                "available",
                "shortfall",
            )
        }  # fmt: skip
    )


@router.get("/transactions")
def list_bss_transactions(account_id: str, request: Request, tx: Tx) -> TmfJSONResponse:
    offset, limit = parse_page(request)
    with tx() as conn:
        account = payments.get_account(conn, account_id)
        rows, more = billing.page_account_transactions(
            conn, account["id"], tz=settings.billing_tz, offset=offset, limit=limit
        )
    items = [
        {"id": str(row["id"]), **views.transaction_body(row, account["currency"])} for row in rows
    ]
    return page_response(request, items, more, offset, limit)

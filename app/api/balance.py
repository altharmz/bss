"""TMF654 v4 prepaid balances: bucket and accumulatedBalance reads. docs/decisions/prepaid.md.

A bucket is a view of the prepaid account's funding ledger, one per account and
currency: `remainingValue` is spendable L - H (unclamped, so a debt shows), and
`reservedValue` is the outstanding holds H. The account's TMF666 `currentBalance` is L.
The accumulatedBalance totals the account's buckets (one today). Balance actions
(top-up, adjustment, reservation, transfer, history) follow in later slices.
"""

from itertools import islice
from typing import Any

from fastapi import APIRouter, Request

from app.api import allowance_buckets, listing
from app.api.account import account_href
from app.api.common import CENT, parse_id, ref, utc, without_nulls
from app.api.customer import customer_href
from app.api.deps import ClockDep, ReadTx, Tx
from app.api.errors import not_found
from app.api.inventory import product_href
from app.api.resource_inventory import BASE as RESOURCE_BASE
from app.api.tmfjson import TmfJSONResponse
from app.billing import bucket_keys
from app.repository import buckets as repo
from app.repository._sql import Row

API = "TMF654"
BASE = bucket_keys.BASE
router = APIRouter(prefix=BASE)
# requestedDate and confirmationDate are timestamps of a specific deduction.
# Both bucket kinds present balances aggregated across operations.
BUCKET_ATTRIBUTES = (
    "name",
    "description",
    "isShared",
    "remainingValueName",
    "logicalResource",
    "partyAccount",
    "product",
    "relatedParty",
    "remainingValue",
    "reservedValue",
    "status",
    "usageType",
    "validFor",
)
ACCUMULATED_ATTRIBUTES = (
    "name",
    "description",
    "bucket",
    "logicalResource",
    "partyAccount",
    "product",
    "relatedParty",
    "totalBalance",
)


def quantity(amount, units: str) -> dict[str, Any]:
    return {"amount": amount.quantize(CENT), "units": units}


def customer_party(customer_id, customer_name: str) -> list[dict[str, Any]]:
    return [
        ref(
            "Customer",
            customer_href(customer_id),
            customer_id,
            customer_name,
            ref_type="RelatedParty",
        )
        | {"role": "customer"}
    ]


def bucket_name(account_name: str, currency: str) -> str:
    return f"{account_name} {currency}"


def _bodies(conn, rows, today, render):
    if not rows:
        return []
    ids = [row["billing_account_id"] for row in rows]
    figures = repo.figures(conn, ids)
    products: dict[Any, list[Row]] = {uid: [] for uid in ids}
    live = repo.live_products_of(conn, ids, today)
    for product in live:
        products[product["billing_account_id"]].append(product)
    numbers = {n["product_id"]: n for n in repo.numbers(conn, [p["id"] for p in live], today)}
    bodies = []
    for row in rows:
        uid = row["billing_account_id"]
        lines = products[uid]
        assigned = [numbers[p["id"]] for p in lines if p["id"] in numbers]
        bodies.append(render(row, _owner(row, figures[uid], lines, assigned)))
    return bodies


def _owner(row, figures, products, numbers) -> dict[str, Any]:
    return {
        "remaining": figures["ledger"] - figures["reserved"],
        "reserved": figures["reserved"],
        "numbers": [
            ref(
                "LogicalResource",
                f"{RESOURCE_BASE}/resource/{n['id']}",
                n["id"],
                n["name"],
                ref_type="LogicalResourceRef",
            )
            for n in sorted(numbers, key=lambda n: n["name"])
        ],
        "partyAccount": ref(
            "BillingAccount",
            account_href(row["billing_account_id"]),
            row["billing_account_id"],
            row["account_name"],
            ref_type="PartyAccountRef",
        )
        | without_nulls(
            {"description": row["account_description"], "status": row["account_state"]}
        ),
        "product": [
            ref("Product", product_href(p["id"]), p["id"], p["name"], ref_type="ProductRef")
            for p in products
        ],
        "relatedParty": customer_party(row["customer_id"], row["customer_name"]),
    }


def bucket_href(bucket_id: Any) -> str:
    return f"{BASE}/bucket/{bucket_id}"


def bucket_body(row: Row, owner: dict[str, Any]) -> dict[str, Any]:
    currency = row["currency"]
    remaining = quantity(owner["remaining"], currency)
    return {
        "id": str(row["id"]),
        "href": bucket_href(row["id"]),
        "@type": "Bucket",
        "name": bucket_name(row["account_name"], currency),
        "description": f"Prepaid {currency} balance of billing account {row['account_name']}",
        "usageType": row["usage_type"],
        "status": row["status"],
        "isShared": len(owner["numbers"]) > 1,
        "remainingValue": remaining,
        "remainingValueName": f"{remaining['amount']} {currency}",
        "reservedValue": quantity(owner["reserved"], currency),
        "validFor": {"startDateTime": utc(row["created_at"])},
        "partyAccount": owner["partyAccount"],
        "relatedParty": owner["relatedParty"],
        "product": owner["product"],
        "logicalResource": owner["numbers"],
    }


def accumulated_body(row: Row, owner: dict[str, Any]) -> dict[str, Any]:
    currency = row["currency"]
    body = {
        "id": str(row["accumulated_balance_id"]),
        "href": f"{BASE}/accumulatedBalance/{row['accumulated_balance_id']}",
        "@type": "AccumulatedBalance",
        "name": f"{row['account_name']} {currency}",
        "description": f"Total prepaid {currency} balance of billing account {row['account_name']}",
        "bucket": [
            ref(
                "Bucket",
                bucket_href(row["id"]),
                row["id"],
                bucket_name(row["account_name"], currency),
                ref_type="BucketRef",
            )
        ],
        "totalBalance": quantity(owner["remaining"], currency),
        "partyAccount": owner["partyAccount"],
        "relatedParty": owner["relatedParty"],
        "product": owner["product"],
    }
    # A single reference in v4: only when the buckets fund exactly one number.
    if len(owner["numbers"]) == 1:
        body["logicalResource"] = owner["numbers"][0]
    return body


FILTERS = {
    "id": ("id", listing.as_uuid),
    "status": ("status", listing.as_str),
    "usageType": ("usage_type", listing.as_str),
    "partyAccount.id": ("billing_account_id", listing.as_uuid),
}


@router.get("/bucket")
def list_buckets(request: Request, tx: ReadTx, clock: ClockDep) -> TmfJSONResponse:
    query = listing.parse_list_query(request, filters=FILTERS, attributes=BUCKET_ATTRIBUTES)
    today = clock.today()
    with tx() as conn:
        rows, more = repo.page(conn, query.where, query.offset, query.limit)
        bodies = _bodies(conn, rows, today, bucket_body)
        kind = query.where.get("usage_type")
        if (
            kind in (None, "data", "voice", "sms")
            and query.where.get("status", "active") == "active"
        ):
            account = query.where.get("billing_account_id")
            if "id" in query.where:  # one derived bucket at most: its account from its key
                owner = repo.key_account(conn, query.where["id"], today)
                account = owner if account in (None, owner) else None
                derived = (
                    iter(())
                    if account is None
                    else allowance_buckets.current(conn, today, BASE, account)
                )
            else:
                derived = allowance_buckets.current(
                    conn, today, BASE, account, first_page_only=more
                )
            matches = (
                body
                for body in derived
                if (kind is None or kind == body["usageType"])
                and ("id" not in query.where or str(query.where["id"]) == body["id"])
            )
            # Monetary rows precede allowances. Recover the remaining offset if the
            # requested page starts after the final monetary bucket.
            skip = 0
            if query.offset and not rows:
                skip = (
                    query.offset
                    if kind
                    else repo.offset_after_monetary(conn, query.where, query.offset)
                )
            take = query.limit + 1 - len(bodies)
            bodies.extend(islice(matches, skip, min(skip + take, 2**63 - 1)))
            bodies, extra = listing.split_page(bodies, query.limit)
            more = more or extra
    return listing.list_response(bodies, more, query)


@router.get("/bucket/{bucket_id}")
def get_bucket(bucket_id: str, request: Request, tx: ReadTx, clock: ClockDep) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, BUCKET_ATTRIBUTES)
    with tx() as conn:
        uid = parse_id("bucket", bucket_id)
        row = repo.get(conn, "id", uid)
        if row is None:
            # a derived allowance bucket: its account from one key lookup (#714), else 404
            today = clock.today()
            account = repo.key_account(conn, uid, today) if uid.version == 5 else None
            body = (
                None
                if account is None
                else next(
                    (
                        b
                        for b in allowance_buckets.current(conn, today, BASE, account)
                        if b["id"] == str(uid)
                    ),
                    None,
                )
            )
            if body is None:
                raise not_found("bucket", bucket_id)
        else:
            body = _bodies(conn, [row], clock.today(), bucket_body)[0]
    return TmfJSONResponse(listing.select_fields(body, fields))


@router.get("/accumulatedBalance")
def list_accumulated_balances(request: Request, tx: Tx, clock: ClockDep) -> TmfJSONResponse:
    query = listing.parse_list_query(
        request,
        filters={
            "id": ("accumulated_balance_id", listing.as_uuid),
            "partyAccount.id": ("billing_account_id", listing.as_uuid),
        },
        attributes=ACCUMULATED_ATTRIBUTES,
    )
    today = clock.today()
    with tx() as conn:
        rows, more = repo.page(conn, query.where, query.offset, query.limit)
        bodies = _bodies(conn, rows, today, accumulated_body)
    return listing.list_response(bodies, more, query)


@router.get("/accumulatedBalance/{balance_id}")
def get_accumulated_balance(
    balance_id: str, request: Request, tx: Tx, clock: ClockDep
) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, ACCUMULATED_ATTRIBUTES)
    with tx() as conn:
        uid = parse_id("accumulatedBalance", balance_id)
        row = repo.get(conn, "accumulated_balance_id", uid)
        if row is None:
            raise not_found("accumulatedBalance", balance_id)
        body = _bodies(conn, [row], clock.today(), accumulated_body)[0]
    return TmfJSONResponse(listing.select_fields(body, fields))

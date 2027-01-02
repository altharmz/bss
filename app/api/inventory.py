"""TMF637 Product Inventory v5: product. Products are created, changed (offering,
status) and terminated only by product orders (TMF622), and each product points back at
the order items that did it.

The writes keep that rule by placing the order themselves, in the same transaction
(docs/decisions/tmf-api.md#product-writes-through-orders-2026-10-17): POST /product an
add order (and a delete order, with terminationDate), PATCH terminationDate a delete
order with that date, PATCH productOffering / status a modify order effective today,
DELETE a delete order effective today. An order that would be rejected is a 409 naming
its reasons, and nothing is stored. DELETE ends the product; it stays readable as
billing history.

A POST without billingAccount or productOffering records an inventory-only product
(inventory_product, never billed) instead; the PATCH that supplies both places its add
order (docs/decisions/tmf-api.md#inventory-only-products-2026-12-01-issue-547).

A product's name (default: its offering's name at creation) and its descriptive
attributes (`DOCUMENTS`: stored as sent, checked against the spec) are its own: they
neither create nor end it, so PATCH changes them directly
(docs/decisions/tmf-api.md#the-last-gaps-2026-10-18)."""

from datetime import date, timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID
from zoneinfo import ZoneInfo

import psycopg
from fastapi import APIRouter, Request, Response
from pydantic import AwareDatetime, Field
from pydantic.alias_generators import to_camel

from app.api import listing
from app.api.account import account_ref, check_rated
from app.api.catalog import OfferingRef, check_version, offering_ref, specification_ref
from app.api.common import (
    DocumentsModel,
    RatedBillingAccountRef,
    check_server_set,
    check_type,
    claim_id,
    created,
    documents_model,
    from_billing_date,
    merge_documents,
    meta_body,
    meta_columns,
    parse_documented,
    parse_id,
    ref,
    take_id,
    take_server_set,
    to_billing_date,
    utc,
    with_meta,
    without_nulls,
)
from app.api.deps import ClockDep, JsonBody, MergePatchBody, ReadTx, Tx
from app.api.errors import bad_request, conflict, not_found, problems_error, unprocessable
from app.api.prices import alterations, monthly_price, tax_on, total_rate
from app.api.service_inventory import service_ref
from app.api.tmfjson import TmfJSONResponse
from app.billing import entitlement
from app.billing.core import cycle_period, product_charge_period
from app.billing.model import MissingPrice, OfferingChange
from app.config import settings
from app.events import emit
from app.network import device, e911, profile
from app.ordering import bundles
from app.ordering import numbers as number_orders
from app.ordering.network import offering_profile
from app.ordering.process import ItemRequest, OrderRefused, OrderRequest, place_order
from app.repository import billing, catalog, orders, parties, products, services
from app.repository._sql import Row, fetch_all, present, rows_by_id, rows_grouped_by

API = "TMF637"
BASE = "/tmf-api/productInventory/v5"
ORDERING_BASE = "/tmf-api/productOrderingManagement/v5"
router = APIRouter(prefix=BASE)

# Documents to us: stored as sent in product.details, checked against the spec.
DOCUMENTS = (
    "description",
    "isBundle",
    "isCustomerVisible",
    "productSerialNumber",
    "agreementItem",
    "intent",
    "place",
    "product",
    "productCharacteristic",
    "productRelationship",
    "productTerm",
    "realizingResource",
    "realizingService",
)
ATTRIBUTES = (
    "name",
    "status",
    "startDate",
    "terminationDate",
    "creationDate",
    "billingAccount",
    "productOffering",
    "productOrderItem",
    "productPrice",
    "productSpecification",
    "relatedParty",
    "orderDate",
    *DOCUMENTS,
)


def product_href(product_id: Any) -> str:
    return f"{BASE}/product/{product_id}"


def order_href(order_id: Any) -> str:
    return f"{ORDERING_BASE}/productOrder/{order_id}"


# RelatedOrderItem.role per item action: what the item did to the product
ROLES = {"add": "creation", "modify": "modification", "delete": "termination"}


def _related_order_item(item: Row) -> dict[str, Any]:
    return {
        "orderId": str(item["product_order_id"]),
        "orderHref": order_href(item["product_order_id"]),
        "orderItemId": item["item_id"],
        "orderItemAction": item["action"],
        "role": ROLES[item["action"]],
        "@type": "RelatedOrderItem",
        "@referredType": "ProductOrder",
    }


def _with_device(details: dict[str, Any], current: Row | None) -> dict[str, Any]:
    """The line's device as characteristics derived from product_device (never from what
    an order sent): imei, deviceCompatibility and, for a warning, deviceReasons."""
    derived = (device.CHARACTERISTIC, device.COMPATIBILITY, device.REASONS)
    kept = [c for c in details.get("productCharacteristic") or [] if c.get("name") not in derived]
    if current is not None:
        values = [
            (device.CHARACTERISTIC, current["imei"]),
            (device.COMPATIBILITY, current["compatibility"]),
            *([(device.REASONS, "; ".join(current["reasons"]))] if current["reasons"] else []),
        ]
        kept += [{"name": n, "value": v, "@type": "StringCharacteristic"} for n, v in values]
    if kept:
        return {**details, "productCharacteristic": kept}
    return {k: v for k, v in details.items() if k != "productCharacteristic"}


PAID_THROUGH = "paidThrough"


def _with_paid_through(details: dict[str, Any], paid: date | None) -> dict[str, Any]:
    """A prepaid product's paid period end (exclusive, as terminationDate) as a characteristic
    derived from its funded intervals, never from what was sent; none when nothing is paid
    (docs/decisions/prepaid.md#paid-through-on-tmf637-2026-11-30-issue-530)."""
    kept = [c for c in details.get("productCharacteristic") or [] if c.get("name") != PAID_THROUGH]
    if paid is not None:
        value = from_billing_date(paid)  # serialized as terminationDate is
        kept.append({"name": PAID_THROUGH, "value": value, "@type": "StringCharacteristic"})
    if kept:
        return {**details, "productCharacteristic": kept}
    return {k: v for k, v in details.items() if k != "productCharacteristic"}


def product_bodies(conn: psycopg.Connection, rows: list[Row], today: date) -> list[dict[str, Any]]:
    """The bodies of a page of products and inventory-only products, in its order."""
    inventory = [r for r in rows if products.is_inventory_only(r)]
    if not inventory:
        return _billable_bodies(conn, rows, today)
    billable = [r for r in rows if not products.is_inventory_only(r)]
    bodies = {
        b["id"]: b
        for b in (*_billable_bodies(conn, billable, today), *inventory_bodies(conn, inventory))
    }
    return [bodies[str(r["id"])] for r in rows]


def inventory_bodies(conn: psycopg.Connection, rows: list[Row]) -> list[dict[str, Any]]:
    """Inventory-only products (#547): what was recorded, with no order, price or
    lifecycle (status is always created)."""
    accounts = rows_by_id(
        conn, "billing_account", [r["billing_account_id"] for r in rows if r["billing_account_id"]]
    )
    offerings = rows_by_id(
        conn,
        "product_offering",
        [r["product_offering_id"] for r in rows if r["product_offering_id"]],
    )
    specifications = rows_by_id(
        conn,
        "product_specification",
        [
            o["product_specification_id"]
            for o in offerings.values()
            if o["product_specification_id"] is not None
        ],
    )
    customers = rows_by_id(conn, "customer", [a["customer_id"] for a in accounts.values()])
    bodies = []
    for row in rows:
        account = accounts.get(row["billing_account_id"])
        offering = offerings.get(row["product_offering_id"])
        specification = (
            specifications.get(offering["product_specification_id"]) if offering else None
        )
        customer = customers[account["customer_id"]] if account else None
        body = {
            "id": str(row["id"]),
            "href": product_href(row["id"]),
            "name": row["name"],
            "status": row["status"],
            **row["details"],
            "creationDate": utc(row["creation_date"]),
            "startDate": from_billing_date(row["start_date"]) if row["start_date"] else None,
            "terminationDate": from_billing_date(row["termination_date"])
            if row["termination_date"]
            else None,
            "billingAccount": account_ref(account) if account else None,
            "productOffering": offering_ref(offering) if offering else None,
            "productSpecification": specification_ref(specification) if specification else None,
            "relatedParty": None if customer is None else [_customer_party(customer)],
            "@type": "Product",
        }
        bodies.append(without_nulls(body) | meta_body(row))
    return bodies


def _customer_party(customer: Row) -> dict[str, Any]:
    return {
        "role": "customer",
        "@type": "RelatedPartyRefOrPartyRoleRef",
        "partyOrPartyRole": ref(
            "Customer",
            f"/tmf-api/customer/v5/customer/{customer['id']}",
            customer["id"],
            customer["name"],
            ref_type="PartyRoleRef",
        ),
    }


def _billable_bodies(
    conn: psycopg.Connection, rows: list[Row], today: date
) -> list[dict[str, Any]]:
    """Load each relation once for the page; rendering never queries per product."""
    if not rows:
        return []
    ids = [row["id"] for row in rows]
    unchecked = [row["id"] for row in rows if "has_network_service" not in row]
    network_lines = services.product_ids(conn, unchecked) if unchecked else set()
    accounts = rows_by_id(conn, "billing_account", [r["billing_account_id"] for r in rows])
    offering_items = rows_grouped_by(
        conn, "product_offering_change", "product_id", ids, "change_date"
    )
    changes = {
        uid: tuple(OfferingChange(c["change_date"], c["product_offering_id"]) for c in group)
        for uid, group in offering_items.items()
    }
    cores = {r["id"]: billing.core_product(r, changes.get(r["id"], ())) for r in rows}
    offering_ids = list({uid for core in cores.values() for uid in core.offering_ids})
    offerings = rows_by_id(conn, "product_offering", offering_ids)
    specifications = rows_by_id(
        conn,
        "product_specification",
        [
            o["product_specification_id"]
            for o in offerings.values()
            if o["product_specification_id"] is not None
        ],
    )
    customers = rows_by_id(conn, "customer", [a["customer_id"] for a in accounts.values()])
    status_items = rows_grouped_by(conn, "product_status_change", "product_id", ids, "change_date")
    numbers = rows_grouped_by(
        conn, "number_assignment", "product_id", ids, "resource_specification_id DESC"
    )
    current_devices = {
        r["product_id"]: r
        for r in fetch_all(
            conn,
            "SELECT * FROM product_device WHERE product_id = ANY(%s) AND ended_at IS NULL",
            (ids,),
        )
    }
    roots = entitlement.root_ids(conn, [r["id"] for r in rows if r["bundle_product_id"]])
    grants = entitlement.latest_grants(conn, [roots.get(uid, uid) for uid in ids])
    item_ids = {}
    for row in rows:
        uid = row["id"]
        item_ids[uid] = [
            row["created_by_item_id"],
            *(c["changed_by_item_id"] for c in offering_items[uid]),
            *(c["changed_by_item_id"] for c in status_items[uid]),
            row["terminated_by_item_id"],
        ]
        if row.get("requires_msisdn") or row.get("requires_imsi"):
            item_ids[uid].extend(
                sorted(
                    {
                        n["assigned_by_item_id"]
                        for n in numbers[uid]
                        if n["cancelled_at"] is None
                        and n["assigned_by_item_id"] != row["created_by_item_id"]
                    }
                )
            )
    items = rows_by_id(
        conn, "product_order_item", [i for group in item_ids.values() for i in group if i]
    )
    creating_orders = rows_by_id(
        conn, "product_order", [items[r["created_by_item_id"]]["product_order_id"] for r in rows]
    )
    recurring = billing.load_recurring_prices(conn, offering_ids)
    price_rows = rows_grouped_by(
        conn, "product_offering_price", "product_offering_id", offering_ids, "id"
    )
    terms = products.terms_of(conn, ids)
    members = products.bundle_members(conn, ids)
    return [
        _product_body(
            row,
            today,
            accounts[row["billing_account_id"]],
            changes.get(row["id"], ()),
            cores[row["id"]],
            offerings,
            specifications,
            customers,
            item_ids[row["id"]],
            items,
            creating_orders,
            recurring,
            price_rows,
            current_devices.get(row["id"]),
            numbers[row["id"]],
            grants.get(roots.get(row["id"]) or row["id"]),
            terms.get(row["id"]),
            members.get(row["id"], []),
            has_service=row.get("has_network_service", row["id"] in network_lines),
        )
        for row in rows
    ]


BUNDLE_RELATIONSHIPS = frozenset({"bundles", "bundledBy"})


def is_bundle_product(offering: Row, members: Any) -> bool:
    """A product is a bundle when it has members or its offering is a bundle (a bundle whose
    options default to no member has none)."""
    return bool(members) or bundles.is_bundle(offering["details"])


def _relationship(product_id: Any, kind: str) -> dict[str, Any]:
    return {
        "id": str(product_id),
        "href": product_href(product_id),
        "relationshipType": kind,
        "@referredType": "Product",
        "@type": "ProductRelationship",
    }


def _with_bundle(details: dict[str, Any], row: Row, offering: Row, members: Any) -> None:
    """TMF637 isBundle and the productRelationship entries `bundles` (a bundle to each
    member) and `bundledBy` (a member to its bundle), derived from product.bundle_product_id
    and merged after the stored relationships of other types."""
    relationships = [
        r
        for r in details.get("productRelationship") or []
        if r.get("relationshipType") not in BUNDLE_RELATIONSHIPS
    ]
    relationships += [_relationship(m["id"], "bundles") for m in members]
    if row.get("bundle_product_id") is not None:
        relationships.append(_relationship(row["bundle_product_id"], "bundledBy"))
    if relationships:
        details["productRelationship"] = relationships
    else:
        details.pop("productRelationship", None)
    if is_bundle_product(offering, members):
        details["isBundle"] = True
    elif details.get("isBundle"):
        details.pop("isBundle")


def bundle_document_problem(documents: dict[str, Any], bundle: bool) -> str | None:
    """A sent bundle relationship, or an isBundle that disagrees with what the product is
    (`bundle`): both are derived from its bundle membership."""
    if any(
        isinstance(r, dict) and r.get("relationshipType") in BUNDLE_RELATIONSHIPS
        for r in documents.get("productRelationship") or []
    ):
        return (
            "productRelationship: bundles and bundledBy are derived from the bundle's order"
            " (a bundle offering's add item and its nested member items)"
        )
    if documents.get("isBundle") is not None and documents["isBundle"] != bundle:
        return f"isBundle: the product is {'' if bundle else 'not '}a bundle"
    return None


def term_body(term: Row) -> dict[str, Any]:
    """TMF637 ProductTerm from product_term: the commitment the add item took
    (docs/decisions/catalog.md#commitment-terms-2026-11-28-issue-430)."""
    body = {
        "name": term["name"],
        "description": term["description"],
        "duration": {"amount": term["duration_amount"], "units": f"{term['duration_units']}s"},
        "validFor": {
            "startDateTime": from_billing_date(term["commitment"].lower),
            "endDateTime": from_billing_date(term["commitment"].upper),
        },
        "@type": "ProductTerm",
    }
    return {k: v for k, v in body.items() if v is not None}


def product_body(conn: psycopg.Connection, row: Row, today: date) -> dict[str, Any]:
    return product_bodies(conn, [row], today)[0]


def _product_body(
    row,
    today,
    account,
    changes,
    core,
    offerings,
    specifications,
    customers,
    item_ids,
    items,
    creating_orders,
    recurring,
    price_rows,
    current_device,
    numbers,
    grant,
    term=None,
    members=(),
    *,
    has_service=False,
):
    paid = None
    if account["rating_type"] == "prepaid":
        from app.billing.entitlement import effective_state, paid_through

        row = row | {"status": effective_state(row, account, grant, today)[0]}
        core = billing.core_product(row, changes)
        paid = paid_through(row, grant)
    # the offering valid today (on the start date for a product that starts later)
    offering = offerings[core.offering_on(max(today, row["start_date"]))]
    terminated = row["termination_date"]
    # creationDate: the creating order's order_date - the injected clock of the request
    # that wrote the product (products are written only by orders), not created_at
    creating_item = items[row["created_by_item_id"]]
    creating_order = creating_orders[creating_item["product_order_id"]]
    spec_id = offering["product_specification_id"]
    specification = specifications.get(spec_id)
    customer = customers[account["customer_id"]]
    prices = []
    # a bundle's member is never billed: the bundle's prices are (app/ordering/bundles.py)
    if (
        row.get("bundle_product_id") is None
        and row["status"] not in ("cancelled", "aborted")
        and (terminated is None or terminated > row["start_date"])
    ):
        day = min(today, terminated - timedelta(days=1)) if terminated else today
        # the first day of the segment that bills `day` (billing-core.md)
        priced_on = max(
            row["start_date"],
            cycle_period(day, account["bill_cycle_day"]).start,
            *(c.day for c in changes if c.day <= day),
        )
        try:
            priced_on = max(
                row["start_date"],
                product_charge_period(
                    core,
                    max(day, row["start_date"]),
                    recurring,
                    account["currency"],
                    account["bill_cycle_day"],
                    ZoneInfo(settings.billing_tz),
                ).start,
                *(c.day for c in changes if c.day <= day),
            )
        except MissingPrice:
            pass  # the lookup below returns no price, as before
        price = next(
            (
                p
                for p in price_rows[core.offering_on(priced_on)]
                if p["price_type"] == "recurring"
                and p["currency"] == account["currency"]
                and from_billing_date(priced_on) in p["valid_for"]
            ),
            None,
        )
        if price is not None:
            taxes = billing.price_taxes(price["details"])
            prices = [
                monthly_price(
                    price["amount"],
                    price["currency"],
                    resource_type="ProductPrice",
                    price_id=price["id"],
                    name=price["name"],
                    recurring_period=price["recurring_period"],
                    recurring_period_length=price["recurring_period_length"],
                    tax=tax_on(price["amount"], taxes),
                    tax_rate=total_rate(taxes),
                    unit_of_measure=price["details"].get("unitOfMeasure"),
                    price_alteration=alterations(
                        next((p for p in recurring if p.id == price["id"]), None),
                        today,
                        ZoneInfo(settings.billing_tz),
                    ),
                )
            ]
    details = _with_paid_through(_with_device(dict(row["details"]), current_device), paid)
    if has_service:
        details["realizingService"] = [service_ref(row["id"])]
    if term is not None:
        # the commitment is the term the order took, never what was sent
        details["productTerm"] = [term_body(term)]
    _with_bundle(
        details,
        row,
        offering,
        [
            member
            for member in members
            if member["status"] not in {"cancelled", "aborted"}
            and (member["status"] != "pendingActive" or row["status"] == "pendingActive")
            and member["start_date"] <= max(today, row["start_date"])
            and (
                member["termination_date"] is None
                or member["termination_date"] > today
                or member["termination_date"] == row["termination_date"]
            )
        ],
    )
    if row.get("e911_address") is not None or (
        specification is not None and profile.is_line(specification["details"])
    ):
        # a line's place is its E911 address, derived from the column (never what was sent)
        details.pop("place", None)
        if (place := e911.place_body(row.get("e911_address"))) is not None:
            details["place"] = place
    if row.get("requires_msisdn") or row.get("requires_imsi"):
        claims = [
            n
            for n in numbers
            if n["cancelled_at"] is None and max(today, row["start_date"]) in n["valid_for"]
        ]
        details["realizingResource"] = [
            {
                "id": str(claim["subscriber_number_id"]),
                "@type": "ResourceRef",
                "@referredType": "LogicalResource",
                "href": f"/tmf-api/resourceInventory/v5/resource/{claim['subscriber_number_id']}",
            }
            for claim in claims
        ]
    return without_nulls(
        {
            "id": str(row["id"]),
            "href": product_href(row["id"]),
            "name": row["name"],
            "status": row["status"],
            **details,
            "creationDate": utc(creating_order["order_date"]),
            "orderDate": utc(creating_order["order_date"]),
            "startDate": from_billing_date(row["start_date"]),
            # exclusive: the first day the product is no longer billed
            "terminationDate": from_billing_date(terminated) if terminated else None,
            "billingAccount": account_ref(account),
            "productPrice": prices,
            "productSpecification": None
            if specification is None
            else specification_ref(specification),
            "relatedParty": [_customer_party(customer)],
            "productOffering": offering_ref(offering),
            "productOrderItem": [
                _related_order_item(items[item_id]) for item_id in item_ids if item_id
            ],
            "@type": "Product",
        }
    ) | meta_body(row)


@router.get("/product")
def list_products(request: Request, tx: ReadTx, clock: ClockDep) -> TmfJSONResponse:
    query = listing.parse_list_query(
        request,
        filters={
            "billingAccount.id": ("billing_account_id", listing.as_uuid),
            "status": ("status", listing.as_str),
            "realizingResource.id": ("realizingResource.id", listing.as_uuid),
        },
        attributes=ATTRIBUTES,
    )
    with tx() as conn:
        rows, more = products.list_products(
            conn, where=query.where, offset=query.offset, limit=query.limit, today=clock.today()
        )
        today = clock.today()
        items = product_bodies(conn, rows, today)
    return listing.list_response(items, more, query)


@router.get("/product/{product_id}")
def get_product(product_id: str, request: Request, tx: ReadTx, clock: ClockDep) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, ATTRIBUTES)
    with tx() as conn:
        uid = parse_id("product", product_id)
        row = products.get_product(conn, uid) or products.get_inventory_product(conn, uid)
        if row is None:
            raise not_found("product", product_id)
        body = product_body(conn, row, clock.today())
    return TmfJSONResponse(listing.select_fields(body, fields))


# --- writes: what creates, changes or ends a product is an order placed on the caller's
# behalf; its name and documents change directly ---

if TYPE_CHECKING:
    ProductDocuments = DocumentsModel
else:
    ProductDocuments = documents_model("ProductDocuments", API, DOCUMENTS)


class ProductCreate(ProductDocuments):
    # either may be left out: the product is then inventory only (#547)
    billing_account: RatedBillingAccountRef | None = None
    product_offering: OfferingRef | None = None
    start_date: AwareDatetime | None = None
    termination_date: AwareDatetime | None = None
    name: str | None = Field(default=None, min_length=1)


class ProductPatch(ProductDocuments):
    name: str | None = Field(default=None, min_length=1)
    termination_date: AwareDatetime | None = None
    product_offering: OfferingRef | None = None
    status: str | None = None
    # a product's account and start date never change: only their current value
    billing_account: RatedBillingAccountRef | None = None
    start_date: AwareDatetime | None = None


# Each places its own order: one of them per PATCH.
PATCH_ORDERS = ("termination_date", "product_offering", "status")


# Derived by the server (from the orders, the catalog, the account): a POST or PATCH may
# repeat them, never set them.
SERVER_SET = (
    "creationDate",
    "orderDate",
    "productOrderItem",
    "productPrice",
    "productSpecification",
    "relatedParty",
)


def _place(conn: psycopg.Connection, request: OrderRequest, *, now, today) -> Row:
    """Place the order; the stored order, or a 409 with its reasons if it would be
    rejected (then nothing is kept: the savepoint is rolled back)."""
    try:
        with conn.transaction():
            order_id = place_order(conn, request, now=now, today=today)
            order = orders.get_order(conn, order_id)
            assert order is not None
            if order["state"] == "rejected":
                reasons = "; ".join(
                    f"{m['code']}: {m['reason']}" for m in orders.error_messages(conn, order_id)
                )
                raise _Rejected(reasons)
    except _Rejected as rejected:
        raise conflict(f"the order for this change would be rejected - {rejected}") from None
    except OrderRefused as exc:
        raise unprocessable(str(exc)) from None
    from app.api.ordering import order_body  # lazily: that module imports this one

    emit.created(conn, "TMF622", "productOrder", lambda: order_body(conn, order), at=now)
    return order


class _Rejected(Exception):
    pass


def _end(conn, product_id: UUID, raw_id: str, ends: date | None, *, now, today) -> Row:
    """A delete order for the product: on `ends`, or today."""
    product = products.get_product(conn, product_id)
    if product is None:
        raise not_found("product", raw_id)
    if product["termination_date"] is not None:
        raise conflict(
            f"product {product_id} already ends on {product['termination_date']}"
            " (its status is " + product["status"] + "); cancel that order with"
            " cancelProductOrder to change it"
        )
    _place(
        conn,
        OrderRequest(
            billing_account_id=product["billing_account_id"],
            items=(ItemRequest("1", "delete", product_id=product_id),),
            requested_start=ends,
        ),
        now=now,
        today=today,
    )
    ended = products.get_product(conn, product_id)
    assert ended is not None
    return ended


def _is_line(conn: psycopg.Connection, offering_id: UUID) -> bool:
    return offering_profile(conn, offering_id) is not None


def _check_offering_version(conn: psycopg.Connection, reference: OfferingRef) -> None:
    """A version sent must be the offering's current one (as in TMF620's references);
    an offering that does not exist is the order's to refuse."""
    offering = catalog.get_product_offering(conn, reference.id)
    if offering is not None:
        check_version(reference, offering, "productOffering")


def _claim_product_id(conn: psycopg.Connection, uid: UUID | None) -> None:
    """A client-chosen id is unique across products and inventory-only products (the
    advisory lock of claim_id serializes both)."""
    claim_id(conn, "product", uid)
    if uid is not None and products.get_inventory_product(conn, uid) is not None:
        raise conflict(f"id {uid} is already in use")


def _check_references(
    conn: psycopg.Connection,
    account: RatedBillingAccountRef | None,
    offering: OfferingRef | None,
) -> Row | None:
    """The references an inventory-only product records must exist (an order refuses
    unknown ones the same way, 422); the offering, if any."""
    if account is not None:
        if parties.get_billing_account(conn, account.id) is None:
            raise unprocessable(f"billingAccount {account.id} does not exist")
        check_rated(conn, account)
    if offering is None:
        return None
    row = catalog.get_product_offering(conn, offering.id)
    if row is None:
        raise unprocessable(f"productOffering {offering.id} does not exist")
    check_version(offering, row, "productOffering")
    return row


def _check_inventory_numbers(conn: psycopg.Connection, documents: dict[str, Any]) -> None:
    """Numbers are only ever attached by a product order: an inventory-only product may
    not reference one (a bare reference no claim backs, #477)."""
    if number_orders.number_rows(conn, documents.get("realizingResource")):
        raise conflict(
            "realizingResource: an inventory-only product takes no subscriber number or IMSI;"
            " order the product with the number"
        )


def _order_product(
    conn: psycopg.Connection,
    *,
    account_id: UUID,
    offering_id: UUID,
    chosen: products.NewProduct,
    start: date | None,
    ends: date | None,
    now,
    today,
) -> Row:
    """An add order for one product of the offering on the account, from `start` (today
    if None), holding `chosen`'s documents (its productTerm chooses the commitment, as an
    add item's itemTerm does), then, with `ends`, a delete order with that date. The new
    product."""
    documents = dict(chosen.details or {})
    # served from the product's term (product_term), never stored as sent
    chosen_terms = documents.pop("productTerm", None)
    chosen = products.NewProduct(
        id=chosen.id,
        base_type=chosen.base_type,
        schema_location=chosen.schema_location,
        name=chosen.name,
        details=documents,
    )
    # a line's place is its E911 address: the order checks and stores it
    line_place = documents.get("place") if _is_line(conn, offering_id) else None
    if line_place is not None:
        if (why := e911.role_problem(line_place)) is not None:
            raise bad_request(why)
        found = e911.address_problems(line_place[0].get("place"), "place.0.place")
        if found:
            raise problems_error([(where, message, False) for where, message in found])
    item_details: dict[str, Any] = {}
    if line_place is not None:
        item_details["product"] = {"place": line_place}
    if chosen_terms:
        item_details["itemTerm"] = [
            {k: v for k, v in t.items() if k in ("name", "description", "duration")}
            | {"@type": "OrderTerm"}
            for t in chosen_terms
        ]
    offering = catalog.get_product_offering(conn, offering_id)
    if offering is not None and (
        why := bundle_document_problem(documents, bundles.is_bundle(offering["details"]))
    ):
        raise unprocessable(why)
    item = ItemRequest(
        "1",
        "add",
        product_offering_id=offering_id,
        new_product=chosen,
        details=item_details or None,
    )
    order = _place(
        conn,
        OrderRequest(billing_account_id=account_id, items=(item,), requested_start=start),
        now=now,
        today=today,
    )
    # a bundle's order also holds its members' items
    placed = next(i for i in order["items"] if i["item_id"] == "1")
    if ends is not None:
        _end(conn, placed["product_id"], str(placed["product_id"]), ends, now=now, today=today)
    product = products.get_product(conn, placed["product_id"])
    assert product is not None
    return product


@router.post("/product")
def create_product(body: JsonBody, request: Request, tx: Tx, clock: ClockDep) -> TmfJSONResponse:
    """With billingAccount and productOffering: an add order for one product of the
    offering on the account, from startDate (today if absent), named `name` (default: the
    offering's name) and holding the documents sent; with terminationDate, a delete order
    with that date follows in the same transaction (two ordinary orders, all or nothing).
    Without either: an inventory-only product, recorded with what was sent and never
    billed until a PATCH supplies both (#547)."""
    fields = listing.retrieve_fields(request, ATTRIBUTES)
    check_type(body, "Product")
    uid = take_id(body)
    server_set = take_server_set(body, (*SERVER_SET, "status"))
    data, documents = parse_documented(ProductCreate, body, DOCUMENTS, API, "Product_FVO")
    if documents.get("productTerm") is not None and len(documents["productTerm"]) > 1:
        raise unprocessable("productTerm: a product takes at most one commitment term")
    now, today = clock.now(), clock.today()
    start = to_billing_date(data.start_date) if data.start_date else None
    ends = to_billing_date(data.termination_date) if data.termination_date else None
    if ends is not None and ends <= (start or today):
        raise unprocessable("terminationDate must be after the product's start date")
    meta = meta_columns(data)
    details = {name: value for name, value in documents.items() if value is not None}
    with tx() as conn:
        if data.billing_account is not None and data.product_offering is not None:
            _check_offering_version(conn, data.product_offering)
            check_rated(conn, data.billing_account)
            _claim_product_id(conn, uid)
            row = _order_product(
                conn,
                account_id=data.billing_account.id,
                offering_id=data.product_offering.id,
                chosen=products.NewProduct(
                    id=uid,
                    base_type=meta.get("base_type"),
                    schema_location=meta.get("schema_location"),
                    name=data.name,
                    details=details,
                ),
                start=start,
                ends=ends,
                now=now,
                today=today,
            )
            new = product_body(conn, row, today)
        else:
            offering = _check_references(conn, data.billing_account, data.product_offering)
            # without an offering only the derived relationships are checked here; the
            # order that makes it billable checks isBundle against the offering
            bundle = (
                bundles.is_bundle(offering["details"])
                if offering
                else bool(details.get("isBundle"))
            )
            if why := bundle_document_problem(details, bundle):
                raise unprocessable(why)
            _check_inventory_numbers(conn, details)
            _claim_product_id(conn, uid)
            row = products.create_inventory_product(
                conn,
                id=uid,
                creation_date=now,
                billing_account_id=data.billing_account.id if data.billing_account else None,
                product_offering_id=data.product_offering.id if data.product_offering else None,
                start_date=start,
                termination_date=ends,
                name=data.name,
                details=details,
                base_type=meta.get("base_type"),
                schema_location=meta.get("schema_location"),
            )
            new = product_body(conn, row, today)
            emit.created(conn, API, "product", new, at=now)
        check_server_set(server_set, new)
    return created(listing.select_fields(new, fields))


# A PATCH of an inventory-only product sets these directly (null removes them).
INVENTORY_FIELDS = {
    "name": "name",
    "billing_account": "billing_account_id",
    "product_offering": "product_offering_id",
    "start_date": "start_date",
    "termination_date": "termination_date",
}


def _patch_inventory(
    conn: psycopg.Connection,
    current: Row,
    data: ProductPatch,
    documents: dict[str, Any],
    server_set: dict[str, Any],
    *,
    now,
    today,
) -> Row:
    """Name, documents, dates and references change directly: it is not billed. Once
    both references are known, the add order (with a delete order for terminationDate)
    makes it a product with the same id and the inventory row is removed, in this
    transaction: the order's rules and its ProductCreateEvent apply (#547)."""
    sent = data.model_fields_set
    if "status" in sent:
        raise conflict(
            "status: an inventory-only product has no lifecycle; supply billingAccount and"
            " productOffering to order it"
        )
    before = product_body(conn, current, today)
    if why := bundle_document_problem(
        documents, bool(documents.get("isBundle", before.get("isBundle")))
    ):
        raise unprocessable(why)
    if documents.get("productTerm") is not None and len(documents["productTerm"]) > 1:
        raise unprocessable("productTerm: a product takes at most one commitment term")
    check_server_set(server_set, before)
    _check_inventory_numbers(conn, documents)
    _check_references(
        conn,
        data.billing_account if "billing_account" in sent else None,
        data.product_offering if "product_offering" in sent else None,
    )
    values: dict[str, Any] = {}
    for name, column in INVENTORY_FIELDS.items():
        if name not in sent:
            continue
        value = getattr(data, name)
        if name in ("billing_account", "product_offering") and value is not None:
            value = value.id
        elif name in ("start_date", "termination_date") and value is not None:
            value = to_billing_date(value)
        values[column] = value
    if documents:
        values["details"] = merge_documents(current["details"], documents)
    values |= meta_columns(data)
    start = values.get("start_date", current["start_date"])
    ends = values.get("termination_date", current["termination_date"])
    if ends is not None and ends <= (start or today):
        raise unprocessable("terminationDate must be after the product's start date")
    account_id = values.get("billing_account_id", current["billing_account_id"])
    offering_id = values.get("product_offering_id", current["product_offering_id"])
    if account_id is None or offering_id is None:
        old = emit.before(conn, API, "product", lambda: before)
        row = (
            products.update_inventory_product(conn, current["id"], **values) if values else current
        )
        emit.changed(conn, API, "product", old, product_body(conn, row, today), at=now)
        return row
    record = current | values
    products.delete_inventory_product(conn, current["id"])
    return _order_product(
        conn,
        account_id=account_id,
        offering_id=offering_id,
        chosen=products.NewProduct(
            id=current["id"],
            base_type=record["base_type"],
            schema_location=record["schema_location"],
            name=record["name"],
            details=record["details"],
        ),
        start=start,
        ends=ends,
        now=now,
        today=today,
    )


def _patch_problems(data: ProductPatch) -> None:
    """What a PATCH body cannot ask for, before anything is read."""
    sent = data.model_fields_set
    placed = [name for name in PATCH_ORDERS if name in sent]
    if len(placed) > 1:
        raise unprocessable(
            "terminationDate, productOffering and status each place their own order:"
            " one of them per PATCH"
        )
    for name in ("name", "product_offering", "status", "billing_account", "start_date"):
        if name in sent and getattr(data, name) is None:
            raise unprocessable(f"{to_camel(name)} cannot be removed")
    if "termination_date" in sent and data.termination_date is None:
        raise unprocessable(
            "terminationDate cannot be removed: cancel the order that set it (cancelProductOrder)"
        )
    if data.status not in (None, "suspended", "active"):
        raise unprocessable(
            "status: PATCH suspends (suspended) or resumes (active) a product; it is created"
            " by an order and ended by terminationDate or DELETE"
        )


def _check_fixed(data: ProductPatch, current: Row) -> None:
    """billingAccount and startDate may only repeat the stored value (_patch_problems
    refused a null)."""
    if (
        data.billing_account is not None
        and data.billing_account.id != current["billing_account_id"]
    ):
        raise conflict(
            "billingAccount: a product's account never changes (billing follows it); order"
            " a product on the other account and end this one"
        )
    if data.start_date is not None and to_billing_date(data.start_date) != current["start_date"]:
        raise conflict(
            "startDate: a start date moves by cancelling the order that created the product"
            " (cancelProductOrder) and placing a new one"
        )


@router.patch("/product/{product_id}")
def patch_product(
    product_id: str, body: MergePatchBody, request: Request, tx: Tx, clock: ClockDep
) -> TmfJSONResponse:
    """name and the documents change directly (they neither create nor end a product).
    terminationDate places a delete order with that date (the product's last day is the
    day before; taking an end back is cancelProductOrder's job), productOffering a modify
    order changing the offering from today, status a modify order suspending (suspended)
    or resuming (active) it from today - one order per PATCH. billingAccount and
    startDate may only repeat their value."""
    fields = listing.retrieve_fields(request, ATTRIBUTES)
    check_type(body, "Product")
    server_set = take_server_set(body, SERVER_SET)
    data, documents = parse_documented(ProductPatch, body, DOCUMENTS, API, "Product_MVO")
    sent = data.model_fields_set
    if not sent and not server_set:
        raise bad_request("PATCH changes nothing")
    now, today = clock.now(), clock.today()
    with tx() as conn:
        uid = parse_id("product", product_id)
        current = products.get_product(conn, uid)
        if current is None:
            inventory = products.get_inventory_product(conn, uid, lock=True)
            if inventory is None:
                raise not_found("product", product_id)
            row = _patch_inventory(
                conn, inventory, data, documents, server_set, now=now, today=today
            )
            return TmfJSONResponse(listing.select_fields(product_body(conn, row, today), fields))
        _patch_problems(data)
        account = present(
            parties.get_billing_account(conn, current["billing_account_id"]), "billing account"
        )
        if account["rating_type"] == "prepaid":
            billing.load_account(conn, account["id"])
        before = product_body(conn, current, today)
        if (
            current.get("requires_msisdn") or current.get("requires_imsi")
        ) and "realizingResource" in documents:
            raise conflict("realizingResource: change subscriber numbers through a product order")
        if "realizingResource" in documents and number_orders.number_rows(
            conn, documents["realizingResource"]
        ):
            # a bare reference no claim backs: the number would stay free (#477)
            raise conflict(f"realizingResource: {number_orders.NOT_SOLD_WITH_NUMBERS}")
        if "place" in documents and _is_line(conn, current["product_offering_id"]):
            raise conflict("place: change the E911 address of a line through a product order")
        if "productTerm" in documents:
            raise conflict(
                "productTerm: a product's commitment is fixed by the order that created it"
            )
        if why := bundle_document_problem(documents, bool(before.get("isBundle"))):
            raise conflict(why)
        check_server_set(server_set, before)
        _check_fixed(data, current)
        check_rated(conn, data.billing_account if "billing_account" in sent else None)
        old = emit.before(conn, API, "product", lambda: before)
        row = current
        if documents or "name" in sent:
            row = products.describe(
                conn,
                uid,
                name=current["name"] if data.name is None else data.name,
                details=merge_documents(current["details"], documents),
            )
        row = with_meta(conn, "product", row, data)
        emit.changed(conn, API, "product", old, product_body(conn, row, today), at=now)
        if data.termination_date is not None:
            _end(
                conn, uid, product_id, to_billing_date(data.termination_date), now=now, today=today
            )
        elif "product_offering" in sent or "status" in sent:
            if data.product_offering is not None:
                _check_offering_version(conn, data.product_offering)
            item = ItemRequest(
                "1",
                "modify",
                product_id=uid,
                product_offering_id=data.product_offering.id if data.product_offering else None,
                product_status=data.status,
            )
            _place(
                conn,
                OrderRequest(billing_account_id=current["billing_account_id"], items=(item,)),
                now=now,
                today=today,
            )
        row = present(products.get_product(conn, uid))
        patched = product_body(conn, row, today)
    return TmfJSONResponse(listing.select_fields(patched, fields))


@router.delete("/product/{product_id}", status_code=204, response_class=Response)
def delete_product(product_id: str, request: Request, tx: Tx, clock: ClockDep) -> Response:
    """Ends the product today (one that has not started is cancelled): a delete order.
    The product stays readable - it is billing history."""
    listing.no_query(request)
    with tx() as conn:
        uid = parse_id("product", product_id)
        inventory = products.get_inventory_product(conn, uid, lock=True)
        if inventory is not None:
            # nothing was ever billed: an inventory-only product is removed (#547)
            body = product_body(conn, inventory, clock.today())
            products.delete_inventory_product(conn, uid)
            emit.deleted(conn, API, "product", body, at=clock.now())
            return Response(status_code=204)
        _end(conn, uid, product_id, None, now=clock.now(), today=clock.today())
    return Response(status_code=204)

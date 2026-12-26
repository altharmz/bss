"""TMF679 v5 Product Offering Qualification: one eligibility check before an order.
docs/decisions/qualification.md.

`checkProductOfferingQualification` asks "can this billing account get these offerings, with
this device, number and address?"; `queryProductOfferingQualification` asks "which offerings
can it get?". Both are answered synchronously (state `done`, instantSyncQualification true)
by a dry run of the order engine (app/ordering/qualification.py) and stored as answered: GET
list and by id, POST, PATCH, DELETE and `/hub` (app/api/hub.py). The worker's housekeeping
deletes a qualification 30 days after its creation.

A check posted without items, or a query without searchCriteria, has nothing to answer: it is
stored `acknowledged`, with no account, result or items, and nothing is qualified or searched.
A PATCH that sends the question (a check's items or provide* flags, a query's searchCriteria,
merge-patched) answers it again as a POST would: the answer, the account, the dates and the
expiry are replaced and the state is `done`. What describes it (description, channel, note,
relatedParty, requestedQualificationCompletionDate) changes alone. The answer (state, result,
dates, a query's items, an item's result, reasons and alternates) is the server's: sent, it
must equal the answer the request ends with, else a 422.

A check item is a TMF622 order item in TMF679 clothes: `action` (default add),
`productOffering`, `product` (id, billingAccount, productCharacteristic imei/simType, place,
realizingResource, productRelationship, status - exactly what an order item's product
takes), `qualificationItemRelationship`, `expectedActivationDate` (the order's
requestedStartDate: one for all items; default today) and nested items
(`CheckProductOfferingQualificationItem`: a bundle's members, the order's nested items). An
item is `qualified` when the order engine names no reason against it nor against the order as
a whole; each reason is an eligibilityResultReason {code, label}: the productOrderErrorMessage
code and reason. A `category` adds one rule (the offering must be in it: `NOT_IN_CATEGORY`);
`promotion` and `note` are kept as sent; `terminationError` is the server's (the reasons that
only say an input is missing). With `provideAlternative`, an unqualified add item gets the
offerings of its category that the same order would accept in its place.

A query's searchCriteria names the billing account (`product.billingAccount`), optionally a
device, an add-on pack's plan and the like (`product`) or one offering (`productOffering`).
Each Active, sellable offering (of `category`, when named) is qualified as an add item; it is
listed when nothing but a missing input (a number, a SIM, an address, a pack's plan:
`NEEDS_INPUT`) stands against it. A listed item carries the product, category and promotion it
was qualified with, and relates to the items of its bundle (bundles / bundledBy).
The engine checks prepaid funds only once nothing else stands against an order, so a plan that
needs a number is listed whatever the balance; the check with the number answers fully.
"""

import copy
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import datetime, time, timedelta
from typing import TYPE_CHECKING, Any, Final, Literal
from uuid import UUID

import psycopg
from fastapi import APIRouter, Request, Response
from pydantic import AwareDatetime, Field, TypeAdapter

from app.api import listing
from app.api.account import account_ref, check_rated
from app.api.catalog import CategoryRef, category_ref, offering_ref
from app.api.common import (
    DocumentsModel,
    IndexedText,
    ProductOfferingRef,
    RatedBillingAccountRef,
    TmfModel,
    billing_tz,
    check_server_set,
    check_type,
    claim_id,
    created,
    documents_model,
    merge_documents,
    meta_body,
    meta_columns,
    not_null,
    parse,
    parse_documented,
    parse_id,
    same,
    take_id,
    take_server_set,
    to_billing_date,
    utc,
    with_meta,
    without_nulls,
)
from app.api.deps import ClockDep, JsonBody, MergePatchBody, Tx
from app.api.errors import bad_request, not_found, unprocessable
from app.api.inventory import product_href
from app.api.ordering import ItemProduct, OrderItemIn, item_request
from app.api.tmfjson import TmfJSONResponse
from app.events import emit
from app.events.types import BASES
from app.ordering import bundles
from app.ordering import qualification as engine
from app.ordering.process import ItemRequest, OrderRefused, OrderRequest, Problem
from app.repository import catalog, classification, parties
from app.repository import qualification as repo
from app.repository._sql import Row

API = "TMF679"
BASE = BASES[API]
CHECK = "checkProductOfferingQualification"
QUERY = "queryProductOfferingQualification"
TYPES = {CHECK: "CheckProductOfferingQualification", QUERY: "QueryProductOfferingQualification"}
KINDS = {CHECK: "check", QUERY: "query"}
CHECK_ITEMS = "checkProductOfferingQualificationItem"
# an item's own items: TMF679 capitalizes it (Final: a literal, which a field alias must be)
NESTED: Final = "CheckProductOfferingQualificationItem"
router = APIRouter(prefix=BASE)

# what describes a qualification: stored as sent (details), changeable by PATCH
DOCUMENTS = (
    "description",
    "channel",
    "note",
    "relatedParty",
    "requestedQualificationCompletionDate",
)
# a check's flags: they shape the answer; kept as sent, a PATCH of them answers again
FLAGS = ("provideAlternative", "provideOnlyAvailable", "provideResultReason")
# the question as sent (details): a check's items, a query's searchCriteria. A PATCH that
# changes the question answers this one, changed
QUESTION = "question"
CREATE_SERVER_SET = ("instantSyncQualification",)  # always true: every qualification is sync
ANSWER = (
    "state",
    "creationDate",
    "effectiveQualificationDate",
    "expectedQualificationCompletionDate",
    "expirationDate",
    "instantSyncQualification",
)
ATTRIBUTES = {
    CHECK: (*ANSWER, *DOCUMENTS, "qualificationResult", *FLAGS, CHECK_ITEMS),
    QUERY: (*ANSWER, *DOCUMENTS, "searchCriteria", "qualifiedProductOfferingItem"),
}
# what a PATCH may send but the server sets: compared with the answer the PATCH ends with
PATCH_SERVER_SET = {
    CHECK: (*(a for a in ANSWER if a != "creationDate"), "qualificationResult"),
    QUERY: (*(a for a in ANSWER if a != "creationDate"), "qualifiedProductOfferingItem"),
}
# an item's answer, which a PATCH's items may carry (the _MVO): compared the same way
ITEM_ANSWER = (
    "qualificationItemResult",
    "state",
    "eligibilityResultReason",
    "alternateProductOfferingProposal",
    "terminationError",
)
ITEM_ANSWER_LISTS = (
    "eligibilityResultReason",
    "alternateProductOfferingProposal",
    "terminationError",
)
# a qualification stored before #556 kept only its answer, which may not hold the question
NO_QUESTION = (
    "this qualification was stored before its question could change: post a new one to ask again"
)
# a query qualifies at most this many offerings; a bigger catalog names one in searchCriteria
MAX_CANDIDATES = 100
# an unqualified item gets at most this many alternates (each one is a dry run of the order)
MAX_ALTERNATES = 3
# the reason a check item's offering is outside the category the item names
NOT_IN_CATEGORY = "offeringNotInCategory"

if TYPE_CHECKING:
    CheckDocuments = DocumentsModel
    QueryDocuments = DocumentsModel
else:
    CheckDocuments = documents_model("CheckQualificationDocuments", API, DOCUMENTS)
    QueryDocuments = documents_model("QueryQualificationDocuments", API, DOCUMENTS)


class QualificationProduct(ItemProduct):
    """An item's product: what a TMF622 order item's product takes, and the billing account
    (TMF679 has no other place for it)."""

    billing_account: RatedBillingAccountRef | None = None


class ItemRelationship(TmfModel):
    id: str = Field(min_length=1)
    relationship_type: str = Field(min_length=1)


class PromotionRef(TmfModel):
    """TMF679 PromotionRef: a promotion of another system (BSS has no promotion catalog), kept
    as sent."""

    id: str = Field(min_length=1)
    href: str | None = Field(default=None, min_length=1)
    name: str | None = Field(default=None, min_length=1)
    at_referred_type: Literal["Promotion"] | None = Field(default=None, alias="@referredType")


class ItemNote(TmfModel):
    id: str | None = Field(default=None, min_length=1)
    author: str | None = Field(default=None, min_length=1)
    date: AwareDatetime | None = None
    text: str = Field(min_length=1)


class TerminationErrorIn(TmfModel):
    """The server's (`_termination_errors`): when sent, it must be what the server answers."""

    id: str | None = None
    value: str | None = None


class CheckItemIn(TmfModel):
    id: IndexedText | None = None  # the order item's id, product_order_item.item_id
    action: Literal["add", "modify", "delete", "noChange"] = "add"
    product_offering: ProductOfferingRef | None = None
    product: QualificationProduct | None = None
    qualification_item_relationship: list[ItemRelationship] | None = None
    expected_activation_date: AwareDatetime | None = None
    category: CategoryRef | None = None
    promotion: PromotionRef | None = None
    note: list[ItemNote] | None = Field(default=None, min_length=1)
    termination_error: list[TerminationErrorIn] | None = None
    # a bundle's members: the order's nested items
    check_product_offering_qualification_item: list["CheckItemIn"] | None = Field(
        default=None, alias=NESTED, min_length=1
    )


CheckItemIn.model_rebuild()


class CheckItemPatch(CheckItemIn):
    """A check item in a PATCH (CheckProductOfferingQualificationItem_MVO): its answer may be
    sent too; it must then equal the new answer (`_item_body`)."""

    qualification_item_result: Any = None
    state: Any = None
    eligibility_result_reason: Any = None
    alternate_product_offering_proposal: Any = None
    check_product_offering_qualification_item: list["CheckItemPatch"] | None = Field(  # type: ignore[assignment]
        default=None, alias=NESTED, min_length=1
    )


CheckItemPatch.model_rebuild()
STORED_ITEMS = TypeAdapter(list[CheckItemIn])  # a question stored as sent (`QUESTION`)


@dataclass(frozen=True)
class FlatItem:
    """A check item with its id (sent or numbered), its parent's and its path in the body."""

    item: CheckItemIn
    item_id: str
    parent: str | None
    path: str


def _flatten(
    items: list[CheckItemIn], parent: str | None = None, path: str = CHECK_ITEMS
) -> Iterator[FlatItem]:
    """Every item, nested ones after their parent (as the order engine lists them). An item
    without an id is numbered: 1, 2, ... at the top, <parent>.1, <parent>.2, ... below."""
    for index, item in enumerate(items):
        number = str(index + 1)
        item_id = item.id or (number if parent is None else f"{parent}.{number}")
        where = f"{path}.{index}"
        if len(item_id) > 255:  # numbered below a long parent id (#726)
            raise bad_request(f"{where}: the numbered id {item_id[:20]}... is over 255 characters")
        yield FlatItem(item, item_id, parent, where)
        yield from _flatten(
            item.check_product_offering_qualification_item or [], item_id, f"{where}.{NESTED}"
        )


class CheckCreate(CheckDocuments):
    # none: the check is acknowledged, answered once a PATCH sends them
    check_product_offering_qualification_item: list[CheckItemIn] | None = Field(
        default=None, min_length=1
    )
    provide_alternative: bool | None = None
    provide_only_available: bool | None = None
    provide_result_reason: bool | None = None


class CheckPatch(CheckDocuments):
    check_product_offering_qualification_item: list[CheckItemPatch] | None = Field(
        default=None, min_length=1
    )
    provide_alternative: bool | None = None
    provide_only_available: bool | None = None
    provide_result_reason: bool | None = None


class SearchCriteria(TmfModel):
    id: str | None = Field(default=None, min_length=1)
    product_offering: ProductOfferingRef | None = None
    product: QualificationProduct
    category: CategoryRef | None = None
    promotion: PromotionRef | None = None
    # the criteria are one item, so a relationship names no other item: kept as sent
    qualification_item_relationship: list[ItemRelationship] | None = None


class SearchCriteriaPatch(SearchCriteria):
    """searchCriteria in a PATCH: a merge patch of the criteria sent before, so nothing is
    required until the two are merged (`Criteria`)."""

    product: QualificationProduct | None = None  # type: ignore[assignment]


class Criteria(TmfModel):
    """The criteria a PATCH ends with, checked whole."""

    search_criteria: SearchCriteria


class QueryCreate(QueryDocuments):
    search_criteria: SearchCriteria | None = None  # none: acknowledged, answered by a PATCH


class QueryPatch(QueryDocuments):
    search_criteria: SearchCriteriaPatch | None = None


# --- rows -> bodies ---


def href(resource: str, uid: Any) -> str:
    return f"{BASE}/{resource}/{uid}"


def qualification_body(row: Row) -> dict[str, Any]:
    resource = CHECK if row["kind"] == "check" else QUERY
    details = row["details"]
    answered = row["answered_at"] and utc(row["answered_at"])  # none while acknowledged
    done = row["state"] == "done"
    body: dict[str, Any] = {
        "id": str(row["id"]),
        "href": href(resource, row["id"]),
        "state": row["state"],
        "creationDate": utc(row["created_at"]),
        "effectiveQualificationDate": answered,
        "expectedQualificationCompletionDate": answered,
        "expirationDate": utc(row["expires_at"]),
        "instantSyncQualification": True,
        **{name: details.get(name) for name in DOCUMENTS},
    }
    if resource == CHECK:
        body["qualificationResult"] = row["qualification_result"]
        body |= {name: details.get(name) for name in FLAGS}
        body[CHECK_ITEMS] = row["items"] if done else None
    else:
        body["searchCriteria"] = details.get("searchCriteria")
        body["qualifiedProductOfferingItem"] = row["items"] if done else None
    body["@type"] = TYPES[resource]
    return without_nulls(body) | meta_body(row)


def _product_body(conn: psycopg.Connection, product: QualificationProduct) -> dict[str, Any]:
    """The item's product as sent, with its references and @type filled in."""
    body = product.model_dump(by_alias=True, exclude_none=True, mode="json")
    if product.billing_account is not None:
        account = parties.get_billing_account(conn, product.billing_account.id)
        assert account is not None  # the dry run refused a missing one
        body["billingAccount"] = account_ref(account)
    if product.id is not None:
        body["href"] = product_href(product.id)
    # TMF679's ProductRefOrValue is a Product or a ProductRef (its discriminator); TMF622
    # clients send "ProductRefOrValue", which names neither
    values = set(body) - {"id", "href", "name", "@type", "@referredType"}
    body["@type"] = "Product" if values else "ProductRef"
    if values:
        body.pop("@referredType", None)
    else:
        body["@referredType"] = "Product"
    return body


def _offering_ref(conn: psycopg.Connection, offering_id: UUID) -> dict[str, Any]:
    offering = catalog.get_product_offering(conn, offering_id)
    assert offering is not None  # the dry run refused a missing one
    return offering_ref(offering)


# --- the dry run ---


def _order_item(
    item_id: str,
    action: str,
    offering: ProductOfferingRef | None,
    product: QualificationProduct | None,
    documents: dict[str, Any],
    path: str,
    *,
    parent: str | None = None,
) -> ItemRequest:
    """The order item a qualification item stands for, checked as POST productOrder checks
    one (the same 4xx for the same mistakes)."""
    order_item = OrderItemIn.model_construct(
        id=item_id,
        action=action,
        quantity=1,
        product_offering=offering,
        product=product,
        billing_account=None if product is None else product.billing_account,
        product_order_item=None,
    )
    return item_request(order_item, parent, documents, path)


def _verdict(
    conn: psycopg.Connection, request: OrderRequest, now: datetime, today: Any
) -> engine.Verdict:
    try:
        return engine.qualify(conn, request, now=now, today=today)
    except OrderRefused as exc:
        raise unprocessable(str(exc)) from None


def _expiry(now: datetime) -> datetime:
    """The end of the qualification's day (BILLING_TZ): prices, funds and numbers move."""
    day = now.astimezone(billing_tz()).date() + timedelta(days=1)
    return datetime.combine(day, time.min, tzinfo=billing_tz())


def _start(items: list[CheckItemIn]) -> Any:
    """The order's start date: the items' expectedActivationDate (one for all), else today."""
    days = {
        to_billing_date(i.expected_activation_date) for i in items if i.expected_activation_date
    }
    if len(days) > 1:
        raise unprocessable(
            f"{CHECK_ITEMS}.expectedActivationDate: the items are qualified as one order, which"
            " starts on one day; send one date for all of them"
        )
    return days.pop() if days else None


def _relationships(relationships: list[ItemRelationship]) -> list[dict[str, Any]]:
    return [
        {
            "id": r.id,
            "relationshipType": r.relationship_type,
            "@type": "ProductOfferingQualificationItemRelationship",
        }
        for r in relationships
    ]


def _promotion_body(promotion: PromotionRef) -> dict[str, Any]:
    return promotion.model_dump(by_alias=True, exclude_none=True, mode="json") | {
        "@type": "PromotionRef"
    }


def _category(conn: psycopg.Connection, reference: CategoryRef, where: str) -> Row:
    category = classification.get(conn, "category", reference.id)
    if category is None:
        raise unprocessable(f"{where}.category: category {reference.id} does not exist")
    return category


def _termination_errors(reasons: list[Problem]) -> list[dict[str, Any]]:
    """The reasons that only say an input is missing: the qualification could not finish
    for the item ("incomplete information provided", as TMF679 puts it)."""
    missing = [p for p in reasons if p.code in engine.NEEDS_INPUT]
    return [
        {"id": str(index), "value": p.reason, "@type": "TerminationError"}
        for index, p in enumerate(missing, 1)
    ]


def _item_body(
    conn: psycopg.Connection,
    flat: FlatItem,
    reasons: list[Problem],
    *,
    with_reasons: bool,
    alternates: list[UUID],
    children: list[dict[str, Any]],
) -> dict[str, Any]:
    item = flat.item
    body: dict[str, Any] = {"id": flat.item_id, "action": item.action}
    if item.product_offering is not None:
        body["productOffering"] = _offering_ref(conn, item.product_offering.id)
    if item.product is not None:
        body["product"] = _product_body(conn, item.product)
    if item.category is not None:
        body["category"] = category_ref(_category(conn, item.category, flat.path))
    if item.promotion is not None:
        body["promotion"] = _promotion_body(item.promotion)
    if item.note:
        body["note"] = [
            n.model_dump(by_alias=True, exclude_none=True, mode="json")
            | ({"date": utc(n.date)} if n.date else {})
            | {"@type": "Note"}
            for n in item.note
        ]
    if item.qualification_item_relationship:
        body["qualificationItemRelationship"] = _relationships(item.qualification_item_relationship)
    if item.expected_activation_date is not None:
        body["expectedActivationDate"] = utc(item.expected_activation_date)
    body["qualificationItemResult"] = "unqualified" if reasons else "qualified"
    errors = _termination_errors(reasons)
    # every reason only an input missing: the check could not finish for the item
    body["state"] = "terminatedWithError" if reasons and len(errors) == len(reasons) else "done"
    if errors:
        body["terminationError"] = errors
    if reasons and with_reasons:
        body["eligibilityResultReason"] = [
            {"code": p.code, "label": p.reason, "@type": "EligibilityResultReason"} for p in reasons
        ]
    if alternates:
        body["alternateProductOfferingProposal"] = [
            {
                "id": str(index),
                "alternateProductOffering": _offering_ref(conn, offering_id),
                "@type": "AlternateProductOfferingProposal",
            }
            for index, offering_id in enumerate(alternates, 1)
        ]
    if children:
        body[NESTED] = children
    body["@type"] = "CheckProductOfferingQualificationItem"
    for name, value in _sent_answer(item).items():
        if not same(value, body.get(name, [] if name in ITEM_ANSWER_LISTS else None)):
            raise unprocessable(
                f"{flat.path}.{name} is set by the server: send its current value or omit it"
            )
    return body


def _sent_answer(item: CheckItemIn) -> dict[str, Any]:
    """The item's answer as sent: terminationError (any check), the rest (a PATCH)."""
    names = {_snake(name) for name in ITEM_ANSWER} & item.model_fields_set
    return item.model_dump(by_alias=True, exclude_none=True, mode="json", include=names)


def _category_problems(conn: psycopg.Connection, flats: list[FlatItem]) -> list[Problem]:
    """An item that names a category and an offering outside it: the one qualification
    rule the order does not have (an order item names no category)."""
    problems = []
    for flat in flats:
        item = flat.item
        if item.category is None:
            continue
        category = _category(conn, item.category, flat.path)
        if item.product_offering is not None and not repo.in_category(
            conn, category["id"], item.product_offering.id
        ):
            offering = catalog.get_product_offering(conn, item.product_offering.id)
            name = offering["name"] if offering else item.product_offering.id
            problems.append(
                Problem(
                    flat.item_id,
                    NOT_IN_CATEGORY,
                    f"productOffering {name} is not in category {category['name']}",
                )
            )
    return problems


def _alternates(
    conn: psycopg.Connection,
    order: OrderRequest,
    flat: FlatItem,
    now: datetime,
    today: Any,
) -> list[UUID]:
    """Offerings the same order would accept in place of an unqualified add item: the
    Active, sellable offerings of the item's category (else of its offering's categories),
    each placed in its stead by a dry run. A bundle or a member is never replaced (its
    members would no longer match), nor anything but an add item."""
    item = flat.item
    if (
        item.action != "add"
        or item.product_offering is None
        or flat.parent is not None
        or item.check_product_offering_qualification_item
    ):
        return []
    requested = item.product_offering.id
    categories = [item.category.id] if item.category else repo.offering_categories(conn, requested)
    if not categories:
        return []  # the catalog says nothing about what could replace it
    found: list[UUID] = []
    for offering_id in repo.sellable_in_categories(conn, categories, MAX_CANDIDATES + 1):
        if offering_id == requested:
            continue
        offering = catalog.get_product_offering(conn, offering_id)
        if offering is None or bundles.is_bundle(offering["details"]):
            continue
        items = tuple(
            replace(i, product_offering_id=offering_id) if i.item_id == flat.item_id else i
            for i in order.items
        )
        if not _verdict(conn, replace(order, items=items), now, today).of(flat.item_id):
            found.append(offering_id)
            if len(found) == MAX_ALTERNATES:
                break
    return found


def _bundle_relationships(
    conn: psycopg.Connection, offerings: list[UUID]
) -> dict[int, list[dict[str, Any]]]:
    """A query's listed items (numbered from 1, as `offerings`) related as a bundle and its
    members, where both are listed: the bundle `bundles` the member, the member is
    `bundledBy` the bundle (TMF622's names for the order's nested items)."""
    number = {offering_id: index for index, offering_id in enumerate(offerings, 1)}
    related: dict[int, list[dict[str, Any]]] = {index: [] for index in number.values()}

    def link(index: int, other: int, kind: str) -> None:
        related[index].append(
            {
                "id": str(other),
                "relationshipType": kind,
                "@type": "ProductOfferingQualificationItemRelationship",
            }
        )

    for offering_id, index in number.items():
        offering = catalog.get_product_offering(conn, offering_id)
        if offering is None or not bundles.is_bundle(offering["details"]):
            continue
        members, problem = bundles.members_of(conn, offering)
        for member in [] if problem else members:
            other = number.get(member.offering["id"])
            if other is not None:
                link(index, other, "bundles")
                link(other, index, "bundledBy")
    return related


def _nest(flats: list[FlatItem], bodies: dict[str, dict[str, Any]], parent: str | None) -> list:
    """The answered items in the body's shape: each one's items under it."""
    return [bodies[f.item_id] for f in flats if f.parent == parent and f.item_id in bodies]


def _snake(name: str) -> str:
    return "".join(f"_{c.lower()}" if c.isupper() else c for c in name)


def _flags(data: TmfModel, *, sent_only: bool = False) -> dict[str, Any]:
    """The provide* flags of a check request; with `sent_only` only those sent (a null
    one: remove it)."""
    return {
        name: getattr(data, _snake(name))
        for name in FLAGS
        if not sent_only or _snake(name) in data.model_fields_set
    }


def _question_items(items: list[CheckItemIn]) -> list[dict[str, Any]]:
    """The items as a question, for a PATCH to answer again: as sent, without any answer."""

    def strip(item: dict[str, Any]) -> dict[str, Any]:
        item = {k: v for k, v in item.items() if k not in ITEM_ANSWER}
        if NESTED in item:
            item[NESTED] = [strip(child) for child in item[NESTED]]
        return item

    return [strip(i.model_dump(by_alias=True, exclude_none=True, mode="json")) for i in items]


def _merge_patch(target: Any, patch: Any) -> Any:
    """RFC 7396: an object merges into an object, member by member; null removes one."""
    if not isinstance(patch, dict):
        return patch
    merged = dict(target) if isinstance(target, dict) else {}
    for name, value in patch.items():
        if value is None:
            merged.pop(name, None)
        else:
            merged[name] = _merge_patch(merged.get(name), value)
    return merged


def _merged_criteria(stored: dict[str, Any], sent: dict[str, Any]) -> SearchCriteria:
    """The criteria a PATCH ends with: the merge patch of those sent before, checked whole."""
    merged = _merge_patch(stored, sent)
    return parse(Criteria, {"searchCriteria": merged}).search_criteria


@dataclass(frozen=True)
class Answer:
    """A question answered: the columns it sets, and a query's searchCriteria as answered."""

    account_id: UUID
    result: str | None
    day: Any
    items: list[dict[str, Any]]
    search: dict[str, Any] | None = None


def _answer_columns(answer: Answer, now: datetime) -> dict[str, Any]:
    return {
        "state": "done",
        "billing_account_id": answer.account_id,
        "qualification_result": answer.result,
        "qualification_date": answer.day,
        "answered_at": now,
        "expires_at": _expiry(now),
        "items": answer.items,
    }


def _answer_check(
    conn: psycopg.Connection,
    items: list[CheckItemIn],
    flags: dict[str, Any],
    now: datetime,
    today: Any,
) -> Answer:
    """The check's items, qualified as one order by a dry run: each item's result, reasons
    and alternates, shaped by the provide* flags."""
    flats = list(_flatten(items))
    ids = [flat.item_id for flat in flats]
    if len(set(ids)) != len(ids):
        raise unprocessable(f"{CHECK_ITEMS} ids must be unique within the qualification")
    if not any(
        f.item.product and (f.item.product.billing_account or f.item.product.id) for f in flats
    ):
        raise unprocessable(
            "a qualification needs a billing account: product.billingAccount on an item, or"
            " the product of a modify, delete or noChange item"
        )
    order = OrderRequest(
        billing_account_id=None,
        items=tuple(
            _order_item(
                flat.item_id,
                flat.item.action,
                flat.item.product_offering,
                flat.item.product,
                {
                    "productOrderItemRelationship": [
                        {"id": r.id, "relationshipType": r.relationship_type}
                        for r in flat.item.qualification_item_relationship
                    ]
                }
                if flat.item.qualification_item_relationship
                else {},
                flat.path,
                parent=flat.parent,
            )
            for flat in flats
        ),
        requested_start=_start([f.item for f in flats]),
        assign_pool_numbers=True,
    )
    for flat in flats:
        check_rated(conn, flat.item.product.billing_account if flat.item.product else None)
    verdict = _verdict(conn, order, now, today)
    problems = (*verdict.problems, *_category_problems(conn, flats))
    verdict = engine.Verdict(verdict.account_id, problems)
    bodies: dict[str, dict[str, Any]] = {}
    for flat in reversed(flats):  # children first: each body nests its own
        reasons = verdict.of(flat.item_id)
        answer = _item_body(
            conn,
            flat,
            reasons,
            with_reasons=flags.get("provideResultReason") is not False,
            alternates=_alternates(conn, order, flat, now, today)
            if reasons and flags.get("provideAlternative")
            else [],
            children=_nest(flats, bodies, flat.item_id),
        )
        if not flags.get("provideOnlyAvailable") or not reasons:
            bodies[flat.item_id] = answer
    return Answer(
        account_id=verdict.account_id,
        result="qualified" if not verdict.problems else "unqualified",
        day=order.requested_start or today,
        items=_nest(flats, bodies, None),
    )


def _answer_query(
    conn: psycopg.Connection, criteria: SearchCriteria, now: datetime, today: Any
) -> Answer:
    """The offerings the criteria's account can get: each candidate qualified as an add
    item by a dry run, listed when only a missing input stands against it."""
    account_ref_sent = criteria.product.billing_account
    if account_ref_sent is None:
        raise unprocessable("searchCriteria.product.billingAccount: the account to qualify for")
    check_rated(conn, account_ref_sent)
    if parties.get_billing_account(conn, account_ref_sent.id) is None:
        raise unprocessable(f"billingAccount {account_ref_sent.id} does not exist")
    category = (
        None if criteria.category is None else _category(conn, criteria.category, "searchCriteria")
    )
    if criteria.product_offering is not None:
        candidates = [criteria.product_offering.id]
        if category is not None and not repo.in_category(
            conn, category["id"], criteria.product_offering.id
        ):
            candidates = []
    elif category is not None:
        candidates = repo.sellable_in_categories(conn, [category["id"]], MAX_CANDIDATES + 1)
    else:
        candidates = repo.sellable_offerings(conn, MAX_CANDIDATES + 1)
        if len(candidates) > MAX_CANDIDATES:
            raise unprocessable(
                f"more than {MAX_CANDIDATES} offerings are for sale: name one in"
                " searchCriteria.productOffering"
            )
    qualified = []
    for offering_id in candidates:
        item = _order_item(
            "1", "add", ProductOfferingRef(id=offering_id), criteria.product, {}, "searchCriteria"
        )
        verdict = _verdict(conn, OrderRequest(billing_account_id=None, items=(item,)), now, today)
        if all(p.code in engine.NEEDS_INPUT for p in verdict.problems):
            qualified.append(offering_id)
    product = _product_body(conn, criteria.product)
    context: dict[str, Any] = {"product": product}
    if category is not None:
        context["category"] = category_ref(category)
    if criteria.promotion is not None:
        context["promotion"] = _promotion_body(criteria.promotion)
    related = _bundle_relationships(conn, qualified)
    answers = [
        {
            "id": str(index),
            "productOffering": _offering_ref(conn, offering_id),
            **context,
            **({"qualificationItemRelationship": related[index]} if related[index] else {}),
            "@type": "QueryProductOfferingQualificationItem",
        }
        for index, offering_id in enumerate(qualified, 1)
    ]
    search = criteria.model_dump(by_alias=True, exclude_none=True, mode="json")
    search |= context
    if criteria.product_offering is not None:
        search["productOffering"] = _offering_ref(conn, criteria.product_offering.id)
    if criteria.qualification_item_relationship:
        search["qualificationItemRelationship"] = _relationships(
            criteria.qualification_item_relationship
        )
    search["@type"] = "QueryProductOfferingQualificationItem"
    return Answer(account_ref_sent.id, None, today, answers, search)


def _insert(
    conn: psycopg.Connection,
    kind: str,
    uid: UUID | None,
    answer: Answer | None,
    details: dict[str, Any],
    now: datetime,
) -> Row:
    """A new qualification: answered (`done`), or `acknowledged` without a question."""
    return repo.insert(
        conn,
        uid=uid,
        kind=kind,
        state="done" if answer else "acknowledged",
        billing_account_id=answer.account_id if answer else None,
        qualification_result=answer.result if answer else None,
        qualification_date=answer.day if answer else None,
        now=now,
        expires_at=_expiry(now),
        items=answer.items if answer else [],
        details=details,
    )


# --- shared handlers ---


def _list(resource: str, request: Request, tx: Tx) -> TmfJSONResponse:
    filters: dict[str, tuple[str, listing.Converter]] = {
        "id": ("id", listing.as_uuid),
        "state": ("state", listing.as_str),
        "billingAccount.id": ("billing_account_id", listing.as_uuid),
    }
    if resource == CHECK:
        filters["qualificationResult"] = ("qualification_result", listing.as_str)
    query = listing.parse_list_query(request, filters=filters, attributes=ATTRIBUTES[resource])
    with tx() as conn:
        rows, more = repo.page(conn, KINDS[resource], query.where, query.offset, query.limit)
    return listing.list_response([qualification_body(row) for row in rows], more, query)


def _get(resource: str, raw_id: str, request: Request, tx: Tx) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, ATTRIBUTES[resource])
    with tx() as conn:
        row = repo.get(conn, KINDS[resource], parse_id(resource, raw_id))
        if row is None:
            raise not_found(resource, raw_id)
    return TmfJSONResponse(listing.select_fields(qualification_body(row), fields))


# a PATCH's question, answered again: (conn, row, merged details, now, today) -> the details
# with the question, and its answer (None: the question is unchanged, or still missing)
Reanswer = Callable[
    [psycopg.Connection, Row, dict[str, Any], datetime, Any], tuple[dict[str, Any], Answer | None]
]


def _patch(
    resource: str,
    raw_id: str,
    data: TmfModel,
    documents: dict[str, Any],
    server_set: dict[str, Any],
    reanswer: Reanswer,
    request: Request,
    tx: Tx,
    clock: Any,
) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, ATTRIBUTES[resource])
    now, today = clock.now(), clock.today()
    with tx() as conn:
        uid = parse_id(resource, raw_id)
        row = repo.get(conn, KINDS[resource], uid, lock=True)
        if row is None:
            raise not_found(resource, raw_id)
        found = row
        old = emit.before(conn, API, resource, lambda: qualification_body(found))
        changes: dict[str, Any] = meta_columns(data)
        details, answer = reanswer(
            conn, row, merge_documents(row["details"], documents), now, today
        )
        if answer is not None:
            changes |= _answer_columns(answer, now)
        if details != row["details"]:
            changes["details"] = details
        if changes:
            row = repo.update(conn, uid, changes | {"updated_at": now})
        new = qualification_body(row)
        check_server_set(server_set, new)  # a 422 rolls the new answer back
        emit.changed(conn, API, resource, old, new, at=now, state="state")
    return TmfJSONResponse(listing.select_fields(new, fields))


def _delete(resource: str, raw_id: str, request: Request, tx: Tx, clock: Any) -> Response:
    listing.no_query(request)
    with tx() as conn:
        uid = parse_id(resource, raw_id)
        row = repo.get(conn, KINDS[resource], uid, lock=True)
        if row is None:
            raise not_found(resource, raw_id)
        gone = qualification_body(row)
        repo.delete(conn, uid)
        emit.deleted(conn, API, resource, gone, at=clock.now())
    return Response(status_code=204)


# --- checkProductOfferingQualification ---


@router.get(f"/{CHECK}")
def list_qualification_checks(request: Request, tx: Tx) -> TmfJSONResponse:
    return _list(CHECK, request, tx)


@router.get(f"/{CHECK}/{{qualification_id}}")
def get_qualification_check(qualification_id: str, request: Request, tx: Tx) -> TmfJSONResponse:
    return _get(CHECK, qualification_id, request, tx)


@router.post(f"/{CHECK}")
def create_qualification_check(
    body: JsonBody, request: Request, tx: Tx, clock: ClockDep
) -> TmfJSONResponse:
    """Answers the check; without items it is acknowledged, answered once a PATCH sends them."""
    fields = listing.retrieve_fields(request, ATTRIBUTES[CHECK])
    check_type(body, TYPES[CHECK])
    uid = take_id(body)
    server_set = take_server_set(body, CREATE_SERVER_SET)
    data, documents = parse_documented(CheckCreate, body, DOCUMENTS, API, f"{TYPES[CHECK]}_FVO")
    items: list[CheckItemIn] | None = data.check_product_offering_qualification_item
    flags = _flags(data)
    details = without_nulls({**documents, **flags})
    if items is not None:
        details[QUESTION] = _question_items(items)
    now, today = clock.now(), clock.today()
    with tx() as conn:
        claim_id(conn, repo.TABLE, uid)
        answer = None if items is None else _answer_check(conn, items, flags, now, today)
        row = _insert(conn, "check", uid, answer, details, now)
        row = with_meta(conn, repo.TABLE, row, data)
        new = qualification_body(row)
        check_server_set(server_set, new)
        emit.created(conn, API, CHECK, new, at=now)
    return created(listing.select_fields(new, fields))


@router.patch(f"/{CHECK}/{{qualification_id}}")
def patch_qualification_check(
    qualification_id: str, body: MergePatchBody, request: Request, tx: Tx, clock: ClockDep
) -> TmfJSONResponse:
    """Changes what describes the check; items or provide* flags sent ask it again: the dry
    run answers the question they make, as a POST would."""
    check_type(body, TYPES[CHECK])
    server_set = take_server_set(body, PATCH_SERVER_SET[CHECK])
    data, documents = parse_documented(CheckPatch, body, DOCUMENTS, API, f"{TYPES[CHECK]}_MVO")
    not_null(data, "check_product_offering_qualification_item")
    sent_items: list[CheckItemPatch] | None = data.check_product_offering_qualification_item
    sent_flags = _flags(data, sent_only=True)

    def reanswer(
        conn: psycopg.Connection, row: Row, details: dict[str, Any], now: datetime, today: Any
    ) -> tuple[dict[str, Any], Answer | None]:
        details = merge_documents(details, sent_flags)
        items: list[CheckItemIn]
        if sent_items is not None:
            items = list(sent_items)
            details[QUESTION] = _question_items(items)
        elif not sent_flags or row["state"] != "done":
            return details, None  # nothing asked again, or still nothing to ask
        elif QUESTION not in row["details"]:
            raise unprocessable(NO_QUESTION)
        else:
            items = STORED_ITEMS.validate_python(row["details"][QUESTION])
        return details, _answer_check(conn, items, details, now, today)

    return _patch(
        CHECK, qualification_id, data, documents, server_set, reanswer, request, tx, clock
    )


@router.delete(f"/{CHECK}/{{qualification_id}}", status_code=204, response_class=Response)
def delete_qualification_check(
    qualification_id: str, request: Request, tx: Tx, clock: ClockDep
) -> Response:
    return _delete(CHECK, qualification_id, request, tx, clock)


# --- queryProductOfferingQualification ---


@router.get(f"/{QUERY}")
def list_qualification_queries(request: Request, tx: Tx) -> TmfJSONResponse:
    return _list(QUERY, request, tx)


@router.get(f"/{QUERY}/{{qualification_id}}")
def get_qualification_query(qualification_id: str, request: Request, tx: Tx) -> TmfJSONResponse:
    return _get(QUERY, qualification_id, request, tx)


@router.post(f"/{QUERY}")
def create_qualification_query(
    body: JsonBody, request: Request, tx: Tx, clock: ClockDep
) -> TmfJSONResponse:
    """Lists the offerings the criteria's account can get; without searchCriteria the query
    is acknowledged (nothing is searched), answered once a PATCH sends them."""
    fields = listing.retrieve_fields(request, ATTRIBUTES[QUERY])
    check_type(body, TYPES[QUERY])
    uid = take_id(body)
    server_set = take_server_set(body, CREATE_SERVER_SET)
    data, documents = parse_documented(QueryCreate, body, DOCUMENTS, API, f"{TYPES[QUERY]}_FVO")
    criteria: SearchCriteria | None = data.search_criteria
    now, today = clock.now(), clock.today()
    with tx() as conn:
        claim_id(conn, repo.TABLE, uid)
        answer = None if criteria is None else _answer_query(conn, criteria, now, today)
        details = without_nulls(documents)
        if criteria is not None and answer is not None:
            details[QUESTION] = criteria.model_dump(by_alias=True, exclude_none=True, mode="json")
            details["searchCriteria"] = answer.search
        row = _insert(conn, "query", uid, answer, details, now)
        row = with_meta(conn, repo.TABLE, row, data)
        new = qualification_body(row)
        check_server_set(server_set, new)
        emit.created(conn, API, QUERY, new, at=now)
    return created(listing.select_fields(new, fields))


@router.patch(f"/{QUERY}/{{qualification_id}}")
def patch_qualification_query(
    qualification_id: str, body: MergePatchBody, request: Request, tx: Tx, clock: ClockDep
) -> TmfJSONResponse:
    """Changes what describes the query; searchCriteria sent (a merge patch of the criteria
    sent before) ask it again: the offerings are listed anew, as a POST would."""
    check_type(body, TYPES[QUERY])
    server_set = take_server_set(body, PATCH_SERVER_SET[QUERY])
    sent_criteria = copy.deepcopy(body.get("searchCriteria"))
    data, documents = parse_documented(QueryPatch, body, DOCUMENTS, API, f"{TYPES[QUERY]}_MVO")
    not_null(data, "search_criteria")

    def reanswer(
        conn: psycopg.Connection, row: Row, details: dict[str, Any], now: datetime, today: Any
    ) -> tuple[dict[str, Any], Answer | None]:
        if sent_criteria is None:
            return details, None
        if row["state"] == "done" and QUESTION not in row["details"]:
            raise unprocessable(NO_QUESTION)
        criteria = _merged_criteria(row["details"].get(QUESTION, {}), sent_criteria)
        answer = _answer_query(conn, criteria, now, today)
        question = criteria.model_dump(by_alias=True, exclude_none=True, mode="json")
        return details | {QUESTION: question, "searchCriteria": answer.search}, answer

    return _patch(
        QUERY, qualification_id, data, documents, server_set, reanswer, request, tx, clock
    )


@router.delete(f"/{QUERY}/{{qualification_id}}", status_code=204, response_class=Response)
def delete_qualification_query(
    qualification_id: str, request: Request, tx: Tx, clock: ClockDep
) -> Response:
    return _delete(QUERY, qualification_id, request, tx, clock)

"""Each self-care request is bound to one customer (#732, docs/decisions/users.md
"Requests bound to one customer"): the app names the TMF629 customer it acts for in
`X-Bss-Customer-Id`, and what the request reads or names must be that customer's.

RULES has one entry for every operation the credential may call. `authenticate` runs the
check before the handler, in a transaction of its own. BSS_SELFCARE_BINDING=warn only logs
and counts what `enforce` refuses."""

import logging
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Annotated, Any
from uuid import UUID

import psycopg
from fastapi import Depends, Request

from app.api import tmfjson
from app.api.deps import check_json_depth
from app.api.errors import TmfError, bad_request, not_found, unprocessable
from app.clock import Clock
from app.config import settings
from app.events.types import BASES
from app.selfcare_principal import (
    BSS_ACCOUNT,
    CUSTOMER_HEADER,
    NUMBER_OWNER,
    PRINCIPAL,
    request_principal,
)

log = logging.getLogger("app.selfcare_binding")


class Unbound:
    """Not about a customer: the catalog, a person before the customer exists, sign-in."""


@dataclass(frozen=True)
class Item:
    """The object the path parameter names, and every object a POST body names."""

    kind: str
    param: str


@dataclass(frozen=True)
class Listed:
    """A list must carry this filter, naming an object of the customer: filters are ANDed,
    so every row is then the customer's."""

    param: str
    kind: str


class Body:
    """Every object the body names."""


class NewCustomer(Body):
    """And the customer created is the bound one."""


Rule = Unbound | Item | Listed | Body
UNBOUND = Unbound()


def _reads(api: str, resource: str, param: str, listed: Listed) -> dict[tuple[str, str], Rule]:
    path = f"{BASES[api]}/{resource}"
    return {("GET", path): listed, ("GET", f"{path}/{{{param}}}"): Item(resource, param)}


ACCOUNT = "billingAccount"
PRODUCT_USAGE = "/tmf-api/productUsageManagement/v5/productUsage"  # no events: not in BASES
_BY_ACCOUNT = Listed("billingAccount.id", ACCOUNT)
_BY_PARTY_ACCOUNT = Listed("partyAccount.id", ACCOUNT)
_BY_CUSTOMER = Listed("relatedParty.id", "customer")
_IN_ACCOUNT = Item(ACCOUNT, "account_id")
RULES: dict[tuple[str, str], Rule] = {
    **_reads("TMF629", "customer", "customer_id", Listed("id", "customer")),
    **_reads("TMF666", ACCOUNT, "account_id", _BY_CUSTOMER),
    **_reads("TMF637", "product", "product_id", _BY_ACCOUNT),
    **_reads("TMF639", "resource", "resource_id", Listed("id", "resource")),
    **_reads("TMF678", "customerBill", "bill_id", _BY_ACCOUNT),
    **_reads("TMF678", "appliedCustomerBillingRate", "rate_id", _BY_ACCOUNT),
    **_reads("TMF621", "troubleTicket", "ticket_id", _BY_CUSTOMER),
    **_reads("TMF654", "bucket", "bucket_id", _BY_PARTY_ACCOUNT),
    **_reads("TMF654", "accumulatedBalance", "balance_id", _BY_PARTY_ACCOUNT),
    **_reads("TMF622", "productOrder", "order_id", _BY_ACCOUNT),
    ("GET", PRODUCT_USAGE): Listed("product.id", "product"),
    ("GET", f"{PRODUCT_USAGE}/{{usage_id}}"): Item("productUsage", "usage_id"),
    ("GET", f"{BASES['TMF670']}/paymentMethod"): Listed("account.id", ACCOUNT),
    ("DELETE", f"{BASES['TMF670']}/paymentMethod/{{method_id}}"): Item(
        "paymentMethod", "method_id"
    ),
    ("GET", f"{BASES['TMF620']}/productOffering"): UNBOUND,
    ("GET", f"{BASES['TMF620']}/productOffering/{{offering_id}}"): UNBOUND,
    ("GET", f"{BASES['TMF620']}/productOfferingPrice/{{price_id}}"): UNBOUND,
    ("GET", NUMBER_OWNER): UNBOUND,
    ("POST", f"{BASES['TMF632']}/individual"): UNBOUND,
    ("POST", f"{BASES['TMF629']}/customer"): NewCustomer(),
    ("POST", f"{BASES['TMF666']}/{ACCOUNT}"): Body(),
    ("POST", f"{BASES['TMF670']}/paymentMethod"): Body(),
    ("POST", f"{BASES['TMF622']}/productOrder"): Body(),
    ("POST", f"{BASES['TMF621']}/troubleTicket"): Body(),
    ("POST", f"{BSS_ACCOUNT}/cardTopup"): _IN_ACCOUNT,
    ("GET", f"{BSS_ACCOUNT}/cardTopup/{{command_id}}"): _IN_ACCOUNT,
    ("GET", f"{BSS_ACCOUNT}/autoTopup"): _IN_ACCOUNT,
    ("PATCH", f"{BSS_ACCOUNT}/autoTopup"): _IN_ACCOUNT,
    ("GET", f"{BSS_ACCOUNT}/firstCharge"): _IN_ACCOUNT,
    ("GET", f"{BSS_ACCOUNT}/transactions"): _IN_ACCOUNT,
}


# --- whose is it: one statement by key ---


def _of_account(table: str, key: str = "id") -> str:
    return (
        f"SELECT 1 FROM {table} t JOIN billing_account a ON a.id = t.billing_account_id"  # noqa: S608 - fixed names
        f" WHERE t.{key} = %(id)s AND a.customer_id = %(customer)s"
    )


# A number is its holder's from the claim to the day it is released: not the next customer's
# before, nor the previous one's after.
OWNED = {
    ACCOUNT: "SELECT 1 FROM billing_account WHERE id = %(id)s AND customer_id = %(customer)s",
    "troubleTicket": "SELECT 1 FROM trouble_ticket WHERE id = %(id)s"
    " AND customer_id = %(customer)s",
    "product": _of_account("product"),
    "customerBill": _of_account("customer_bill"),
    "appliedCustomerBillingRate": _of_account("applied_customer_billing_rate"),
    "productOrder": _of_account("product_order"),
    "paymentMethod": _of_account("payment_method"),
    "accumulatedBalance": _of_account("prepaid_bucket", "accumulated_balance_id"),
    "bucket": f"{_of_account('prepaid_bucket')}"
    f" UNION ALL {_of_account('allowance_bucket_key', 'bucket_id')}",
    "productUsage": "SELECT 1 FROM usage_record u JOIN product p ON p.id = u.product_id"
    " JOIN billing_account a ON a.id = coalesce(u.billing_account_id, p.billing_account_id)"
    " WHERE u.id = %(id)s AND a.customer_id = %(customer)s",
    "resource": "SELECT 1 FROM number_assignment n JOIN product p ON p.id = n.product_id"
    " JOIN billing_account a ON a.id = p.billing_account_id"
    " WHERE n.subscriber_number_id = %(id)s AND n.cancelled_at IS NULL"
    " AND (n.released_on IS NULL OR n.released_on > %(today)s) AND a.customer_id = %(customer)s"
    " UNION ALL SELECT 1 FROM subscriber_number s JOIN product p ON p.id = s.sim_product_id"
    " JOIN billing_account a ON a.id = p.billing_account_id"
    " WHERE s.id = %(id)s AND s.sim_state IN ('reserved', 'active')"
    " AND a.customer_id = %(customer)s",
}


def _others(table: str) -> str:
    return (
        f"SELECT t.id FROM {table} t JOIN billing_account a ON a.id = t.billing_account_id"  # noqa: S608 - fixed names
        " WHERE t.id = ANY(%(ids)s) AND a.customer_id <> %(customer)s"
    )


# What a create can name and another customer has. An id nobody has is the handler's to
# refuse, a catalog id is nobody's. A person or a financial account is another customer's
# when only others use it.
FOREIGN = " UNION ALL ".join(
    [
        "SELECT id FROM customer WHERE id = ANY(%(ids)s) AND id <> %(customer)s",
        "SELECT c.party_id FROM customer c WHERE c.party_id = ANY(%(ids)s)"
        " AND NOT EXISTS (SELECT 1 FROM customer m"
        " WHERE m.party_id = c.party_id AND m.id = %(customer)s)",
        "SELECT id FROM billing_account WHERE id = ANY(%(ids)s) AND customer_id <> %(customer)s",
        "SELECT b.financial_account_id FROM billing_account b"
        " WHERE b.financial_account_id = ANY(%(ids)s)"
        " AND NOT EXISTS (SELECT 1 FROM billing_account m"
        " WHERE m.financial_account_id = b.financial_account_id"
        " AND m.customer_id = %(customer)s)",
        "SELECT id FROM trouble_ticket WHERE id = ANY(%(ids)s) AND customer_id <> %(customer)s",
        *map(_others, ("product", "product_order", "payment_method", "customer_bill")),
        "SELECT n.subscriber_number_id FROM number_assignment n"
        " JOIN product p ON p.id = n.product_id"
        " JOIN billing_account a ON a.id = p.billing_account_id"
        " WHERE n.subscriber_number_id = ANY(%(ids)s) AND n.cancelled_at IS NULL"
        " AND (n.released_on IS NULL OR n.released_on > %(today)s)"
        " AND a.customer_id <> %(customer)s",
    ]
)


def _uuid(raw: Any) -> UUID | None:
    try:
        return UUID(raw) if isinstance(raw, str) else None
    except ValueError:
        return None


def named_ids(body: Any) -> Iterator[UUID]:
    """Every `id` of a JSON document that is a UUID, at any depth (at most 64: the body's
    depth was checked): a reference the API gains later is covered without a rule here."""
    if isinstance(body, dict):
        if (uid := _uuid(body.get("id"))) is not None:
            yield uid
        for value in body.values():
            yield from named_ids(value)
    elif isinstance(body, list):
        for value in body:
            yield from named_ids(value)


class Refused(Exception):
    def __init__(self, reason: str, error: TmfError) -> None:
        super().__init__(error.message)
        self.reason = reason  # the metric's label
        self.error = error


def _bound_customer(request: Request) -> UUID:
    sent = request.headers.getlist(CUSTOMER_HEADER)
    customer = _uuid(sent[0]) if len(sent) == 1 else None
    if customer is None:
        raise Refused("header", bad_request("X-Bss-Customer-Id must name one customer"))
    return customer


def _owned(
    conn: psycopg.Connection, kind: str, uid: UUID | None, customer: UUID, clock: Clock
) -> bool:
    if uid is None:
        return False
    if kind == "customer":
        return uid == customer
    values = {"id": uid, "customer": customer, "today": clock.today()}
    return conn.execute(OWNED[kind], values).fetchone() is not None


def _check_body(
    conn: psycopg.Connection, rule: Rule, body: Any, customer: UUID, clock: Clock
) -> None:
    if not isinstance(body, dict):
        return  # not a JSON object: the handler's 400 or 415
    if isinstance(rule, NewCustomer) and _uuid(body.get("id")) != customer:
        raise Refused("body", unprocessable("id must be the customer X-Bss-Customer-Id names"))
    ids = list(set(named_ids(body)))
    values = {"ids": ids, "customer": customer, "today": clock.today()}
    found = conn.execute(FOREIGN, values).fetchone() if ids else None
    if found is not None:
        raise Refused("body", unprocessable(f"{found[0]} does not exist"))


def _check(request: Request, tx: Any, clock: Clock, body: Any) -> None:
    rule = RULES.get((request.method, request.scope["route"].path))
    if isinstance(rule, Unbound):
        return
    if rule is None:  # tests/internal/test_selfcare_binding.py: never merged
        raise Refused("rule", TmfError(403, "the operation has no ownership rule"))
    customer = _bound_customer(request)
    with tx() as conn:
        if isinstance(rule, Item):
            raw = request.path_params[rule.param]
            if not _owned(conn, rule.kind, _uuid(raw), customer, clock):
                raise Refused("item", not_found(rule.kind, raw))
        elif isinstance(rule, Listed):
            sent = request.query_params.getlist(rule.param)
            if len(sent) != 1:
                raise Refused("list", TmfError(403, f"the list needs the filter {rule.param}"))
            if not _owned(conn, rule.kind, _uuid(sent[0]), customer, clock):
                raise Refused("list", not_found(rule.kind, sent[0]))
        if request.method == "POST":
            _check_body(conn, rule, body, customer, clock)


async def selfcare_body(request: Request) -> Any:
    """The JSON body of a self-care POST, else None. Read here because `authenticate` is
    synchronous; Starlette keeps the bytes for the handler."""
    if request_principal.get() != PRINCIPAL or request.method != "POST":
        return None
    raw = await request.body()
    check_json_depth(raw)
    try:
        return tmfjson.loads(raw)
    except tmfjson.InvalidJSON:
        return None


SelfcareBody = Annotated[Any, Depends(selfcare_body)]


def bind(request: Request, tx: Any, clock: Clock, body: Any) -> None:
    try:
        _check(request, tx, clock, body)
    except Refused as refused:
        from app import metrics  # here: app.metrics imports app.internal, which imports app.auth

        route = request.scope["route"].path
        enforce = settings.bss_selfcare_binding == "enforce"
        metrics.SELFCARE_UNBOUND.labels(request.method, route, refused.reason).inc()
        log.warning(
            "selfcare binding: %s %s %s (%s): %s",
            "refused" if enforce else "would refuse",
            request.method, route, refused.reason, refused,
        )  # fmt: skip
        if enforce:
            raise refused.error from None

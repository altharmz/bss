"""Bundles (TMF620 isBundle / bundledProductOffering, TMF622 nested items, TMF637
productRelationship `bundles`).

docs/decisions/catalog.md#bundles-2026-11-30-issue-531. A bundle offering has `isBundle:
true` and a non-empty `bundledProductOffering[]`; each entry's `bundledProductOfferingOption`
says how many members of that offering a bundle has (lower limit, default, upper limit;
without an option exactly one).

An order names a bundle's members as `add` items nested under the bundle's add item (a
family plan sends each line's number there); for each bundled offering the client sends
none of, the server adds that offering's default count. The members are products of their
own (`product.bundle_product_id`), never billed: the bundle's prices are. On a prepaid
account (#544) only the bundle is bought and renewed; a member has no funded interval and
its entitlement follows its bundle's grant (app/billing/entitlement.py `grant_of`), and the
bundle and its members are plans (offeringKind), never add-ons or pay-as-you-go lines.

A member changes only with its bundle: a delete or a status change (suspend, resume) of a
bundle gets one nested item of the same action for each live member the client did not
send, so every product is ended or changed by its own item and cancelProductOrder undoes
the tree together. Number, device and E911 changes of a member stay its own.
"""

from collections import defaultdict
from dataclasses import dataclass, replace
from typing import Any, Protocol
from uuid import UUID

import psycopg

from app.network import kind as offering_kind
from app.repository import catalog, products
from app.repository._sql import Row

ENDED = frozenset({"terminated", "cancelled", "aborted"})


class _Item(Protocol):  # app/ordering/process.py ItemRequest (imported there, not here)
    item_id: str
    action: str
    product_offering_id: UUID | None
    product_id: UUID | None
    parent_item_id: str | None
    product_status: str | None
    lifecycle: bool
    dunning: bool
    bundled: bool


@dataclass(frozen=True)
class Bundled:
    """One entry of a bundle offering's bundledProductOffering[]."""

    offering: Row
    lower: int
    default: int
    upper: int


def is_bundle(details: dict[str, Any] | None) -> bool:
    return bool((details or {}).get("isBundle"))


def _count(option: dict[str, Any], name: str) -> int | None:
    value = option.get(name)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be a whole number")
    return value


def members_of(
    conn: psycopg.Connection, offering: Row
) -> tuple[list[Bundled], tuple[str, str] | None]:
    """A bundle offering's member offerings with their limits, or the problem that keeps it
    from being ordered (code, reason)."""
    details = offering["details"] or {}
    if details.get("bundledGroupProductOffering"):
        return [], (
            "bundleGroupsUnsupported",
            "choice groups (bundledGroupProductOffering) cannot be ordered yet",
        )
    entries = details.get("bundledProductOffering") or []
    if not entries:
        return [], ("bundleEmpty", f"bundle {offering['name']} names no bundledProductOffering")
    out: list[Bundled] = []
    seen: set[UUID] = set()
    for entry in entries:
        raw = entry.get("id")
        try:
            offering_id = UUID(str(raw))
        except ValueError:
            offering_id = None
        member = None if offering_id is None else catalog.get_product_offering(conn, offering_id)
        if member is None or not member["is_sellable"] or member["lifecycle_status"] != "Active":
            return [], ("bundleOfferingUnknown", f"bundled productOffering {raw} is not for sale")
        if is_bundle(member["details"]):
            return [], ("bundleNested", f"bundled productOffering {member['name']} is a bundle")
        if member["id"] in seen:
            return [], ("bundleOptionInvalid", f"bundled productOffering {raw} is listed twice")
        seen.add(member["id"])
        option = entry.get("bundledProductOfferingOption") or {}
        try:
            lower = _count(option, "numberRelOfferLowerLimit")
            default = _count(option, "numberRelOfferDefault")
            upper = _count(option, "numberRelOfferUpperLimit")
        except ValueError as exc:
            return [], ("bundleOptionInvalid", f"bundled productOffering {raw}: {exc}")
        default = default if default is not None else (lower if lower is not None else 1)
        lower = default if lower is None else lower
        upper = default if upper is None else upper
        if not 0 <= lower <= default <= upper or upper == 0:
            return [], (
                "bundleOptionInvalid",
                f"bundled productOffering {raw}: needs 0 <= lower ({lower}) <= default"
                f" ({default}) <= upper ({upper}), upper at least 1",
            )
        out.append(Bundled(member, lower, default, upper))
    return out, None


def _kind_problem(offering: Row, bundled: list[Bundled]) -> tuple[str, str] | None:
    """On prepaid a bundle and its members are plans: the bundle is renewed, its members
    are lines that live on its paid period (#544)."""
    for found in [offering, *(b.offering for b in bundled)]:
        if (kind := offering_kind.kind_of(found["details"])) != offering_kind.PLAN:
            return (
                "bundleMemberKind",
                f"productOffering {found['name']} is a {kind} offering: a prepaid bundle"
                " and its members are plans",
            )
    return None


def _flatten(roots: list[Any], children: dict[str | None, list[Any]]) -> list[Any]:
    out = []
    for item in roots:
        out.append(item)
        out += _flatten(children.get(item.item_id, []), children)
    return out


def expand(
    conn: psycopg.Connection, items: tuple[Any, ...], *, prepaid: bool
) -> tuple[tuple[Any, ...], list[tuple[str, str, str]]]:
    """The order's items with each bundle's members (sent ones marked `bundled`, missing
    ones added after them) and the problems found: (item id, code, reason). An item with a
    problem gets no members added; the problem rejects the order anyway."""
    problems: list[tuple[str, str, str]] = []
    children: dict[str | None, list[Any]] = defaultdict(list)
    for item in items:
        children[item.parent_item_id].append(item)
    used = {item.item_id for item in items}
    named = {item.product_id for item in items if item.product_id is not None}

    def new_id(parent: str) -> str:
        n = 1
        while f"{parent}.{n}" in used:
            n += 1
        used.add(f"{parent}.{n}")
        return f"{parent}.{n}"

    for item in items:
        if item.action == "add" and item.product_offering_id is not None:
            offering = catalog.get_product_offering(conn, item.product_offering_id)
            if offering is None or not is_bundle(offering["details"]):
                continue  # an unknown offering is refused by processing
            bundled, problem = members_of(conn, offering)
            if problem is None and prepaid:
                problem = _kind_problem(offering, bundled)
            if problem is not None:
                problems.append((item.item_id, *problem))
                continue
            limits = {b.offering["id"]: b for b in bundled}
            sent: dict[UUID, int] = defaultdict(int)
            kids = children[item.item_id]
            for index, kid in enumerate(kids):
                if kid.action != "add":
                    continue
                if kid.product_offering_id not in limits:
                    problems.append(
                        (
                            kid.item_id,
                            "bundleOfferingNotIncluded",
                            f"its productOffering is not bundled in {offering['name']}",
                        )
                    )
                    continue
                sent[kid.product_offering_id] += 1
                kids[index] = replace(kid, bundled=True)
            for b in bundled:
                count = sent.get(b.offering["id"], 0)
                if count == 0:
                    kids += [
                        type(item)(
                            item_id=new_id(item.item_id),
                            action="add",
                            product_offering_id=b.offering["id"],
                            parent_item_id=item.item_id,
                            bundled=True,
                        )
                        for _ in range(b.default)
                    ]
                elif not b.lower <= count <= b.upper:
                    problems.append(
                        (
                            item.item_id,
                            "bundleCardinality",
                            f"{count} x {b.offering['name']}: the bundle takes"
                            f" {b.lower} to {b.upper}",
                        )
                    )
    cascading = [
        i
        for i in items
        if i.product_id is not None
        and (i.action == "delete" or (i.action == "modify" and i.product_status is not None))
    ]
    members = products.bundle_members(conn, [i.product_id for i in cascading])
    for item in cascading:
        kids = children[item.item_id]
        for member in members.get(item.product_id, []):
            if member["status"] in ENDED or member["termination_date"] is not None:
                continue
            index = next(
                (
                    n
                    for n, kid in enumerate(kids)
                    if kid.product_id == member["id"]
                    and kid.action == item.action
                    and kid.product_status == item.product_status
                ),
                None,
            )
            if index is not None:
                kids[index] = replace(kids[index], bundled=True)
            elif member["id"] not in named:  # named elsewhere: refused as bundleMember
                kids.append(
                    type(item)(
                        item_id=new_id(item.item_id),
                        action=item.action,
                        product_id=member["id"],
                        parent_item_id=item.item_id,
                        product_status=item.product_status,
                        lifecycle=item.lifecycle,
                        dunning=item.dunning,
                        bundled=True,
                    )
                )
    return tuple(_flatten(children[None], children)), problems


def member_problem(item: _Item, product: Row) -> tuple[str, str] | None:
    """A delete, status or offering change of a member that does not come with the same
    change of its bundle."""
    if product.get("bundle_product_id") is None or item.bundled:
        return None
    return (
        "bundleMember",
        f"the product is a member of bundle {product['bundle_product_id']}: it changes with"
        " its bundle",
    )


def offering_change_problem(
    conn: psycopg.Connection, item: _Item, product: Row
) -> tuple[str, str] | None:
    """An offering change of a bundle, or to a bundle offering (follow-up #579)."""
    target = catalog.get_product_offering(conn, item.product_offering_id)
    if products.bundle_members(conn, [product["id"]]) or (
        target is not None and is_bundle(target["details"])
    ):
        return ("bundleOfferingChange", "a bundle's offering cannot change yet")
    return None

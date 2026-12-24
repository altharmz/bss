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

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import date
from typing import Any, Protocol
from uuid import UUID

import psycopg

from app.network import kind as offering_kind
from app.repository import catalog, products
from app.repository._sql import Row, fetch_one, present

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
    details: dict[str, Any] | None


@dataclass(frozen=True)
class Bundled:
    """One entry of a bundle offering's bundledProductOffering[]."""

    offering: Row
    lower: int
    default: int
    upper: int
    groups: tuple[tuple[int, ...], ...]


@dataclass(frozen=True)
class Group:
    name: str
    path: tuple[int, ...]
    lower: int
    upper: int | None


class InvalidBundle(ValueError):
    def __init__(self, code: str, reason: str):
        super().__init__(reason)
        self.problem = (code, reason)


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
    try:
        members, _ = _definition(conn, offering)
    except InvalidBundle as exc:
        return [], exc.problem
    return members, None


def _definition(conn, offering: Row) -> tuple[list[Bundled], list[Group]]:
    out: list[Bundled] = []
    groups: list[Group] = []
    seen: set[UUID] = set()

    def visit(details, path=(), ancestors=()):
        offset = len(out)
        for entry in details.get("bundledProductOffering") or ():
            member = _member(conn, entry, ancestors)
            if member.offering["id"] in seen:
                raise InvalidBundle(
                    "bundleOptionInvalid",
                    f"bundled productOffering {member.offering['id']} is listed twice",
                )
            seen.add(member.offering["id"])
            out.append(member)
        for index, child in enumerate(details.get("bundledGroupProductOffering") or ()):
            child_path = (*path, index)
            name = child.get("name") or child.get("id") or str(child_path)
            option = child.get("bundledGroupProductOfferingOption") or {}
            try:
                lower = _count(option, "numberRelOfferLowerLimit") or 0
                upper = _count(option, "numberRelOfferUpperLimit")
            except ValueError as exc:
                raise InvalidBundle("bundleOptionInvalid", f"choice group {name}: {exc}") from exc
            if lower < 0 or (upper is not None and upper < lower):
                raise InvalidBundle("bundleOptionInvalid", f"choice group {name}: invalid limits")
            groups.append(Group(name, child_path, lower, upper))
            visit(child, child_path, (*ancestors, child_path))
        if len(out) == offset:
            raise InvalidBundle("bundleEmpty", "a bundle or choice group names no member offerings")

    visit(offering["details"] or {})
    return out, groups


def _member(conn, entry, groups) -> Bundled:
    raw = entry.get("id")
    try:
        offering_id = UUID(str(raw))
    except ValueError:
        offering_id = None
    member = None if offering_id is None else catalog.get_product_offering(conn, offering_id)
    if member is None or not member["is_sellable"] or member["lifecycle_status"] != "Active":
        raise InvalidBundle(
            "bundleOfferingUnknown", f"bundled productOffering {raw} is not for sale"
        )
    option = entry.get("bundledProductOfferingOption") or {}
    try:
        lower = _count(option, "numberRelOfferLowerLimit")
        default = _count(option, "numberRelOfferDefault")
        upper = _count(option, "numberRelOfferUpperLimit")
    except ValueError as exc:
        raise InvalidBundle("bundleOptionInvalid", f"bundled productOffering {raw}: {exc}") from exc
    default = default if default is not None else (lower if lower is not None else int(not groups))
    lower = default if lower is None else lower
    upper = (max(1, default) if groups else default) if upper is None else upper
    if not 0 <= lower <= default <= upper or upper == 0:
        raise InvalidBundle(
            "bundleOptionInvalid",
            f"bundled productOffering {raw}: needs 0 <= lower ({lower}) <= default"
            f" ({default}) <= upper ({upper}), upper at least 1",
        )
    return Bundled(member, lower, default, upper, groups)


def _catalog_tree(conn, offering, prepaid, ancestors, definitions):
    uid = offering["id"]
    if uid in ancestors:
        raise InvalidBundle("bundleCycle", f"bundle {offering['name']} includes itself")
    if uid in definitions:
        return
    members, groups = _definition(conn, offering)
    if prepaid and (problem := _kind_problem(offering, members)):
        raise InvalidBundle(*problem)
    for member in members:
        if is_bundle(member.offering["details"]):
            _catalog_tree(conn, member.offering, prepaid, ancestors | {uid}, definitions)
    definitions[uid] = members, groups


def _validate_counts(item_id, members, groups, counts):
    problems = []
    totals: Counter[Any] = Counter()
    for member in members:
        count = counts[member.offering["id"]]
        if not member.lower <= count <= member.upper:
            problems.append(
                (
                    item_id,
                    "bundleCardinality",
                    f"{count} x {member.offering['name']}: the bundle takes"
                    f" {member.lower} to {member.upper}",
                )
            )
        for path in member.groups:
            totals[path] += count
    for group in groups:
        count = totals[group.path]
        if count < group.lower or (group.upper is not None and count > group.upper):
            problems.append(
                (
                    item_id,
                    "bundleGroupCardinality",
                    f"{group.name} has {count} members, outside its selection limits",
                )
            )
    return problems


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
    conn: psycopg.Connection, items: tuple[Any, ...], *, prepaid: bool, start: date, today: date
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

    definitions: dict[Any, Any] = {}

    def cascade(item, members, action):
        kids = children[item.item_id]
        for member in members:
            index = next(
                (
                    n
                    for n, kid in enumerate(kids)
                    if kid.product_id == member["id"]
                    and kid.action == action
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
                        action=action,
                        product_id=member["id"],
                        parent_item_id=item.item_id,
                        product_status=item.product_status,
                        lifecycle=item.lifecycle,
                        dunning=item.dunning,
                        bundled=True,
                    )
                )
            else:
                problems.append((item.item_id, "bundleMember", "nest the member under its bundle"))

    def visit(item):
        kids = children[item.item_id]
        existing = live_members(conn, item.product_id, start) if item.product_id else []
        if item.action == "delete" or item.product_status is not None:
            targets = existing
            if item.lifecycle and item.product_status is not None:
                targets = [
                    member
                    for member in existing
                    if member["status"] != "pendingActive"
                    and bool(member["manually_suspended"]) == (item.product_status == "active")
                ]
            cascade(item, targets, item.action)
        product = products.get_product(conn, item.product_id) if item.product_id else None
        current_id = (
            products.offering_on(conn, product["id"], start)
            if product and product["product_offering_id"]
            else None
        )
        current = catalog.get_product_offering(conn, current_id) if current_id else None
        target = (
            catalog.get_product_offering(conn, item.product_offering_id)
            if item.product_offering_id
            else current
        )
        current_bundle = current is not None and is_bundle(current["details"])
        target_bundle = target is not None and is_bundle(target["details"])
        editing = membership_only(item)
        changing = item.action == "modify" and item.product_offering_id is not None
        controlled = (changing and (current_bundle or target_bundle or existing)) or editing
        if (
            item.product_id is not None
            and (current_bundle or existing or controlled)
            and (controlled or item.action == "delete" or item.product_status is not None)
        ):
            waiting = pending_membership(conn, item.product_id, today)
            can_suspend = (
                item.lifecycle
                and item.product_status == "suspended"
                and waiting
                and waiting["mode"] == "renewal"
                and waiting["quote"] is None
            )
            if waiting and not can_suspend:
                problems.append((item.item_id, "openModifyItem", "a bundle change is pending"))
        if editing and (
            not current_bundle or not any(k.action in {"add", "delete", "modify"} for k in kids)
        ):
            problems.append(
                (item.item_id, "bundleMember", "a membership edit needs a bundle and member items")
            )
        if changing and controlled and not target_bundle:
            cascade(item, existing, "delete")
        if (item.action == "add" and target_bundle) or controlled:
            try:
                if (
                    prepaid
                    and changing
                    and (
                        current is None
                        or target is None
                        or any(
                            offering_kind.kind_of(o["details"]) != offering_kind.PLAN
                            for o in (current, target)
                        )
                    )
                ):
                    raise InvalidBundle(
                        "bundleMemberKind", "a prepaid bundle changes between plans"
                    )
                if target_bundle:
                    _catalog_tree(conn, target, prepaid, set(), definitions)
                members, groups = (
                    definitions[present(target, "product offering")["id"]]
                    if target_bundle
                    else ([], [])
                )
                arrange(item, members, groups, existing, defaults=not editing)
            except InvalidBundle as exc:
                problems.append((item.item_id, *exc.problem))
        for kid in kids:
            visit(kid)

    def arrange(item, members, groups, existing, *, defaults):
        limits = {b.offering["id"]: b for b in members}
        kids = children[item.item_id]
        kept = {m["id"]: m for m in existing}
        sent: Counter[Any] = Counter()
        for index, kid in enumerate(kids):
            if kid.action == "add" and kid.product_offering_id in limits:
                sent[kid.product_offering_id] += 1
            elif kid.action == "delete" and kid.product_id in kept:
                del kept[kid.product_id]
            elif kid.product_id in kept and (kid.action == "noChange" or membership_only(kid)):
                pass
            else:
                code = "bundleOfferingNotIncluded" if kid.action == "add" else "bundleMember"
                problems.append((kid.item_id, code, "the item does not match the bundle's members"))
                continue
            kids[index] = replace(kid, bundled=True)
        for member in kept.values():
            offering_id = products.offering_on(conn, member["id"], start)
            if offering_id not in limits:
                problems.append(
                    (
                        item.item_id,
                        "bundleOfferingNotIncluded",
                        f"remove member {member['id']} before changing to this offering",
                    )
                )
            sent[offering_id] += 1
        if defaults:
            chosen_groups = {path for b in members if sent[b.offering["id"]] for path in b.groups}
            for b in members:
                uid = b.offering["id"]
                if sent[uid] == 0 and not any(path in chosen_groups for path in b.groups):
                    sent[uid] = b.default
                    kids.extend(
                        type(item)(
                            item_id=new_id(item.item_id),
                            action="add",
                            product_offering_id=uid,
                            parent_item_id=item.item_id,
                            bundled=True,
                        )
                        for _ in range(b.default)
                    )
        problems.extend(_validate_counts(item.item_id, members, groups, sent))

    for root in children[None]:
        visit(root)
    return tuple(_flatten(children[None], children)), problems


def membership_only(item: _Item) -> bool:
    return item.action == "modify" and bool((item.details or {}).get("bundleMembership"))


def prepaid_edit(items):
    """A membership transaction has an existing product at the head of its tree."""
    roots = [item for item in items if item.parent_item_id is None]
    return any(membership_only(item) for item in items) or (
        any(item.action == "modify" and item.product_offering_id for item in roots)
        and any(item.bundled and item.action in {"add", "delete"} for item in items)
    )


def live_members(conn, product_id, day):
    return [
        row
        for row in products.bundle_members(conn, [product_id]).get(product_id, ())
        if row["status"] not in ENDED
        and (row["termination_date"] is None or row["termination_date"] > day)
    ]


def pending_membership(conn, product_id, today):
    return fetch_one(
        conn,
        "SELECT c.request->>'bundle_membership' AS mode, q.quote"
        " FROM product_order_item i JOIN product_order o ON o.id = i.product_order_id"
        " LEFT JOIN prepaid_command c ON c.id = o.id"
        " LEFT JOIN bundle_renewal_quote q ON q.command_id = c.id"
        " WHERE i.product_id = %s AND i.action = 'modify'"
        " AND (i.details ? 'bundleMembership' OR EXISTS (SELECT FROM product_order_item c"
        " WHERE c.parent_id = i.id AND c.action IN ('add', 'delete')))"
        " AND (i.state = 'inProgress' OR (i.state = 'completed' AND o.requested_start_date > %s))"
        " LIMIT 1",
        (product_id, today),
    )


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

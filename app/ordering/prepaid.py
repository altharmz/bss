"""Accept immediate and future prepaid purchases under command/account/catalog/number locks,
apply manual suspension/resumption orders, accept terminations and retain offering
changes for the next renewal.

A dated status change (slice 8) stays inProgress with an `order` command due on its date;
the billing owner revalidates and applies it then (app/billing/status_change.py).
A number-only change runs as on postpaid: synchronous, no money, no command.

A suspend order keeps the paid interval and its charge; at expiry it blocks renewal.
A resume order reuses a still-live grant, or queues the renewal of the expired one,
which authorizes from today. A status change dated today takes effect at once.
A termination ends the product and releases its number at the requested date; its
command, due that day, has the billing owner credit the unused dates
(app/billing/termination.py) and complete the order.
"""

from dataclasses import replace
from datetime import datetime, time, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from app.billing import entitlement
from app.billing.engine_tax import TaxUnavailable, quote_taxes
from app.billing.one_time import Charge, ChargeOrder
from app.billing.prepaid import IntervalQuote, fee_quotes, net_of
from app.config import settings
from app.events import emit
from app.network import kind as offering_kind
from app.ordering import devices, e911, network, numbers
from app.ordering.states import item_transition, order_transition
from app.repository import balance_actions, billing, funding, orders, parties, products, sims
from app.repository import catalog as catalog_repo
from app.repository import prepaid_commands as commands
from app.repository._sql import fetch_all, fetch_one, present


def lock_renewals(conn, product_ids):
    """Before the account lock, as the producer: the renewal identities of the latest grants."""
    rows = fetch_all(
        conn,
        "SELECT DISTINCT ON (product_id) id FROM funded_interval WHERE product_id = ANY(%s)"
        " ORDER BY product_id, lower(period) DESC, authorized_at DESC,"
        " supersedes_interval_id IS NULL, id DESC",
        (list(product_ids),),
    )
    ids = sorted(commands.renewal_id(row["id"]) for row in rows)
    for command_id in ids:
        commands.lock_identity(conn, command_id)
    return set(ids)


def problems(conn, request, account, start, today):
    """Prepaid orders purchase, terminate, change the offering at renewal, suspend or
    resume (today or dated), or change a number; a non-Active account only suspends
    and terminates."""
    if all(item.action == "add" for item in request.items):
        kinds = kinds_of(conn, request)
        return _kind_problems(conn, request, account, kinds, start, today) or _address_problems(
            request, account, kinds
        )
    if all(item.action == "delete" for item in request.items):
        return _not_started(conn, request)
    if all(item.action == "modify" and item.product_offering_id for item in request.items):
        return _offering_problems(conn, request, start, today)
    if any(e911.address_only(item) for item in request.items):
        if all(e911.address_only(item) for item in request.items):
            return []
        return [
            (
                None,
                "e911ChangeAlone",
                "change E911 addresses in an order of their own, changing nothing else",
            )
        ]
    if number_only(request):
        return []
    if any(item.action != "modify" or item.product_status is None for item in request.items):
        return [
            (
                None,
                "prepaidLifecycleUnavailable",
                "prepaid orders purchase, terminate, change offering, suspend or resume",
            )
        ]
    found = []
    if account["state"] != "Active" and any(i.product_status == "active" for i in request.items):
        found.append(
            (
                None,
                "accountNotActive",
                f"billing account is {account['state']}: only suspensions and cleanup orders",
            )
        )
    return found + _not_started(conn, request)


def kinds_of(conn, request) -> dict[str, str]:
    """The offering kind (plan, addOn, payAsYouGo) of each add item."""
    out = {}
    for item in request.items:
        offering = catalog_repo.get_product_offering(conn, item.product_offering_id)
        out[item.item_id] = offering_kind.kind_of(offering["details"] if offering else None)
    return out


def grantless(kinds: dict[str, str]) -> bool:
    """An add-on or pay-as-you-go purchase: no funded interval, only one-time fees."""
    return any(k != offering_kind.PLAN for k in kinds.values())


def _kind_problems(conn, request, account, kinds, start, today):
    """Plans, add-on packs and pay-as-you-go lines are bought in separate orders; the
    last two start today. An add-on names a plan of the account that is paid today."""
    if len(set(kinds.values())) > 1:
        return [
            (
                None,
                "mixedOfferingKinds",
                "plans, add-on packs and pay-as-you-go lines are ordered separately",
            )
        ]
    if not grantless(kinds):
        return []
    found = []
    if start != today:
        found.append((None, "startNotToday", "add-ons and pay-as-you-go lines start today"))
    for item in request.items:
        if kinds[item.item_id] == offering_kind.ADD_ON:
            found += [
                (item.item_id, code, text)
                for code, text in _add_on_problems(conn, item, account, today, start)
            ]
    return found


def _add_on_problems(conn, item, account, today, start):
    parent_id = network.add_on_parent(item)
    if parent_id is None:
        return [
            (
                "addOnParentRequired",
                "an add-on names its plan: product.productRelationship"
                " [{relationshipType: addOn, product: {id}}]",
            )
        ]
    parent = products.lock_products(conn, [parent_id]).get(parent_id)
    if parent is None or parent["billing_account_id"] != account["id"]:
        return [("addOnParentUnknown", "the plan product is not one of this account's")]
    if parent["grantless"]:
        return [("addOnParentNotPlan", "an add-on is bought for a plan product")]
    if bundle_not_line(conn, parent):
        return [
            (
                "addOnParentNotPlan",
                "an add-on is bought for a line: name a member line of the bundle",
            )
        ]
    grant = entitlement.grant_of(conn, parent)
    status = entitlement.view(conn, parent, account, today)["status"]
    if (
        grant is None
        or not grant["period"].lower <= today < grant["period"].upper
        or status not in {"active", "pendingTerminate"}
    ):
        return [("addOnParentNotActive", "the plan has no paid period running today")]
    found = []
    if not billing.load_fee_prices(
        conn,
        item.product_offering_id,
        account["currency"],
        datetime.combine(start, time.min, tzinfo=ZoneInfo(settings.billing_tz)),
    ):
        found.append(("noOneTimePrice", f"no one-time price in {account['currency']} on {start}"))
    return found


def bundle_not_line(conn, product) -> bool:
    """A bundle whose own offering is not a network line: its add-ons go on a member line
    (catalog.md bundles, #544)."""
    return bool(products.bundle_members(conn, [product["id"]])) and (
        network.offering_profile(conn, product["product_offering_id"]) is None
    )


def _address_problems(request, account, kinds=None):
    """A prepaid line is taxed by the place of its primary use: no service address, no line
    (an add-on is bought for a line that has one)."""
    kinds = kinds or {}
    if account["service_address"] is not None or not settings.tax_require_service_address:
        return []
    return [
        (
            item.item_id,
            "serviceAddressRequired",
            "the billing account needs a service address (a contact of type serviceAddress)"
            " before a prepaid line is activated",
        )
        for item in request.items
        if kinds.get(item.item_id) != offering_kind.ADD_ON
    ]


def sim_swap_problems(conn, request, start, *, only=None):
    """A SIM swap is an order of its own on a line: the IMSI alone changes, and no other
    swap or activation of the line waits for the network. `only`: the products to check."""
    found = []
    for item in request.items:
        if item.action != "modify" or numbers.references(item) is None:
            continue
        if only is not None and item.product_id not in only:
            continue
        product, line = network._line_profile(conn, item)
        moved = numbers.changes(conn, item, product, start)
        if line is None or "imsi" not in moved:
            continue
        if (
            item.product_offering_id is not None
            or item.product_status is not None
            or len(moved) > 1
        ):
            found.append(
                (
                    item.item_id,
                    "simSwapAlone",
                    "swap the SIM of a network line in an order of its own, changing nothing else",
                )
            )
        elif sims.reserved_of(conn, product["id"]) is not None:
            found.append(
                (
                    item.item_id,
                    "imsiUnavailable",
                    "a SIM activation or swap of this line is still waiting for the network",
                )
            )
    return found


def number_only(request):
    """Every item is a modify of the subscriber number or of the device alone (no offering,
    no status)."""
    return all(
        item.action == "modify"
        and item.product_offering_id is None
        and item.product_status is None
        and (numbers.references(item) is not None or devices.device_only(item))
        for item in request.items
    )


def _not_started(conn, request):
    return [
        (
            item.item_id,
            "productNotStarted",
            "the prepaid product has no funded grant yet: cancel its order instead",
        )
        for item in request.items
        if not (product := present(products.get_product(conn, item.product_id), "product"))[
            "grantless"
        ]
        and entitlement.grant_of(conn, product) is None
    ]


def _offering_problems(conn, request, start, today):
    """An offering change takes effect at the next renewal (the latest grant's paid-through
    date, or today once that has passed) or, on a live grant, on a date inside the paid
    interval (slice 151). One change may wait per product."""
    found = _not_started(conn, request)
    for item in request.items:
        grant = entitlement.latest_grant(conn, item.product_id)
        if grant is None:
            continue
        paid = grant["period"].upper
        if paid <= today and start != today:
            found.append(
                (
                    item.item_id,
                    "offeringChangeNotAtRenewal",
                    f"a funding-suspended prepaid offering changes today ({today})",
                )
            )
        elif paid > today and start > paid:
            found.append(
                (
                    item.item_id,
                    "offeringChangeNotAtRenewal",
                    f"{start} is after the current paid-through date {paid}",
                )
            )
    return found


def waiting_change(conn, product_id):
    """The product's retained offering change that has not taken effect yet."""
    return fetch_one(
        conn,
        "SELECT * FROM product_offering_change WHERE product_id = %s"
        " AND effect_announced_at IS NULL",
        (product_id,),
    )


def mid_period(conn, request, start):
    """The items changing inside their paid interval (before its end)."""
    return [
        item
        for item in request.items
        if present(entitlement.latest_grant(conn, item.product_id), "funded interval")[
            "period"
        ].upper
        > start
    ]


def _fees(conn, core, offering_id, start, tz):
    """The one-time fees of a purchase; an unavailable tax engine refuses it (503)."""
    try:
        return fee_quotes(conn, core, offering_id, start, tz)
    except TaxUnavailable as error:
        from app.api.errors import TmfError  # lazily: app.api imports this package

        raise TmfError(503, f"tax engine unavailable: {error}") from None


def _taxes(conn, core, price, start, tz, net):
    """The tax lines of a first interval of `net` (after a multi-line discount), from the
    engine when the account has a service address; an unavailable engine refuses the request
    (503) and nothing is held."""
    try:
        return quote_taxes(conn, core, core.id, price, net, start, tz)
    except TaxUnavailable as error:
        from app.api.errors import TmfError  # lazily: app.api imports this package

        raise TmfError(503, f"tax engine unavailable: {error}") from None


def prepare_changes(conn, request, account, quotes, start, now):
    """Quote the new offering's first interval from `start` for each mid-period item and
    check the total against current spendable funds: the anticipated credit never funds it.
    Returns the quotes, or None when every item changes at its renewal."""
    items = mid_period(conn, request, start)
    if not items:
        return None
    core = billing.core_account(account)
    prices = {
        p.id: p for p in billing.load_recurring_prices(conn, [i.product_offering_id for i in items])
    }
    tz = ZoneInfo(settings.billing_tz)
    out = []
    for item in items:
        price = prices[quotes[item.item_id]["id"]]
        # the changing line is live on `start`: it counts itself
        net, discount, percent = net_of(conn, account["id"], account["currency"], price, start, tz)
        taxes, tax_quote_id = _taxes(conn, core, price, start, tz, net)
        out.append(
            IntervalQuote(
                product_id=item.product_id,
                offering_id=item.product_offering_id,
                price_id=price.id,
                currency=account["currency"],
                amount=net,
                discount=discount,
                percent_discount=percent,
                taxes=taxes,
                tax_quote_id=tax_quote_id,
                anchor=start,
                index=0,
                unit=price.recurring_period,
                length=price.recurring_period_length,
            )
        )
    balance_actions.release_expired(conn, account["id"], now)
    funding.plan(conn, account["id"], quote_total(out))
    return out


def quote_total(quotes):
    return sum((q.gross for q in quotes), Decimal(0))


def accept_bundle_change(conn, order, request, rows, start, today, now, command_id, quoted):
    from app.ordering import bundle_changes

    root = request.items[0]
    bundle_changes.stage(conn, order, request, rows, start, now, today)
    payload: dict[str, Any] = {"order_id": str(order["id"]), "bundle_membership": "standalone"}
    if root.product_offering_id is not None:
        products.change_offering(
            conn,
            root.product_id,
            change_date=start,
            product_offering_id=root.product_offering_id,
            changed_by_item_id=rows[root.item_id]["id"],
        )
        numbers.execute(conn, root, root.product_id, rows[root.item_id]["id"], start, now)
        e911.execute(conn, root, root.product_id)
        payload["bundle_membership"] = "renewal"
        payload["product_id"] = str(root.product_id)
    if quoted:
        funding.reserve_for_command(
            conn,
            order["billing_account_id"],
            quote_total(quoted),
            command_id=command_id,
            held_at=now,
        )
        payload["bundle_membership"] = "midPeriod"
        payload.pop("product_id")
        payload["offering_changes"] = [q.model_dump(mode="json") for q in quoted]
    commands.enqueue(
        conn,
        command_id,
        order["billing_account_id"],
        kind="order",
        due_date=start,
        request=payload,
        now=now,
    )


def change_offerings(
    conn, order, request, rows, start, today, now, command_id, quoted=None, gated=False
):
    """Retain each change. At a renewal only a funded renewal applies it
    (app/billing/prepaid.py) and the order completes at once. A mid-period change holds
    the quoted amount and leaves the order inProgress until its command, due `start`, is
    posted (app/billing/offering_change.py). A number change takes effect on `start`
    regardless. A `gated` change at a renewal (a network line) also waits: a `profile_changes`
    command due `start` completes the items once the network confirmed `change_profile`
    (app/worker/network.py)."""
    state = order_transition(order["state"], "inProgress")
    orders.set_order_state(conn, order["id"], state)
    if quoted:
        funding.reserve_for_command(
            conn,
            order["billing_account_id"],
            quote_total(quoted),
            command_id=command_id,
            held_at=now,
        )
    for item in request.items:
        row = rows[item.item_id]
        progress = item_transition(row["state"], "inProgress")
        orders.set_order_item_state(conn, row["id"], progress)
        products.change_offering(
            conn,
            item.product_id,
            change_date=start,
            product_offering_id=item.product_offering_id,
            changed_by_item_id=row["id"],
        )
        e911.execute(conn, item, item.product_id)
        if numbers.references(item) is not None:
            numbers.execute(conn, item, item.product_id, row["id"], start, now)
            if start <= today:
                emit.product(conn, item.product_id, "AttributeValueChange", at=now, today=today)
        if not quoted and not gated:
            orders.set_order_item_state(conn, row["id"], item_transition(progress, "completed"))
    if gated and not quoted:
        commands.enqueue(
            conn,
            command_id,
            order["billing_account_id"],
            kind="order",
            due_date=start,
            request={
                "order_id": str(order["id"]),
                "profile_changes": [str(i.product_id) for i in request.items],
            },
            now=now,
        )
        return
    if quoted:
        commands.enqueue(
            conn,
            command_id,
            order["billing_account_id"],
            kind="order",
            due_date=start,
            request={
                "order_id": str(order["id"]),
                "offering_changes": [q.model_dump(mode="json") for q in quoted],
            },
            now=now,
        )
        return
    orders.set_order_state(
        conn, order["id"], order_transition(state, "completed"), completion_date=now
    )


def terminate(conn, order, request, rows, command_id, start, today, now):
    """End the products on `start` and queue the credit command due that day; the order
    stays inProgress until the billing owner posts it."""
    orders.set_order_state(conn, order["id"], order_transition(order["state"], "inProgress"))
    for item in request.items:
        row = rows[item.item_id]
        orders.set_order_item_state(conn, row["id"], item_transition(row["state"], "inProgress"))
        numbers.execute(conn, item, item.product_id, row["id"], start, now)
        products.terminate_product(
            conn,
            item.product_id,
            termination_date=start,
            terminated_by_item_id=row["id"],
            status="terminated" if start <= today else "pendingTerminate",
        )
        emit.product(conn, item.product_id, "StateChange", at=now, today=today)
    commands.enqueue(
        conn,
        command_id,
        order["billing_account_id"],
        kind="order",
        due_date=start,
        request={
            "order_id": str(order["id"]),
            "terminations": [str(item.product_id) for item in request.items],
        },
        now=now,
    )


def restore_status(conn, product_id, account, today):
    """After a cancelled status change: the latest applied change's manual cause and the
    effective status. True if the status changed."""
    before = present(products.get_product(conn, product_id), "product")["status"]
    latest = fetch_one(
        conn,
        "SELECT status, cause FROM product_status_change WHERE product_id = %s"
        " AND applied_at IS NOT NULL ORDER BY change_date DESC LIMIT 1",
        (product_id,),
    )
    suspended = latest is not None and latest["status"] == "suspended"
    conn.execute(
        "UPDATE product SET manually_suspended = %s, lifecycle_suspended = %s WHERE id = %s",
        (
            suspended,
            suspended and latest is not None and latest["cause"] == "lifecycle",
            product_id,
        ),
    )
    product = present(products.get_product(conn, product_id), "product")
    status = entitlement.view(conn, product, account, today)["status"]
    products.set_product_status(conn, product_id, status)
    return status != before


def schedule_statuses(conn, order, request, rows, command_id, start, today, now):
    """Retain dated status changes: the items stay inProgress and one `order` command
    due on `start` applies them (app/billing/status_change.py)."""
    state = order_transition(order["state"], "inProgress")
    orders.set_order_state(conn, order["id"], state)
    for item in request.items:
        row = rows[item.item_id]
        orders.set_order_item_state(conn, row["id"], item_transition(row["state"], "inProgress"))
        products.change_status(
            conn,
            item.product_id,
            change_date=start,
            status=item.product_status,
            changed_by_item_id=row["id"],
            cause="lifecycle" if item.lifecycle else "manual",
        )
    commands.enqueue(
        conn,
        command_id,
        order["billing_account_id"],
        kind="order",
        due_date=start,
        request={
            "order_id": str(order["id"]),
            "status_changes": [
                {"product_id": str(i.product_id), "status": i.product_status} for i in request.items
            ],
        },
        now=now,
    )


def schedule_sim_swaps(conn, order, request, rows, command_id, start, now, targets):
    """Reserve the new SIM of each item and wait for the network: one `order` command due
    on `start` moves the claims, retires the old SIM and completes the items once
    `swap_sim` is confirmed (app/worker/network.py); a refusal only drops the reservation."""
    orders.set_order_state(conn, order["id"], order_transition(order["state"], "inProgress"))
    swaps = []
    for item in request.items:
        row = rows[item.item_id]
        orders.set_order_item_state(conn, row["id"], item_transition(row["state"], "inProgress"))
        sims.hold(conn, targets[item.item_id], item.product_id, "reserved", now)
        swaps.append(
            {
                "item_id": str(row["id"]),
                "product_id": str(item.product_id),
                "subscriber_number_id": str(targets[item.item_id]),
            }
        )
    commands.enqueue(
        conn,
        command_id,
        order["billing_account_id"],
        kind="order",
        due_date=start,
        request={"order_id": str(order["id"]), "sim_swaps": swaps},
        now=now,
    )


def schedule_e911_changes(conn, order, request, rows, command_id, today, now):
    """E911 address changes, at least one on a Wi-Fi calling line: those are sent to the
    network (update_e911, due today) and one `order` command completes the items once every one
    is confirmed (app/worker/network.py), when the worker has stored the new address; a refusal
    leaves the old one. An item on another line stores its address now."""
    orders.set_order_state(conn, order["id"], order_transition(order["state"], "inProgress"))
    for item in request.items:
        row = rows[item.item_id]
        orders.set_order_item_state(conn, row["id"], item_transition(row["state"], "inProgress"))
        e911.execute(conn, item, item.product_id)
    commands.enqueue(
        conn,
        command_id,
        order["billing_account_id"],
        kind="order",
        due_date=today,
        request={
            "order_id": str(order["id"]),
            "e911_changes": [str(i.product_id) for i in request.items],
        },
        now=now,
    )


def change_statuses(conn, order, request, rows, renewals, today, now):
    """Set or lift the manual cause; the stored status follows effective entitlement."""
    account = present(
        parties.get_billing_account(conn, order["billing_account_id"]), "billing account"
    )
    state = order_transition(order["state"], "inProgress")
    orders.set_order_state(conn, order["id"], state)
    for item in request.items:
        row = rows[item.item_id]
        progress = item_transition(row["state"], "inProgress")
        orders.set_order_item_state(conn, row["id"], progress)
        before = present(products.get_product(conn, item.product_id), "product")["status"]
        products.change_status(
            conn,
            item.product_id,
            change_date=today,
            status=item.product_status,
            changed_by_item_id=row["id"],
            applied_at=now,
            cause="lifecycle" if item.lifecycle else "manual",
        )
        product = present(products.get_product(conn, item.product_id), "product")
        status = entitlement.view(conn, product, account, today)["status"]
        products.set_product_status(conn, item.product_id, status)
        grant = entitlement.latest_grant(conn, item.product_id)
        resumed = item.product_status == "active"
        if (
            resumed
            and grant is not None
            and grant["period"].upper <= today
            and (renewal := commands.renewal_id(grant["id"])) in renewals
        ):
            commands.enqueue(
                conn,
                renewal,
                account["id"],
                kind="renewal",
                due_date=grant["period"].upper,
                request={"previous_interval_id": str(grant["id"])},
                now=now,
            )
        if status != before:
            emit.product(conn, item.product_id, "StateChange", at=now, today=today)
        orders.set_order_item_state(conn, row["id"], item_transition(progress, "completed"))
    orders.set_order_state(
        conn, order["id"], order_transition(state, "completed"), completion_date=now
    )


def prepare(conn, request, account, quotes, start, now, *, future=False):
    """Validate immediate funds, or retain future product identities without a quote."""
    core = billing.core_account(account)
    if grantless(kinds_of(conn, request)):
        return _prepare_charges(conn, request, account, core, start, now)
    prices = {
        p.id: p
        for p in billing.load_recurring_prices(conn, [i.product_offering_id for i in request.items])
    }
    accepted: dict[str, tuple[products.NewProduct, IntervalQuote | None]] = {}
    # a bundle's members are bought with it: the bundle's interval is quoted and held, the
    # members have none of their own and their offerings' fees are not charged (#544)
    priced = [item for item in request.items if not item.bundled]
    for item in request.items:
        new = item.new_product or products.NewProduct(details=(item.details or {}).get("product"))
        product_id = new.id or uuid4()
        new = replace(new, id=product_id)
        if future or item.bundled:
            accepted[item.item_id] = (new, None)
            continue
        price = prices[quotes[item.item_id]["id"]]
        tz = ZoneInfo(settings.billing_tz)
        # the lines of this order count with the account's live ones (prepaid.md)
        net, discount, percent = net_of(
            conn,
            account["id"],
            account["currency"],
            price,
            start,
            tz,
            extra_lines=len(priced),
        )
        taxes, tax_quote_id = _taxes(conn, core, price, start, tz, net)
        quote = IntervalQuote(
            product_id=product_id,
            offering_id=item.product_offering_id,
            price_id=price.id,
            currency=account["currency"],
            amount=net,
            discount=discount,
            percent_discount=percent,
            taxes=taxes,
            tax_quote_id=tax_quote_id,
            anchor=start,
            index=0,
            unit=price.recurring_period,
            length=price.recurring_period_length,
            fees=_fees(conn, core, item.product_offering_id, start, ZoneInfo(settings.billing_tz)),
        )
        accepted[item.item_id] = (new, quote)
    if future:
        return accepted, None
    total = sum((q.gross for _, q in accepted.values() if q is not None), Decimal(0))
    balance_actions.release_expired(conn, account["id"], now)
    funding.plan(conn, account["id"], total)
    return accepted, total


def add_on_end(conn, parent_id, offering_details, start):
    """The exclusive end of an add-on bought on `start` for the plan `parent_id`: its plan's
    paid period (or the plan's termination, if earlier), and for a pass of passDays `start`
    plus them if that is earlier still (#200). The order and the firstCharge quote use it."""
    parent = present(products.get_product(conn, parent_id), "product")
    ends = present(entitlement.grant_of(conn, parent), "funded interval")["period"].upper
    terminating = parent["termination_date"]
    ends = ends if terminating is None else min(ends, terminating)
    days = offering_kind.pass_days(offering_details)
    return ends if days is None else min(ends, start + timedelta(days=days))


def _prepare_charges(conn, request, account, core, start, now):
    """An add-on pack or a pay-as-you-go line: only its one-time fees are charged, held from
    the spendable balance now. An add-on ends with its plan's paid period, a pass with
    passDays after them if that is earlier."""
    tz = ZoneInfo(settings.billing_tz)
    accepted = {}
    for item in request.items:
        new = item.new_product or products.NewProduct(details=(item.details or {}).get("product"))
        product_id = new.id or uuid4()
        new = replace(new, id=product_id)
        parent = network.add_on_parent(item)
        ends = None
        if parent is not None:
            offering = catalog_repo.get_product_offering(conn, item.product_offering_id)
            ends = add_on_end(
                conn, parent, None if offering is None else offering["details"], start
            )
        accepted[item.item_id] = (
            new,
            Charge(
                product_id=product_id,
                offering_id=item.product_offering_id,
                fees=_fees(conn, core, item.product_offering_id, start, tz),
                parent_product_id=parent,
                ends=ends,
            ),
        )
    total = sum((q.gross for _, q in accepted.values()), Decimal(0))
    balance_actions.release_expired(conn, account["id"], now)
    if total > 0:
        funding.plan(conn, account["id"], total)
    return accepted, total


def accept(conn, order, request, rows, prepared, command_id, start, now):
    """Caller transaction retains the hold, complete item tree and command together."""
    accepted, total = prepared
    charges = [q for _, q in accepted.values() if isinstance(q, Charge)]
    if charges:
        _accept_charges(conn, order, request, rows, accepted, total, command_id, start, now)
        return
    if total is not None:
        funding.reserve_for_command(
            conn, order["billing_account_id"], total, command_id=command_id, held_at=now
        )
    orders.set_order_state(conn, order["id"], "inProgress")
    for item in request.items:
        row = rows[item.item_id]
        new, _ = accepted[item.item_id]
        orders.set_order_item_state(conn, row["id"], "inProgress")
        product = products.create_product(
            conn,
            billing_account_id=order["billing_account_id"],
            product_offering_id=item.product_offering_id,
            created_by_item_id=row["id"],
            start_date=start,
            status="pendingActive",
            new=new,
            bundle_product_id=accepted[item.parent_item_id][0].id if item.bundled else None,
        )
        orders.set_order_item_product(conn, row["id"], product["id"])
        numbers.execute(conn, item, product["id"], row["id"], start, now)
        devices.execute(conn, item, product["id"], row["id"], now)
        e911.execute(conn, item, product["id"])
        emit.product(conn, product["id"], "Create", at=now, today=start)
    commands.enqueue(
        conn,
        command_id,
        order["billing_account_id"],
        kind="order",
        due_date=start,
        request={
            "order_id": str(order["id"]),
            **(
                {"products": [str(new.id) for new, _ in accepted.values()]}
                if total is None
                else {
                    "intervals": [
                        quote.model_dump(mode="json")
                        for _, quote in accepted.values()
                        if quote is not None
                    ],
                    **(
                        {"members": [str(new.id) for new, q in accepted.values() if q is None]}
                        if any(q is None for _, q in accepted.values())
                        else {}
                    ),
                }
            ),
        },
        now=now,
    )


def _accept_charges(conn, order, request, rows, accepted, total, command_id, start, now):
    """The add-on / pay-as-you-go twin of `accept`: products without a funded interval."""
    if total > 0:
        funding.reserve_for_command(
            conn, order["billing_account_id"], total, command_id=command_id, held_at=now
        )
    orders.set_order_state(conn, order["id"], "inProgress")
    for item in request.items:
        row = rows[item.item_id]
        new, charge = accepted[item.item_id]
        orders.set_order_item_state(conn, row["id"], "inProgress")
        product = products.create_product(
            conn,
            billing_account_id=order["billing_account_id"],
            product_offering_id=item.product_offering_id,
            created_by_item_id=row["id"],
            start_date=start,
            status="pendingActive",
            new=new,
            parent_product_id=charge.parent_product_id,
            grantless=True,
            termination_date=charge.ends,
        )
        orders.set_order_item_product(conn, row["id"], product["id"])
        numbers.execute(conn, item, product["id"], row["id"], start, now)
        devices.execute(conn, item, product["id"], row["id"], now)
        e911.execute(conn, item, product["id"])
        emit.product(conn, product["id"], "Create", at=now, today=start)
    commands.enqueue(
        conn,
        command_id,
        order["billing_account_id"],
        kind="order",
        due_date=start,
        request=ChargeOrder(
            order_id=order["id"], charges=[q for _, q in accepted.values()]
        ).model_dump(mode="json"),
        now=now,
    )

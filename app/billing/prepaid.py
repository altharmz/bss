"""Atomic prepaid purchase posting, called only by the billing owner.

Immediate-order acceptance and renewal requests retain accepted purchase quotes
or renewal predecessor identities; callers never supply replacement retry amounts.
A renewal prices the product's offering on its date, so a change retained for it
applies only once it is funded.
"""

from calendar import monthrange
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any, Self
from uuid import UUID
from zoneinfo import ZoneInfo

import psycopg
from psycopg.types.range import Range
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.billing import bucket_keys, engine_tax, entitlement, multi_line, settlement
from app.billing.core import discount_at, discounted, midnight, price_at, tax_of
from app.billing.engine_tax import quote_taxes
from app.billing.model import Account, AppliedTax, DateRange, Price, Product, RecurringPeriod
from app.billing.multi_line import DiscountQuote
from app.events import emit
from app.repository import (
    balance_actions,
    billing,
    buckets,
    funding,
    orders,
    presentation,
    products,
)
from app.repository import prepaid_commands as commands
from app.repository._sql import Row, fetch_all, fetch_one, jsonb, present, returning
from app.worker.db import holds_ownership

Cents = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=2)]


class TaxQuote(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: str = Field(min_length=1)
    rate: Decimal = Field(ge=0, allow_inf_nan=False)
    amount: Cents
    jurisdiction: str | None = None  # a tax engine's line (docs/decisions/taxes.md)


class FeeQuote(BaseModel):
    """A one-time fee charged with a purchase: a `oneTime` price of the offering."""

    model_config = ConfigDict(extra="forbid")
    price_id: UUID
    name: str = Field(min_length=1)
    amount: Cents
    taxes: list[TaxQuote]
    tax_quote_id: str | None = None  # the tax engine's quote, committed when this is posted

    @model_validator(mode="after")
    def valid_taxes(self) -> Self:
        if self.tax_quote_id is None and (
            len({t.category for t in self.taxes}) != len(self.taxes)
            or any(t.amount != tax_of(self.amount, t.rate) for t in self.taxes)
        ):
            raise ValueError("fee tax does not match amount and rate")
        return self

    @property
    def gross(self) -> Decimal:
        return self.amount + sum((t.amount for t in self.taxes), Decimal(0))


class PercentDiscountQuote(BaseModel):
    """The TMF620 percentage discount an interval was quoted with: its price, its percentage
    and what it took off the recurring price."""

    model_config = ConfigDict(extra="forbid")
    price_id: UUID
    percentage: Decimal = Field(gt=0, le=100, max_digits=5, decimal_places=2)
    amount: Decimal = Field(gt=0, max_digits=18, decimal_places=2)


class IntervalQuote(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_id: UUID
    offering_id: UUID
    price_id: UUID
    currency: str
    amount: Cents
    taxes: list[TaxQuote]
    anchor: date
    index: int = Field(ge=0, strict=True)
    unit: RecurringPeriod
    length: int = Field(ge=1, le=1000, strict=True)
    tax_quote_id: str | None = None  # the tax engine's quote, committed when this is posted
    fees: list[FeeQuote] = []  # one-time fees charged with the first interval of a purchase
    # the multi-line tier quoted (docs/decisions/prepaid.md); `amount` is already net of it
    discount: DiscountQuote | None = None
    # the percentage discount quoted (docs/decisions/catalog.md), before the tier
    percent_discount: PercentDiscountQuote | None = None

    @property
    def gross(self) -> Decimal:
        """Everything the purchase charges: the interval, its taxes and the fees."""
        return (
            self.amount
            + sum((t.amount for t in self.taxes), Decimal(0))
            + sum((f.gross for f in self.fees), Decimal(0))
        )

    @model_validator(mode="after")
    def valid_taxes(self) -> Self:
        if self.tax_quote_id is None and len({t.category for t in self.taxes}) != len(self.taxes):
            raise ValueError("duplicate tax category")
        if self.tax_quote_id is None and any(
            t.amount != tax_of(self.amount, t.rate) for t in self.taxes
        ):
            raise ValueError("quote tax does not match amount and rate")
        return self

    def period(self) -> DateRange:
        def boundary(index: int) -> date:
            if self.unit in {"daily", "weekly"}:
                return self.anchor + timedelta(
                    days=index * self.length * (7 if self.unit == "weekly" else 1)
                )
            months = index * self.length * (12 if self.unit == "yearly" else 1)
            year, month = divmod(self.anchor.year * 12 + self.anchor.month - 1 + months, 12)
            return date(year, month + 1, min(self.anchor.day, monthrange(year, month + 1)[1]))

        return DateRange(boundary(self.index), boundary(self.index + 1))


class OrderQuote(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intervals: list[IntervalQuote] = Field(min_length=1)
    order_id: UUID | None = None
    # a prepaid bundle's members: bought with it, no interval of their own (#544)
    members: list[UUID] = Field(default_factory=list)

    @model_validator(mode="after")
    def unique_products(self) -> Self:
        ids = [q.product_id for q in self.intervals] + self.members
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate product in order quote")
        return self


def net_of(
    conn: psycopg.Connection,
    account_id: UUID,
    currency: str,
    price: Price,
    day: date,
    tz: ZoneInfo,
    extra_lines: int = 0,
) -> tuple[Decimal, DiscountQuote | None, PercentDiscountQuote | None]:
    """The recurring amount an interval of `price` starting on `day` charges: the price less
    its percentage discount valid then, less the multi-line discount of the account's line
    count then (at least 0); and those two discounts."""
    found = discount_at(price, day, tz)
    after_percent, off = discounted(price.amount, found)
    percent = (
        None
        if found is None or off == 0
        else PercentDiscountQuote(price_id=found.id, percentage=found.percentage, amount=off)
    )
    net, tier = multi_line.discounted(
        conn,
        account_id=account_id,
        offering_id=price.offering_id,
        currency=currency,
        period=price.recurring_period,
        amount=after_percent,
        day=day,
        tz=tz,
        extra_lines=extra_lines,
    )
    return net, tier, percent


class RenewalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    previous_interval_id: UUID


def _renewal_quote(
    conn: psycopg.Connection, cmd: Row, account: Account, today: date, tz: ZoneInfo
) -> IntervalQuote:
    request = RenewalRequest.model_validate(cmd["request"])
    previous = fetch_one(
        conn, "SELECT * FROM funded_interval WHERE id = %s", (request.previous_interval_id,)
    )
    if previous is None or previous["billing_account_id"] != account.id:
        raise ValueError("renewal requires an owned previous interval")
    prod = present(
        fetch_one(
            conn, "SELECT * FROM product WHERE id = %s FOR UPDATE", (previous["product_id"],)
        ),
        "product",
    )
    latest = present(
        fetch_one(
            conn,
            "SELECT id FROM funded_interval WHERE product_id = %s"
            " ORDER BY lower(period) DESC, authorized_at DESC,"
            " supersedes_interval_id IS NULL, id DESC LIMIT 1",
            (prod["id"],),
        ),
        "funded interval",
    )
    if latest["id"] != previous["id"] or previous["period"].upper != cmd["due_date"]:
        raise ValueError("renewal must follow the latest interval at its paid-through boundary")
    # a change retained for this renewal prices it; there is no fallback to the old plan
    offering_id = products.offering_on(conn, prod["id"], today)
    price = price_at(
        Product(
            prod["id"],
            offering_id,
            prod["status"],
            prod["start_date"],
            prod["termination_date"],
        ),
        today,
        billing.load_recurring_prices(conn, [offering_id]),
        account.currency,
        tz,
    )
    net, discount, percent = net_of(conn, account.id, account.currency, price, today, tz)
    taxes, tax_quote_id = quote_taxes(conn, account, account.id, price, net, today, tz)
    old = IntervalQuote.model_validate(previous["quote"])
    continuous = today == cmd["due_date"] and (old.unit, old.length) == (
        price.recurring_period,
        price.recurring_period_length,
    )
    return IntervalQuote(
        product_id=prod["id"],
        offering_id=price.offering_id,
        price_id=price.id,
        currency=account.currency,
        amount=net,
        discount=discount,
        percent_discount=percent,
        taxes=taxes,
        tax_quote_id=tax_quote_id,
        anchor=previous["anchor_date"] if continuous else today,
        index=previous["interval_index"] + 1 if continuous else 0,
        unit=price.recurring_period,
        length=price.recurring_period_length,
    )


def reserve_bundle_renewal(
    conn: psycopg.Connection,
    order: Row,
    command: Row,
    now: datetime,
    today: date,
    tz: ZoneInfo,
) -> None:
    """Pin renewal pricing and funding before any network commands for the member tree."""
    root = next(item for item in order["items"] if item["parent_id"] is None)
    grant = present(entitlement.latest_grant(conn, root["product_id"]), "funded interval")
    account = billing.load_account(conn, order["billing_account_id"])
    quote = _renewal_quote(
        conn,
        {"request": {"previous_interval_id": grant["id"]}, "due_date": grant["period"].upper},
        account,
        today,
        tz,
    )
    funding.reserve_for_command(
        conn, account.id, quote.gross, command_id=command["id"], held_at=now
    )
    conn.execute(
        "INSERT INTO bundle_renewal_quote (command_id, quote) VALUES (%s, %s)",
        (command["id"], jsonb(quote.model_dump(mode="json"))),
    )


def _bundle_renewal(conn: psycopg.Connection, cmd: Row, today: date) -> Row | None:
    return fetch_one(
        conn,
        "SELECT c.id, c.state, c.result, q.quote FROM funded_interval f"
        " JOIN product_offering_change ch ON ch.product_id = f.product_id"
        " JOIN product_order_item i ON i.id = ch.changed_by_item_id"
        " JOIN prepaid_command c ON c.id = i.product_order_id"
        " LEFT JOIN bundle_renewal_quote q ON q.command_id = c.id"
        " WHERE f.id = %s::uuid AND ch.change_date <= %s AND ch.effect_announced_at IS NULL"
        " AND c.request->>'bundle_membership' = 'renewal'",
        (cmd["request"]["previous_interval_id"], today),
    )


class FutureOrder(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: UUID
    products: list[UUID] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_products(self) -> Self:
        if len(set(self.products)) != len(self.products):
            raise ValueError("duplicate future product")
        return self


def fee_quotes(
    conn: psycopg.Connection, account: Account, offering_id: UUID, day: date, tz: ZoneInfo
) -> list[FeeQuote]:
    """The one-time fees of a purchase of `offering_id` starting on `day`: each `oneTime`
    price valid then, in the account's currency, taxed like any charge (the engine as
    `one_time`, else the price's flat tax). Raises `TaxUnavailable` when the engine is down."""
    out = []
    for price, name in billing.load_fee_prices(
        conn, offering_id, account.currency, midnight(day, tz)
    ):
        taxes, tax_quote_id = quote_taxes(
            conn,
            account,
            account.id,
            price,
            price.amount,
            day,
            tz,
            transaction_type="one_time",
        )
        out.append(
            FeeQuote(
                price_id=price.id,
                name=name,
                amount=price.amount,
                taxes=taxes,
                tax_quote_id=tax_quote_id,
            )
        )
    return out


def _future_quotes(
    conn: psycopg.Connection,
    request: FutureOrder,
    account: Account,
    today: date,
    tz: ZoneInfo,
    due_date: date,
) -> list[IntervalQuote]:
    quotes = []
    for product_id in sorted(request.products):
        prod = fetch_one(conn, "SELECT * FROM product WHERE id = %s FOR UPDATE", (product_id,))
        if prod is None or prod["billing_account_id"] != account.id:
            raise ValueError("future product does not belong to account")
        if prod["bundle_product_id"] is not None:
            continue  # a bundle's member: the bundle's interval is its paid period (#544)
        price = price_at(
            Product(
                prod["id"],
                prod["product_offering_id"],
                prod["status"],
                prod["start_date"],
                prod["termination_date"],
            ),
            today,
            billing.load_recurring_prices(conn, [prod["product_offering_id"]]),
            account.currency,
            tz,
        )
        net, discount, percent = net_of(conn, account.id, account.currency, price, today, tz)
        taxes, tax_quote_id = quote_taxes(conn, account, account.id, price, net, today, tz)
        quotes.append(
            IntervalQuote(
                product_id=product_id,
                offering_id=price.offering_id,
                price_id=price.id,
                currency=account.currency,
                amount=net,
                discount=discount,
                percent_discount=percent,
                taxes=taxes,
                tax_quote_id=tax_quote_id,
                anchor=due_date,
                index=0,
                unit=price.recurring_period,
                length=price.recurring_period_length,
                fees=fee_quotes(conn, account, prod["product_offering_id"], today, tz),
            )
        )
    return quotes


def post_interval(
    conn: psycopg.Connection, command_id: UUID, *, now: datetime, tz: ZoneInfo
) -> dict[str, Any]:
    """Post a single quote or complete initial-order quote set atomically.

    Caller owns the transaction and technical-error bookkeeping after rollback.
    Initial orders retain accepted money and buy coverage from today. Renewals
    remain single-product. Previous-interval requests select today's price/tax
    and reserve funds atomically, including after an outage.
    """
    if not holds_ownership(conn):
        raise ValueError("prepaid posting requires billing ownership")
    if now.tzinfo is None:
        raise ValueError("authorization requires an aware instant")
    today = now.astimezone(tz).date()
    with conn.transaction():
        cmd = commands.ready(conn, command_id, now=now, today=today)
        if cmd["state"] == "completed":
            done: dict[str, Any] = cmd["result"]
            return done
        if cmd["kind"] not in {"order", "renewal"}:
            raise ValueError("interval posting requires an order or renewal command")
        future = "products" in cmd["request"]
        batch = "intervals" in cmd["request"] or future
        if batch and cmd["kind"] != "order":
            raise ValueError("multi-product posting requires an order command")
        future_request = FutureOrder.model_validate(cmd["request"]) if future else None
        order_id = (
            future_request.order_id
            if future_request is not None
            else OrderQuote.model_validate(cmd["request"]).order_id
            if batch
            else None
        )
        account = billing.load_account(conn, cmd["billing_account_id"])
        balance_actions.release_expired(conn, account.id, now)
        state = present(
            fetch_one(conn, "SELECT * FROM billing_account WHERE id = %s", (account.id,)),
            "billing account",
        )
        if state["rating_type"] != "prepaid" or state["state"] != "Active":
            raise ValueError("authorization requires an active prepaid account")
        renewal = cmd["kind"] == "renewal" and "previous_interval_id" in cmd["request"]
        bundle_renewal = _bundle_renewal(conn, cmd, today) if renewal else None
        hold_owner = bundle_renewal["id"] if bundle_renewal else command_id
        if future_request is not None:
            parsed = _future_quotes(conn, future_request, account, today, tz, cmd["due_date"])
            originals = [q.model_dump(mode="json") for q in parsed]
        elif bundle_renewal:
            if (
                bundle_renewal["state"] != "completed"
                or bundle_renewal["result"].get("outcome") != "readyForRenewal"
            ):
                raise ValueError("the bundle's member changes are not ready for renewal")
            quote = IntervalQuote.model_validate(bundle_renewal["quote"])
            if quote.period().start != today:
                quote = quote.model_copy(update={"anchor": today, "index": 0})
            parsed = [quote]
            originals = [bundle_renewal["quote"]]
        elif renewal:
            parsed = [_renewal_quote(conn, cmd, account, today, tz)]
            originals = [parsed[0].model_dump(mode="json")]
        elif batch:
            parsed = OrderQuote.model_validate(cmd["request"]).intervals
            originals = cmd["request"]["intervals"]
        else:
            parsed = [IntervalQuote.model_validate(cmd["request"])]
            originals = [cmd["request"]]
        quotes = sorted(zip(parsed, originals, strict=True), key=lambda q: q[0].product_id)
        members = _members(conn, cmd["request"], account, future) if batch else set()
        accepted = []
        for quote, original_quote in quotes:
            period = quote.period()
            if cmd["kind"] == "order":
                if quote.index != 0 or period.start != cmd["due_date"]:
                    raise ValueError("initial order quote must start on its due date at index zero")
                quote = quote.model_copy(update={"anchor": today})
                period = quote.period()
            if period.start != today:
                raise ValueError("funded interval must start on authorization business date")
            if quote.currency != account.currency:
                raise ValueError("quote currency does not match account")
            prod = fetch_one(
                conn, "SELECT * FROM product WHERE id = %s FOR UPDATE", (quote.product_id,)
            )
            if prod is None or prod["billing_account_id"] != account.id:
                raise ValueError("quote product does not belong to account")
            if (
                (prod["status"] == "suspended" and not renewal)
                or (prod["manually_suspended"] and not prod["lifecycle_suspended"])
                or prod["status"] in {"terminated", "cancelled", "aborted"}
            ):
                raise ValueError("product lifecycle prevents authorization")
            if products.offering_on(conn, prod["id"], period.start) != quote.offering_id:
                raise ValueError("quote offering is not the product's on its start")
            if period.start < prod["start_date"] or (
                prod["termination_date"] is not None and prod["termination_date"] <= period.start
            ):
                raise ValueError("product is not eligible on authorization date")
            total = quote.gross
            accepted.append((quote, period, total, original_quote))
        order = None
        if order_id is not None:
            orders.lock_order(conn, order_id)
            order = orders.get_order(conn, order_id)
            if (
                order_id != cmd["id"]
                or order is None
                or order["billing_account_id"] != account.id
                or order["state"] != "inProgress"
                or any(i["action"] != "add" or i["state"] != "inProgress" for i in order["items"])
                or {i["product_id"] for i in order["items"]}
                != {q[0].product_id for q in accepted} | members
            ):
                raise ValueError("purchase command must match its entire pending order")
        total = sum((q[2] for q in accepted), Decimal(0))
        if (renewal and not bundle_renewal) or future:
            funding.reserve_for_command(conn, account.id, total, command_id=command_id, held_at=now)
        hold = fetch_one(
            conn,
            "SELECT h.* FROM funding_command_hold c JOIN funding_hold h ON h.id = c.hold_id"
            " WHERE c.command_id = %s AND c.billing_account_id = %s",
            (hold_owner, account.id),
        )
        if hold is None or hold["released_at"] is not None or hold["amount"] != total:
            raise ValueError("posting requires the exact outstanding command hold")
        run = commands.ensure_run(conn, command_id, run_date=today, now=now)
        if run["status"] != "running":
            raise ValueError("command run is not running")
        purchases = [
            _post_purchase(conn, cmd, account, run, quote, period, total, original, now, today)
            for quote, period, total, original in accepted
        ]
        buckets.insert_keys(
            conn,
            [
                key
                for quote, period, _, _ in accepted
                for key in bucket_keys.interval_keys(
                    quote.product_id, account.id, account.bill_cycle_day, period.start, period.end
                )
            ],
        )
        if batch:
            funding.convert_bills_for_command(
                conn,
                account.id,
                [UUID(p["bill_id"]) for p in purchases],
                command_id=command_id,
                converted_at=now,
            )
            result: dict[str, Any] = {
                "outcome": "funded",
                "run_id": str(run["id"]),
                "purchases": purchases,
            }
        else:
            result = purchases[0]
            funding.convert_for_command(
                conn, account.id, UUID(result["bill_id"]), command_id=hold_owner, converted_at=now
            )
        if order is not None:
            _complete_order(conn, order, now, today)
        if renewal:
            _apply_changes(
                conn,
                parsed[0].product_id,
                now,
                today,
                order_id=bundle_renewal["id"] if bundle_renewal else None,
            )
        conn.execute(
            "UPDATE billing_run SET status = 'completed', finished_at = %s, heartbeat_at = %s"
            " WHERE id = %s",
            (now, now, run["id"]),
        )
        completed: dict[str, Any] = commands.complete(conn, command_id, result, now=now)["result"]
        return completed


def _members(
    conn: psycopg.Connection, request: dict[str, Any], account: Account, future: bool
) -> set[UUID]:
    """The bundle members an order command buys with their bundles: each one of the
    account's products, a member of a bundle the command buys (#544)."""
    if future:
        ids = [UUID(str(i)) for i in request["products"]]
    else:
        ids = [UUID(str(i)) for i in request.get("members", [])]
    if not ids:
        return set()
    rows = fetch_all(conn, "SELECT * FROM product WHERE id = ANY(%s)", (ids,))
    bought = set(ids) | {UUID(str(q["product_id"])) for q in request.get("intervals", [])}
    found = {r["id"] for r in rows if r["bundle_product_id"] is not None}
    for row in rows:
        if row["id"] in found and (
            row["billing_account_id"] != account.id or row["bundle_product_id"] not in bought
        ):
            raise ValueError("a bundle member is bought with its bundle")
    if not future and found != set(ids):
        raise ValueError("an order command's members are bundle members")
    return found


def post_fees(
    conn: psycopg.Connection,
    account: Account,
    run: Row,
    product_id: UUID,
    offering_id: UUID,
    fees: list[FeeQuote],
    now: datetime,
    today: date,
) -> list[UUID]:
    """One `oneTime` ABR per fee of a purchase, for the day of its charge, under the
    command's run; the caller attaches them to the purchase's bill. The tax engine's quote
    of each is committed with it."""
    ids = []
    day = Range(today, today + timedelta(days=1), "[)")
    for fee in fees:
        abr = billing.insert_abr(
            conn,
            product_id=product_id,
            billing_account_id=account.id,
            charge_type="oneTime",
            amount=fee.amount,
            currency=account.currency,
            period=day,
            billing_run_id=run["id"],
            applied_at=now,
            product_offering_id=offering_id,
            taxes=tuple(
                AppliedTax(t.category, t.rate, t.amount, t.jurisdiction) for t in fee.taxes
            ),
            one_time_price_id=fee.price_id,
            charge_name=fee.name,
        )
        if fee.tax_quote_id is not None:
            engine_tax.commit(conn, abr, account.id, fee, now=now)
        ids.append(abr["id"])
    return ids


def _post_purchase(
    conn: psycopg.Connection,
    cmd: Row,
    account: Account,
    run: Row,
    quote: IntervalQuote,
    period: DateRange,
    total: Decimal,
    original_quote: dict[str, Any],
    now: datetime,
    today: date,
    supersedes: UUID | None = None,
) -> dict[str, str]:
    coverage = Range(period.start, period.end, "[)")
    abr = billing.insert_abr(
        conn,
        product_id=quote.product_id,
        billing_account_id=account.id,
        charge_type="recurring",
        amount=quote.amount,
        currency=account.currency,
        period=coverage,
        billing_run_id=run["id"],
        applied_at=now,
        product_offering_id=quote.offering_id,
        taxes=tuple(AppliedTax(t.category, t.rate, t.amount, t.jurisdiction) for t in quote.taxes),
        discount_price_id=None if quote.discount is None else quote.discount.price_id,
        discount_amount=Decimal(0) if quote.discount is None else quote.discount.amount,
        percent_discount_price_id=(
            None if quote.percent_discount is None else quote.percent_discount.price_id
        ),
        percent_discount_amount=(
            Decimal(0) if quote.percent_discount is None else quote.percent_discount.amount
        ),
    )
    if quote.tax_quote_id is not None:
        engine_tax.commit(conn, abr, account.id, quote, now=now)
    fee_abrs = post_fees(
        conn, account, run, quote.product_id, quote.offering_id, quote.fees, now, today
    )
    bill = billing.insert_bill(
        conn,
        billing_account_id=account.id,
        currency=account.currency,
        bill_period=coverage,
        bill_date=today,
        amount_due=total,
        billing_run_id=run["id"],
        payment_due_date=today,
        run_type="offCycle",
    )
    billing.record_bill_issue(conn, bill["id"], now=now)
    billing.attach_abrs_to_bill(conn, bill["id"], account.id, [abr["id"], *fee_abrs])
    candidate = next(
        c for c in billing.load_issue_candidates(conn, account.id) if c.id == bill["id"]
    )
    settlement.validate(candidate, period.end)
    presentation.snapshot_bill(conn, bill["id"], now=now)
    for change in settlement.issue(candidate):
        billing.record_bill_state(conn, change, now=now, cause="run", notify=False)
    emit.bill(conn, bill["id"], "Create", at=now)
    grant = returning(
        conn,
        "INSERT INTO funded_interval (product_id, billing_account_id, currency, command_id,"
        " command_kind, billing_run_id, applied_rate_id, authorized_at, period, anchor_date,"
        " interval_index, amount, tax_amount, quote, supersedes_interval_id)"
        " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
        (
            quote.product_id,
            account.id,
            account.currency,
            cmd["id"],
            cmd["kind"],
            run["id"],
            abr["id"],
            now,
            coverage,
            quote.anchor,
            quote.index,
            quote.amount,
            sum((t.amount for t in quote.taxes), Decimal(0)),  # the interval's, not the fees'
            jsonb(original_quote),
            supersedes,
        ),
    )
    return {
        "outcome": "funded",
        "interval_id": str(grant["id"]),
        "bill_id": str(bill["id"]),
        "applied_rate_id": str(abr["id"]),
        "run_id": str(run["id"]),
    }


def _apply_changes(
    conn: psycopg.Connection,
    product_id: UUID,
    now: datetime,
    today: date,
    *,
    order_id: UUID | None = None,
) -> None:
    """A funded renewal applies the offering change retained for it."""
    applied = conn.execute(
        "UPDATE product_offering_change SET effect_announced_at = %s"
        " WHERE product_id = %s AND change_date <= %s AND effect_announced_at IS NULL",
        (now, product_id, today),
    ).rowcount
    if order_id is not None:
        from app.ordering import bundle_changes

        orders.lock_order(conn, order_id)
        bundle_changes.finish(
            conn, present(orders.get_order(conn, order_id), "order"), now, today, applied_date=today
        )
    elif applied:
        emit.product(conn, product_id, "AttributeValueChange", at=now, today=today)


def _complete_order(conn: psycopg.Connection, order: Row, now: datetime, today: date) -> None:
    from app.api.ordering import order_body
    from app.ordering.states import item_transition, order_transition

    for item in order["items"]:
        products.set_product_status(conn, item["product_id"], "active")
        orders.set_order_item_state(conn, item["id"], item_transition(item["state"], "completed"))
        emit.product(conn, item["product_id"], "StateChange", at=now, today=today)
    orders.set_order_state(
        conn, order["id"], order_transition(order["state"], "completed"), completion_date=now
    )
    emit.emit(
        conn,
        "TMF622",
        "productOrder",
        "StateChange",
        lambda: order_body(conn, present(orders.get_order(conn, order["id"]), "order")),
        at=now,
    )

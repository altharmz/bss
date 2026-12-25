"""The billing core: what one account's run at `as_of` must write.

Expected-vs-actual diff. For every product and cycle period whose first billable day is
<= as_of, the expected net is the recurring price x billable days / period days, rounded
once (ROUND_HALF_EVEN). The stored ABRs of that period are compared with it and only the
difference is emitted: a charge when nothing is stored, a refund (expected - charged) when
the expected net dropped because a termination became known later. Pricing the unused
days separately instead would let cent drift accumulate.

Offering changes (docs/decisions/billing-core.md#offering-changes-2026-10-18): the change
days inside a period cut its billable range into segments, each billed like a period -
charged once its first day is <= as_of, at its own offering's price on that day, rounded
once - and matched to its stored charge by that first day. A change seen after the
period was charged refunds the old offering's charge from the change day on.

Taxes (docs/decisions/billing-core.md#taxes-2026-10-18): a charge carries one line per
tax item of its price, the net amount x rate / 100 rounded once, half-even, at rate 0
where the account is exempt from that tax type at midnight of the charge's first day. A
refund's line is the expected tax minus the charge's line, at the charge's rate - the
same diff as the net, so the account's state at refund time never changes a past charge.

Percentage discounts (docs/decisions/catalog.md#percentage-discounts-2026-12-02-issue-532): a
charge of a recurring price is priced net of the largest percentage discount linked to it
that is valid at midnight of the charge's first day - the discount is the prorated amount x
percentage / 100, rounded once, half-even - and taxed on the net. A stored charge is checked,
and refunded, with the discount it was priced with.

Early termination (docs/decisions/catalog.md#commitment-terms-2026-11-28-issue-430): a
product that ends before its commitment does is charged its penalty price x committed days
left / committed days, rounded once, with the price's taxes - one `penalty` ABR covering
the termination day, written by the first run on or after it. A cancelled or aborted
product, or one without a penalty price, is charged nothing.

Bills: a bill on cycle day D, for [D, next D), collects the unbilled ABRs whose run date is
<= D. A run issues the bills for every cycle day after the last bill up to as_of, skipping
those that would be empty. A bill's amount due includes the taxes of its ABRs.
"""

from calendar import monthrange
from collections import defaultdict
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from uuid import UUID
from zoneinfo import ZoneInfo

from app.billing.model import (
    AbrKind,
    Account,
    AppliedTax,
    BillingResult,
    BillingState,
    DateRange,
    Discount,
    InconsistentState,
    MissingPrice,
    NewAbr,
    NewBill,
    Price,
    Product,
    StoredAbr,
)

CENT = Decimal("0.01")
NOT_BILLABLE = frozenset({"cancelled", "aborted"})


def add_month(day: date) -> date:
    """The same day one month later. Only called with days 1..28, which exist every month."""
    if day.month == 12:
        return day.replace(year=day.year + 1, month=1)
    return day.replace(month=day.month + 1)


def sub_month(day: date) -> date:
    if day.month == 1:
        return day.replace(year=day.year - 1, month=12)
    return day.replace(month=day.month - 1)


def cycle_period(day: date, cycle_day: int) -> DateRange:
    """The billing period [cycle day of month M, cycle day of month M+1) containing `day`."""
    if not 1 <= cycle_day <= 28:
        raise ValueError(  # pragma: no cover - billing_account enforces cycle days 1 through 28
            f"bill cycle day {cycle_day} not in 1..28"
        )
    start = day.replace(day=cycle_day)
    if day.day < cycle_day:
        start = sub_month(start)
    return DateRange(start, add_month(start))


def billable_range(product: Product, period: DateRange) -> DateRange:
    """The days of `period` the product is billable on: start_date <= d < termination_date,
    never for cancelled or aborted products. Empty if there are none."""
    if product.status in NOT_BILLABLE:
        return DateRange(period.start, period.start)
    start = max(product.start_date, period.start)
    end = period.end
    if product.termination_date is not None:
        end = min(end, product.termination_date)
    if end <= start:
        return DateRange(start, start)
    return DateRange(start, end)


def charge_period(day: date, anchor: date, price: Price, cycle_day: int) -> DateRange:
    """Charge interval containing day. Legacy monthly fees keep calendar alignment;
    all new cadences use anniversaries of anchor, clamped independently at month ends."""
    unit, length = price.recurring_period, price.recurring_period_length
    if unit not in {"daily", "weekly", "monthly", "yearly"} or not 1 <= length <= 1000:
        raise InconsistentState(  # pragma: no cover - catalog CHECKs enforce unit and length
            f"price {price.id}: invalid charge interval {unit}/{length}"
        )
    if unit == "monthly" and length == 1:
        return cycle_period(day, cycle_day)
    if unit in {"daily", "weekly"}:
        days = length * (7 if unit == "weekly" else 1)
        start = anchor + timedelta(days=((day - anchor).days // days) * days)
        return DateRange(start, start + timedelta(days=days))
    months = length * (12 if unit == "yearly" else 1)

    def boundary(index: int) -> date:
        year, month = divmod(anchor.year * 12 + anchor.month - 1 + index * months, 12)
        return date(year, month + 1, min(anchor.day, monthrange(year, month + 1)[1]))

    index = ((day.year - anchor.year) * 12 + day.month - anchor.month) // months
    if boundary(index) > day:
        index -= 1
    return DateRange(boundary(index), boundary(index + 1))


def product_charge_period(
    product: Product,
    day: date,
    prices: tuple[Price, ...],
    currency: str,
    cycle_day: int,
    tz: ZoneInfo,
) -> DateRange:
    anchor = max([product.start_date, *(c.day for c in product.changes if c.day <= day)])
    # Cadence stays fixed across successor prices, even when validity ends at a
    # known termination. The period can still be inspected after that price ends.
    matching = [
        p
        for p in prices
        if p.offering_id == product.offering_on(max(day, anchor)) and p.currency == currency
    ]
    if not matching:
        raise MissingPrice(product.id, day, currency)
    price = matching[0]
    return charge_period(day, anchor, price, cycle_day)


def prorate(amount: Decimal, days: int, period: DateRange) -> Decimal:
    """amount x days / period days, rounded once, half-even, to cents."""
    if not isinstance(amount, Decimal):
        raise TypeError(f"money must be Decimal, got {type(amount).__name__}")
    with localcontext(prec=50):
        exact = amount * days / period.days
    return exact.quantize(CENT, rounding=ROUND_HALF_EVEN)


def tax_of(amount: Decimal, rate: Decimal) -> Decimal:
    """amount x rate / 100 (a rate in percent), rounded once, half-even, to cents."""
    with localcontext(prec=50):
        exact = amount * rate / 100
    return exact.quantize(CENT, rounding=ROUND_HALF_EVEN)


def percent_of(amount: Decimal, percentage: Decimal) -> Decimal:
    """amount x percentage / 100, rounded once, half-even, to cents."""
    with localcontext(prec=50):
        exact = amount * percentage / 100
    return exact.quantize(CENT, rounding=ROUND_HALF_EVEN)


def discount_at(price: Price, day: date, tz: ZoneInfo) -> Discount | None:
    """The percentage discount of a charge of `price` first billable on `day`: of those
    linked to it and valid at midnight (tz) of `day`, the largest (ties: the lowest id).
    Discounts never stack."""
    at = midnight(day, tz)
    valid = [
        d for d in price.discounts if d.valid_from <= at and (d.valid_to is None or at < d.valid_to)
    ]
    return min(valid, key=lambda d: (-d.percentage, str(d.id)), default=None)


def discounted(gross: Decimal, discount: Discount | None) -> tuple[Decimal, Decimal]:
    """(net, amount off) of a charge of `gross` with `discount`."""
    if discount is None:
        return gross, Decimal("0.00")
    off = percent_of(gross, discount.percentage)
    return gross - off, off


def midnight(day: date, tz: ZoneInfo) -> datetime:
    return datetime.combine(day, time(0), tzinfo=tz)


def is_exempt(account: Account, category: str, day: date, tz: ZoneInfo) -> bool:
    at = midnight(day, tz)
    return any(
        e.tax_type == category
        and (e.valid_from is None or e.valid_from <= at)
        and (e.valid_to is None or at < e.valid_to)
        for e in account.exemptions
    )


def charge_taxes(
    net: Decimal, price: Price, account: Account, day: date, tz: ZoneInfo
) -> tuple[AppliedTax, ...]:
    """The tax lines of a charge of `net` first billable on `day`."""
    lines = []
    for tax in price.taxes:
        rate = Decimal(0) if is_exempt(account, tax.category, day, tz) else tax.rate
        lines.append(AppliedTax(tax.category, rate, tax_of(net, rate)))
    return tuple(lines)


def price_at(
    product: Product, day: date, prices: tuple[Price, ...], currency: str, tz: ZoneInfo
) -> Price:
    """The recurring price in `currency` of the product's offering on `day`, valid at
    midnight (tz) of `day`."""
    at = midnight(day, tz)
    offering_id = product.offering_on(day)
    found = [
        p
        for p in prices
        if p.offering_id == offering_id
        and p.currency == currency
        and p.valid_from <= at
        and (p.valid_to is None or at < p.valid_to)
    ]
    if not found:
        raise MissingPrice(product.id, day, currency)
    if len(found) > 1:
        raise InconsistentState(  # pragma: no cover - recurring price validity exclusion constraint
            f"product {product.id}: {len(found)} prices valid on {day}"
        )
    return found[0]


def compute(state: BillingState, as_of: date, tz: ZoneInfo) -> BillingResult:
    """Everything the run at `as_of` must write for this account. Running it again after
    the result has been stored yields an empty result."""
    if state.account.rating_type == "prepaid":
        return BillingResult(abrs=(), bills=())
    _check_stored(state, as_of)
    abrs = tuple(
        abr
        for product in state.products
        for abr in (
            *_product_abrs(state, product, as_of, tz),
            *_penalty_abr(state, product, as_of, tz),
        )
    )
    return BillingResult(abrs=abrs, bills=_bills(state, as_of, abrs))


def penalty(product: Product, ends: date) -> tuple[Price, Decimal] | None:
    """The penalty price and net an end on `ends` (exclusive) costs, or None: no
    commitment or penalty price, the commitment is over, or the product never started."""
    commitment = product.commitment
    if (
        commitment is None
        or commitment.penalty is None
        or product.status in NOT_BILLABLE
        or ends <= product.start_date
        or ends >= commitment.period.end
    ):
        return None
    left = (commitment.period.end - max(ends, commitment.period.start)).days
    net = prorate(commitment.penalty.amount, left, commitment.period)
    return (commitment.penalty, net) if net > 0 else None


def _penalty_abr(state: BillingState, product: Product, as_of: date, tz: ZoneInfo) -> list[NewAbr]:
    """The early-termination charge: expected once the termination day is <= as_of. A
    stored one must be exactly it (a termination that took effect is never undone)."""
    stored = [a for a in state.abrs if a.product_id == product.id and a.kind == "penalty"]
    ends = product.termination_date
    found = penalty(product, ends) if ends is not None and ends <= as_of else None
    if len(stored) > 1:
        raise InconsistentState(  # pragma: no cover - abr_penalty_once
            f"product {product.id}: {len(stored)} penalty charges"
        )
    if found is None:
        if stored:
            raise InconsistentState(f"penalty {stored[0].id}: product {product.id} owes none")
        return []
    assert ends is not None
    price, net = found
    day = DateRange(ends, ends + timedelta(days=1))
    if stored:
        if stored[0].amount != net or stored[0].period != day:
            raise InconsistentState(
                f"penalty {stored[0].id} of {stored[0].amount} does not match {net} on {ends}"
            )
        return []
    taxes = charge_taxes(net, price, state.account, ends, tz)
    return [_new_abr(product, "penalty", net, state.account, day, price.offering_id, taxes=taxes)]


def _check_stored(state: BillingState, as_of: date) -> None:
    account = state.account
    known = {p.id for p in state.products}
    for abr in state.abrs:
        if abr.currency != account.currency:
            raise InconsistentState(  # pragma: no cover - composite account/currency foreign key
                f"ABR {abr.id} in {abr.currency}, account in {account.currency}"
            )
        if abr.product_id not in known:
            raise InconsistentState(f"ABR {abr.id} of product {abr.product_id} not in the account")
        if abr.run_date > as_of:
            raise InconsistentState(f"ABR {abr.id} written by the run of {abr.run_date} > {as_of}")
        if abr.period.is_empty or (
            all(
                p.recurring_period == "monthly" and p.recurring_period_length == 1
                for p in state.prices
            )
            and not abr.period.within(cycle_period(abr.period.start, account.bill_cycle_day))
        ):
            raise InconsistentState(f"ABR {abr.id} period {abr.period} not inside one cycle period")
    for bill in state.bills:
        if bill.bill_date > as_of:
            raise InconsistentState(f"bill {bill.id} dated {bill.bill_date} > {as_of}")


def _product_abrs(state: BillingState, product: Product, as_of: date, tz: ZoneInfo) -> list[NewAbr]:
    if any(
        p.offering_id in product.offering_ids
        and (p.recurring_period != "monthly" or p.recurring_period_length != 1)
        for p in state.prices
    ):
        return _anniversary_abrs(state, product, as_of, tz)
    account = state.account
    by_period: dict[date, list[StoredAbr]] = defaultdict(list)
    for abr in state.abrs:
        if abr.product_id == product.id and abr.kind in ("recurring", "refund"):
            if not abr.period.within(cycle_period(abr.period.start, account.bill_cycle_day)):
                raise InconsistentState(f"ABR {abr.id} outside its monthly charge period")
            by_period[cycle_period(abr.period.start, account.bill_cycle_day).start].append(abr)

    out: list[NewAbr] = []
    period = cycle_period(product.start_date, account.bill_cycle_day)
    while period.start <= as_of:
        stored = by_period.pop(period.start, [])
        out += _period_diff(state, product, period, stored, as_of, tz)
        period = DateRange(period.end, add_month(period.end))
    if by_period:
        raise InconsistentState(
            f"product {product.id}: stored ABRs in periods {sorted(by_period)} it is not billed for"
        )
    return out


def _anniversary_abrs(
    state: BillingState, product: Product, as_of: date, tz: ZoneInfo
) -> list[NewAbr]:
    """Each offering era has its own schedule. Match stored charges by segment start;
    their refunds follow the charge id, even across a monthly invoice boundary."""
    charges = {
        a.period.start: a
        for a in state.abrs
        if a.product_id == product.id and a.kind == "recurring"
    }
    refunds: dict[UUID, list[StoredAbr]] = defaultdict(list)
    if len(charges) != sum(
        a.product_id == product.id and a.kind == "recurring" for a in state.abrs
    ):
        raise InconsistentState(f"product {product.id}: duplicate charge starts")
    for a in state.abrs:
        if a.product_id == product.id and a.kind == "refund":
            if a.refunds_id is None:  # pragma: no cover - a CHECK: a refund names its charge
                raise InconsistentState(f"refund {a.id}: names no charge")
            refunds[a.refunds_id].append(a)
    eras = sorted(set([product.start_date, *(c.day for c in product.changes)]))
    out = []
    for i, anchor in enumerate(eras):
        if anchor > as_of:
            break
        end = eras[i + 1] if i + 1 < len(eras) else None
        if product.status in NOT_BILLABLE and not charges:
            continue
        price = price_at(product, anchor, state.prices, state.account.currency, tz)
        period = charge_period(anchor, anchor, price, state.account.bill_cycle_day)
        while period.start <= as_of and (end is None or period.start < end):
            start = max(anchor, period.start)
            stop = min(period.end, end) if end is not None else period.end
            if product.termination_date is not None:
                stop = min(stop, product.termination_date)
            rng = DateRange(start, start if product.status in NOT_BILLABLE else max(start, stop))
            charge = charges.pop(start, None)
            if charge is not None and not charge.period.within(period):
                raise InconsistentState(f"charge {charge.id} outside its charge period {period}")
            abr = _segment_diff(
                state,
                product,
                period,
                start,
                rng,
                charge,
                refunds.pop(charge.id, []) if charge else [],
                as_of,
                tz,
            )
            if abr is not None:
                out.append(abr)
            ended = product.termination_date is not None and period.end >= product.termination_date
            if ended and not charges:  # a period charged before the end was known is refunded
                break
            period = charge_period(period.end, anchor, price, state.account.bill_cycle_day)
    if charges or refunds:
        raise InconsistentState(f"product {product.id}: charges or refunds outside its schedule")
    return out


def segment_starts(product: Product, period: DateRange) -> list[date]:
    """The first days of the period's segments: the product's first day in it, then each
    offering change day inside the period. Each segment is billed on its own."""
    first_day = max(product.start_date, period.start)
    return [first_day, *(c.day for c in product.changes if first_day < c.day < period.end)]


def _period_diff(
    state: BillingState,
    product: Product,
    period: DateRange,
    stored: list[StoredAbr],
    as_of: date,
    tz: ZoneInfo,
) -> list[NewAbr]:
    """The period's billable range cut at the offering change days into segments, each
    billed like a whole period: its charge is matched by its first day."""
    rng = billable_range(product, period)
    charges: dict[date, StoredAbr] = {}
    for charge in (a for a in stored if a.kind == "recurring"):
        if charge.period.start in charges:
            raise InconsistentState(f"product {product.id}: ABRs of period {period} are {stored}")
        charges[charge.period.start] = charge
    refunds: dict[UUID, list[StoredAbr]] = defaultdict(list)
    charge_ids = {c.id for c in charges.values()}
    for refund in (a for a in stored if a.kind == "refund"):
        if refund.refunds_id not in charge_ids:
            raise InconsistentState(
                f"refund {refund.id} does not belong to a charge of period {period}"
            )
        refunds[refund.refunds_id].append(refund)
    starts = segment_starts(product, period)
    if stray := sorted(set(charges) - set(starts)):
        raise InconsistentState(
            f"product {product.id}: charges start {stray}, not on a segment's first day {starts}"
        )
    out = []
    for i, start in enumerate(starts):
        end = starts[i + 1] if i + 1 < len(starts) else period.end
        if rng.is_empty or rng.end <= start:
            seg = DateRange(start, start)
        else:
            seg = DateRange(start, min(end, rng.end))
        billed = charges.get(start)
        abr = _segment_diff(
            state,
            product,
            period,
            start,
            seg,
            billed,
            refunds.get(billed.id, []) if billed else [],
            as_of,
            tz,
        )
        if abr is not None:
            out.append(abr)
    return out


def _segment_diff(
    state: BillingState,
    product: Product,
    period: DateRange,
    start: date,
    rng: DateRange,
    charge: StoredAbr | None,
    refunds: list[StoredAbr],
    as_of: date,
    tz: ZoneInfo,
) -> NewAbr | None:
    """One segment from `start`, billable on `rng` (empty: nothing billable any more)."""
    account = state.account
    offering_id = product.offering_on(start)
    if len(refunds) > 1:
        raise InconsistentState(  # pragma: no cover - refunds_rate_id is unique
            f"product {product.id}: ABRs of period {period} are {refunds}"
        )

    if charge is None:
        if rng.is_empty or rng.start > as_of:
            return None
        price = price_at(product, rng.start, state.prices, account.currency, tz)
        discount = discount_at(price, rng.start, tz)
        net, off = discounted(prorate(price.amount, rng.days, period), discount)
        taxes = charge_taxes(net, price, account, rng.start, tz)
        abr = _new_abr(product, "recurring", net, account, rng, offering_id, taxes=taxes)
        if off == 0 or discount is None:
            return abr
        return replace(abr, discount_id=discount.id, discount_amount=off)

    if charge.offering_id is not None and charge.offering_id != offering_id:
        raise InconsistentState(
            f"charge {charge.id} bills offering {charge.offering_id}, the product is on"
            f" {offering_id} from {start}"
        )
    price = price_at(product, charge.period.start, state.prices, account.currency, tz)
    discount = _charge_discount(charge, price)
    if (charge.amount, charge.discount_amount) != discounted(
        prorate(price.amount, charge.period.days, period), discount
    ):
        raise InconsistentState(
            f"charge {charge.id} of {charge.amount} does not match price {price.id}"
        )
    _check_charge_taxes(charge, price)
    actual = charge.amount
    for refund in refunds:
        if (
            refund.refunds_id != charge.id
            or not refund.period.within(charge.period)
            or refund.offering_id not in (None, offering_id)
        ):
            raise InconsistentState(f"refund {refund.id} does not belong to charge {charge.id}")
        actual += refund.amount

    expected = (
        Decimal("0.00")
        if rng.is_empty
        else discounted(prorate(price.amount, rng.days, period), discount)[0]
    )
    diff = expected - actual
    if diff == 0:
        for refund in refunds:
            if refund.taxes != refund_taxes(charge.taxes, expected):
                raise InconsistentState(
                    f"refund {refund.id}: taxes {refund.taxes} do not match charge {charge.id}"
                )
        return None
    if diff > 0:
        raise InconsistentState(
            f"product {product.id}: period {period} expected {expected} > charged {actual}"
        )
    if refunds:
        raise InconsistentState(f"charge {charge.id} already refunded; one refund per charge")
    unbilled = charge.period if rng.is_empty else DateRange(rng.end, charge.period.end)
    if unbilled.is_empty or not unbilled.within(charge.period):
        # Both ranges start on the same day. A negative diff then requires fewer used days.
        raise InconsistentState(  # pragma: no cover - the negative diff guarantees a paid tail
            f"product {product.id}: refund range {unbilled} for {charge.id}"
        )
    return _new_abr(
        product,
        "refund",
        diff,
        account,
        unbilled,
        offering_id,
        refunds_id=charge.id,
        taxes=refund_taxes(charge.taxes, expected),
    )


def _charge_discount(charge: StoredAbr, price: Price) -> Discount | None:
    """The percentage discount a stored charge was priced with (a discount that has priced
    a charge keeps its percentage and its link: docs/decisions/catalog.md)."""
    if charge.discount_id is None:
        return None
    for discount in price.discounts:
        if discount.id == charge.discount_id:
            return discount
    raise InconsistentState(
        f"charge {charge.id}: discount {charge.discount_id} is not linked to price {price.id}"
    )


def _check_charge_taxes(charge: StoredAbr, price: Price) -> None:
    """A stored charge has one line per tax item of its price, in order, at the price's
    rate or at 0 (the account was exempt when it was charged), each the tax of the
    charge's amount at that rate."""
    if [t.category for t in charge.taxes] != [t.category for t in price.taxes] or any(
        line.rate not in (tax.rate, 0) or line.amount != tax_of(charge.amount, line.rate)
        for line, tax in zip(charge.taxes, price.taxes, strict=True)
    ):
        raise InconsistentState(
            f"charge {charge.id}: taxes {charge.taxes} do not match price {price.id}"
        )


def refund_taxes(
    lines: tuple[AppliedTax, ...], expected: Decimal, charge_amount: Decimal | None = None
) -> tuple[AppliedTax, ...]:
    """Per tax line of the charge: the tax of the expected net minus the tax charged. A line
    from a tax engine (it has a jurisdiction; fixed fees have no rate to apply) is reduced
    in proportion to the net kept, `expected / charge_amount`, rounded once."""
    out = []
    for line in lines:
        if line.jurisdiction is None:
            kept = tax_of(expected, line.rate)
        else:
            kept = (
                (line.amount * expected / charge_amount).quantize(CENT, rounding=ROUND_HALF_EVEN)
                if charge_amount
                else Decimal("0.00")
            )
        out.append(AppliedTax(line.category, line.rate, kept - line.amount, line.jurisdiction))
    return tuple(out)


def _new_abr(
    product: Product,
    kind: AbrKind,
    amount: Decimal,
    account: Account,
    period: DateRange,
    offering_id: UUID,
    refunds_id: UUID | None = None,
    taxes: tuple[AppliedTax, ...] = (),
) -> NewAbr:
    return NewAbr(
        key=f"{kind}:{product.id}:{period.start.isoformat()}",
        product_id=product.id,
        kind=kind,
        amount=amount,
        currency=account.currency,
        period=period,
        refunds_id=refunds_id,
        taxes=taxes,
        offering_id=offering_id,
    )


def _bills(state: BillingState, as_of: date, new: tuple[NewAbr, ...]) -> tuple[NewBill, ...]:
    account = state.account
    last = max((b.bill_date for b in state.bills), default=None)
    # (run date, stored id or new key, amount with taxes); this run's ABRs have run date as_of
    pending: list[tuple[date, UUID | str, Decimal]] = []
    for abr in state.abrs:
        if abr.bill_id is None:
            if last is not None and abr.run_date <= last:
                raise InconsistentState(
                    f"ABR {abr.id} of run {abr.run_date} missed the bill of {last}"
                )
            pending.append((abr.run_date, abr.id, abr.total))
    pending.extend((as_of, abr.key, abr.total) for abr in new)
    if not pending:
        return ()

    since = min(run_date for run_date, _, _ in pending)
    if last is not None:
        since = max(since, last + timedelta(days=1))
    period = cycle_period(since, account.bill_cycle_day)
    day = period.start if period.start == since else period.end

    bills = []
    while day <= as_of:
        take = [p for p in pending if p[0] <= day]
        pending = [p for p in pending if p[0] > day]
        if take:
            bills.append(
                NewBill(
                    period=DateRange(day, add_month(day)),
                    bill_date=day,
                    amount_due=sum((amount for _, _, amount in take), Decimal("0.00")),
                    currency=account.currency,
                    abr_ids=tuple(ref for _, ref, _ in take if isinstance(ref, UUID)),
                    abr_keys=tuple(ref for _, ref, _ in take if isinstance(ref, str)),
                )
            )
        day = add_month(day)
    return tuple(bills)

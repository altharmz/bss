"""The ids of the derived allowance buckets and their lookup keys (#714; docs/decisions/
usage.md "Allowance buckets").

A derived bucket id is a uuid5 of `{base}/{owner}/{start}/{zone}/{kind}`: it cannot be read
back to its owner. So every id a funded interval can make current is stored with its account
in `allowance_bucket_key` when the interval is created, and `GET /bucket/{id}` finds the
account in one indexed lookup instead of deriving the buckets of every funded line.

Per interval: one id per zone and kind of the line (nine; an id whose allowance is 0 never
resolves to a body, so add-ons and passes confirmed later need no other write), and the
account's domestic data pool id of every pool period the interval overlaps (the pool period
follows the account's bill cycle day, which never changes, so a pool period that starts
between two of a member's intervals is keyed too).
"""

from collections.abc import Iterator
from datetime import date
from uuid import NAMESPACE_URL, UUID, uuid5

from app.billing.core import add_month, cycle_period
from app.billing.model import DateRange
from app.repository.usage import KINDS, ZONES

BASE = "/tmf-api/prepayBalanceManagement/v4"


def bucket_id(base: str, owner: str, start: date, zone: str, kind: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"{base}/{owner}/{start}/{zone}/{kind}"))


def line_owner(product_id: UUID) -> str:
    return f"product/{product_id}"


def pool_owner(account_id: UUID) -> str:
    return f"pool/{account_id}"


def pool_periods(start: date, end: date, cycle_day: int) -> Iterator[DateRange]:
    """The pool periods (bill cycles) that overlap [start, end)."""
    period = cycle_period(start, cycle_day)
    while period.start < end:
        yield period
        period = DateRange(period.end, add_month(period.end))


# (bucket_id, billing_account_id, product_id, period_start, period_end)
Key = tuple[str, UUID, UUID | None, date, date]


def interval_keys(
    product_id: UUID, account_id: UUID, cycle_day: int, start: date, end: date
) -> list[Key]:
    """The keys of every bucket the funded interval [start, end) of the line can make current."""
    owner = line_owner(product_id)
    keys: list[Key] = [
        (bucket_id(BASE, owner, start, zone, kind), account_id, product_id, start, end)
        for zone in ZONES
        for kind in KINDS
    ]
    keys += [
        (
            bucket_id(BASE, pool_owner(account_id), p.start, "domestic", "data"),
            account_id,
            None,
            p.start,
            p.end,
        )
        for p in pool_periods(start, end, cycle_day)
    ]
    return keys

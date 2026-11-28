"""Commitment terms (TMF620 productOfferingTerm, TMF622 itemTerm, TMF637 productTerm).

docs/decisions/catalog.md#commitment-terms-2026-11-28-issue-430. An offering term whose
`duration` is a whole number (1 or more) of days, weeks, months or years is a commitment:
an add item of a postpaid account that takes it gives the product a `product_term` row
whose commitment runs `[start date, start date + duration)`. Ending the product before
that end charges the offering's `penalty` price (the one valid at ordering) prorated by
the committed days left, on the next bill (app/billing/core.py `_penalty_abr`). A term
without a duration stays a record, as before.

Which term: the item's `itemTerm` names it (`name`, or the same `duration`); without one,
the offering's single commitment term applies. A penalty price whose own
`productOfferingTerm` names terms applies to those terms only; without one, to all.
"""

from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, NamedTuple

UNITS = {
    "day": "day",
    "days": "day",
    "week": "week",
    "weeks": "week",
    "month": "month",
    "months": "month",
    "year": "year",
    "years": "year",
}


class CatalogProblem(NamedTuple):
    """A problem with an offering's terms: where (a document path) and what."""

    path: str
    message: str


@dataclass(frozen=True)
class Term:
    """A commitment term of an offering, its duration normalised."""

    name: str | None
    description: str | None
    amount: int
    unit: str  # day, week, month or year

    def end(self, start: date) -> date:
        """The first day after the commitment that starts on `start` (exclusive)."""
        if self.unit in {"day", "week"}:
            return start + timedelta(days=self.amount * (7 if self.unit == "week" else 1))
        months = self.amount * (12 if self.unit == "year" else 1)
        year, month = divmod(start.year * 12 + start.month - 1 + months, 12)
        return date(year, month + 1, min(start.day, monthrange(year, month + 1)[1]))

    @property
    def duration(self) -> dict[str, Any]:
        """The TMF Duration `{amount, units}` of the term, plural units as TMF writes them."""
        return {"amount": self.amount, "units": f"{self.unit}s"}


def _unit(duration: Any) -> str | None:
    units = duration.get("units") if isinstance(duration, dict) else None
    return UNITS.get(units.strip().lower()) if isinstance(units, str) else None


def offering_problems(details: dict[str, Any] | None) -> list[CatalogProblem]:
    """Problems with an offering's productOfferingTerm[]. A term with a duration must be a
    commitment we can bill: 1 or more days, weeks, months or years."""
    found = []
    for index, term in enumerate((details or {}).get("productOfferingTerm") or []):
        duration = term.get("duration") if isinstance(term, dict) else None
        if duration is None:
            continue  # a record only
        where = f"productOfferingTerm.{index}.duration"
        amount = duration.get("amount")
        if isinstance(amount, bool) or not isinstance(amount, int) or amount < 1:
            found.append(CatalogProblem(f"{where}.amount", "a whole number (1 or more)"))
        if _unit(duration) is None:
            found.append(CatalogProblem(f"{where}.units", "days, weeks, months or years"))
    names = [t.get("name") for t in commitments(details)]
    if len([n for n in names if n is not None]) != len({n for n in names if n is not None}):
        found.append(CatalogProblem("productOfferingTerm", "term names must be unique"))
    return found


def commitments(details: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The offering terms that are commitments (they have a billable duration)."""
    return [
        t
        for t in (details or {}).get("productOfferingTerm") or []
        if isinstance(t, dict)
        and isinstance(t.get("duration"), dict)
        and _unit(t["duration"]) is not None
        and isinstance(t["duration"].get("amount"), int)
        and t["duration"]["amount"] >= 1
    ]


def _term(entry: dict[str, Any]) -> Term:
    return Term(
        name=entry.get("name"),
        description=entry.get("description"),
        amount=entry["duration"]["amount"],
        unit=UNITS[entry["duration"]["units"].strip().lower()],
    )


def _same_duration(a: dict[str, Any], b: Any) -> bool:
    return (
        isinstance(b, dict)
        and a["duration"]["amount"] == b.get("amount")
        and _unit(a["duration"]) == _unit(b)
    )


def choose(
    offering_details: dict[str, Any] | None, item_details: dict[str, Any] | None
) -> tuple[Term | None, tuple[str, str] | None]:
    """The term an add item takes, or the problem (code, reason). (None, None): the
    offering has no commitment and the item names none."""
    offered = commitments(offering_details)
    asked = (item_details or {}).get("itemTerm") or []
    if len(asked) > 1:
        return None, ("termUnknown", "an item takes at most one itemTerm")
    if not asked:
        if not offered:
            return None, None
        if len(offered) > 1:
            names = ", ".join(repr(t.get("name")) for t in offered)
            return None, (
                "termRequired",
                f"the offering has several commitment terms ({names}): name one in itemTerm",
            )
        return _term(offered[0]), None
    (wanted,) = asked
    if wanted.get("name") is not None:
        matching = [t for t in offered if t.get("name") == wanted["name"]]
        if matching and (
            wanted.get("duration") is None or _same_duration(matching[0], wanted["duration"])
        ):
            return _term(matching[0]), None
    elif wanted.get("duration") is not None:
        matching = [t for t in offered if _same_duration(t, wanted["duration"])]
        if len(matching) == 1:
            return _term(matching[0]), None
    return None, ("termUnknown", "itemTerm names no commitment term of the offering")


def applies(price_details: dict[str, Any] | None, term: Term) -> bool:
    """Whether a penalty price applies to `term`: it names no term, or names this one."""
    named = [t.get("name") for t in (price_details or {}).get("productOfferingTerm") or []]
    return not named or term.name in named

"""Runs the billing core against the database for one account.

The stage 4 worker calls `bill_account` once per account inside a billing run. Everything
the core needs is loaded as dataclasses through the repository, and everything it returns
is written in one transaction (a savepoint when the caller already has one open): an
account is billed completely for the run date, or not at all.
"""

from datetime import date, datetime, time
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import psycopg

from app.billing import bill_pdf, settlement
from app.billing.core import add_month, compute, cycle_period
from app.billing.model import Account, BillingResult, BillingState, DocumentFailed, Price
from app.config import settings
from app.events import emit
from app.repository import balance_actions, bill_documents, billing, presentation


def visible_before(run_date: date, tz: ZoneInfo) -> datetime:
    """The run for D sees order-driven facts completed before 00:00 of D in BILLING_TZ:
    end-of-day processing of D-1. The run's own wall-clock time never matters, so a run
    replayed after an outage sees exactly what the daily run would have seen."""
    return datetime.combine(run_date, time.min, tzinfo=tz)


class RunPrices:
    """The recurring prices of the offerings one run has met, each offering read once
    (#305: it was a query per account).

    Remembering them for the run changes nothing the run charges. The run of D prices
    only at midnights up to 00:00 of D, and it starts after that (a date still ahead is
    NotYet). Every price change takes effect at or after the moment it is made: a new or
    newly attached price never starts in the past, a price of an ordered offering only
    gets its validFor ended (not in the past), and a price that priced nothing is not on
    any product of the run (docs/decisions/catalog.md). A price changed during the run
    therefore has the same value at every instant the run looks at."""

    def __init__(self) -> None:
        self._by_offering: dict[UUID, tuple[Price, ...]] = {}

    def load(self, conn: psycopg.Connection, offering_ids: list[UUID]) -> tuple[Price, ...]:
        """As billing.load_recurring_prices: every recurring price of the offerings, by id."""
        wanted = set(offering_ids)
        missing = sorted(wanted - self._by_offering.keys())
        if missing:
            found = billing.load_recurring_prices(conn, missing)
            for offering_id in missing:
                self._by_offering[offering_id] = tuple(
                    p for p in found if p.offering_id == offering_id
                )
        prices = (p for offering_id in wanted for p in self._by_offering[offering_id])
        return tuple(sorted(prices, key=lambda p: p.id))


def load_state(
    conn: psycopg.Connection,
    account_id: UUID,
    run_date: date,
    tz: ZoneInfo,
    account: Account | None = None,
    prices: RunPrices | None = None,
) -> BillingState:
    """`account`: the caller already holds its row lock (`billing.lock_account`).
    `prices`: the run's remembered prices (the worker's DateRun); None: read here."""
    account = account or billing.load_account(conn, account_id)
    products = billing.load_products(conn, account_id, visible_before=visible_before(run_date, tz))
    offerings = [offering for p in products for offering in p.offering_ids]
    return BillingState(
        account=account,
        products=products,
        prices=(
            billing.load_recurring_prices(conn, offerings)
            if prices is None
            else prices.load(conn, offerings)
        ),
        abrs=billing.load_abrs(conn, account_id),
        bills=billing.load_bills(conn, account_id),
    )


def apply_result(
    conn: psycopg.Connection,
    account: Account,
    run_id: UUID,
    result: BillingResult,
    *,
    issued_at: datetime,
) -> None:
    """Write the ABRs and bills, both dated `issued_at` (the injected clock of the run's
    attempt): the ABRs' applied_at, and each bill's issue row in the state history."""
    ids = {
        abr.key: billing.write_abr(conn, account, run_id, abr, applied_at=issued_at)
        for abr in result.abrs
    }
    for bill in result.bills:
        bill_id = billing.write_bill(conn, account, run_id, bill, settings.bill_payment_term_days)
        billing.record_bill_issue(conn, bill_id, now=issued_at)
        members = [*bill.abr_ids, *(ids[key] for key in bill.abr_keys)]
        billing.attach_abrs_to_bill(conn, bill_id, account.id, members)


def issue_bills(conn: psycopg.Connection, account: Account, *, now: datetime) -> list[UUID]:
    """Issue every bill of the account still waiting (written by this run, or `new` from
    before migration 0006): validate it, then new -> validated -> sent (-> settled when
    nothing is due). A bill that fails validation raises InconsistentState, so the account
    fails in the run and nothing of it is written. Returns the ids of the bills issued:
    the caller settles the account, then renders their PDFs (`store_documents`)."""
    issued: list[UUID] = []
    for candidate in billing.load_issue_candidates(conn, account.id):
        end = (
            cycle_period(candidate.bill_date, account.bill_cycle_day).end
            if candidate.on_demand
            else add_month(candidate.bill_date)
        )
        settlement.validate(candidate, end)
        presentation.snapshot_bill(conn, candidate.id, now=now)
        for change in settlement.issue(candidate):
            billing.record_bill_state(conn, change, now=now, cause="run", notify=False)
        # one event for the bill as issued: its new -> validated -> sent steps are internal
        emit.bill(conn, candidate.id, "Create", at=now)
        issued.append(candidate.id)
    return issued


def store_documents(conn: psycopg.Connection, bill_ids: list[UUID], *, now: datetime) -> None:
    """The PDF of each bill just issued, rendered after the settlement so it shows what
    paid the bill at issue. A render failure is DocumentFailed: the account fails in the
    run, and nothing of it is written (docs/decisions/bills.md)."""
    for bill_id in bill_ids:
        try:
            bill_documents.store(conn, bill_id, now=now)
        except bill_pdf.RenderError as error:
            raise DocumentFailed(str(error)) from error


def settle_account(
    conn: psycopg.Connection,
    account: Account,
    *,
    now: datetime,
    cause: str,
    explicit: tuple[settlement.ExplicitItem, ...] = (),
    explicit_payment_id: UUID | None = None,
) -> settlement.Settlement:
    """Apply the account's unused credit to its open bills and write the result. The
    caller holds the billing account's row lock (`billing.load_account`)."""
    balance_actions.release_expired(conn, account.id, now)  # a lapsed hold keeps nothing back
    bills, payments = billing.load_settlement(conn, account.id)
    result = settlement.settle(bills, payments, explicit, explicit_payment_id)
    billing.write_settlement(conn, account, result, now=now, cause=cause)
    return result


def bill_account(
    conn: psycopg.Connection,
    account_id: UUID,
    run: dict[str, Any],
    *,
    tz: ZoneInfo | None = None,
    account: Account | None = None,
    prices: RunPrices | None = None,
) -> BillingResult:
    """Bill one account for `run` (a billing_run row that is still running): write the
    ABRs and bills due up to its run date, issue the bills, and settle the account (its
    unused credit pays its open bills). Running it again for the same run writes nothing.
    Raises BillingError (nothing written) if the account cannot be billed. `account`: the
    caller already locked it in its open transaction (the worker, #283); else it is locked
    here. `prices`: the run's remembered prices (RunPrices, the worker's DateRun)."""
    tz = tz or ZoneInfo(settings.billing_tz)
    with conn.transaction():
        current = billing.running_run(conn, run["id"])
        run_date = current["run_date"]
        state = load_state(conn, account_id, run_date, tz, account, prices)
        result = compute(state, run_date, tz)
        now = current["started_at"]
        apply_result(conn, state.account, run["id"], result, issued_at=now)
        issued = issue_bills(conn, state.account, now=now)
        settle_account(conn, state.account, now=now, cause="run")
        store_documents(conn, issued, now=now)
    return result

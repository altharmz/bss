"""Commitment terms (docs/decisions/catalog.md#commitment-terms-2026-11-28-issue-430): an
offering's productOfferingTerm with a duration is a commitment an add item takes (itemTerm
chooses among several); the product's TMF637 productTerm shows it; ending the product
before the commitment does charges the offering's penalty price, prorated by the committed
days left, on the next bill. Clock: the API's FixedClock and dated billing runs."""

from datetime import date
from decimal import Decimal as D
from uuid import UUID

import psycopg
import pytest

from app.billing.core import penalty
from app.billing.model import Commitment, DateRange, Price, Product
from app.ordering.terms import Term, choose
from tests import apidata
from tests.apiclient import decimals
from tests.apidata import CATALOG, PRODUCT, RATE, START
from tests.builders.billing.billing_db import add, at, bill, delete
from tests.builders.orders.api_product_writes import product_body, timeline_z

INTERNAL = "/internal/v1"
DEC1, MAR1 = date(2026, 12, 1), date(2027, 3, 1)


def term(name: str | None, amount=12, units="months") -> dict:
    body = {"@type": "ProductOfferingTerm", "duration": {"amount": amount, "units": units}}
    return body if name is None else {**body, "name": name}


def term_offering(api, terms, *, penalty=None, penalty_terms=None, tax=None) -> dict:
    """A 300/month offering with `terms`, and a penalty price of `penalty` (with `tax`,
    applying to the terms named `penalty_terms`; None: to all)."""
    offering = apidata.sellable_offering(api, value=300)
    refs = [
        {"id": p["id"], "@type": "ProductOfferingPriceRef"}
        for p in offering["productOfferingPrice"]
    ]
    if penalty is not None:
        price = api.post(
            f"{CATALOG}/productOfferingPrice",
            {
                "@type": "ProductOfferingPrice",
                "name": "Early termination",
                "lifecycleStatus": "Active",
                "priceType": "penalty",
                "price": {"unit": "USD", "value": penalty},
                "validFor": {"startDateTime": START},
                **({} if tax is None else {"tax": tax}),
                **(
                    {}
                    if penalty_terms is None
                    else {"productOfferingTerm": [term(n) for n in penalty_terms]}
                ),
            },
        )
        assert price.status_code == 201, price.text
        refs.append({"id": price.json()["id"], "@type": "ProductOfferingPriceRef"})
    response = api.patch(
        offering["href"], {"productOfferingTerm": terms, "productOfferingPrice": refs}
    )
    assert response.status_code == 200, response.text
    return response.json()


def codes(order: dict) -> list[str]:
    return [m["code"] for m in order.get("productOrderErrorMessage", [])]


def penalties(result) -> list[tuple]:
    return [
        (a.amount, a.period.start, a.period.end, tuple(t.amount for t in a.taxes))
        for a in result.abrs
        if a.kind == "penalty"
    ]


# --- the term itself ---


def test_month_terms_end_on_the_same_day_clamped_to_the_month_end():
    month, year = Term(None, None, 1, "month"), Term(None, None, 1, "year")
    assert month.end(date(2027, 1, 31)) == date(2027, 2, 28)
    assert Term(None, None, 24, "month").end(DEC1) == date(2028, 12, 1)
    assert year.end(date(2028, 2, 29)) == date(2029, 2, 28)
    assert Term(None, None, 2, "week").end(DEC1) == date(2026, 12, 15)
    assert Term(None, None, 30, "day").end(DEC1) == date(2026, 12, 31)


def test_the_item_term_picks_by_name_or_duration():
    offered = {"productOfferingTerm": [term("12m", 12), term("24m", 24), {"name": "record"}]}
    chosen, problem = choose(offered, None)
    assert chosen is None and problem[0] == "termRequired"  # the record is no commitment
    assert choose(offered, {"itemTerm": [{"name": "24m"}]})[0].amount == 24
    by_duration = {"itemTerm": [{"duration": {"amount": 12, "units": "Month"}}]}
    assert choose(offered, by_duration)[0].name == "12m"
    mismatch = {"itemTerm": [{"name": "24m", "duration": {"amount": 12, "units": "months"}}]}
    assert choose(offered, mismatch)[1][0] == "termUnknown"
    assert choose({}, {"itemTerm": [{"name": "12m"}]})[1][0] == "termUnknown"
    assert choose({}, None) == (None, None)


def test_the_penalty_is_prorated_by_the_committed_days_left():
    price = Price(UUID(int=1), UUID(int=2), D("365.00"), "USD", at(DEC1), None)
    commitment = Commitment(DateRange(DEC1, date(2027, 12, 1)), price)

    def product(status="active", commitment=commitment):
        return Product(UUID(int=3), UUID(int=2), status, DEC1, None, commitment=commitment)

    assert penalty(product(), MAR1) == (price, D("275.00"))  # 275 of 365 days left
    assert penalty(product(), date(2027, 12, 1)) is None  # the commitment is over
    assert penalty(product(), DEC1) is None  # never started: cancelled
    assert penalty(product(status="cancelled"), MAR1) is None
    assert penalty(product(commitment=Commitment(commitment.period)), MAR1) is None


# --- catalog ---


def test_the_catalog_refuses_a_term_billing_cannot_count(api):
    offering = apidata.sellable_offering(api)
    for bad in (
        [term("x", units="fortnights")],
        [term("x", amount=0)],
        [term("same"), term("same", 24)],
    ):
        response = api.patch(offering["href"], {"productOfferingTerm": bad})
        assert response.status_code == 422, (bad, response.text)
    record = [{"@type": "ProductOfferingTerm", "name": "Loyalty", "description": "no duration"}]
    response = api.patch(offering["href"], {"productOfferingTerm": record})
    assert response.status_code == 200, response.text


# --- ordering and inventory ---


def test_an_add_item_takes_the_offering_s_only_term(api):
    offering = term_offering(api, [term("24 months", 24)])
    account = apidata.account(api)
    product = add(api, account, offering, DEC1, on=at(date(2026, 11, 20)))
    assert product["productTerm"] == [
        {
            "name": "24 months",
            "duration": {"amount": 24, "units": "months"},
            "validFor": {
                "startDateTime": timeline_z(DEC1),
                "endDateTime": timeline_z(date(2028, 12, 1)),
            },
            "@type": "ProductTerm",
        }
    ]


def test_several_terms_need_one_named_in_item_term(api):
    offering = term_offering(api, [term("12 months", 12), term("24 months", 24)])
    plain = apidata.sellable_offering(api)
    account = apidata.account(api)
    api.clock.set(at(date(2026, 11, 20)))

    def place(**over):
        return apidata.order(api, account, apidata.add_item(offering, **over))

    assert codes(place()) == ["termRequired"]
    assert codes(place(itemTerm=[{"@type": "OrderTerm", "name": "36 months"}])) == ["termUnknown"]
    named = place(itemTerm=[{"@type": "OrderTerm", "name": "12 months"}])
    assert named["state"] == "completed", named
    assert apidata.product_of(api, named)["productTerm"][0]["duration"]["amount"] == 12
    by_duration = place(
        itemTerm=[{"@type": "OrderTerm", "duration": {"amount": 24, "units": "months"}}]
    )
    assert apidata.product_of(api, by_duration)["productTerm"][0]["name"] == "24 months"
    unknown = apidata.order(
        api, account, apidata.add_item(plain, itemTerm=[{"@type": "OrderTerm", "name": "x"}])
    )
    assert codes(unknown) == ["termUnknown"]


def test_a_prepaid_account_takes_no_commitment(api, db_conn):
    offering = term_offering(api, [term("12 months")])
    account = apidata.account(api)
    db_conn.execute(
        "UPDATE billing_account SET rating_type = 'prepaid' WHERE id = %s", (account["id"],)
    )
    db_conn.commit()
    api.clock.set(at(date(2026, 11, 20)))
    assert codes(apidata.order(api, account, apidata.add_item(offering))) == ["termNotOnPrepaid"]


def test_product_post_chooses_the_term_and_patch_cannot_change_it(api):
    offering = term_offering(api, [term("12 months", 12), term("24 months", 24)])
    account = apidata.account(api)
    api.clock.set(at(date(2026, 11, 20)))
    chosen = [{"@type": "ProductTerm", "name": "24 months"}]
    response = api.post(PRODUCT, product_body(account, offering, productTerm=chosen))
    assert response.status_code == 201, response.text
    product = response.json()
    assert product["productTerm"][0]["validFor"]["endDateTime"] == timeline_z(date(2028, 11, 20))
    refused = api.patch(product["href"], {"productTerm": [{"@type": "ProductTerm", "name": "x"}]})
    assert refused.status_code == 409
    assert api.post(PRODUCT, product_body(account, offering)).status_code == 409  # termRequired


def test_a_product_term_is_immutable(api, db_conn):
    offering = term_offering(api, [term("12 months")])
    account = apidata.account(api)
    product = add(api, account, offering, DEC1, on=at(date(2026, 11, 20)))
    with pytest.raises(psycopg.errors.CheckViolation):
        db_conn.execute(
            "UPDATE product_term SET name = 'x' WHERE product_id = %s", (product["id"],)
        )
    db_conn.rollback()


# --- billing ---


def test_an_early_end_is_charged_the_prorated_penalty_with_its_taxes(api, db_conn):
    vat = [apidata.tax_item("VAT", 20)]
    offering = term_offering(api, [term("12 months")], penalty=365, tax=vat)
    account = apidata.account(api)
    product = add(api, account, offering, DEC1, on=at(date(2026, 11, 20)))

    api.clock.set(at(date(2027, 2, 20)))
    (line,) = decimals(api.get(f"{INTERNAL}/billingAccount/{account['id']}/products"))
    assert line["commitment"] == {
        "name": "12 months",
        "duration": {"amount": 12, "units": "months"},
        "startDate": "2026-12-01",
        "endDate": "2027-12-01",
        "penalty": {"unit": "USD", "value": D("365")},
        # ended today: 284 of 365 days left
        "earlyTerminationCharge": {"unit": "USD", "value": D("284")},
    }

    delete(api, account, product, MAR1, on=at(date(2027, 2, 20)))
    assert penalties(bill(db_conn, account, date(2027, 2, 28))) == []  # not ended yet
    result = bill(db_conn, account, MAR1)
    assert penalties(result) == [(D("275.00"), MAR1, date(2027, 3, 2), (D("55.00"),))]
    assert result.bills[-1].bill_date == MAR1
    assert bill(db_conn, account, MAR1).is_empty  # written once
    assert penalties(bill(db_conn, account, date(2027, 4, 1))) == []

    rates = decimals(api.get(f"{RATE}?billingAccount.id={account['id']}"))
    (charge,) = [r for r in rates if r["description"].startswith("early termination")]
    assert charge["appliedBillingRateType"] == "appliedBillingCharge"
    assert charge["taxIncludedAmount"]["value"] == D("330.00")
    assert charge["isBilled"] is True


def test_no_penalty_after_the_term_or_for_a_cancellation(api, db_conn):
    offering = term_offering(api, [term("1 month", 1)], penalty=100)
    account = apidata.account(api)
    ended = add(api, account, offering, DEC1, on=at(date(2026, 11, 20)))
    delete(api, account, ended, date(2027, 1, 1), on=at(date(2026, 12, 20)))
    cancelled = add(api, account, offering, date(2026, 12, 20), on=at(date(2026, 12, 7)))
    delete(api, account, cancelled, None, on=at(date(2026, 12, 8)))
    assert api.get(cancelled["href"]).json()["status"] == "cancelled"
    assert penalties(bill(db_conn, account, date(2027, 1, 1))) == []


def test_a_penalty_price_naming_another_term_does_not_apply(api, db_conn):
    terms = [term("12 months", 12), term("24 months", 24)]
    offering = term_offering(api, terms, penalty=240, penalty_terms=["24 months"])
    account = apidata.account(api)
    api.clock.set(at(date(2026, 11, 20)))
    placed = {
        name: apidata.order(
            api,
            account,
            apidata.add_item(offering, itemTerm=[{"@type": "OrderTerm", "name": name}]),
        )
        for name in ("12 months", "24 months")
    }
    for order in placed.values():
        delete(api, account, apidata.product_of(api, order), MAR1, on=at(date(2027, 2, 20)))
    # 24 months from 2026-11-20: 731 days, 630 left on 2027-03-01: 240 x 630/731
    assert penalties(bill(db_conn, account, MAR1)) == [(D("206.84"), MAR1, date(2027, 3, 2), ())]

"""Indexed text is bounded in characters even for four-byte UTF-8 input."""

import logging

import psycopg
import pytest

from app.repository import reports
from tests import apidata as data
from tests.builders.billing.billing_completion import MEDIA
from tests.builders.prepaid.api_topup import prepaid
from tests.builders.prepaid.payment_gateway import METHODS, card_body


@pytest.mark.parametrize(
    ("resource", "field"),
    [
        ("Individual", "givenName"),
        ("Individual", "familyName"),
        ("Organization", "name"),
        ("Customer", "name"),
        ("BssBillingAccount", "name"),
        ("BillPresentationMedia", "name"),
    ],
)
def test_name_limits(api, resource, field):
    if resource == "Customer":
        url, body = data.CUSTOMER, data.customer_body(data.individual(api))
    elif resource == "BssBillingAccount":
        url, body = data.ACCOUNT, data.account_body(data.customer(api))
    elif resource == "BillPresentationMedia":
        url, body = MEDIA, {"@type": resource}
    elif resource == "Individual":
        url = f"{data.PARTY}/individual"
        body = {"@type": resource, "givenName": "A", "familyName": "B"}
    else:
        url, body = f"{data.PARTY}/organization", {"@type": resource}
    value = "🌐" * 255
    assert api.post(url, body | {field: value + "x"}).status_code == 400
    created = api.post(url, body | {field: value})
    assert created.status_code == 201, created.text
    href = created.json()["href"]
    assert api.patch(href, {field: value + "x"}).status_code == 400
    assert api.get(href).json()[field] == value
    assert api.patch(href, {field: "a" * 255}).status_code == 200


@pytest.mark.parametrize("size", [255, 256])
def test_order_item_id(api, size):
    item = data.add_item(data.sellable_offering(api), "a" * size)
    response = api.post(data.ORDER, data.order_body(data.account(api), item))
    if size == 256:
        assert response.status_code == 400
    else:
        assert response.status_code == 201, response.text
        assert api.get(response.json()["href"]).json()["productOrderItem"][0]["id"] == item["id"]


@pytest.mark.parametrize("size", [255, 256])
def test_saved_token(api, db_conn, size):
    _, account = prepaid(api, db_conn)
    token = "tok_visa_".ljust(size, "x")
    response = api.post(METHODS, card_body(account, token))
    if size == 256:
        assert response.status_code == 400
    else:
        assert response.status_code == 201, response.text
        assert db_conn.execute(
            "SELECT gateway_token FROM payment_method WHERE id=%s", (response.json()["id"],)
        ).fetchone() == (token,)


@pytest.mark.parametrize("offset", [2**31 - 1, 2**31, 2**63])
def test_offset(api, offset):
    assert api.get(f"{data.CUSTOMER}?offset={offset}").status_code == (
        200 if offset < 2**31 else 400
    )


@pytest.mark.parametrize(
    "error", [psycopg.errors.ProgramLimitExceeded, psycopg.errors.NumericValueOutOfRange]
)
def test_database_limit(api, monkeypatch, caplog, error):
    def fail(*args):
        raise error("private detail")

    route = "/internal/v1/report/kpi"
    monkeypatch.setattr(reports, "line_movements", fail)
    with caplog.at_level(logging.WARNING, logger="app.api"):
        response = api.client.get(route)
    assert response.status_code == 400
    assert response.json()["code"] == "400"
    assert "private detail" not in response.text
    assert any(r.levelno == logging.WARNING and route in r.getMessage() for r in caplog.records)

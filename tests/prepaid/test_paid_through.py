"""TMF637 `paidThrough`: a prepaid product's paid period end (exclusive), derived from its
latest funded interval or a grantless product's end date, never from what was sent
(docs/decisions/prepaid.md#paid-through-on-tmf637-2026-11-30-issue-530)."""

from datetime import date

from app.billing.entitlement import latest_grant
from app.worker import db as worker_db
from tests.builders.prepaid.prepaid_posting import post, prepared
from tests.factories import NOW, account, offering, product
from tests.timeline import midnight, z

PRODUCT = "/tmf-api/productInventory/v5/product"
SENT = {"@type": "StringCharacteristic", "name": "paidThrough", "value": "2099-01-01T00:00:00Z"}
SPEED = {"@type": "StringCharacteristic", "name": "speed", "value": "5G"}


def paid_through(api, product_id):
    """The characteristic's value on GET /product/{id}, checked equal on GET /product."""
    body = api.get(f"{PRODUCT}/{product_id}").json()
    listed = api.get(f"{PRODUCT}?billingAccount.id={body['billingAccount']['id']}").json()
    assert [p for p in listed if p["id"] == str(product_id)] == [body]
    values = [
        c["value"] for c in body.get("productCharacteristic", []) if c["name"] == "paidThrough"
    ]
    assert len(values) <= 1
    return values[0] if values else None


def test_a_paid_period_states_its_exclusive_end(db_conn, api):
    api.clock.set(NOW)
    acc, prod, cmd, _ = prepared(db_conn)
    db_conn.commit()
    assert paid_through(api, prod["id"]) is None  # nothing paid yet
    assert worker_db.acquire_ownership(db_conn)
    post(db_conn, cmd)
    db_conn.commit()
    upper = latest_grant(db_conn, prod["id"])["period"].upper
    assert upper > NOW.date()
    assert paid_through(api, prod["id"]) == z(midnight(upper))


def test_a_sent_paid_through_is_ignored(db_conn, api):
    api.clock.set(NOW)
    acc, prod, cmd, _ = prepared(db_conn)
    db_conn.commit()
    response = api.patch(f"{PRODUCT}/{prod['id']}", {"productCharacteristic": [SENT, SPEED]})
    assert response.status_code == 200, response.text
    assert response.json()["productCharacteristic"] == [SPEED]  # nothing paid: none shown
    assert worker_db.acquire_ownership(db_conn)
    post(db_conn, cmd)
    db_conn.commit()
    upper = latest_grant(db_conn, prod["id"])["period"].upper
    assert paid_through(api, prod["id"]) == z(midnight(upper))


def test_a_grantless_product_is_paid_through_its_end_date(db_conn, api):
    api.clock.set(NOW)
    acc, prod, _, _ = prepared(db_conn)
    # a pay-as-you-go line: no funded interval; open-ended, then with an end date
    db_conn.execute("UPDATE product SET grantless = true WHERE id = %s", (prod["id"],))
    db_conn.commit()
    assert paid_through(api, prod["id"]) is None
    end = date(2026, 3, 1)
    db_conn.execute("UPDATE product SET termination_date = %s WHERE id = %s", (end, prod["id"]))
    db_conn.commit()
    assert paid_through(api, prod["id"]) == z(midnight(end))


def test_a_postpaid_product_has_no_paid_through(db_conn, api):
    api.clock.set(NOW)
    acc = account(db_conn)
    prod = product(db_conn, acc["id"], offering(db_conn)["id"], NOW.date())
    db_conn.commit()
    assert paid_through(api, prod["id"]) is None
    response = api.patch(f"{PRODUCT}/{prod['id']}", {"productCharacteristic": [SENT]})
    assert response.status_code == 200, response.text
    assert "productCharacteristic" not in response.json()

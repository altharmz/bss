"""Local browser-test identities; generated credentials never enter source or logs."""

import argparse
import json
import secrets
from datetime import datetime, time, timedelta
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from app import db
from app.clock import FixedClock, SystemClock
from app.config import settings
from app.users import audit, hash_password, lock_users
from tests import apidata
from tests.apidata import ACCOUNT, CUSTOMER, ORDER, PAYMENT

FILE = Path("/e2e/credentials.json")
CATALOG_FILE = Path("/e2e/numbered-offering.json")
OVERFLOW_FILE = Path("/e2e/overflow.json")
# the cell-overflow browser check (#617) needs rows that reach a column's edge
OVERFLOW_CUSTOMER = ("Maximiliana-Alexandrina", "Wolfeschlegelsteinhausen-Bergerdorff")
OVERFLOW_OFFERING = "Unlimited Premium Family Plan with International Roaming and Streaming"
OVERFLOW_PRICE = 987654  # a large amount: 987,654.00 in the UI currency


def numbered_offering(client):
    """A fresh, unordered offering; the browser attaches its UI-created specification.

    Like the demo seed, prepare prices with an in-process clock at business midnight.
    Real-time API calls cannot create a price valid earlier today, and a price created
    just before an offering cannot subsequently attach without becoming backdated.
    """
    name = f"Numbered browser fixture {secrets.token_hex(8)}"
    response = client.request(
        "POST",
        "/tmf-api/productCatalogManagement/v5/productOffering",
        json={
            "@type": "ProductOffering",
            "name": name,
            "lifecycleStatus": "Active",
            "isSellable": True,
            "productOfferingPrice": [
                {
                    "@type": "ProductOfferingPrice",
                    "name": name,
                    "lifecycleStatus": "Active",
                    "priceType": "recurring",
                    "recurringChargePeriodType": "monthly",
                    "price": {"unit": settings.ui_currency, "value": 1},
                }
            ],
        },
    )
    if response.status_code != 201:
        raise RuntimeError(f"browser catalog fixture failed: HTTP {response.status_code}")
    return {"id": response.json()["id"], "currency": settings.ui_currency}


def overflow_rows(client, clock):
    """Rows that reach a table column's edge: a long customer and offering name, a large
    price and payment, and products that are active, not started yet and about to end.

    The catalog is created at business midnight (a price valid from then can be ordered
    today); the orders at 10:00, so today's noon start is not in the past.
    """

    def post(path, body):
        response = client.request("POST", path, json=body)
        if response.status_code != 201:
            raise RuntimeError(f"overflow fixture: POST {path} -> HTTP {response.status_code}")
        return response.json()

    currency = settings.ui_currency
    tag = secrets.token_hex(4)
    offering = post(
        "/tmf-api/productCatalogManagement/v5/productOffering",
        {
            "@type": "ProductOffering",
            "name": f"{OVERFLOW_OFFERING} {tag}",
            "lifecycleStatus": "Active",
            "isSellable": True,
            "productOfferingPrice": [
                {
                    "@type": "ProductOfferingPrice",
                    "name": f"{OVERFLOW_OFFERING} {tag} monthly",
                    "lifecycleStatus": "Active",
                    "priceType": "recurring",
                    "recurringChargePeriodType": "monthly",
                    "price": {"unit": currency, "value": OVERFLOW_PRICE},
                }
            ],
        },
    )
    given, family = OVERFLOW_CUSTOMER
    party = post(
        "/tmf-api/partyManagement/v5/individual",
        {"@type": "Individual", "givenName": given, "familyName": family},
    )
    name = f"{given} {family} {tag}"
    # a party role and its specification with long values for the Party roles screen (#649)
    roles = "/tmf-api/partyRoleManagement/v5"
    specification = post(
        f"{roles}/partyRoleSpecification",
        {
            "name": f"{OVERFLOW_OFFERING} partner {tag}",
            "version": "2026.12-extended",
            "lifecycleStatus": "inStudyPendingApproval",
            "status": "approvedWithConditions",
            "description": f"{OVERFLOW_OFFERING} partner programme for regional resellers",
        },
    )
    post(
        f"{roles}/partyRole",
        {
            "@type": "BusinessPartner",
            "name": f"{name} regional reseller",
            "engagedParty": {"id": party["id"]},
            "role": "regional reseller and handset distributor",
            "status": "approvedWithConditions",
            "partyRoleSpecification": {"id": specification["id"]},
        },
    )
    customer = post(CUSTOMER, apidata.customer_body(party, name=name, status="Active"))
    account = post(ACCOUNT, apidata.account_body(customer, name=f"{name} main", currency=currency))
    today = clock.now().date()
    clock.set(datetime.combine(today, time(10), ZoneInfo(settings.billing_tz)))

    def order(item, start=None):
        body = apidata.order_body(account, item)
        if start is not None:
            noon = datetime.combine(start, time(12), ZoneInfo(settings.billing_tz))
            body["requestedStartDate"] = noon.isoformat()
        placed = post(ORDER, body)
        if placed["state"] != "completed":
            raise RuntimeError(f"overflow fixture: an order ended {placed['state']}")
        return placed["productOrderItem"][0]

    order(apidata.add_item(offering))  # active from today
    order(apidata.add_item(offering), today + timedelta(days=5))  # created: not started
    ending = order(apidata.add_item(offering))
    order(apidata.delete_item(ending["product"]["id"]), today + timedelta(days=12))
    post(PAYMENT, apidata.payment_body(account, OVERFLOW_PRICE, unit=currency))
    return {"accountId": account["id"], "customer": name, "offering": offering["name"]}


def in_process(prepare):
    """Run `prepare(client, clock)` on the in-process API, its clock at business midnight."""
    from fastapi.testclient import TestClient

    from app.api.deps import get_clock
    from app.main import app

    clock = FixedClock(
        datetime.combine(SystemClock().today(), time.min, ZoneInfo(settings.billing_tz))
    )
    previous_secret = settings.bss_service_secret
    previous_clock = app.dependency_overrides.get(get_clock)
    settings.bss_service_secret = secrets.token_urlsafe(32)
    app.dependency_overrides[get_clock] = lambda: clock
    try:
        with TestClient(
            app,
            headers={
                "X-Bss-Service": settings.bss_service_secret,
                "X-Remote-User": "mcp-token:e2e",
            },
        ) as client:
            return prepare(client, clock)
    finally:
        settings.bss_service_secret = previous_secret
        if previous_clock is None:
            app.dependency_overrides.pop(get_clock, None)
        else:
            app.dependency_overrides[get_clock] = previous_clock


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "cleanup"])
    parser.add_argument("--numbered-offering", action="store_true")
    parser.add_argument("--overflow-rows", action="store_true")
    args = parser.parse_args()
    if settings.app_env != "dev" or urlparse(settings.database_url).hostname != "db":
        parser.error("browser fixtures require APP_ENV=dev and the local db")
    now = SystemClock().now()
    with db.connection() as conn, conn.transaction():
        lock_users(conn)
        if args.action == "prepare":
            if FILE.exists():
                parser.error("clean up the previous browser fixtures first")
            if args.numbered_offering:
                fixture = in_process(lambda client, clock: numbered_offering(client))
                CATALOG_FILE.write_text(json.dumps(fixture))
            if args.overflow_rows:
                OVERFLOW_FILE.write_text(json.dumps(in_process(overflow_rows)))
            identities = {}
            for role in ("admin", "user"):
                username = f"e2e-{role}-{secrets.token_hex(8)}"
                password = secrets.token_urlsafe(32)
                conn.execute(
                    "INSERT INTO app_user (username, role, password_hash, must_change_password,"
                    " created_at, updated_at) VALUES (%s,%s,%s,%s,%s,%s)",
                    (username, role, hash_password(password), role == "user", now, now),
                )
                audit(conn, username, "e2e:fixture", "create", now)
                identities[role] = {"username": username, "password": password}
            # Both local containers run as UID 1000; credentials need no other readers.
            FILE.touch(mode=0o600, exist_ok=False)
            FILE.write_text(json.dumps(identities))
        elif FILE.exists():
            for identity in json.loads(FILE.read_text()).values():
                username = identity["username"]
                if not username.startswith("e2e-"):
                    parser.error("refusing to clean up a non-fixture user")
                conn.execute("DELETE FROM app_session WHERE username = %s", (username,))
                updated = conn.execute(
                    "UPDATE app_user SET disabled = true, updated_at = %s WHERE username = %s",
                    (now, username),
                )
                # Preparation may have been interrupted before its DB commit.
                if updated.rowcount:
                    audit(conn, username, "e2e:fixture", "disabled", now)
            FILE.unlink()
    if args.action == "cleanup":
        CATALOG_FILE.unlink(missing_ok=True)
        OVERFLOW_FILE.unlink(missing_ok=True)
        for name in ("care-plan.json", "care-mail.json", "care-finished"):
            (FILE.parent / name).unlink(missing_ok=True)


if __name__ == "__main__":
    main()

"""TMF679 qualification requests and answers for tests (docs/decisions/qualification.md)."""

from datetime import timedelta

from tests import apidata, timeline

BASE = "/tmf-api/productOfferingQualification/v5"
CHECK = f"{BASE}/checkProductOfferingQualification"
QUERY = f"{BASE}/queryProductOfferingQualification"
WRITTEN = (
    "product_order",
    "product",
    "number_assignment",
    "funding_hold",
    "prepaid_command",
    "network_command",
    "event",
)


def sellable(api, **over):
    """apidata.sellable_offering (valid from START on), then the clock on START: a price
    cannot start in the past, an order cannot use an offering before it is valid."""
    api.clock.set(timeline.NOW)
    made = apidata.sellable_offering(api, **over)
    api.clock.set(timeline.START + timedelta(hours=9))
    return made


def account_ref(acc):
    return {"id": acc["id"], "@type": "BillingAccountRef"}


def check_item(order_item, acc=None):
    """A TMF622 order item as a TMF679 check item; `acc` names the billing account."""
    item = {k: v for k, v in order_item.items() if k not in ("@type", "billingAccount")}
    item["@type"] = "CheckProductOfferingQualificationItem"
    if acc is not None:
        item["product"] = {
            "@type": "Product",
            **item.get("product", {}),
            "billingAccount": account_ref(acc),
        }
    return item


def check(api, *items, status=201, **over):
    body = {
        "@type": "CheckProductOfferingQualification",
        "checkProductOfferingQualificationItem": list(items),
        **over,
    }
    response = api.post(CHECK, body)
    assert response.status_code == status, response.text
    return response.json()


def reasons(item):
    return [r["code"] for r in item.get("eligibilityResultReason", [])]


def counts(conn):
    conn.commit()
    return {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in WRITTEN}  # noqa: S608


def query(api, acc, status=201, **criteria):
    body = {
        "@type": "QueryProductOfferingQualification",
        "searchCriteria": {
            "@type": "QueryProductOfferingQualificationItem",
            "product": {"@type": "Product", "billingAccount": account_ref(acc)},
            **criteria,
        },
    }
    response = api.post(QUERY, body)
    assert response.status_code == status, response.text
    return response.json()


def offered(answer):
    return [i["productOffering"]["name"] for i in answer["qualifiedProductOfferingItem"]]

"""A TestClient wrapper that contract-checks every response it sees.

Every body that comes back through this client is validated against the vendored TMF
schema for its path: the resource schema for 2xx, `Error` for everything else. A test
therefore cannot pass with a response that violates the spec, whatever it asserts itself.
"""

import json
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from httpx import Response
from jsonschema import Draft7Validator

from tests import contract

MERGE_PATCH = "application/merge-patch+json"

# base path -> (spec, {resource: response schema})
APIS: dict[str, tuple[str, dict[str, str]]] = {
    "/tmf-api/resourceInventory/v5": ("TMF639", {"resource": "LogicalResource"}),
    "/tmf-api/productCatalogManagement/v5": (
        "TMF620",
        {
            "productSpecification": "ProductSpecification",
            "productOffering": "ProductOffering",
            "productOfferingPrice": "ProductOfferingPrice",
            "category": "Category",
            "productCatalog": "ProductCatalog",
            "importJob": "ImportJob",
            "exportJob": "ExportJob",
        },
    ),
    "/tmf-api/partyManagement/v5": (
        "TMF632",
        {"individual": "Individual", "organization": "Organization"},
    ),
    "/tmf-api/customer/v5": ("TMF629", {"customer": "Customer"}),
    "/tmf-api/accountManagement/v5": (
        "TMF666",
        {
            "billingAccount": "BillingAccount",
            "billingCycleSpecification": "BillingCycleSpecification",
            "billFormat": "BillFormat",
            "billPresentationMedia": "BillPresentationMedia",
            "financialAccount": "FinancialAccount",
            "partyAccount": "PartyAccount",
            "settlementAccount": "SettlementAccount",
        },
    ),
    "/tmf-api/payment/v4": ("TMF676", {"payment": "Payment", "refund": "Refund"}),
    "/tmf-api/paymentMethod/v4": ("TMF670", {"paymentMethod": "PaymentMethod"}),
    "/tmf-api/prepayBalanceManagement/v4": (
        "TMF654",
        {
            "bucket": "Bucket",
            "accumulatedBalance": "AccumulatedBalance",
            "topupBalance": "TopupBalance",
            "adjustBalance": "AdjustBalance",
            "reserveBalance": "ReserveBalance",
            "transferBalance": "TransferBalance",
            "balanceActionHistory": "BalanceActionHistory",
        },
    ),
    "/tmf-api/productInventory/v5": ("TMF637", {"product": "Product"}),
    "/tmf-api/productOrderingManagement/v5": (
        "TMF622",
        {"productOrder": "ProductOrder", "cancelProductOrder": "CancelProductOrder"},
    ),
    "/tmf-api/customerBillManagement/v5": (
        "TMF678",
        {
            "customerBill": "CustomerBill",
            "appliedCustomerBillingRate": "AppliedCustomerBillingRate",
            "billCycle": "BillCycle",
            "customerBillOnDemand": "CustomerBillOnDemand",
        },
    ),
    "/tmf-api/partyInteractionManagement/v5": ("TMF683", {"partyInteraction": "PartyInteraction"}),
    "/tmf-api/troubleTicket/v5": (
        "TMF621",
        {
            "troubleTicket": "TroubleTicket",
            "troubleTicketSpecification": "TroubleTicketSpecification",
        },
    ),
    "/tmf-api/productOfferingQualification/v5": (
        "TMF679",
        {
            "checkProductOfferingQualification": "CheckProductOfferingQualification",
            "queryProductOfferingQualification": "QueryProductOfferingQualification",
        },
    ),
}
# every API has a hub: Hub in v5, EventSubscription in TMF676 v4
for _base, (_spec, _resources) in APIS.items():
    _resources["hub"] = "EventSubscription" if _spec in ("TMF676", "TMF654", "TMF670") else "Hub"
# APIs whose responses are checked but that have no /hub (and so no generic hub tests)
NO_HUB = {
    "/tmf-api/productUsageManagement/v5": ("TMF635", {"productUsage": "ProductUsage"}),
    "/tmf-api/usageConsumption/v5": (
        "TMF677",
        {"usageConsumptionReport": "UsageConsumptionReport"},
    ),
    "/tmf-api/communicationManagement/v4": (
        "TMF681",
        {"communicationMessage": "CommunicationMessage"},
    ),
}
# Our internal API (spec/internal/bss-internal.oas.yaml): spec path -> response schema
# (of the items, for a list).
INTERNAL_BASE = "/internal/v1"
INTERNAL: dict[str, str] = {
    "/session": "Session",
    "/session/password": "Session",
    "/users": "User",
    "/users/{id}": "User",
    "/context": "Context",
    "/billingAccount/{id}/firstCharge": "FirstCharge",
    "/billingAccount/{id}/products": "AccountProduct",
    "/billingAccount/{id}/charges": "Charge",
    "/billingAccount/{id}/settlement": "AccountSettlement",
    "/customerBill/{id}": "BillDetail",
    "/billingAccount/{id}/transactions": "Transaction",
    "/productOffering/{id}/priceChange": "PriceChange",
    "/subscriber": "SubscriberRow",
    "/party": "PartyRow",
    "/partyCustomer": "PartyCustomerRow",
    "/billingRun": "BillingRun",
    "/billingRun/{id}": "BillingRun",
    "/billingRun/{id}/accounts": "RunAccount",
    "/billingRun/catchUp": "CatchUp",
    "/billingRun/{id}/retry": "RetryQueued",
    "/eventSubscription": "EventSubscription",
    "/prepaid/command": "PrepaidCommand",
    "/prepaid/command/{id}": "PrepaidCommand",
    "/prepaid/command/{id}/retry": "PrepaidCommand",
    "/lifecycle/settings": "LifecycleSettings",
    "/dunning/settings": "DunningSettings",
    "/dunning/accounts": "DunningAccount",
    "/billingAccount/{id}/dunning": "AccountDunning",
    "/logging": "LogSettings",
    "/service/log-level": "ServiceLogLevel",
    "/device": "ProductDevice",
    "/product/{id}/history": "ProductHistoryEntry",
    "/device/check": "DeviceCheck",
    "/network/command": "NetworkCommand",
    "/network/command/{id}": "NetworkCommand",
    "/network/command/{id}/retry": "NetworkCommand",
    "/sim/batch": "SimBatch",
    "/sim/esim-generate": "SimBatch",
    "/number/pool": "NumberPool",
    "/usage/summary": "UsageSummary",
    "/report/kpi": "KpiReport",
    "/security/pin/{id}": "AccountPin",
    "/security/lock/{id}": "LineLock",
    "/security/audit": "AuditEntry",
    "/wholesale/invoice": "WholesaleInvoice",
    "/wholesale/invoice/{id}": "WholesaleInvoice",
    "/wholesale/invoice/{id}/discrepancies": "WholesaleDiscrepancy",
    "/wholesale/invoice/{id}/lines": "WholesaleLine",
    "/customer/{id}/careLogin": "CareLogin",
    "/careSignup": "CareSignup",
    "/careSignup/{id}": "CareSignup",
    "/careSignup/{id}/decision": "CareSignup",
    "/notification/consent": "NotificationConsent",
    "/notification/message/{id}/resend": "ResentMessage",
    "/port": "PortRequest",
    "/port/in": "PortRequest",
    "/port/pin": "TransferPin",
    "/port/{id}": "PortRequest",
    "/port/{id}/resubmit": "PortRequest",
    "/port/{id}/cancel": "PortRequest",
    "/billingAccount/{id}/cardTopup": "PaymentCommand",
    "/billingAccount/{id}/autoTopup": "AutoTopup",
    "/payment/command": "PaymentCommand",
    "/payment/command/{id}": "PaymentCommand",
    "/payment/command/{id}/retry": "PaymentCommand",
}
# The customers' self-care API (spec/self-care/bss-self-care.oas.yaml): the response schema is
# the one the spec names for the method and status.
SELF_CARE_BASE = "/self-care/v1"
BSS_EXTENSIONS_BASE = "/tmf-api/bss/v1"
SELF_CARE_LITERALS = {"/session/verify", "/password/reset", "/signup/plans"}  # no id
# Our own JSON Schemas for TMF extensions, served outside the TMF resource paths.
SCHEMA_PREFIX = "/tmf-api/schema/"
# Statuses we return that the specs do not declare on any operation (decided in
# docs/decisions/tmf-api.md, "Errors").
UNDECLARED_BUT_OURS = {"415", "422"}


def decimals(response: Response) -> Any:
    """The body with every non-integer number as an exact Decimal."""
    return json.loads(response.text, parse_float=Decimal)


class TmfClient:
    def __init__(self, client: TestClient) -> None:
        self.client = client
        self.checked = 0

    def request(self, method: str, url: str, **kwargs: Any) -> Response:
        response = self.client.request(method, url, **kwargs)
        # Billing timelines deliberately move months/years between requests. Renew
        # the fixture's real session when it expires; authentication tests use raw clients.
        if response.status_code == 401:
            signed_in = self.client.post(
                "/internal/v1/session",
                json={
                    "username": "i.petrova",
                    "password": "test-password-123",
                },
            )
            assert signed_in.status_code == 200, signed_in.text
            response = self.client.request(method, url, **kwargs)
        self._check(method, url.split("?")[0], response, partial="fields=" in url)
        return response

    def get(self, url: str, **kwargs: Any) -> Response:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, body: Any, **kwargs: Any) -> Response:
        return self.request("POST", url, json=body, **kwargs)

    def put(self, url: str, body: Any, **kwargs: Any) -> Response:
        return self.request("PUT", url, json=body, **kwargs)

    def delete(self, url: str) -> Response:
        return self.request("DELETE", url)

    def post_raw(self, url: str, text: str, content_type: str = "application/json") -> Response:
        """Send the body text verbatim - for number literals the json module would alter."""
        return self.request("POST", url, content=text, headers={"Content-Type": content_type})

    def patch(
        self,
        url: str,
        body: Any,
        content_type: str = MERGE_PATCH,
        headers: dict[str, str] | None = None,
    ) -> Response:
        return self.request(
            "PATCH",
            url,
            content=json.dumps(body),
            headers={"Content-Type": content_type, **(headers or {})},
        )

    def patch_raw(self, url: str, text: str) -> Response:
        """A merge patch whose text is sent verbatim (exact number tokens)."""
        return self.request("PATCH", url, content=text, headers={"Content-Type": MERGE_PATCH})

    def _check(self, method: str, path: str, response: Response, partial: bool = False) -> None:
        self.checked += 1
        if response.status_code == 204:  # DELETE: no body, and the spec must declare it
            assert response.content == b"" and "content-type" not in response.headers, path
            api, _, _, spec_path = self._locate(path)
            declared = contract.declared_statuses(api, spec_path, method.lower())
            assert "204" in declared, f"{method} {spec_path} answered 204, spec declares {declared}"
            return
        assert response.headers["content-type"] == "application/json", path
        body = response.json()
        if path.startswith(SCHEMA_PREFIX) and response.status_code == 200:
            Draft7Validator.check_schema(body)
            return
        api, resource, schema, spec_path = self._locate(path)

        if response.status_code >= 400:
            contract.assert_valid(api, "Error", body)
            assert "detail" not in body, "FastAPI's default error body leaked"
            return

        if api in {"SELF_CARE", "BSS_EXTENSIONS"}:
            schema = contract.response_schema(api, spec_path, method.lower(), response.status_code)
        assert schema is not None, f"2xx from a path with no schema: {path}"
        declared = contract.declared_statuses(api, spec_path, method.lower())
        assert str(response.status_code) in declared, (
            f"{method} {spec_path} answered {response.status_code}, spec declares {declared}"
        )
        if isinstance(body, list):
            # lists page without counts (#312): X-Result-Count, never X-Total-Count
            assert "X-Result-Count" in response.headers, f"list without X-Result-Count: {path}"
            assert "X-Total-Count" not in response.headers, f"a list counted its rows: {path}"
            for item in body:
                self._validate(api, schema, item, partial)
        else:
            self._validate(api, schema, body, partial)

    def _validate(self, api: str, schema: str, body: dict[str, Any], partial: bool) -> None:
        if schema == "BalanceActionHistory":
            # the schema's one exception: only a transfer has a receiver number
            problems = [
                p
                for p in contract.balance_history_errors(body["@type"], body)
                if not (partial and p.endswith("is a required property") and p.startswith("<root>"))
            ]
            assert not problems, "history entry does not conform:\n  " + "\n  ".join(problems)
        else:
            contract.assert_valid(api, schema, body, partial=partial)
        if api == "TMF666" and schema == "BillingAccount" and not partial:
            # A TMF extension: the body must name the schema of its additions, the app
            # must serve it, and the body must satisfy it. (A fields= selection leaves
            # attributes out on request, so only full bodies are checked.)
            location = body.get("@schemaLocation")
            assert location, "an extended resource must carry @schemaLocation"
            extension = self.client.get(location)
            assert extension.status_code == 200, f"@schemaLocation {location} is not served"
            problems = [e.message for e in Draft7Validator(extension.json()).iter_errors(body)]
            assert not problems, f"body does not conform to {location}: {problems}"

    @staticmethod
    def _locate(path: str) -> tuple[str, str | None, str | None, str]:
        if path.startswith(BSS_EXTENSIONS_BASE + "/"):
            parts = path[len(BSS_EXTENSIONS_BASE) + 1 :].split("/")
            if len(parts) >= 2:
                parts[1] = "{account_id}"
            if len(parts) == 4 and parts[2] == "cardTopup":
                parts[3] = "{command_id}"
            return "BSS_EXTENSIONS", parts[0], None, "/" + "/".join(parts)
        if path.startswith(SELF_CARE_BASE + "/"):
            spec_path = path[len(SELF_CARE_BASE) :]
            parts = spec_path.split("/")  # "", collection, id, sub-resource...
            if len(parts) > 2 and spec_path not in SELF_CARE_LITERALS:
                spec_path = "/".join([*parts[:2], "{id}", *parts[3:]])
            return "SELF_CARE", "selfCare", "", spec_path
        if path.startswith(INTERNAL_BASE + "/"):
            parts = path[len(INTERNAL_BASE) + 1 :].split("/")
            if parts[:2] == ["prepaid", "command"]:  # a two-segment collection
                spec_path = "/prepaid/command" + ("/{id}" if len(parts) > 2 else "")
                spec_path += "".join(f"/{part}" for part in parts[3:])
                return "INTERNAL", "prepaid", INTERNAL.get(spec_path), spec_path
            if parts[:2] == ["payment", "command"]:
                spec_path = "/payment/command" + ("/{id}" if len(parts) > 2 else "")
                spec_path += "".join(f"/{part}" for part in parts[3:])
                return "INTERNAL", "payment", INTERNAL.get(spec_path), spec_path
            if parts[:2] == ["network", "command"]:
                spec_path = "/network/command" + ("/{id}" if len(parts) > 2 else "")
                spec_path += "".join(f"/{part}" for part in parts[3:])
                return "INTERNAL", "network", INTERNAL.get(spec_path), spec_path
            if parts[:2] == ["wholesale", "invoice"]:
                spec_path = "/wholesale/invoice" + ("/{id}" if len(parts) > 2 else "")
                spec_path += "".join(f"/{part}" for part in parts[3:])
                return "INTERNAL", "wholesale", INTERNAL.get(spec_path), spec_path
            if parts[0] == "security":
                spec_path = "/security/" + parts[1] + ("/{id}" if len(parts) > 2 else "")
                return "INTERNAL", "security", INTERNAL.get(spec_path), spec_path
            if parts[:2] == ["notification", "message"]:
                spec_path = "/notification/message/{id}" + "".join(f"/{part}" for part in parts[3:])
                return "INTERNAL", "notification", INTERNAL.get(spec_path), spec_path
            if len(parts) == 3:  # /<resource>/{id}/<view or action>
                parts[1] = "{id}"
            elif len(parts) == 2 and "/" + "/".join(parts) not in INTERNAL:
                parts[1] = "{id}"  # /<resource>/{id}, unless a literal path (/billingRun/catchUp)
            spec_path = "/" + "/".join(parts)
            return "INTERNAL", parts[0], INTERNAL.get(spec_path), spec_path
        for base, (api, resources) in (APIS | NO_HUB).items():
            if path.startswith(base + "/"):
                parts = path[len(base) + 1 :].split("/")
                spec_path = f"/{parts[0]}" + ("/{id}" if len(parts) > 1 else "")
                return api, parts[0], resources.get(parts[0]), spec_path
        # outside every API (unknown route): only an error can come back; any spec's
        # Error schema will do
        return "TMF620", None, None, path


def total(response: Response, client: Any) -> str:
    """Every row a list matches, as the old X-Total-Count header said it: the rows before
    this page (its offset), this page, and every page after it, followed through
    `Link: rel="next"` with `client`. Tests only: the app counts nothing (#312)."""
    from urllib.parse import parse_qs, urlsplit

    query = parse_qs(urlsplit(str(response.request.url)).query)
    count = int(query.get("offset", ["0"])[0]) + int(response.headers["X-Result-Count"])
    page = response
    while 'rel="next"' in page.headers.get("Link", ""):
        target = page.headers["Link"].split(">")[0].lstrip("<")
        page = client.get(target)
        count += int(page.headers["X-Result-Count"])
    return str(count)

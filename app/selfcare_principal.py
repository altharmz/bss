"""Request scope for the external self-care application's machine credential."""

from contextvars import ContextVar

from starlette.routing import compile_path

from app.events.types import BASES

PRINCIPAL = "selfcare"
ROLE = "selfcare"
LOGIN_HEADER = "x-bss-customer-login-id"
CUSTOMER_HEADER = "x-bss-customer-id"
BSS_API_BASE = "/tmf-api/bss/v1"
BSS_ACCOUNT = f"{BSS_API_BASE}/billingAccount/{{account_id}}"
NUMBER_OWNER = f"{BSS_API_BASE}/numberOwner"
request_principal: ContextVar[str | None] = ContextVar("request_principal", default=None)

# Each entry names the resource and its installed item route. Payment method reads are
# collection-only. Product offering prices are read individually by the TMF910 catalog.
_READS = (
    ("TMF629", "customer", "customer_id"),
    ("TMF666", "billingAccount", "account_id"),
    ("TMF637", "product", "product_id"),
    ("TMF639", "resource", "resource_id"),
    ("TMF620", "productOffering", "offering_id"),
    ("TMF678", "customerBill", "bill_id"),
    ("TMF678", "appliedCustomerBillingRate", "rate_id"),
    ("TMF621", "troubleTicket", "ticket_id"),
    ("TMF654", "bucket", "bucket_id"),
    ("TMF654", "accumulatedBalance", "balance_id"),
    ("TMF622", "productOrder", "order_id"),
)
_CREATE = (
    ("TMF632", "individual"),
    ("TMF629", "customer"),
    ("TMF666", "billingAccount"),
    ("TMF670", "paymentMethod"),
    ("TMF622", "productOrder"),
    ("TMF621", "troubleTicket"),
)
OPERATIONS = frozenset(
    {
        ("GET", f"{BASES[api]}/{resource}{suffix}")
        for api, resource, param in _READS
        for suffix in ("", f"/{{{param}}}")
    }
    | {("POST", f"{BASES[api]}/{resource}") for api, resource in _CREATE}
    | {
        ("GET", f"{BASES['TMF620']}/productOfferingPrice/{{price_id}}"),
        ("GET", f"{BASES['TMF670']}/paymentMethod"),
        ("DELETE", f"{BASES['TMF670']}/paymentMethod/{{method_id}}"),
        ("GET", "/tmf-api/productUsageManagement/v5/productUsage"),
        ("GET", "/tmf-api/productUsageManagement/v5/productUsage/{usage_id}"),
        ("POST", f"{BSS_ACCOUNT}/cardTopup"),
        ("GET", f"{BSS_ACCOUNT}/cardTopup/{{command_id}}"),
        ("GET", f"{BSS_ACCOUNT}/autoTopup"),
        ("PATCH", f"{BSS_ACCOUNT}/autoTopup"),
        ("GET", f"{BSS_ACCOUNT}/firstCharge"),
        ("GET", f"{BSS_ACCOUNT}/transactions"),
        ("GET", NUMBER_OWNER),
    }
)
_PATHS = tuple((method, compile_path(path)[0]) for method, path in OPERATIONS)


def allows_path(method: str, path: str) -> bool:
    # The route dependency also checks the resolved template, so an item pattern cannot
    # grant access to a different static route that happens to match it.
    return any(method == verb and pattern.fullmatch(path) for verb, pattern in _PATHS)

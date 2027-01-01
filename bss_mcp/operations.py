"""What the generated tools need to know beyond app.openapi() (bss_mcp/tools.py).

The app parses query parameters and bodies itself (app/api/listing.py, `parse(Model,
body)`), so app.openapi() carries neither. This registry adds, per operation: the request
model of a write, the query parameters of a read, and a one-line note condensed from the
API notes (scripts/docs/api-notes/, docs/api/) - the handlers mostly have no docstring.

Kept honest by tests/mcp/test_mcp_tools.py (the drift check): the operations here are exactly
app.openapi()'s minus EXCLUDED and AUTH_OPERATIONS. EXCLUDED is exactly the progress
scope's excluded API entries; AUTH_OPERATIONS keeps interactive credentials and user
management outside MCP. Every exposed POST/PATCH names the model its handler parses
(read from the handler's source), and nothing else does.
"""

from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from app.api.account import AccountCreate, AccountPatch, CycleCreate, CyclePatch
from app.api.accounts import (
    FinancialCreate,
    FinancialPatch,
    PartyAccountCreate,
    PartyAccountPatch,
)
from app.api.adjust import AdjustCreate, AdjustPatch
from app.api.bill import BillPatch
from app.api.catalog import (
    OfferingCreate,
    OfferingPatch,
    PriceCreate,
    PricePatch,
    SpecificationCreate,
    SpecificationPatch,
)
from app.api.catalog_jobs import ExportJobCreate, ImportJobCreate
from app.api.classification import CatalogCreate, CatalogPatch, CategoryCreate, CategoryPatch
from app.api.communication import MessageCreate, MessagePatch
from app.api.consumption import ReportQuery
from app.api.customer import CustomerCreate, CustomerPatch
from app.api.hub import HUB_APIS, HubIn
from app.api.interaction import InteractionCreate, InteractionPatch
from app.api.inventory import ProductCreate, ProductPatch
from app.api.on_demand import DemandCreate
from app.api.ordering import CancelIn, OrderIn, OrderPatch
from app.api.party import IndividualCreate, IndividualPatch, OrganizationCreate, OrganizationPatch
from app.api.party_role import PartyRoleCreate, PartyRolePatch
from app.api.party_role_specification import (
    PartyRoleSpecificationCreate,
    PartyRoleSpecificationPatch,
)
from app.api.payment import PaymentCreate
from app.api.payment_method import PaymentMethodCreate, PaymentMethodPatch
from app.api.presentation import FormatCreate, FormatPatch, MediaCreate, MediaPatch
from app.api.qualification import CheckCreate, CheckPatch, QueryCreate, QueryPatch
from app.api.refunds import RefundCreate
from app.api.reserve import ReserveCreate, ReservePatch
from app.api.resource_inventory import ResourceCreate, ResourcePatch
from app.api.topup import TopupCreate, TopupPatch
from app.api.transfer import TransferCreate, TransferPatch
from app.api.trouble_ticket import TicketCreate, TicketPatch
from app.api.trouble_ticket_specification import (
    TroubleTicketSpecificationCreate,
    TroubleTicketSpecificationPatch,
)
from app.api.usage import UsageCreate
from app.events.types import BASES
from app.internal.billing_runs import OUTCOMES, CatchUp
from app.internal.catalog import PriceChange
from app.internal.dunning import LAST_STEPS as DUNNING_STEPS
from app.internal.dunning import Exemption as DunningExemption
from app.internal.dunning import SettingsChange as DunningSettingsChange
from app.internal.network_commands import STATES as NETWORK_STATES
from app.internal.payments import STATES as PAYMENT_STATES
from app.internal.payments import AutoTopup, CardTopup
from app.internal.prepaid_commands import STATES

# Not tools: the same list as docs/progress/scope.yaml `excluded` (area api).
EXCLUDED = {
    ("GET", "/"),
    ("GET", "/livez"),
    ("GET", "/tmf-api/customerBillManagement/v5/customerBill/{bill_id}/document.pdf"),
    ("GET", "/tmf-api/document/v5/document"),
    ("GET", "/tmf-api/document/v5/document/{document_id}"),
    ("GET", "/internal/v1/sim/batch"),
    ("POST", "/internal/v1/sim/batch"),
    ("POST", "/internal/v1/sim/esim-generate"),
    ("GET", "/internal/v1/lifecycle/settings"),
    ("PUT", "/internal/v1/lifecycle/settings"),
    ("GET", "/internal/v1/logging"),
    ("PUT", "/internal/v1/logging"),
    ("GET", "/internal/v1/service/log-level"),
    ("POST", "/internal/v1/number/pool"),
    ("GET", "/internal/v1/port"),
    ("GET", "/internal/v1/port/{port_id}"),
    ("POST", "/internal/v1/port/in"),
    ("GET", "/internal/v1/port/pin"),
    ("POST", "/internal/v1/port/pin"),
    ("POST", "/internal/v1/port/{port_id}/resubmit"),
    ("POST", "/internal/v1/port/{port_id}/cancel"),
    ("GET", "/internal/v1/security/pin/{customer_id}"),
    ("PUT", "/internal/v1/security/pin/{customer_id}"),
    ("GET", "/internal/v1/security/lock/{product_id}"),
    ("PUT", "/internal/v1/security/lock/{product_id}"),
    ("GET", "/internal/v1/security/audit"),
    ("POST", "/tmf-api/privacyManagement/v5/partyPrivacyAgreement"),
    ("POST", "/internal/v1/notification/message/{message_id}/resend"),
    ("POST", "/internal/v1/wholesale/invoice"),
}
# Operations for interactive accounts or the dedicated self-care credential are outside MCP.
AUTH_OPERATIONS = {
    ("GET", "/internal/v1/session"),
    ("POST", "/internal/v1/session"),
    ("DELETE", "/internal/v1/session"),
    ("POST", "/internal/v1/session/password"),
    ("POST", "/internal/v1/service/credential-check"),
    ("GET", "/internal/v1/service/log-level"),
    ("POST", "/internal/v1/payment/stripe/webhook"),
    ("GET", "/internal/v1/users"),
    ("POST", "/internal/v1/users"),
    ("PATCH", "/internal/v1/users/{username}"),
    ("POST", "/tmf-api/bss/v1/billingAccount/{account_id}/cardTopup"),
    ("GET", "/tmf-api/bss/v1/billingAccount/{account_id}/cardTopup/{command_id}"),
    ("GET", "/tmf-api/bss/v1/billingAccount/{account_id}/autoTopup"),
    ("PATCH", "/tmf-api/bss/v1/billingAccount/{account_id}/autoTopup"),
    ("GET", "/tmf-api/bss/v1/billingAccount/{account_id}/firstCharge"),
    ("GET", "/tmf-api/bss/v1/billingAccount/{account_id}/transactions"),
    ("GET", "/tmf-api/bss/v1/numberOwner"),
}

# Query shapes
NONE = "none"  # no query parameters (any is a 400)
FIELDS = "fields"  # TMF get-one: fields=
LIST = "list"  # TMF list: offset, limit, fields, equality filters (probed from the code)
PAGE = "page"  # offset, limit only

UUID_ARG = {"type": "string", "format": "uuid"}
DATE_ARG = {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$", "description": "YYYY-MM-DD"}
MONTH_ARG = {"type": "string", "pattern": r"^\d{4}-(0[1-9]|1[0-2])$", "description": "YYYY-MM"}
CURRENCY_ARG = {"type": "string", "pattern": r"^[A-Z]{3}$", "description": "ISO 4217 code"}

# path prefix -> what the API is, at the head of each description
FAMILIES = {
    "/tmf-api/privacyManagement/v5": "TMF644 Privacy Management",
    "/tmf-api/serviceInventory/v5": "TMF638 Mobile Service Inventory",
    "/tmf-api/resourceInventory/v5": "TMF639 Subscriber Number Inventory",
    "/tmf-api/productCatalogManagement/v5": "TMF620 Product Catalog",
    "/tmf-api/partyManagement/v5": "TMF632 Party",
    "/tmf-api/customer/v5": "TMF629 Customer",
    "/tmf-api/accountManagement/v5": "TMF666 Account",
    "/tmf-api/payment/v4": "TMF676 Payment (v4)",
    "/tmf-api/paymentMethod/v4": "TMF670 Payment Method (v4)",
    "/tmf-api/prepayBalanceManagement/v4": "TMF654 Prepay Balance (v4)",
    "/tmf-api/productUsageManagement/v5": "TMF635 Product Usage",
    "/tmf-api/communicationManagement/v4": "TMF681 Communication (v4)",
    "/tmf-api/partyInteractionManagement/v5": "TMF683 Party Interaction",
    "/tmf-api/troubleTicket/v5": "TMF621 Trouble Ticket",
    "/tmf-api/productOfferingQualification/v5": "TMF679 Product Offering Qualification",
    "/tmf-api/productInventory/v5": "TMF637 Product Inventory",
    "/tmf-api/customerBillManagement/v5": "TMF678 Customer Bill",
    "/tmf-api/productOrderingManagement/v5": "TMF622 Product Ordering",
    "/tmf-api/schema": "TMF666 extension schema",
    "/internal/v1": "bss internal API (dates are plain YYYY-MM-DD business dates)",
    "": "bss service",
}


@dataclass(frozen=True)
class Op:
    note: str
    body: type[BaseModel] | None = None
    query: str = NONE
    # more query parameters (name -> JSON schema), on top of the shape's
    extra: dict[str, Any] = field(default_factory=dict)
    required: tuple[str, ...] = ()
    # a POST that takes no body (its handler parses none)
    no_body: bool = False
    body_extra: dict[str, Any] = field(default_factory=dict)
    filters: dict[str, Any] = field(default_factory=dict)
    # a POST whose handler replays a stored success for the same Idempotency-Key header
    idempotent: bool = False
    # a write the app may refuse without the customer's account PIN (the X-Account-Pin header)
    account_pin: bool = False


OPERATIONS: dict[str, Op] = {
    "list_services": Op(
        "Mobile-line service inventory. Filter by id, state, relatedParty.id or"
        " supportingResource.id.",
        query=LIST,
    ),
    "get_service": Op("One mobile-line service with its confirmed network state.", query=FIELDS),
    "list_service_specifications": Op(
        "TMF633 service specifications: the one built-in mobileLine specification (read-only),"
        " which declares every characteristic a TMF638 service returns. Filters id, name,"
        " lifecycleStatus.",
        query=LIST,
    ),
    "get_service_specification": Op(
        "One service specification (mobileLine): its specCharacteristic and resource refs.",
        query=FIELDS,
    ),
    "list_resource_specifications": Op(
        "TMF634 resource specifications: the built-in msisdn and imsi specifications"
        " (read-only), each declaring the characteristics the server sets on its TMF639"
        " resources. Filters id, name, lifecycleStatus.",
        query=LIST,
    ),
    "get_resource_specification": Op(
        "One resource specification (msisdn or imsi): its resourceSpecCharacteristic.",
        query=FIELDS,
    ),
    "list_resources": Op(
        "Subscriber numbers and SIMs (IMSI); filter by value, administrativeState, usageState,"
        " allocationStatus, or for SIMs simState, simType and batchNumber.",
        query=LIST,
    ),
    "get_resource": Op("One subscriber number with dated allocation state.", query=FIELDS),
    "create_resource": Op(
        "Create an MSISDN (canonical E.164 digits) or an IMSI. Name and value may be omitted."
        " An optional href must match the canonical link for the supplied UUID.",
        body=ResourceCreate,
    ),
    "patch_resource": Op(
        "Edit descriptions, lock/unlock, or supply a pending resource's first value."
        " An existing value and the specification are fixed. Echo only the current id and href.",
        body=ResourcePatch,
    ),
    "delete_resource": Op(
        "Delete a never-assigned number; any retained assignment history gives 409."
    ),
    # --- TMF654 prepaid balances ---
    "create_usage_consumption_report": Op(
        "Capture remaining allowances for a product, billing account or subscriber number.",
        body=ReportQuery,
    ),
    "get_usage_consumption_report": Op("Retrieve a usage consumption snapshot.", query=FIELDS),
    "list_buckets": Op(
        "Prepaid monetary and allowance buckets. Filter by partyAccount.id, status or usageType.",
        query=LIST,
    ),
    "get_bucket": Op(
        "One prepaid bucket with spendable and held amounts, live products and numbers.",
        query=FIELDS,
    ),
    "list_accumulated_balances": Op(
        "Total prepaid balance per account and currency; filter by partyAccount.id.",
        query=LIST,
    ),
    "get_accumulated_balance": Op(
        "One account's total prepaid balance over its buckets.", query=FIELDS
    ),
    "list_topup_balances": Op(
        "Top-ups, newest first: money received on a prepaid bucket (payments to a prepaid"
        " account appear here too); filter by status, bucket.id or partyAccount.id.",
        query=LIST,
    ),
    "get_topup_balance": Op("One top-up.", query=FIELDS),
    "create_topup_balance": Op(
        "Record money received or redeem an issued voucher on a prepaid bucket. To schedule"
        " saved-card charges, give recurringPeriod with an optional numberOfPeriods."
        " Supply idempotency_key when retrying. Each installment credits after confirmation.",
        body=TopupCreate,
        idempotent=True,
    ),
    "patch_topup_balance": Op(
        "status cancelled stops an active schedule or reverses a completed receipt whose"
        " money is unspent and unheld. Reason and description may change.",
        body=TopupPatch,
    ),
    "delete_topup_balance": Op(
        "Delete a failed one-time top-up. Scheduled instructions are retained."
    ),
    "list_adjust_balances": Op(
        "Balance adjustments (signed corrections), newest first; filter by status, bucket.id or"
        " partyAccount.id.",
        query=LIST,
    ),
    "get_adjust_balance": Op("One balance adjustment.", query=FIELDS),
    "create_adjust_balance": Op(
        "Correct a prepaid bucket: a positive amount credits it, a negative one debits it, limited"
        " to the spendable funds. Monetary only, exact cents in the bucket currency; a refusal"
        " (closed account, debit above the spendable funds) is stored failed with 201.",
        body=AdjustCreate,
        idempotent=True,
    ),
    "patch_adjust_balance": Op(
        "status cancelled reverses a completed adjustment (a credit only while its money is"
        " unspent and unheld, 409 otherwise); reason and description may change; the rest must"
        " repeat as stored.",
        body=AdjustPatch,
    ),
    "delete_adjust_balance": Op(
        "Delete a failed adjustment; a completed or cancelled one is history."
    ),
    "list_history": Op(
        "History of every top-up, reservation, adjustment and transfer, each once with its action's"
        " id; filter by status, bucket.id, receiverBucket.id or partyAccount.id.",
        query=LIST,
    ),
    "get_history": Op("One balance action's history entry.", query=FIELDS),
    "list_reserve_balances": Op(
        "Operator holds on prepaid funds, newest first; filter by status, bucket.id or"
        " partyAccount.id.",
        query=LIST,
    ),
    "get_reserve_balance": Op("One operator hold.", query=FIELDS),
    "create_reserve_balance": Op(
        "Hold an amount of a prepaid bucket's spendable funds so nothing can spend it, until"
        " it is cancelled or validFor.endDateTime passes. Monetary only, exact cents in the"
        " bucket currency. An omitted amount records a failed request with zero reserved."
        " Business refusals return 201 with status failed.",
        body=ReserveCreate,
        idempotent=True,
    ),
    "patch_reserve_balance": Op(
        "status cancelled releases a created hold (one an order or renewal owns is 409); reason"
        " is required and may change with description; the rest must repeat as stored.",
        body=ReservePatch,
    ),
    "delete_reserve_balance": Op(
        "Delete a failed hold; cancel a created one instead, a cancelled one is history."
    ),
    "list_transfer_balances": Op(
        "Credit transfers between prepaid buckets, newest first; filter by status, bucket.id,"
        " receiverBucket.id or partyAccount.id.",
        query=LIST,
    ),
    "get_transfer_balance": Op("One credit transfer.", query=FIELDS),
    "create_transfer_balance": Op(
        "Move credit from one prepaid bucket to another (same currency, both prepaid). The"
        " sender's amount plus an originator-paid transferCost is held and the billing worker"
        " completes the transfer later, so it is answered created. Final: there is no cancel;"
        " correct it with a new opposite transfer. A refusal (same bucket, currency, a number"
        " that is not the account's, too few spendable funds) is stored failed with 201.",
        body=TransferCreate,
        idempotent=True,
    ),
    "patch_transfer_balance": Op(
        "Only reason changes; reason, channel, logicalResource and receiverLogicalResource are"
        " required and the rest must repeat as stored. There is no status.",
        body=TransferPatch,
    ),
    "delete_transfer_balance": Op("Delete a failed transfer; an accepted one is final."),
    # --- TMF620 product catalog ---
    "list_categories": Op("Categories and their offerings and child categories.", query=LIST),
    "get_category": Op("One category.", query=FIELDS),
    "create_category": Op(
        "Create a category; parent is optional; productOffering replaces membership.",
        body=CategoryCreate,
    ),
    "patch_category": Op(
        "Change a category; parent controls hierarchy, subCategory is derived.", body=CategoryPatch
    ),
    "delete_category": Op(
        "Delete an empty category: 409 while subcategories, offerings or catalogs refer to it."
    ),
    "list_catalogs": Op("Product catalogs and their root categories.", query=LIST),
    "get_catalog": Op("One product catalog.", query=FIELDS),
    "create_catalog": Op(
        "Create a product catalog referencing root categories.", body=CatalogCreate
    ),
    "patch_catalog": Op(
        "Change a product catalog; category replaces the root category list.", body=CatalogPatch
    ),
    "delete_catalog": Op("Delete a product catalog; its root categories stay."),
    "list_export_jobs": Op("Catalog export jobs (finished: Succeeded or Failed).", query=LIST),
    "get_export_job": Op(
        "One export job; url is the exported document as a data: URL.", query=FIELDS
    ),
    "create_export_job": Op(
        "Export the whole catalog, or one product catalog with query productCatalog.id=<id>:"
        " the job's url is the document as a data: URL that create_import_job accepts.",
        body=ExportJobCreate,
    ),
    "delete_export_job": Op("Delete an export job record."),
    "list_import_jobs": Op("Catalog import jobs (finished: Succeeded or Failed).", query=LIST),
    "get_import_job": Op("One import job; errorLog says why a failed one failed.", query=FIELDS),
    "create_import_job": Op(
        "Import a catalog document: url is an export's data: URL. All or nothing under the"
        " POST rules, keeping the source ids; identical entries are skipped, a failure is"
        " stored as status Failed with errorLog.",
        body=ImportJobCreate,
    ),
    "delete_import_job": Op("Delete an import job record; what it imported stays."),
    "list_specifications": Op("Product specifications.", query=LIST),
    "get_specification": Op("One product specification.", query=FIELDS),
    "create_specification": Op(
        "Create a product specification (lifecycleStatus In Design, Active or Retired).",
        body=SpecificationCreate,
    ),
    "patch_specification": Op(
        "Change a specification; lifecycleStatus only moves forward (In Design -> Active ->"
        " Retired).",
        body=SpecificationPatch,
    ),
    "delete_specification": Op("Delete a specification no offering uses (409 otherwise)."),
    "list_prices": Op("Product offering prices.", query=LIST),
    "get_price": Op("One product offering price.", query=FIELDS),
    "create_price": Op(
        "Create a price on its own; attach it through an offering's productOfferingPrice."
        " Recurring prices use daily, weekly, monthly or yearly periods with length 1..1000;"
        " a price never starts in the past.",
        body=PriceCreate,
    ),
    "patch_price": Op(
        "Change a price: lifecycle, name, or end it (validFor.endDateTime, not in the past)."
        " The charge (price, priceType, period) changes only while its offering was never"
        " ordered - to change a live price use price_change.",
        body=PricePatch,
    ),
    "delete_price": Op(
        "Delete a price that is unattached or whose offering was never ordered; a price of"
        " an ordered offering is a 409 (end its validFor instead)."
    ),
    "list_offerings": Op("Product offerings (what can be ordered).", query=LIST),
    "get_offering": Op("One product offering.", query=FIELDS),
    "create_offering": Op(
        "Create an offering: prices attached by reference or sent inline (new prices);"
        " an optional offering code as the externalIdentifier of type offeringCode.",
        body=OfferingCreate,
    ),
    "patch_offering": Op(
        "Change an offering: attach prices, move lifecycleStatus forward, set validFor (not"
        " in the past), categories, its specification (while never ordered). Prices are"
        " never detached.",
        body=OfferingPatch,
    ),
    "delete_offering": Op(
        "Delete an offering that was never ordered and has no prices left (delete them"
        " first); an ordered one is a 409 - retire it instead."
    ),
    # --- TMF632 party ---
    "list_individuals": Op("Individuals (people).", query=LIST),
    "get_individual": Op("One individual.", query=FIELDS),
    "create_individual": Op(
        "Create an individual: givenName and familyName; optional status (initialized,"
        " validated, deceased) and every other TMF632 attribute (contactMedium, birthDate,"
        " ...), checked against the spec - nested objects need their @type.",
        body=IndividualCreate,
    ),
    "patch_individual": Op(
        "Change an individual's attributes; an attribute sent replaces it whole, null removes it.",
        body=IndividualPatch,
        account_pin=True,
    ),
    "delete_individual": Op(
        "Delete an individual nothing refers to: 409 while a customer or a party role"
        " engages it or it owns an account."
    ),
    "list_organizations": Op("Organizations.", query=LIST),
    "get_organization": Op("One organization.", query=FIELDS),
    "create_organization": Op(
        "Create an organization: name; optional status (initialized, validated, closed) and"
        " every other TMF632 attribute (tradingName, contactMedium, ...), checked against"
        " the spec.",
        body=OrganizationCreate,
    ),
    "patch_organization": Op(
        "Change an organization's attributes; an attribute sent replaces it whole, null"
        " removes it.",
        body=OrganizationPatch,
        account_pin=True,
    ),
    "delete_organization": Op(
        "Delete an organization nothing refers to: 409 while a customer or a party role"
        " engages it or it owns an account."
    ),
    # --- TMF629 customer ---
    "list_customers": Op("Customers (the role a party plays towards us).", query=LIST),
    "get_customer": Op("One customer.", query=FIELDS),
    "create_customer": Op(
        "Create a customer for an existing party: name, engagedParty (an Individual or"
        " Organization); status Created, Active or Inactive; optional TMF629 attributes"
        " (description, contactMedium, creditProfile, ...) checked against the spec.",
        body=CustomerCreate,
    ),
    "patch_customer": Op(
        "Change a customer's name, status or other attributes; engagedParty only while"
        " the customer has no billing account; account is the billing accounts' list.",
        body=CustomerPatch,
        account_pin=True,
    ),
    "delete_customer": Op("Delete a customer without billing accounts (409 otherwise)."),
    # --- TMF669 party role ---
    "list_party_roles": Op(
        "Party roles other than customer (supplier, partner, ...): records only, they gate"
        " nothing. Filters name, status, role, @type, engagedParty.id,"
        " partyRoleSpecification.id.",
        query=LIST,
    ),
    "get_party_role": Op("One party role.", query=FIELDS),
    "create_party_role": Op(
        "Record a party role: name, engagedParty (an existing Individual or Organization);"
        " @type PartyRole (default), Supplier, Producer, Consumer or BusinessPartner"
        " (customers are create_customer); optional role, status (free text) and the other"
        " TMF669 attributes (contactMedium, characteristic, validFor, ...) checked against"
        " the spec; partyRoleSpecification must be an existing specification.",
        body=PartyRoleCreate,
    ),
    "patch_party_role": Op(
        "Change a party role's attributes, engagedParty or partyRoleSpecification; an"
        " attribute sent replaces it"
        " whole, null removes it; @type cannot change.",
        body=PartyRolePatch,
    ),
    "delete_party_role": Op("Delete a party role (nothing refers to one)."),
    "list_party_role_specifications": Op(
        "Party role specifications (the types of party roles), newest first. Filters name,"
        " lifecycleStatus, status, version.",
        query=LIST,
    ),
    "get_party_role_specification": Op("One party role specification.", query=FIELDS),
    "create_party_role_specification": Op(
        "Record a party role specification: name; optional description, version,"
        " lifecycleStatus and status (free text) and the other TMF669 attributes"
        " (specCharacteristic, validFor, permissionSpecificationSet, ...) checked against the"
        " spec.",
        body=PartyRoleSpecificationCreate,
    ),
    "patch_party_role_specification": Op(
        "Change a party role specification; an attribute sent replaces it whole, null removes it.",
        body=PartyRoleSpecificationPatch,
    ),
    "delete_party_role_specification": Op(
        "Delete a party role specification (409 while a party role refers to it)."
    ),
    # --- TMF666 account ---
    "list_bill_formats": Op("Bill formats (JSON detailed or JSON summary).", query=LIST),
    "get_bill_format": Op("One bill format.", query=FIELDS),
    "create_bill_format": Op(
        "Create a supported JSON bill renderer configuration.", body=FormatCreate
    ),
    "patch_bill_format": Op("Change a bill format for future documents.", body=FormatPatch),
    "delete_bill_format": Op(
        "Delete a bill format no billing account uses (409 otherwise); issued bills keep"
        " their snapshot."
    ),
    "list_bill_media": Op("Bill presentation media preferences.", query=LIST),
    "get_bill_media": Op("One presentation medium.", query=FIELDS),
    "create_bill_media": Op(
        "Create a presentation medium descriptor; no external delivery.", body=MediaCreate
    ),
    "patch_bill_media": Op("Change a presentation medium descriptor.", body=MediaPatch),
    "delete_bill_media": Op(
        "Delete a presentation medium no billing account prefers (409 otherwise)."
    ),
    "list_cycle_specifications": Op("Supported billing cycle specifications.", query=LIST),
    "get_cycle_specification": Op(
        "One billing cycle specification: monthly (built in) or a stored one.", query=FIELDS
    ),
    "create_cycle_specification": Op(
        "Name a billing cycle specification: name, description; billingPeriod/frequency"
        " monthly and billingDateShift 0 only - billing has one monthly policy.",
        body=CycleCreate,
    ),
    "patch_cycle_specification": Op(
        "Rename or describe a stored cycle specification (the built-in one is fixed).",
        body=CyclePatch,
    ),
    "delete_cycle_specification": Op(
        "Delete a stored cycle specification no billing account names (409 otherwise)."
    ),
    "list_accounts": Op("Billing accounts, with their balance.", query=LIST),
    "get_account": Op(
        "One billing account; accountBalance is payments minus charges (positive = credit).",
        query=FIELDS,
    ),
    "create_account": Op(
        "Create a billing account for a customer: relatedParty needs exactly one party with"
        " role customer (others, e.g. bill receiver, are stored as sent); billCycleDay"
        " (1..28, default today's day) and currency (default creditLimit's unit or the"
        " server's) are optional; ratingType is always postpaid; @type BssBillingAccount.",
        body=AccountCreate,
    ),
    "patch_account": Op(
        "Change an account's name, state (Active, Suspended, Closed), creditLimit,"
        " financialAccount (null unlinks), documents (contact, paymentPlan, ...) or"
        " relatedParty (the customer only while the account has no history: 409);"
        " currency and billCycleDay are fixed.",
        body=AccountPatch,
        account_pin=True,
    ),
    "delete_account": Op(
        "Delete a billing account without history: 409 once anything was ordered, charged,"
        " billed, paid or refunded on it or a billing run processed it - close it instead."
    ),
    "list_financial_accounts": Op(
        "Financial accounts: a party's receivables across its linked billing accounts.",
        query=LIST,
    ),
    "get_financial_account": Op(
        "One financial account; accountBalance is one entry per currency of the linked"
        " billing accounts, accountRelationship lists them.",
        query=FIELDS,
    ),
    "create_financial_account": Op(
        "Create a financial account owned by one party (relatedParty role owner, an"
        " Individual or Organization). Link billing accounts via their financialAccount.",
        body=FinancialCreate,
    ),
    "patch_financial_account": Op(
        "Change a financial account's name, description, accountType, state, creditLimit,"
        " contact, taxExemption or relatedParty (the owner only while no account links"
        " to it: 409).",
        body=FinancialPatch,
    ),
    "delete_financial_account": Op(
        "Delete a financial account no account links to (409 otherwise: unlink them first)."
    ),
    "list_party_accounts": Op(
        "Party accounts: a party's accounts that are not billed (no balance).", query=LIST
    ),
    "get_party_account": Op("One party account.", query=FIELDS),
    "create_party_account": Op(
        "Create a party account owned by one party (relatedParty role owner); optional"
        " financialAccount of the same owner.",
        body=PartyAccountCreate,
    ),
    "patch_party_account": Op(
        "Change a party account; financialAccount null unlinks; a new owner needs the"
        " link unlinked or to one of its own financial accounts.",
        body=PartyAccountPatch,
    ),
    "delete_party_account": Op("Delete a party account (nothing refers to one)."),
    "list_settlement_accounts": Op(
        "Settlement accounts: records for settling with a party; never billed.", query=LIST
    ),
    "get_settlement_account": Op("One settlement account.", query=FIELDS),
    "create_settlement_account": Op(
        "Create a settlement account owned by one party (relatedParty role owner);"
        " optional financialAccount of the same owner.",
        body=PartyAccountCreate,
    ),
    "patch_settlement_account": Op(
        "Change a settlement account; financialAccount null unlinks; a new owner needs the"
        " link unlinked or to one of its own financial accounts.",
        body=PartyAccountPatch,
    ),
    "delete_settlement_account": Op("Delete a settlement account (nothing refers to one)."),
    # --- TMF676 payment ---
    "list_refunds": Op("Completed refunds paid out of unused credit, newest first.", query=LIST),
    "get_refund": Op("One completed refund.", query=FIELDS),
    "create_refund": Op(
        "Record a completed payout, bounded by unused credit and net account balance.",
        body=RefundCreate,
    ),
    "list_payments": Op("Payments received, newest first.", query=LIST),
    "get_payment": Op("One payment, with the bills it paid (paymentItem).", query=FIELDS),
    "create_payment": Op(
        "Record a payment that has been received (status done) on a billing account, in"
        " its currency; it settles the account's bills at once (oldest first, or the bills"
        " named in paymentItem). Taxes are out of scope. Payments are never changed.",
        body=PaymentCreate,
        idempotent=True,
    ),
    # --- TMF637 product inventory ---
    "list_products": Op(
        "Products (subscriptions). Written only by orders; terminationDate is exclusive.",
        query=LIST,
    ),
    "get_product": Op("One product.", query=FIELDS),
    "create_product": Op(
        "Add a product: places an add order (billingAccount, productOffering, optional"
        " startDate). A rejection is a 409 with the reasons; nothing is stored.",
        body=ProductCreate,
    ),
    "patch_product": Op(
        "Schedule a product's end: terminationDate only (exclusive), through a delete"
        " order. To take an end back, cancel that order (cancel_order).",
        body=ProductPatch,
    ),
    "delete_product": Op(
        "End a product today through a delete order (a product not started is"
        " cancelled); it stays readable as history."
    ),
    # --- TMF678 customer bill ---
    "list_bill_demands": Op("On-demand bill requests.", query=LIST),
    "get_bill_demand": Op("One on-demand bill request and its result.", query=FIELDS),
    "create_bill_demand": Op(
        "Queue an off-cycle bill; the worker waits for the next daily run then collects"
        " posted unbilled charges.",
        body=DemandCreate,
    ),
    "list_bills": Op("Customer bills, written by the billing runs, newest first.", query=LIST),
    "list_bill_cycles": Op(
        "Daily billing cycles, one per billing run.",
        query=LIST,
        filters={
            "billingDate": {
                "type": "string",
                "format": "date-time",
                "examples": ["2026-10-12T21:00:00Z"],
                "description": "Local midnight of the billing day (BILLING_TZ), with offset.",
            }
        },
    ),
    "get_bill_cycle": Op(
        "One daily billing cycle (not an account's monthly period).", query=FIELDS
    ),
    "get_bill": Op(
        "One customer bill: amounts, remainingAmount, paymentDueDate, state.", query=FIELDS
    ),
    "patch_bill": Op(
        "Hold or release a bill: state onHold (from sent or partiallyPaid), or back to the"
        " state its payments imply. Nothing else can be changed.",
        body=BillPatch,
    ),
    "list_rates": Op(
        "Applied customer billing rates (charges and refunds), written by the billing runs.",
        query=LIST,
    ),
    "get_rate": Op("One applied customer billing rate.", query=FIELDS),
    # --- TMF622 product ordering ---
    "list_orders": Op("Product orders.", query=LIST),
    "get_order": Op("One product order, with its items and any rejection reasons.", query=FIELDS),
    "create_order": Op(
        "Place an order - the only way to add (action add + productOffering) or end (action"
        " delete + product) a product. Processed at once: a business problem is stored as"
        " state rejected with productOrderErrorMessage (still 201); a malformed order is a"
        " 4xx and stores nothing. An offering with several commitment terms"
        " (productOfferingTerm) needs one named in the add item's itemTerm [{name}]; ending"
        " a product before its commitment ends charges the penalty on the next bill. A bundle"
        " takes nested member add items within its offering and choice-group limits."
        " On creation, the catalog can supply default members. To edit a live bundle,"
        " use modify with the bundle product and nested member add or delete items."
        " Include productOffering on the modify item to change the bundle's offering."
        " On postpaid and prepaid accounts, the root bundle pays for its members and"
        " its lifecycle applies to them.",
        body=OrderIn,
        idempotent=True,
        account_pin=True,
    ),
    "patch_order": Op(
        "Change what describes an order: description, category, priority (0 highest ..4),"
        " externalId; null removes. A draft also accepts items, account and start date;"
        " state acknowledged submits it. After processing, placed-with attributes cannot change.",
        body=OrderPatch,
        account_pin=True,
        body_extra={
            "state": {
                "anyOf": [{"type": "string", "enum": ["acknowledged"]}, {"type": "null"}],
                "description": "Submit a draft for processing with acknowledged.",
            }
        },
    ),
    "delete_order": Op(
        "Delete a rejected order (it never executed); any other order is a 409 - cancel a"
        " completed one instead."
    ),
    "list_cancellations": Op("Order cancellations (cancelProductOrder), all done.", query=LIST),
    "get_cancellation": Op("One order cancellation.", query=FIELDS),
    "cancel_order": Op(
        "Cancel a completed order before it takes effect: its new products have not started,"
        " its terminations have not happened and billing has not charged those periods."
        " New products are cancelled, ended ones open-ended again; 409 (nothing stored) if"
        " any of it already took effect. requestedCancellationDate: omit or today.",
        body=CancelIn,
    ),
    "extension_schema": Op("The JSON Schema of BssBillingAccount (the TMF666 extension)."),
    # --- TMF hubs: event subscriptions, one pair per API ---
    **{
        f"create_hub_{short}": Op(
            f"Subscribe a callback to {api} events: callback (https, public host outside"
            " dev), optional query eventType=<type>[,<type>]; events are POSTed to it.",
            body=HubIn,
        )
        for api, short in HUB_APIS
    },
    **{
        f"delete_hub_{short}": Op(f"Remove a {api} event subscription; nothing more is sent.")
        for api, short in HUB_APIS
    },
    "get_hub_customer": Op("One TMF629 event subscription.", query=FIELDS),
    "get_hub_resource": Op("One TMF639 event subscription.", query=FIELDS),
    "get_hub_ticket": Op("One TMF621 event subscription.", query=FIELDS),
    "get_hub_qualification": Op("One TMF679 event subscription.", query=FIELDS),
    # --- TMF679 qualification: a dry run of the order engine before an order ---
    "list_qualification_checks": Op(
        "Stored eligibility checks, newest first (kept 30 days). Filter by billingAccount.id,"
        " qualificationResult (qualified, unqualified), state or id.",
        query=LIST,
    ),
    "get_qualification_check": Op(
        "One eligibility check with each item's qualificationItemResult and"
        " eligibilityResultReason [{code, label}].",
        query=FIELDS,
    ),
    "create_qualification_check": Op(
        "Ask whether an order would be accepted, without placing it: the order engine runs and"
        " is rolled back, so the reasons are exactly the order's (productOrderErrorMessage"
        " codes). checkProductOfferingQualificationItem [{id, action (default add),"
        " productOffering {id}, product {billingAccount {id}, productCharacteristic imei or"
        " simType, place (E911), realizingResource (number), productRelationship (an add-on's"
        " plan), id (modify/delete)}, expectedActivationDate}]; at least one item names the"
        " billing account. Answer: qualificationResult and per item qualified or unqualified"
        " with reasons. Nothing is reserved; the answer expires at the end of the day."
        " Without items the check is acknowledged and answers nothing until patched.",
        body=CheckCreate,
    ),
    "patch_qualification_check": Op(
        "Change what describes a check (description, note, channel, relatedParty), or ask it"
        " again: new checkProductOfferingQualificationItem (replaced whole) or provide* flags"
        " are answered as a create would be. Answer attributes (state, qualificationResult,"
        " dates) are the server's: sent, they must equal the new answer.",
        body=CheckPatch,
    ),
    "delete_qualification_check": Op("Delete a stored eligibility check."),
    "list_qualification_queries": Op(
        "Stored offering queries, newest first (kept 30 days). Filter by billingAccount.id,"
        " state or id.",
        query=LIST,
    ),
    "get_qualification_query": Op(
        "One offering query with the offerings it found (qualifiedProductOfferingItem).",
        query=FIELDS,
    ),
    "create_qualification_query": Op(
        "Which offerings can this billing account get? searchCriteria {product {billingAccount"
        " {id}, optional productCharacteristic imei, productRelationship (an add-on's plan)},"
        " optional productOffering {id}}. Each Active, sellable offering is checked as an add"
        " item; it is listed when only a missing input (number, SIM, address, a pack's plan)"
        " stands against it - check it with those inputs before ordering. Without"
        " searchCriteria the query is acknowledged and searches nothing until patched.",
        body=QueryCreate,
    ),
    "patch_qualification_query": Op(
        "Change what describes a query (description, note, channel, relatedParty), or ask it"
        " again: searchCriteria (merged into the criteria sent before) lists the offerings"
        " anew. Answer attributes (state, qualifiedProductOfferingItem, dates) are the"
        " server's: sent, they must equal the new answer.",
        body=QueryPatch,
    ),
    "delete_qualification_query": Op("Delete a stored offering query."),
    # --- customer care: TMF683 interactions (notes on a subscriber), TMF621 cases ---
    "list_party_interactions": Op(
        "Recorded contacts with customers (calls, chats, emails, store visits), newest first:"
        " direction, reason, channel, status (open, inProgress, completed), what each was about"
        " and the agents' notes. Filter by relatedParty.id (customer), product.id (the line),"
        " billingAccount.id, status, direction or id.",
        query=LIST,
    ),
    "get_party_interaction": Op(
        "One recorded contact with its items (product, billing account, trouble ticket or"
        " audit entry) and notes.",
        query=FIELDS,
    ),
    "create_party_interaction": Op(
        "Log a contact with a customer: direction inbound or outbound, reason, relatedChannel"
        " [{role, channel {id: phone|chat|email|store|other}}], relatedParty [{role customer,"
        " partyOrPartyRole {id, @referredType Customer}}]; optional description, status (open,"
        " inProgress, completed; default completed), interactionDate, note [{text}] and"
        " interactionItem [{item {role, entity {id, @referredType Product|BillingAccount|"
        "TroubleTicket|AuditEntry}}}] of the same customer. Written to the account audit log.",
        body=InteractionCreate,
    ),
    "patch_party_interaction": Op(
        "Add notes (note [{text}]; notes are append-only) or change status, description and"
        " reason of a contact; a completed one only takes more notes (409 otherwise).",
        body=InteractionPatch,
    ),
    "list_trouble_tickets": Op(
        "Customer cases, newest first: status (acknowledged, inProgress, pending, held,"
        " resolved, closed, rejected, cancelled), severity, ticketType, priority, the status"
        " history, what each is about and the notes. Filter by relatedParty.id (customer),"
        " product.id, billingAccount.id, status, severity, ticketType, priority or id.",
        query=LIST,
    ),
    "get_trouble_ticket": Op(
        "One case with its status history, related entities and notes.", query=FIELDS
    ),
    "create_trouble_ticket": Op(
        "Open a case (created acknowledged): description, severity (minor, major, critical),"
        " ticketType (incident, complaint, request), relatedParty [{role customer,"
        " partyOrPartyRole {id, @referredType Customer}}]; optional name, priority (low, medium,"
        " high, critical), channel {id}, requestedResolutionDate, expectedResolutionDate, note"
        " [{text}] and relatedEntity [{role, entity {id, @referredType Product|BillingAccount|"
        "PartyInteraction|AuditEntry}}] of the same customer. Optional"
        " troubleTicketSpecification {id}. Written to the account audit log.",
        body=TicketCreate,
    ),
    "patch_trouble_ticket": Op(
        "Change a case, add notes (append-only), replace relatedEntity or move its status:"
        " acknowledged -> inProgress|rejected|cancelled; inProgress -> pending|held|resolved|"
        "cancelled; pending, held -> inProgress|cancelled; resolved -> closed|inProgress"
        " (reopened). Another move is a 409; closed, rejected and cancelled take no change."
        " statusChangeReason is required for rejected, cancelled, pending, held and a"
        " reopening. Set troubleTicketSpecification by id or clear it with null.",
        body=TicketPatch,
    ),
    "list_trouble_ticket_specifications": Op("Ticket templates, newest first.", query=LIST),
    "get_trouble_ticket_specification": Op("One ticket template.", query=FIELDS),
    "create_trouble_ticket_specification": Op(
        "Create a template with a name and optional version, lifecycle status and characteristics.",
        body=TroubleTicketSpecificationCreate,
    ),
    "patch_trouble_ticket_specification": Op(
        "Update a ticket template.", body=TroubleTicketSpecificationPatch
    ),
    "delete_trouble_ticket_specification": Op("Delete an unused ticket template (409 if linked)."),
    # --- internal ---
    "get_context": Op(
        "Business date, time zone, currency, billing run time, payment term, and the"
        " operator (your principal)."
    ),
    "first_charge": Op(
        "Dry run of an add order: what the first charge of an offering would be for this"
        " account from startDate. Changes nothing.",
        extra={"productOffering.id": UUID_ARG, "startDate": DATE_ARG},
        required=("productOffering.id", "startDate"),
    ),
    "open_products": Op("The account's products that have not ended, with the price valid today."),
    "account_settlement": Op(
        "The account's settlement summary: outstanding, unallocated credit, bills on hold, overdue."
    ),
    "charges": Op("The account's charges (ABRs), newest run first.", query=PAGE),
    "list_wholesale_invoices": Op(
        "Imported wholesale invoices of the network partner, newest first, each with its"
        " discrepancy counts, cost, revenue and margin.",
        query=PAGE,
    ),
    "get_wholesale_invoice": Op(
        "A wholesale invoice's summary: period, total, line count, the count of each"
        " discrepancy kind (billedNotActive, activeNotBilled, usageMismatch, duplicateCharge),"
        " cost, BSS revenue of the matched lines for the period and margin."
    ),
    "list_wholesale_discrepancies": Op(
        "What the reconciliation of a wholesale invoice found, by kind then line: expected and"
        " invoiced are days live for the line kinds, MB, minutes or messages for usageMismatch.",
        query=PAGE,
        extra={
            "kind": {
                "type": "string",
                "enum": ["billedNotActive", "activeNotBilled", "usageMismatch", "duplicateCharge"],
            }
        },
    ),
    "list_wholesale_lines": Op(
        "Cost, revenue and margin per line of a wholesale invoice (one row per matched product,"
        " one per number no product held); sort msisdn (default), margin (lowest first) or"
        " -margin.",
        query=PAGE,
        extra={"sort": {"type": "string", "enum": ["msisdn", "margin", "-margin"]}},
    ),
    "transactions": Op(
        "The account's ledger: charges, refunds and payments with the balance after each.",
        query=PAGE,
    ),
    "price_change": Op(
        "Change the price of a live offering in one step: ends the current recurring price"
        " in that currency at validFrom and attaches the new amount from then on,"
        " preserving its charge interval.",
        body=PriceChange,
    ),
    "search_subscribers": Op(
        "Billing accounts with their customer, oldest first, paged: the Subscribers list. q"
        " matches by prefix a customer or account name, a subscriber number or a short id"
        " (BA-1F3A9C2B, or its first characters); state and ratingType filter;"
        " serviceAddress=missing lists the prepaid accounts with live lines and no service"
        " address (their new lines are refused, charges taxed at the flat rate). Each row has"
        " the balance, active products and how many accounts the customer has.",
        query=PAGE,
        extra={
            "q": {"type": "string", "maxLength": 200},
            "state": {"type": "string", "enum": ["Active", "Suspended", "Closed"]},
            "ratingType": {"type": "string", "enum": ["prepaid", "postpaid"]},
            "serviceAddress": {"type": "string", "enum": ["missing"]},
        },
    ),
    "search_parties": Op(
        "Individuals and organizations, oldest first, paged: the Parties list. q matches by"
        ' prefix (any case) a given name, "given family", a family name or an organization'
        " name, or the first characters of the id; kind and status filter. Each row has the"
        " party's customers and their billing accounts, and whether it owns accounts.",
        query=PAGE,
        extra={
            "kind": {"type": "string", "enum": ["Individual", "Organization"]},
            "q": {"type": "string", "maxLength": 200},
            "status": {
                "type": "string",
                "enum": ["initialized", "validated", "deceased", "closed"],
            },
        },
    ),
    "search_customers": Op(
        "Customers, oldest first, paged, each with its party and billing accounts. q matches"
        " the customer name by prefix (any case) or the first characters of the id; status"
        " filters.",
        query=PAGE,
        extra={
            "q": {"type": "string", "maxLength": 200},
            "status": {"type": "string", "enum": ["Created", "Active", "Inactive"]},
        },
    ),
    "list_runs": Op(
        "Billing runs, newest first, with status, account counts and charges.", query=PAGE
    ),
    "get_run": Op("One billing run."),
    "run_accounts": Op(
        "The accounts of a billing run with their outcome.",
        query=PAGE,
        extra={"status": {"type": "string", "enum": list(OUTCOMES)}},
    ),
    "catch_up": Op(
        "Queue billing runs up to a date (the worker bills them; the API never does)."
        " upTo may not be after the business date.",
        body=CatchUp,
    ),
    "retry": Op("Queue a retry of a failed billing run (409 if it is not failed).", no_body=True),
    "list_prepaid_commands": Op(
        "Prepaid order, renewal and transfer commands, newest first: internal state"
        " (pending, completed, failedTechnical), outcome, technical error, needs-top-up"
        " amounts and the linked order, products, run and bills.",
        query=PAGE,
        extra={"billingAccount.id": UUID_ARG, "state": {"type": "string", "enum": list(STATES)}},
    ),
    "get_prepaid_command": Op("One prepaid command with its state, outcome and links."),
    "retry_prepaid_command": Op(
        "Return a failedTechnical prepaid command to pending with the same identity, request"
        " and hold; the worker attempts it within a minute (409 unless failedTechnical).",
        no_body=True,
    ),
    # --- TMF635 usage ---
    "list_usage": Op(
        "Usage records the network reported for lines (data bytes, voice seconds, sms messages),"
        " newest first; product.id or id is required (a list across every line is refused),"
        " then filter by usageType (data, voice, sms) or status (notRated, rejected).",
        query=LIST,
    ),
    "get_usage": Op("One usage record with its characteristics and product.", query=FIELDS),
    "create_usage": Op(
        "Record one usage on a product (usageSpecification id data/voice/sms, product, one"
        " externalIdentifier = the network's record id, usageCharacteristic quantity and"
        " optional eventTime, roaming, throttled). Idempotent by the external id.",
        body=UsageCreate,
    ),
    "usage_summary": Op(
        "A line's usage against its plan allowance for the plan period covering today (or"
        " date): per kind used, included (add-ons included), remaining, percent, the 80/100"
        " marks reached, and whether the line is throttled. A pooled line's domestic data"
        " entry has pooled true: the account data pool's used, included and remaining in"
        " the pool period, with the member count.",
        extra={"product.id": UUID_ARG, "date": DATE_ARG},
        required=("product.id",),
    ),
    # --- reports ---
    "kpi_report": Op(
        "Prepaid KPIs per calendar month for one currency (default the UI currency): lines"
        " (opening, grossAdds, disconnects, netAdds, closing, average), churnRate percent,"
        " tax-excluded revenue (plans, addOns, usage, fees) and ARPU. from/to are YYYY-MM"
        " (default the last 12 months to the business month, at most 24).",
        extra={"from": MONTH_ARG, "to": MONTH_ARG, "currency": CURRENCY_ARG},
    ),
    # --- TMF644 marketing consent ---
    "list_privacy_specifications": Op("The built-in marketing consent specification.", query=LIST),
    "get_privacy_specification": Op(
        "The marketing specification and its SMS and email purposes.", query=FIELDS
    ),
    "list_privacy_profiles": Op(
        "Customer marketing consent profiles with the latest choice for each channel.", query=LIST
    ),
    "get_privacy_profile": Op("Current marketing consent for one customer.", query=FIELDS),
    "list_privacy_agreements": Op(
        "Recorded marketing consent decisions and their effective periods, newest first.",
        query=LIST,
    ),
    "get_privacy_agreement": Op(
        "One recorded marketing consent decision with its timing and provenance.", query=FIELDS
    ),
    # --- TMF681 customer messages ---
    "list_communication_messages": Op(
        "The customer messages (SMS and email) the system sent or queued, newest first: state"
        " (initial, inProgress, completed, cancelled, failed), the event and template in the"
        " characteristics, receiver, attempts and last error. Filter by state, messageType (SMS,"
        " Email), receiver.party.id (customer), billingAccount.id, product.id, id or attachment.id"
        " ({bill id}-pdf: the emails that carried that bill).",
        query=LIST,
    ),
    "get_communication_message": Op(
        "One customer message with its content, receiver, state and characteristics.",
        query=FIELDS,
    ),
    "create_communication_message": Op(
        "Queue a message an operator writes: messageType SMS or Email, content, subject (Email),"
        " one receiver (phoneNumber or email, or party {id} of a Customer to use its contact"
        " media) and a sender. characteristic category marketing needs the customer's recorded"
        " opt-in, else the message is cancelled with noConsent. The worker sends it (quiet hours"
        " apply to SMS).",
        body=MessageCreate,
    ),
    "patch_communication_message": Op(
        "Cancel a message that has not been sent: state cancelled (409 once it is completed,"
        " failed or cancelled).",
        body=MessagePatch,
    ),
    "list_devices": Op(
        "The devices (IMEI) a prepaid line has had, newest first: the network's compatibility"
        " answer (compatible, unknown) with its reasons and the times; the row without endedAt"
        " is the current device. A device is recorded by an order item with an imei"
        " characteristic (activation, or a modify item of its own).",
        extra={"product.id": UUID_ARG},
        required=("product.id",),
    ),
    "list_product_history": Op(
        "What happened to one product, newest first: statusChange (status and cause: manual,"
        " lifecycle or dunning), offeringChange (the new offering) and numberAssignment (a"
        " number or SIM IMSI held from date until the exclusive endDate), each with the date"
        " it takes effect and the order that made it. The order items are on the product.",
        query=PAGE,
    ),
    "check_device": Op(
        "Ask the network whether a device (15-digit IMEI, Luhn-checked) works on it:"
        " compatible, incompatible or unknown, with the reasons. Stores nothing.",
        extra={"imei": {"type": "string", "pattern": "^[0-9]{15}$"}},
        required=("imei",),
    ),
    "list_network_commands": Op(
        "Network provisioning commands of prepaid order items, newest first: kind (activate,"
        " suspend, restore, deactivate, change_profile), state (pending, confirmed, refused,"
        " exhausted, cancelled), attempts, last error, refusal code, profile and request.",
        query=PAGE,
        extra={
            "productOrder.id": UUID_ARG,
            "product.id": UUID_ARG,
            "state": {"type": "string", "enum": list(NETWORK_STATES)},
        },
    ),
    "get_network_command": Op("One network provisioning command with its state and request."),
    "retry_network_command": Op(
        "Return an exhausted network command to pending with the same key and request; the"
        " worker sends it within a minute (409 unless exhausted; a refusal is final).",
        no_body=True,
    ),
    # --- TMF670 payment methods (saved cards) ---
    "list_payment_methods": Op(
        "Saved cards (tokenizedCard) of billing accounts: brand, last four digits, expiry,"
        " isPreferred (the default card). The gateway token is never shown.",
        query=LIST,
    ),
    "get_payment_method": Op("One saved card.", query=FIELDS),
    "create_payment_method": Op(
        "Save a card as a gateway token (@type tokenizedCard, name, account, token): the"
        " gateway fills the brand, last four digits and expiry; sent ones that differ are a"
        " 422 (cardMismatch), a token it rejects is a 422 (cardRejected). A card number or"
        " security code is a 400. Stub tokens: tok_visa, tok_mastercard, tok_decline"
        " (declined), tok_fail (errors), each optionally with a _suffix for a new token of"
        " the same card. The first card of an account becomes its default.",
        body=PaymentMethodCreate,
    ),
    "patch_payment_method": Op(
        "Change a card's name, description or isPreferred (the default card).",
        body=PaymentMethodPatch,
    ),
    "delete_payment_method": Op(
        "Remove a saved card (409 while a charge with it is in progress); removing the"
        " default leaves the account without one."
    ),
    "card_topup": Op(
        "Queue a card top-up of a prepaid account: amount {unit, value}, optional"
        " paymentMethod {id} (default: the default card) and idempotencyKey. The balance"
        " rises only after the gateway confirms (the worker sends the charge); the same key"
        " is the same charge (200). 202 with the command.",
        body=CardTopup,
    ),
    "list_card_topups": Op(
        "The card charges of one billing account, newest first: state, decline reason,"
        " last error, the payment and top-up recorded on confirmation.",
        query=PAGE,
    ),
    "get_auto_topup": Op(
        "The account's auto top-up rule: enabled, threshold, amount, default card."
    ),
    "patch_auto_topup": Op(
        "Set the account's opt-in auto top-up rule: enabled, threshold {unit, value} and"
        " amount {unit, value} (amount at least the threshold). Below the threshold the"
        " default card is charged for the amount; one attempt at a time.",
        body=AutoTopup,
    ),
    "list_payment_commands": Op(
        "Card charges to the payment gateway, newest first: purpose (topup, auto_topup),"
        " state (pending, sent, confirmed, declined, exhausted, cancelled), attempts, last"
        " error, decline reason.",
        query=PAGE,
        extra={
            "billingAccount.id": UUID_ARG,
            "state": {"type": "string", "enum": list(PAYMENT_STATES)},
        },
    ),
    "get_payment_command": Op("One card charge with its state, reason and links."),
    "retry_payment_command": Op(
        "Return an exhausted card charge to pending with the same key; the worker sends it"
        " within a minute (409 unless exhausted; a decline is final).",
        no_body=True,
    ),
    "list_event_subscriptions": Op(
        "Live event subscriptions (hubs) of every API, newest first: API, callback, event"
        " types, when subscribed, the last delivery and the deliveries that failed for good.",
        query=PAGE,
        extra={"api": {"type": "string", "enum": sorted(BASES)}},
    ),
    "list_changes": Op(
        "One resource's recorded changes, newest first: event type, when, who made it (the"
        " operator or service principal; worker for the worker) and the request id. Every"
        " change a request makes is recorded; kept 13 months. resource is the TMF resource"
        " name (customer, billingAccount, productOrder ...), id its id.",
        query=PAGE,
        extra={"resource": {"type": "string"}, "id": {"type": "string"}},
        required=("resource", "id"),
    ),
    # --- postpaid dunning (docs/decisions/dunning.md) ---
    "get_dunning_settings": Op(
        "The postpaid dunning steps: reminder1Days, reminder2Days and suspendDays after O (the"
        " first date an account had an open, non-held bill past due) and minimumOverdue (an"
        " account owing less past due is not in dunning)."
    ),
    "patch_dunning_settings": Op(
        "Change any of reminder1Days, reminder2Days, suspendDays (0..365, increasing) or"
        " minimumOverdue; applies to the steps not yet taken.",
        body=DunningSettingsChange,
    ),
    "list_dunning_accounts": Op(
        "Postpaid accounts in dunning, oldest overdue date first: O, the amount past due, the"
        " last step (none, reminder1, reminder2, suspend), the suspension date and whether the"
        " account is a deactivation candidate (suspended over 60 days; lines are never ended"
        " automatically).",
        query=PAGE,
        extra={
            "step": {"type": "string", "enum": list(DUNNING_STEPS)},
            "deactivationCandidate": {"type": "string", "enum": ["true"]},
            "billingAccount.id": UUID_ARG,
        },
    ),
    "get_account_dunning": Op(
        "One account's dunning state: exempt, inDunning, O, the amount past due, the steps"
        " taken, the next step and its date, the products under a dunning suspension."
    ),
    "patch_account_dunning": Op(
        "Exempt a postpaid account from dunning (exempt true, optional reason) or end the"
        " exemption; audited. An exempt account takes no step and its dunning suspensions are"
        " lifted on the next worker pass.",
        body=DunningExemption,
    ),
    "bill_detail": Op(
        "A bill with its charges, payments and state history (who held or released it)."
    ),
    # --- service ---
    "billing_status": Op(
        "Billing freshness: the latest run's date, status and age (503 when overdue)."
    ),
    "healthz": Op("Liveness: the app and its database answer."),
}

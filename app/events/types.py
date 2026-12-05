"""The event types of every API: its spec's /listener/<event> operations, PascalCase.

A hub may subscribe to any of them (`eventType=` in its query). Some are never emitted
here - nothing in this service produces them (InformationRequired, JeopardyAlert,
Milestone, ProductBatch, ErrorMessage, billingCycleSpecification changes) - but they
remain valid names. tests/tmf/test_api_hub.py checks this table against spec/.
"""

BASES: dict[str, str] = {
    "TMF639": "/tmf-api/resourceInventory/v5",
    "TMF620": "/tmf-api/productCatalogManagement/v5",
    "TMF622": "/tmf-api/productOrderingManagement/v5",
    "TMF629": "/tmf-api/customer/v5",
    "TMF632": "/tmf-api/partyManagement/v5",
    "TMF637": "/tmf-api/productInventory/v5",
    "TMF638": "/tmf-api/serviceInventory/v5",
    "TMF644": "/tmf-api/privacyManagement/v5",
    "TMF666": "/tmf-api/accountManagement/v5",
    "TMF669": "/tmf-api/partyRoleManagement/v5",
    "TMF676": "/tmf-api/payment/v4",
    "TMF670": "/tmf-api/paymentMethod/v4",
    "TMF678": "/tmf-api/customerBillManagement/v5",
    "TMF654": "/tmf-api/prepayBalanceManagement/v4",
    "TMF683": "/tmf-api/partyInteractionManagement/v5",
    "TMF621": "/tmf-api/troubleTicket/v5",
    "TMF679": "/tmf-api/productOfferingQualification/v5",
}

_CRUD = ("AttributeValueChange", "Create", "Delete", "StateChange")


def _crud(*resources: str) -> tuple[str, ...]:
    return tuple(f"{resource}{kind}Event" for resource in resources for kind in _CRUD)


EVENT_TYPES: dict[str, frozenset[str]] = {
    "TMF639": frozenset(_crud("Resource")),
    "TMF620": frozenset(
        _crud(
            "Category",
            "ProductCatalog",
            "ProductOffering",
            "ProductOfferingPrice",
            "ProductSpecification",
        )
        + (
            "ExportJobCreateEvent",
            "ExportJobStateChangeEvent",
            "ImportJobCreateEvent",
            "ImportJobStateChangeEvent",
        )
    ),
    "TMF622": frozenset(
        {
            "CancelProductOrderCreateEvent",
            "CancelProductOrderInformationRequiredEvent",
            "CancelProductOrderStateChangeEvent",
            "ProductOrderAttributeValueChangeEvent",
            "ProductOrderCreateEvent",
            "ProductOrderDeleteEvent",
            "ProductOrderErrorMessageEvent",
            "ProductOrderInformationRequiredEvent",
            "ProductOrderJeopardyAlertEvent",
            "ProductOrderMilestoneEvent",
            "ProductOrderStateChangeEvent",
        }
    ),
    "TMF629": frozenset(_crud("Customer")),
    "TMF632": frozenset(_crud("Individual", "Organization")),
    "TMF637": frozenset(
        {
            "ProductAttributeValueChangeEvent",
            "ProductCreateEvent",
            "ProductDeleteEvent",
            "ProductProductBatchEvent",
            "ProductStateChangeEvent",
        }
    ),
    # Mobile-line services follow confirmed network commands (docs/decisions/events.md): a
    # service is never deleted and has no operatingStatus, so Delete and OperatingStatusChange
    # are never sent.
    "TMF638": frozenset(_crud("Service") + ("ServiceOperatingStatusChangeEvent",)),
    # Marketing consent (docs/decisions/events.md): an agreement is Created and, once a newer
    # decision supersedes it, changes its period (AttributeValueChange); a customer's profile
    # is Created by the first decision and changes with a choice. Records are never deleted,
    # nothing has a status, and the built-in specification never changes.
    "TMF644": frozenset(
        f"{resource}{kind}Event"
        for resource in (
            "PartyPrivacyAgreement",
            "PartyPrivacyProfile",
            "PartyPrivacyProfileSpecification",
        )
        for kind in ("AttributeValueChange", "Create", "Delete", "StatusChange")
    ),
    "TMF666": frozenset(
        _crud(
            "BillFormat",
            "BillPresentationMedia",
            "BillingAccount",
            "BillingCycleSpecification",
            "FinancialAccount",
            "PartyAccount",
            "SettlementAccount",
        )
    ),
    # Party roles and their specifications are records written through the API: every write
    # emits (docs/decisions/events.md). The role's state is its `status`, the specification's
    # its `lifecycleStatus`.
    "TMF669": frozenset(_crud("PartyRole", "PartyRoleSpecification")),
    "TMF676": frozenset(
        {
            "PaymentAttributeValueChangeEvent",
            "PaymentCreateEvent",
            "PaymentDeleteEvent",
            "PaymentStateChangeEvent",
            "RefundAttributeValueChangeEvent",
            "RefundCreateEvent",
            "RefundDeleteEvent",
            "RefundStateChangeEvent",
        }
    ),
    # TMF670 names its state event "StatusChange"; a card's status only changes by removal
    # (a Delete event), so only Create, AttributeValueChange and Delete are sent.
    "TMF670": frozenset(
        {
            "PaymentMethodAttributeValueChangeEvent",
            "PaymentMethodCreateEvent",
            "PaymentMethodDeleteEvent",
            "PaymentMethodStatusChangeEvent",
        }
    ),
    "TMF678": frozenset(
        {
            "CustomerBillCreateEvent",
            "CustomerBillOnDemandCreateEvent",
            "CustomerBillOnDemandStateChangeEvent",
            "CustomerBillStateChangeEvent",
        }
    ),
    # Create, Failure and Cancel of each balance action; a transfer is final, so
    # TransferBalanceCancelEvent is never sent.
    "TMF654": frozenset(
        f"{action}{kind}Event"
        for action in ("TopupBalance", "AdjustBalance", "ReserveBalance", "TransferBalance")
        for kind in ("Create", "Failure", "Cancel")
    ),
    # Both name their state event "StatusChange". Interactions and tickets are records:
    # their Delete events and the ticket's InformationRequired event are never sent.
    "TMF683": frozenset(
        f"PartyInteraction{kind}Event"
        for kind in ("AttributeValueChange", "Create", "Delete", "StatusChange")
    ),
    "TMF621": frozenset(
        {
            "TroubleTicketAttributeValueChangeEvent",
            "TroubleTicketCreateEvent",
            "TroubleTicketDeleteEvent",
            "TroubleTicketInformationRequiredEvent",
            "TroubleTicketResolvedEvent",
            "TroubleTicketSpecificationAttributeValueChangeEvent",
            "TroubleTicketSpecificationCreateEvent",
            "TroubleTicketSpecificationDeleteEvent",
            "TroubleTicketSpecificationStatusChangeEvent",
            "TroubleTicketStatusChangeEvent",
        }
    ),
    # A qualification is answered at once (always done): its StateChange is never sent.
    "TMF679": frozenset(
        _crud("CheckProductOfferingQualification", "QueryProductOfferingQualification")
    ),
}

# The v4 APIs: their hub is an EventSubscription and their events keep the v4 notification
# structure (eventId, eventTime, eventType, event; no id, timeOccurred or @type).
V4_APIS = frozenset({"TMF676", "TMF654", "TMF670"})

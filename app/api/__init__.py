"""TMF Open API surface (v5; TMF676 Payment, TMF654 Prepay Balance and TMF633 Service Catalog
are v4).
See docs/decisions/tmf-api.md.

Each API is one module with its router, request models and row -> body mapping. Handlers
open exactly one database transaction per request (app.api.deps.Tx).
"""

from fastapi import FastAPI

from app.api import (
    account,
    accounts,
    adjust,
    balance,
    bill,
    catalog,
    catalog_jobs,
    classification,
    communication,
    consumption,
    customer,
    errors,
    history,
    hub,
    interaction,
    inventory,
    on_demand,
    ordering,
    party,
    party_role,
    party_role_specification,
    payment,
    payment_method,
    presentation,
    privacy,
    qualification,
    refunds,
    reserve,
    resource_catalog,
    resource_inventory,
    service_catalog,
    service_inventory,
    topup,
    transfer,
    trouble_ticket,
    trouble_ticket_specification,
    usage,
)


def install(app: FastAPI) -> None:
    errors.install(app)
    for module in (
        catalog,
        classification,
        catalog_jobs,
        party,
        party_role,
        party_role_specification,
        customer,
        account,
        accounts,
        payment,
        payment_method,
        refunds,
        presentation,
        privacy,
        inventory,
        bill,
        on_demand,
        ordering,
        resource_inventory,
        resource_catalog,
        service_inventory,
        service_catalog,
        balance,
        topup,
        adjust,
        reserve,
        transfer,
        history,
        usage,
        communication,
        consumption,
        interaction,
        trouble_ticket,
        trouble_ticket_specification,
        qualification,
    ):
        app.include_router(module.router)
    app.include_router(account.schema_router)
    app.include_router(bill.document_router)
    for router in hub.ROUTERS:
        app.include_router(router)

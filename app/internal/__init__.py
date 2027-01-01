"""Internal API for the admin UI (stage 5), under /internal/v1. Ours, not TMF.

What the TMF APIs cannot answer without the UI re-implementing billing rules: the
business date, the first-charge preview, an account's open products with their next
charge, and its charge and transaction history. Same conventions as app/api (TMF Error
bodies, Decimal-exact Money, one transaction per request, the injected clock), but dates
are plain business dates (YYYY-MM-DD in BILLING_TZ). The contract is
spec/internal/bss-internal.oas.yaml; tests validate every response against it.
"""

from fastapi import FastAPI

from app.internal import (
    accounts,
    billing_runs,
    bills,
    catalog,
    changes,
    context,
    devices,
    dunning,
    event_subscriptions,
    lifecycle,
    logging_settings,
    network_commands,
    notifications,
    parties,
    payments,
    ports,
    prepaid_commands,
    products,
    reports,
    security,
    sims,
    stripe_webhook,
    subscribers,
    usage,
    users,
    wholesale,
)


def install(app: FastAPI) -> None:
    for module in (
        context,
        accounts,
        catalog,
        billing_runs,
        prepaid_commands,
        lifecycle,
        dunning,
        logging_settings,
        network_commands,
        devices,
        products,
        notifications,
        security,
        sims,
        subscribers,
        parties,
        ports,
        usage,
        reports,
        payments,
        stripe_webhook,
        bills,
        users,
        event_subscriptions,
        changes,
        wholesale,
    ):
        app.include_router(module.router)
    app.include_router(payments.accounts)

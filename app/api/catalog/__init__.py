"""TMF620 Product Catalog Management v5: productSpecification, productOffering,
productOfferingPrice.

A price is created on its own, or inline in an offering's productOfferingPrice[], and
attached by the offering, as in the spec. A price belongs to at most one offering and is
never detached; once its offering was ordered, its charge is fixed: billing needs the
historical price, so changing it means ending its validFor - not retroactively - and
attaching a new one. Nor does a price ever start in the past: one created or attached
with validFor.startDateTime < now is a 409.

An offering may carry a code: the externalIdentifier entry with externalIdentifierType
"offeringCode" (owner "bss"). The code is unique (409) and upper case
(^[A-Z0-9][A-Z0-9_-]{0,31}$).

The attributes with no behaviour here (brand, version, attachment, terms, a price's
popRelationship, ...) are documents: checked against the spec and stored as sent
(docs/decisions/catalog.md, "Catalog attributes"). A price's tax is one too, stored as
sent, but billing applies it: `tax_problems` holds it to billing's rules, and it is part
of the charge (docs/decisions/billing-core.md, "Taxes").

priceType is recurring, oneTime, usage (a pay-as-you-go price per block of its unitOfMeasure,
docs/decisions/usage.md), or one of the alterations TMF620 names as examples (discount,
allowance, penalty): those have no arithmetic in the spec, so they are records - stored,
served, exported - and billing never applies them (docs/decisions/catalog.md, "Alteration
price types"). Billing charges recurring, oneTime and usage prices.

DELETE removes only what nothing references (see "deletes" below and in
app/api/classification.py).

The package: `models` (constants, references, request models), `price_rules` (the price
rules specifications, prices and offerings share), `specification`, `price`, `attach` (an
offering's productOfferingPrice[]) and `offering`; each resource module has its router,
assembled here (docs/decisions/catalog.md, "Catalog API package").
"""

from fastapi import APIRouter

from app.api.catalog import offering, price, specification
from app.api.catalog.attach import price_entries
from app.api.catalog.models import (
    API,
    BASE,
    OFFERING_DOCUMENTS,
    PRICE_DOCUMENTS,
    SPEC_DOCUMENTS,
    CategoryRef,
    LifecycleStatus,
    OfferingCreate,
    OfferingPatch,
    OfferingRef,
    PriceCreate,
    PricePatch,
    SpecificationCreate,
    SpecificationPatch,
    _check_lifecycle,
    category_ref,
    check_version,
    offering_ref,
    specification_ref,
    versioned,
)
from app.api.catalog.offering import insert_offering, offering_body
from app.api.catalog.price import insert_price, price_body
from app.api.catalog.specification import insert_specification, specification_body

router = APIRouter()
for _module in (specification, price, offering):
    router.include_router(_module.router)

__all__ = [
    "API",
    "BASE",
    "OFFERING_DOCUMENTS",
    "PRICE_DOCUMENTS",
    "SPEC_DOCUMENTS",
    "CategoryRef",
    "LifecycleStatus",
    "OfferingCreate",
    "OfferingPatch",
    "OfferingRef",
    "PriceCreate",
    "PricePatch",
    "SpecificationCreate",
    "SpecificationPatch",
    "_check_lifecycle",
    "category_ref",
    "check_version",
    "insert_offering",
    "insert_price",
    "insert_specification",
    "offering_body",
    "offering_ref",
    "price_body",
    "price_entries",
    "router",
    "specification_body",
    "specification_ref",
    "versioned",
]

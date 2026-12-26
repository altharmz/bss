"""TMF620 catalog: the shared constants, references and request models."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Literal
from uuid import UUID

from pydantic import Field, model_validator

from app.api.common import (
    DocumentsModel,
    Money,
    ProductOfferingPriceRef,
    ProductOfferingRef,
    ProductSpecificationRef,
    Ref,
    TimePeriod,
    TmfModel,
    documents_field,
    documents_model,
    ref,
)
from app.api.errors import (
    Problem,
    bad_request,
    conflict,
    unprocessable,
)
from app.repository._sql import (
    Row,
)

API = "TMF620"
BASE = "/tmf-api/productCatalogManagement/v5"


LifecycleStatus = Literal["In Design", "Active", "Retired"]

# Every catalog entity's lifecycle only moves forward: In Design -> Active -> Retired, and
# Retired is final. Repeating the current status is not a transition (a merge patch may
# repeat values). Ordering refuses an offering that is not Active, so reopening a Retired
# one would silently make it sellable again; going back to In Design would hide a live
# one. Specifications and prices follow the same steps, so the catalog has one lifecycle.
LIFECYCLE_STEPS = {("In Design", "Active"), ("Active", "Retired")}


def _check_lifecycle(entity: str, current: str, wanted: str) -> None:
    if wanted == current or (current, wanted) in LIFECYCLE_STEPS:
        return
    if current == "Retired":
        raise conflict(f"lifecycleStatus: Retired is final; the {entity} cannot change status")
    raise conflict(
        f"lifecycleStatus cannot go from {current} to {wanted}: only In Design -> Active -> Retired"
    )


# Documents to us: stored as sent (checked against the spec), no behaviour. References
# among them (bundledProductSpecification, productOfferingRelationship, popRelationship,
# a specification's category, ...) are not resolved, as the spec's own examples need.
SPEC_DOCUMENTS = (
    "attachment",
    "brand",
    "bundledProductSpecification",
    "category",
    "externalIdentifier",
    "intentSpecification",
    "isBundle",
    "policy",
    "productNumber",
    "productSpecCharacteristic",
    "productSpecificationRelationship",
    "relatedParty",
    "resourceSpecification",
    "serviceSpecification",
    "targetProductSchema",
    "validFor",
    "version",
)
SPEC_ATTRIBUTES = ("name", "description", "lifecycleStatus", "lastUpdate", *SPEC_DOCUMENTS)
# externalIdentifier is stored as sent too; its offeringCode entry is also the code column.
OFFERING_DOCUMENTS = (
    "agreement",
    "allowedAction",
    "attachment",
    "bundledGroupProductOffering",
    "bundledProductOffering",
    "channel",
    "externalIdentifier",
    "isBundle",
    "marketSegment",
    "place",
    "policy",
    "prodSpecCharValueUse",
    "productOfferingCharacteristic",
    "productOfferingRelationship",
    "productOfferingTerm",
    "resourceCandidate",
    "serviceCandidate",
    "serviceLevelAgreement",
    "statusReason",
    "version",
)
OFFERING_ATTRIBUTES = (
    "name",
    "description",
    "lifecycleStatus",
    "isSellable",
    "validFor",
    "productSpecification",
    "productOfferingPrice",
    "lastUpdate",
    "category",
    *OFFERING_DOCUMENTS,
)
CODE_TYPE = "offeringCode"
CODE_OWNER: Final = "bss"
# A price's percentage and popRelationship are records - except a discount's percentage
# with its relyOn/discountedBy links, a percentage discount (_percentage_of,
# _sync_discounts) - billing charges `price`, and adds `tax` on top of it (tax_problems).
PRICE_DOCUMENTS = (
    "bundledPopRelationship",
    "description",
    "externalIdentifier",
    "isBundle",
    "percentage",
    "place",
    "policy",
    "popRelationship",
    "pricingLogicAlgorithm",
    "prodSpecCharValueUse",
    "productOfferingTerm",
    "tax",
    "unitOfMeasure",
    "version",
)
PRICE_ATTRIBUTES = (
    "name",
    "lifecycleStatus",
    "priceType",
    "recurringChargePeriodType",
    "recurringChargePeriodLength",
    "price",
    "validFor",
    "lastUpdate",
    *PRICE_DOCUMENTS,
)
# What defines the charge: changeable only while the price has priced nothing.
PRICE_CHARGE = (
    "price",
    "price_type",
    "recurring_charge_period_type",
    "recurring_charge_period_length",
)


def _href(resource: str, row_id: UUID) -> str:
    return f"{BASE}/{resource}/{row_id}"


def _document_fields(documents: tuple[str, ...]) -> frozenset[str]:
    return frozenset(map(documents_field, documents))


def _read_only(body: dict[str, Any], *names: str) -> None:
    for name in names:
        if name in body:
            raise bad_request(f"{name} is read-only")


def _prefixed(problems: list[Problem], path: str) -> list[Problem]:
    return [(f"{path}.{loc}" if loc else path, msg, unknown) for loc, msg, unknown in problems]


# --- references: a `version` (and a specification's targetProductSchema) must be the
# referred entry's current one - no versions are kept, so no other can be referred to ---


class SpecificationRef(ProductSpecificationRef):
    version: str | None = None
    target_product_schema: dict[str, Any] | None = None


class CategoryRef(Ref):
    referred_type = "Category"
    version: str | None = None


class OfferingRef(ProductOfferingRef):
    version: str | None = None


class PriceRef(ProductOfferingPriceRef):
    version: str | None = None


def version_of(row: Row) -> str | None:
    """A category's or catalog's version is a column; the others' a document."""
    return row["version"] if "version" in row else row["details"].get("version")


def check_version(reference: Ref, row: Row, name: str) -> None:
    sent = getattr(reference, "version", None)
    current = version_of(row)
    if sent is not None and sent != current:
        held = f"its current version is {current}" if current else "it has no version"
        raise unprocessable(
            f"{name}.version: {reference.id} is referred to at version {sent}, but {held}"
        )


def offering_ref(offering: Row) -> dict[str, Any]:
    return versioned(
        ref("ProductOffering", _href("productOffering", offering["id"]), offering["id"],
            offering["name"]),
        offering,
    )  # fmt: skip


def category_ref(category: Row) -> dict[str, Any]:
    return versioned(
        ref("Category", _href("category", category["id"]), category["id"], category["name"]),
        category,
    )


def versioned(body: dict[str, Any], row: Row) -> dict[str, Any]:
    """A reference body with the referred entry's version, when it has one."""
    version = version_of(row)
    return body | {"version": version} if version else body


def specification_ref(spec: Row) -> dict[str, Any]:
    body = versioned(
        ref("ProductSpecification", _href("productSpecification", spec["id"]), spec["id"],
            spec["name"]),
        spec,
    )  # fmt: skip
    schema = spec["details"].get("targetProductSchema")
    return body | {"targetProductSchema": schema} if schema else body


if TYPE_CHECKING:
    SpecificationDocuments = DocumentsModel
else:
    SpecificationDocuments = documents_model("SpecificationDocuments", API, SPEC_DOCUMENTS)


class SpecificationCreate(SpecificationDocuments):
    name: str = Field(min_length=1)
    lifecycle_status: LifecycleStatus
    description: str | None = None
    # The spec's _FVO schema makes the client send lastUpdate; it is server-managed here.
    last_update: Any = None


class SpecificationPatch(SpecificationDocuments):
    name: str | None = Field(default=None, min_length=1)
    lifecycle_status: LifecycleStatus | None = None
    description: str | None = None


if TYPE_CHECKING:
    PriceDocuments = DocumentsModel
else:
    PriceDocuments = documents_model("PriceDocuments", API, PRICE_DOCUMENTS)


PriceType = Literal["recurring", "oneTime", "usage", "discount", "allowance", "penalty"]


def _check_charge(
    price_type: str, period: str | None, price: Money | None, *, lines: int | None = None
) -> None:
    """`lines`: the N of a multi-line discount, which takes the plan's period too."""
    if lines is not None and period is None:
        raise ValueError(
            "recurringChargePeriodType is required for a multi-line discount: the plan's period"
        )
    if lines is None and (price_type == "recurring") != (period is not None):
        raise ValueError(
            "recurringChargePeriodType is required for a recurring price and not allowed"
            f" for a {price_type} price"
        )
    if price is not None and price.value < 0:
        raise ValueError("price.value must not be negative")


class PriceCreate(PriceDocuments):
    name: str = Field(min_length=1)
    lifecycle_status: LifecycleStatus
    price_type: PriceType
    # Optional, as in the spec; a price without one cannot be attached to an offering.
    price: Money | None = None
    # Absent: from now on.
    valid_for: TimePeriod | None = None
    recurring_charge_period_type: Literal["daily", "weekly", "monthly", "yearly"] | None = None
    recurring_charge_period_length: int = Field(default=1, ge=1, le=1000, strict=True)
    last_update: Any = None

    @model_validator(mode="after")
    def _recurring_has_period(self) -> "PriceCreate":
        if self.price_type != "discount":  # a discount's unit decides (insert_price)
            _check_charge(self.price_type, self.recurring_charge_period_type, self.price)
        return self


class PricePatch(PriceDocuments):
    name: str | None = Field(default=None, min_length=1)
    lifecycle_status: LifecycleStatus | None = None
    valid_for: TimePeriod | None = None
    # The charge: only while the price has priced nothing (see patch_price).
    price: Money | None = None
    price_type: PriceType | None = None
    recurring_charge_period_type: Literal["daily", "weekly", "monthly", "yearly"] | None = None
    recurring_charge_period_length: int | None = Field(default=None, ge=1, le=1000, strict=True)


class OfferingCode(TmfModel):
    """The externalIdentifier entry that is the offering code."""

    id: str = Field(pattern=r"^[A-Z0-9][A-Z0-9_-]{0,31}$")
    external_identifier_type: Literal["offeringCode"]
    owner: Literal["bss"] = CODE_OWNER


if TYPE_CHECKING:
    OfferingDocuments = DocumentsModel
else:
    OfferingDocuments = documents_model("OfferingDocuments", API, OFFERING_DOCUMENTS)


class OfferingCreate(OfferingDocuments):
    name: str = Field(min_length=1)
    lifecycle_status: LifecycleStatus
    # Absent: orderable at any time.
    valid_for: TimePeriod | None = None
    product_specification: SpecificationRef | None = None
    description: str | None = None
    is_sellable: bool = True
    # ProductOfferingPriceRefOrValue: references, or new prices (checked by `price_entries`)
    product_offering_price: list[Any] = []
    category: list[CategoryRef] = []
    last_update: Any = None


class OfferingPatch(OfferingDocuments):
    name: str | None = Field(default=None, min_length=1)
    lifecycle_status: LifecycleStatus | None = None
    valid_for: TimePeriod | None = None
    description: str | None = None
    is_sellable: bool | None = None
    product_specification: SpecificationRef | None = None
    product_offering_price: list[Any] | None = None
    category: list[CategoryRef] | None = None


@dataclass
class NewPrice:
    """A price sent inline in an offering's productOfferingPrice[]."""

    data: PriceCreate
    documents: dict[str, Any]
    id: UUID | None
    path: str


PriceEntry = PriceRef | NewPrice

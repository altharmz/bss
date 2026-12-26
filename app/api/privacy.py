"""TMF644 marketing consent over the append-only notification consent history.

Recording an agreement emits TMF644 events in its transaction (docs/decisions/events.md):
the new agreement's Create, an AttributeValueChange of the agreement it supersedes (its
period now ends), and the customer's profile Create (first decision) or AttributeValueChange
(a choice changed). The specification is built in and never changes.
"""

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import Field, StrictBool

from app.api import listing
from app.api.common import (
    Ref,
    TmfModel,
    claim_id,
    created,
    meta_body,
    meta_columns,
    operator_of,
    parse,
    parse_id,
    ref,
    take_id,
    utc,
)
from app.api.customer import customer_href
from app.api.deps import ClockDep, JsonBody, Tx
from app.api.errors import not_found
from app.api.tmfjson import TmfJSONResponse
from app.events import emit
from app.repository import notifications as repo
from app.repository._sql import Row, fetch_one

API = "TMF644"
BASE = "/tmf-api/privacyManagement/v5"
AGREEMENT = "/partyPrivacyAgreement"
PROFILE = "/partyPrivacyProfile"
SPECIFICATION = "/partyPrivacyProfileSpecification"
SPECIFICATION_ID = "marketing"
AGREEMENT_RES = "partyPrivacyAgreement"  # the event payload keys
PROFILE_RES = "partyPrivacyProfile"
STATUS = "StatusChange"  # TMF644's name for the state event; nothing here has a status
TITLE = "Marketing consent"
PURPOSES = {"sms": "marketingSms", "email": "marketingEmail"}
CHANNELS = {purpose: channel for channel, purpose in PURPOSES.items()}
AGREEMENT_FIELDS = (
    "name",
    "agreementType",
    "engagedParty",
    "agreementPeriod",
    "characteristic",
    "partyPrivacyProfile",
    "partyPrivacyProfileCharacteristic",
)
PROFILE_FIELDS = (
    "name",
    "applicableForParty",
    "partyPrivacyProfileSpecification",
    "partyPrivacyProfileCharacteristic",
)
SPECIFICATION_FIELDS = ("name", "lifecycleStatus", "specCharacteristic")
router = APIRouter(prefix=BASE)


class ConsentCustomer(Ref):
    referred_type = "Customer"
    at_type: Literal["PartyRoleRef"] = Field(alias="@type")


class ConsentValue(TmfModel):
    at_type: Literal["BooleanCharacteristic"] = Field(alias="@type")
    name: Literal["optedIn"]
    value: StrictBool


class ConsentChoice(TmfModel):
    at_type: Literal["PartyPrivacyProfileCharacteristic"] = Field(alias="@type")
    privacy_usage_purpose: Literal["marketingSms", "marketingEmail"]
    characterisitc: ConsentValue


class ConsentSource(TmfModel):
    at_type: Literal["StringCharacteristic"] = Field(alias="@type")
    name: Literal["source"]
    value: str = Field(min_length=1, max_length=200)


class AgreementCreate(TmfModel):
    at_type: Literal["PartyPrivacyAgreement"] = Field(alias="@type")
    name: Literal["Marketing consent"]
    agreement_type: Literal["marketingConsent"]
    engaged_party: Annotated[list[ConsentCustomer], Field(min_length=1, max_length=1)]
    party_privacy_profile_characteristic: Annotated[
        list[ConsentChoice], Field(min_length=1, max_length=1)
    ]
    characteristic: Annotated[list[ConsentSource], Field(min_length=1, max_length=1)]


def _href(path: str, resource_id: UUID | str) -> str:
    return f"{BASE}{path}/{resource_id}"


def _customer_ref(customer_id: UUID) -> dict[str, Any]:
    return ref("Customer", customer_href(customer_id), customer_id, ref_type="PartyRoleRef")


def _choice(row: Row) -> dict[str, Any]:
    return {
        "@type": "PartyPrivacyProfileCharacteristic",
        "privacyUsagePurpose": PURPOSES[row["channel"]],
        "characterisitc": {
            "@type": "BooleanCharacteristic",
            "name": "optedIn",
            "value": row["opted_in"],
        },
    }


def _agreement_body(row: Row) -> dict[str, Any]:
    agreement_id, customer_id = row["id"], row["customer_id"]
    period = {"startDateTime": utc(row["recorded_at"])}
    if row["ended_at"] is not None:
        period["endDateTime"] = utc(row["ended_at"])
    return {
        "@type": "PartyPrivacyAgreement",
        **meta_body(row),
        "id": str(agreement_id),
        "href": _href(AGREEMENT, agreement_id),
        "name": TITLE,
        "agreementType": "marketingConsent",
        "engagedParty": [_customer_ref(customer_id)],
        "agreementPeriod": period,
        "partyPrivacyProfile": [
            ref("PartyPrivacyProfile", _href(PROFILE, customer_id), customer_id)
        ],
        "partyPrivacyProfileCharacteristic": [_choice(row)],
        "characteristic": [
            {"@type": "StringCharacteristic", "name": "source", "value": row["source"]},
            {"@type": "StringCharacteristic", "name": "recordedBy", "value": row["recorded_by"]},
        ],
    }


def _profile_body(customer_id: UUID, rows: list[Row]) -> dict[str, Any]:
    return {
        "@type": "PartyPrivacyProfile",
        "id": str(customer_id),
        "href": _href(PROFILE, customer_id),
        "name": TITLE,
        "applicableForParty": {
            "@type": "RelatedPartyRefOrPartyRoleRef",
            "role": "customer",
            "partyOrPartyRole": _customer_ref(customer_id),
        },
        "partyPrivacyProfileSpecification": ref(
            "PartyPrivacyProfileSpecification",
            _href(SPECIFICATION, SPECIFICATION_ID),
            SPECIFICATION_ID,
        ),
        "partyPrivacyProfileCharacteristic": [_choice(row) for row in rows],
    }


SPECIFICATION_BODY = {
    "@type": "PartyPrivacyProfileSpecification",
    "id": SPECIFICATION_ID,
    "href": _href(SPECIFICATION, SPECIFICATION_ID),
    "name": TITLE,
    "lifecycleStatus": "Active",
    "specCharacteristic": [
        {
            "@type": "PartyPrivacyProfileSpecificationCharacteristic",
            "name": purpose,
            "privacyUsagePurpose": purpose,
            "valueType": "boolean",
        }
        for purpose in PURPOSES.values()
    ],
}


@router.get(SPECIFICATION)
def list_privacy_specifications(request: Request) -> TmfJSONResponse:
    """List the built-in marketing consent specification."""
    query = listing.parse_list_query(
        request, filters={"id": ("id", listing.as_str)}, attributes=SPECIFICATION_FIELDS
    )
    matches = query.offset == 0 and query.where.get("id", SPECIFICATION_ID) == SPECIFICATION_ID
    return listing.list_response([SPECIFICATION_BODY] if matches else [], False, query)


@router.get(SPECIFICATION + "/{specification_id}")
def get_privacy_specification(specification_id: str, request: Request) -> TmfJSONResponse:
    """Read the marketing consent specification and its supported purposes."""
    fields = listing.retrieve_fields(request, SPECIFICATION_FIELDS)
    if specification_id != SPECIFICATION_ID:
        raise not_found("partyPrivacyProfileSpecification", specification_id)
    return TmfJSONResponse(listing.select_fields(SPECIFICATION_BODY, fields))


@router.get(PROFILE)
def list_privacy_profiles(request: Request, tx: Tx) -> TmfJSONResponse:
    """List current marketing consent profiles for customers with recorded decisions."""
    query = listing.parse_list_query(
        request,
        filters={
            "id": ("customer_id", listing.as_uuid),
            "applicableForParty.partyOrPartyRole.id": ("customer_id", listing.as_uuid),
        },
        attributes=PROFILE_FIELDS,
    )
    with tx() as conn:
        profiles = repo.consent_profiles(
            conn, customer_id=query.where.get("customer_id"), offset=query.offset, limit=query.limit
        )
    page, more = listing.split_page(list(profiles.items()), query.limit)
    return listing.list_response([_profile_body(uid, rows) for uid, rows in page], more, query)


@router.get(PROFILE + "/{customer_id}")
def get_privacy_profile(customer_id: str, request: Request, tx: Tx) -> TmfJSONResponse:
    """Read the latest recorded choice per channel for one customer."""
    fields = listing.retrieve_fields(request, PROFILE_FIELDS)
    uid = parse_id("partyPrivacyProfile", customer_id)
    with tx() as conn:
        current = repo.consent_current(conn, uid)
    if not current:
        raise not_found("partyPrivacyProfile", customer_id)
    return TmfJSONResponse(
        listing.select_fields(_profile_body(uid, list(current.values())), fields)
    )


@router.get(AGREEMENT)
def list_privacy_agreements(request: Request, tx: Tx) -> TmfJSONResponse:
    """List append-only marketing consent records, newest first."""
    query = listing.parse_list_query(
        request,
        filters={
            "id": ("id", listing.as_uuid),
            "engagedParty.id": ("customer_id", listing.as_uuid),
            "partyPrivacyProfileCharacteristic.privacyUsagePurpose": ("purpose", listing.as_str),
        },
        attributes=AGREEMENT_FIELDS,
    )
    purpose = query.where.get("purpose")
    if purpose is not None and purpose not in CHANNELS:
        return listing.list_response([], False, query)
    with tx() as conn:
        rows = repo.consent_agreements(
            conn,
            agreement_id=query.where.get("id"),
            customer_id=query.where.get("customer_id"),
            channel=None if purpose is None else CHANNELS[purpose],
            offset=query.offset,
            limit=query.limit,
        )
    page, more = listing.split_page(rows, query.limit)
    return listing.list_response([_agreement_body(row) for row in page], more, query)


@router.get(AGREEMENT + "/{agreement_id}")
def get_privacy_agreement(agreement_id: str, request: Request, tx: Tx) -> TmfJSONResponse:
    """Read a recorded decision and its effective period."""
    fields = listing.retrieve_fields(request, AGREEMENT_FIELDS)
    uid = parse_id("partyPrivacyAgreement", agreement_id)
    with tx() as conn:
        rows = repo.consent_agreements(conn, agreement_id=uid)
    if not rows:
        raise not_found("partyPrivacyAgreement", agreement_id)
    return TmfJSONResponse(listing.select_fields(_agreement_body(rows[0]), fields))


@router.post(AGREEMENT, status_code=201)
def create_privacy_agreement(
    body: JsonBody, request: Request, tx: Tx, clock: ClockDep
) -> TmfJSONResponse:
    """Record a customer's observed opt-in or opt-out and its provenance."""
    fields = listing.retrieve_fields(request, AGREEMENT_FIELDS)
    uid = take_id(body)
    data = parse(AgreementCreate, body)
    customer_id = data.engaged_party[0].id
    choice = data.party_privacy_profile_characteristic[0]
    channel = CHANNELS[choice.privacy_usage_purpose]
    now = clock.now()
    with tx() as conn:
        if fetch_one(conn, "SELECT 1 FROM customer WHERE id = %s", (customer_id,)) is None:
            raise not_found("customer", str(customer_id))
        claim_id(conn, "notification_consent", uid)
        current = repo.consent_current(conn, customer_id)
        superseded = current[channel]["id"] if channel in current else None
        old_agreement = old_profile = None
        if superseded is not None:  # its period ends with this decision
            old_agreement = emit.before(
                conn, API, AGREEMENT_RES, lambda: _agreement(conn, superseded), kind=STATUS
            )
        if current:
            old_profile = emit.before(
                conn, API, PROFILE_RES, lambda: _profile(conn, customer_id), kind=STATUS
            )
        inserted = repo.record_consent(
            conn,
            customer_id=customer_id,
            channel=channel,
            opted_in=choice.characterisitc.value,
            source=data.characteristic[0].value,
            operator=operator_of(request) or "unknown",
            now=now,
            uid=uid,
            **meta_columns(data),
        )
        agreement = _agreement(conn, inserted["id"])
        emit.created(conn, API, AGREEMENT_RES, agreement, at=now)
        if superseded is not None and old_agreement is not None:
            new = _agreement(conn, superseded)
            emit.changed(conn, API, AGREEMENT_RES, old_agreement, new, at=now, kind=STATUS)
        if not current:
            emit.created(conn, API, PROFILE_RES, lambda: _profile(conn, customer_id), at=now)
        elif old_profile is not None:
            new = _profile(conn, customer_id)
            emit.changed(conn, API, PROFILE_RES, old_profile, new, at=now, kind=STATUS)
    return created(listing.select_fields(agreement, fields))


def _agreement(conn, agreement_id: UUID) -> dict[str, Any]:
    [row] = repo.consent_agreements(conn, agreement_id=agreement_id)
    return _agreement_body(row)


def _profile(conn, customer_id: UUID) -> dict[str, Any]:
    return _profile_body(customer_id, list(repo.consent_current(conn, customer_id).values()))

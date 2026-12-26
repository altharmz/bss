"""TMF683 v5 Party Interaction: the notes on a subscriber. docs/decisions/care.md.

A party interaction is one recorded contact with a customer (a call, a chat, an email, a
store visit): who, through which channel, why, what it was about (`interactionItem`: a
product, a billing account, a trouble ticket or an audit log entry) and the agent's notes.
GET list and retrieve, POST, PATCH and `/hub`. An interaction is a record: DELETE is 405, its
notes (and its items' notes) are append-only, and once `completed` it only takes more notes;
until then a PATCH may correct its date, channel and items. An item has its own date,
channels, parties (the customer), notes, attachments and relationships to the other items;
the server sets its `creationDate` and `lastUpdate`. `attachment` and `externalIdentifier`
are kept as sent; `interactionRelationship` names other interactions of the same customer.
Every interaction logged and every note added leaves an entry in the account audit log.
"""

from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, Request
from pydantic import AwareDatetime, Field

from app.api import care, listing, specschema
from app.api.common import (
    DocumentsModel,
    IndexedText,
    TimePeriod,
    TmfModel,
    check_server_set,
    check_type,
    claim_id,
    created,
    documents_model,
    merge_documents,
    meta_body,
    meta_columns,
    not_null,
    parse_documented,
    parse_id,
    take_id,
    take_server_set,
    utc,
    with_meta,
    without_nulls,
)
from app.api.deps import ClockDep, JsonBody, MergePatchBody, Tx
from app.api.errors import Problem, conflict, not_found, unprocessable
from app.api.guards import actor_of
from app.api.tmfjson import TmfJSONResponse, equal
from app.events import emit
from app.events.types import BASES
from app.repository import care as repo
from app.repository._sql import Row, jsonb, present, rows_by_id

API = "TMF683"
BASE = BASES[API]
RESOURCE = "partyInteraction"
KIND = repo.INTERACTION
router = APIRouter(prefix=BASE)

DOCUMENTS = ("attachment", "externalIdentifier", "interactionRelationship")
if TYPE_CHECKING:
    InteractionDocuments = DocumentsModel
else:
    InteractionDocuments = documents_model("InteractionDocuments", API, DOCUMENTS)
ATTRIBUTES = (
    "relatedChannel",
    "direction",
    "reason",
    "interactionDate",
    "description",
    "status",
    "statusChangeDate",
    "creationDate",
    "lastUpdate",
    "relatedParty",
    "note",
    "interactionItem",
    *DOCUMENTS,
)
# what an interaction item keeps as sent, checked against InteractionItem_FVO / _MVO
ITEM_DOCUMENTS = ("attachment", "interactionItemRelationship")
if TYPE_CHECKING:
    InteractionItemDocuments = DocumentsModel
else:
    InteractionItemDocuments = documents_model("InteractionItemDocuments", API, ITEM_DOCUMENTS)
# attributes that only follow the status: alone they make no AttributeValueChange event
DERIVED = frozenset({"statusChangeDate"})


class RelatedChannelIn(TmfModel):
    role: str = Field(min_length=1)
    channel: care.ChannelRefIn


class ItemRelatedPartyIn(TmfModel):
    """An item's party (RelatedPartyRefOrPartyRoleRef): the interaction's customer, in any
    role."""

    role: str = Field(min_length=1)
    party_or_party_role: care.CustomerRoleRef


class InteractionItemIn(InteractionItemDocuments):
    id: IndexedText | None = None
    reason: str | None = None
    resolution: str | None = None
    interaction_item_type: str | None = None
    item: care.RelatedEntityIn
    item_date: TimePeriod | None = None
    # set by the server: sent, they must be the item's current values (now for a new item)
    creation_date: AwareDatetime | None = None
    last_update: AwareDatetime | None = None
    related_channel: list[RelatedChannelIn] | None = None
    related_party: list[ItemRelatedPartyIn] | None = None
    note: list[care.NoteIn] | None = None


class InteractionCreate(InteractionDocuments):
    direction: str
    reason: str = Field(min_length=1)
    related_channel: list[RelatedChannelIn] = Field(min_length=1, max_length=1)
    related_party: list[care.RelatedPartyIn] | None = None
    description: str | None = None
    status: str = "completed"
    interaction_date: TimePeriod | None = None
    interaction_item: list[InteractionItemIn] | None = None
    note: list[care.NoteIn] | None = None


class InteractionPatch(InteractionDocuments):
    reason: str | None = Field(default=None, min_length=1)
    description: str | None = None
    status: str | None = None
    interaction_date: TimePeriod | None = None
    related_channel: list[RelatedChannelIn] | None = Field(default=None, min_length=1, max_length=1)
    related_party: list[care.RelatedPartyIn] | None = None
    interaction_item: list[InteractionItemIn] | None = None
    note: list[care.NoteIn] | None = None


def _period(start: datetime | None, end: datetime | None) -> dict[str, Any] | None:
    if start is None:
        return None
    period = {"startDateTime": utc(start)}
    if end is not None:
        period["endDateTime"] = utc(end)
    return period


def _item_note_body(note: dict[str, Any]) -> dict[str, Any]:
    """An item note as stored in `details` (date as ISO text), as a Note."""
    return note | {"date": utc(datetime.fromisoformat(note["date"])), "@type": "Note"}


def _item_body(row: Row, customer: Row) -> dict[str, Any]:
    details = row["details"]
    channels = details.get("relatedChannel")
    parties = details.get("relatedParty")
    notes = details.get("note")
    return without_nulls(
        {
            "id": row["item_id"],
            "reason": row["reason"],
            "resolution": row["resolution"],
            "interactionItemType": row["item_type"],
            "itemDate": _period(row["item_start"], row["item_end"]),
            "creationDate": utc(row["created_at"]),
            "lastUpdate": utc(row["updated_at"]),
            "item": {
                "role": row["role"],
                "entity": care.entity_body(row),
                "@type": "RelatedEntityRefOrValue",
            },
            "relatedChannel": None
            if channels is None
            else [
                {
                    "role": related["role"],
                    "channel": care.channel_body(related["channel"]),
                    "@type": "RelatedChannel",
                }
                for related in channels
            ],
            "relatedParty": None
            if parties is None
            else [
                care.customer_party(customer, "RelatedPartyRefOrPartyRoleRef")
                | {"role": related["role"]}
                for related in parties
            ],
            "note": None if notes is None else [_item_note_body(note) for note in notes],
            "attachment": details.get("attachment"),
            "interactionItemRelationship": details.get("interactionItemRelationship"),
            "@type": "InteractionItem",
        }
    )


def _body(row: Row, customer: Row, items: list[Row], notes: list[Row]) -> dict[str, Any]:
    body = without_nulls(
        {
            "id": str(row["id"]),
            "href": care.interaction_href(row["id"]),
            "@type": "PartyInteraction",
            "direction": row["direction"],
            "reason": row["reason"],
            "description": row["description"],
            "status": row["status"],
            "statusChangeDate": utc(row["status_change_date"]),
            "creationDate": utc(row["created_at"]),
            "lastUpdate": utc(row["updated_at"]),
            "interactionDate": _period(row["interaction_start"], row["interaction_end"]),
            "relatedChannel": [
                {
                    "role": row["channel_role"],
                    "channel": care.channel_body(row["channel"]),
                    "@type": "RelatedChannel",
                }
            ],
            "relatedParty": [care.customer_party(customer, "RelatedPartyOrPartyRole")],
            "interactionItem": [_item_body(item, customer) for item in items],
            "note": [care.note_body(note) for note in notes],
        }
    )
    return body | row["details"] | meta_body(row)


def item_documents(body: dict[str, Any], schema: str) -> tuple[list[dict[str, Any]], list[Problem]]:
    """The documents of each item sent (`ITEM_DOCUMENTS`), checked against the spec's item
    schema and normalized, with their problems: the model types them Any."""
    items = body.get("interactionItem")
    if not isinstance(items, list):
        return [], []
    found: list[dict[str, Any]] = []
    problems: list[Problem] = []
    for index, item in enumerate(items):
        sent = {}
        if isinstance(item, dict):
            sent = {name: item[name] for name in ITEM_DOCUMENTS if item.get(name) is not None}
        values, wrong = specschema.check(API, schema, sent)
        problems += [
            (f"interactionItem.{index}.{loc}", msg, unknown) for loc, msg, unknown in wrong
        ]
        found.append(values)
    return found, problems


def _item_state(link: repo.Link) -> tuple[Any, ...]:
    """What makes an item what it is, its notes left out (they may still be added)."""
    details = {name: value for name, value in link.details.items() if name != "note"}
    return (
        link.item_id,
        link.reason,
        link.resolution,
        link.item_type,
        link.role,
        link.entity_type,
        link.entity_id,
        link.item_start,
        link.item_end,
        details,
    )


def _stored_link(row: Row) -> repo.Link:
    kind = row["entity_type"]
    return repo.Link(
        kind,
        row[repo.LINK_COLUMNS[kind]],
        row["role"],
        item_id=row["item_id"],
        reason=row["reason"],
        resolution=row["resolution"],
        item_type=row["item_type"],
        item_start=row["item_start"],
        item_end=row["item_end"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        details=row["details"],
    )


def _same_item(a: repo.Link, b: repo.Link) -> bool:
    *rest_a, details_a = _item_state(a)
    *rest_b, details_b = _item_state(b)
    return rest_a == rest_b and equal(details_a, details_b)


def _items(
    conn: psycopg.Connection,
    customer_id: UUID,
    sent: list[InteractionItemIn] | None,
    documents: list[dict[str, Any]],
    stored: list[Row],
    operator: str,
    now: datetime,
) -> tuple[list[repo.Link], list[tuple[str, str]]]:
    """The items an interaction will have, checked, and the notes added to them (item id,
    note id). An item sent with the id of a stored one is that item: it keeps its
    creationDate and its notes (append-only); its lastUpdate moves when it changes."""
    before = {row["item_id"]: _stored_link(row) for row in stored}
    links: list[repo.Link] = []
    added: list[tuple[str, str]] = []
    for index, item in enumerate(sent or []):
        path = f"interactionItem.{index}"
        item_id = item.id or str(index + 1)
        if any(link.item_id == item_id for link in links):
            raise unprocessable(f"{path}.id {item_id} is given twice")
        old = before.get(item_id)
        period = None if item.item_date is None else item.item_date.to_range(f"{path}.itemDate")
        details: dict[str, Any] = without_nulls(documents[index] if documents else {})
        if item.related_channel is not None:
            details["relatedChannel"] = [
                {
                    "role": related.role,
                    "channel": care.channel_of(
                        f"{path}.relatedChannel.{n}.channel", related.channel
                    ),
                }
                for n, related in enumerate(item.related_channel)
            ]
        if item.related_party is not None:
            for n, related in enumerate(item.related_party):
                if related.party_or_party_role.id != customer_id:
                    raise unprocessable(
                        f"{path}.relatedParty.{n} must be the interaction's customer"
                    )
            details["relatedParty"] = [{"role": related.role} for related in item.related_party]
        notes = [] if old is None else list(old.details.get("note", []))
        texts = care.new_note_texts(
            item.note, [_item_note_body(note) for note in notes], f"{path}.note"
        )
        for text in texts:
            note_id = str(uuid4())
            notes.append({"id": note_id, "author": operator, "date": now.isoformat(), "text": text})
            added.append((item_id, note_id))
        if notes:
            details["note"] = notes
        link = care.link(
            conn,
            KIND,
            customer_id,
            f"{path}.item",
            item.item,
            item_id=item_id,
            reason=item.reason,
            resolution=item.resolution,
            item_type=item.interaction_item_type,
            item_start=None if period is None else period.lower,
            item_end=None if period is None else period.upper,
            details=details,
        )
        if old is None:
            created_at, updated_at = now, now
        else:
            unchanged = _same_item(link, old) and not texts
            created_at = present(old.created_at, "item creationDate")
            updated_at = present(old.updated_at, "item lastUpdate") if unchanged else now
        for name, value, current in (
            ("creationDate", item.creation_date, now if old is None else old.created_at),
            ("lastUpdate", item.last_update, now if old is None else old.updated_at),
        ):
            if value is not None and value != current:
                raise unprocessable(
                    f"{path}.{name} is set by the server: send its current value or omit it"
                )
        links.append(replace(link, created_at=created_at, updated_at=updated_at))
    ids = {link.item_id for link in links}
    for index, link in enumerate(links):
        for n, related in enumerate(link.details.get("interactionItemRelationship", [])):
            target = related.get("id")
            where = f"interactionItem.{index}.interactionItemRelationship.{n}.id"
            if target == link.item_id:
                raise unprocessable(f"{where} cannot refer to the item itself")
            if target not in ids:
                raise unprocessable(f"{where} must name another item of this interaction")
    return links, added


def _check_relationships(
    conn: psycopg.Connection, customer_id: UUID, uid: UUID | None, documents: dict[str, Any]
) -> None:
    care.check_relationships(
        conn,
        KIND,
        customer_id,
        uid,
        documents,
        "interactionRelationship",
        "PartyInteraction",
        "interaction",
    )


def interaction_bodies(conn: psycopg.Connection, rows: list[Row]) -> list[dict[str, Any]]:
    """The bodies of a page: customers, items and notes are read for the whole page at once."""
    ids = [row["id"] for row in rows]
    customers = rows_by_id(conn, "customer", [row["customer_id"] for row in rows])
    items = repo.links_of(conn, KIND, ids)
    notes = repo.notes_of(conn, KIND, ids)
    return [
        _body(row, customers[row["customer_id"]], items[row["id"]], notes[row["id"]])
        for row in rows
    ]


def interaction_body(conn: psycopg.Connection, row: Row) -> dict[str, Any]:
    return interaction_bodies(conn, [row])[0]


FILTERS = {
    "id": ("id", listing.as_uuid),
    "status": ("status", care.one_of(repo.INTERACTION_STATUSES)),
    "direction": ("direction", care.one_of(repo.DIRECTIONS)),
    "relatedParty.id": ("customer_id", listing.as_uuid),
    "product.id": ("product_id", listing.as_uuid),
    "billingAccount.id": ("billing_account_id", listing.as_uuid),
}


@router.get(f"/{RESOURCE}")
def list_party_interactions(request: Request, tx: Tx) -> TmfJSONResponse:
    query = listing.parse_list_query(request, filters=FILTERS, attributes=ATTRIBUTES)
    with tx() as conn:
        rows, more = repo.page(conn, KIND, query.where, query.offset, query.limit)
        bodies = interaction_bodies(conn, rows)
    return listing.list_response(bodies, more, query)


@router.get(f"/{RESOURCE}/{{interaction_id}}")
def get_party_interaction(interaction_id: str, request: Request, tx: Tx) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, ATTRIBUTES)
    with tx() as conn:
        row = repo.get(conn, KIND, parse_id(RESOURCE, interaction_id))
        if row is None:
            raise not_found(RESOURCE, interaction_id)
        return TmfJSONResponse(listing.select_fields(interaction_body(conn, row), fields))


@router.post(f"/{RESOURCE}")
def create_party_interaction(
    body: JsonBody, request: Request, tx: Tx, clock: ClockDep
) -> TmfJSONResponse:
    fields = listing.retrieve_fields(request, ATTRIBUTES)
    check_type(body, "PartyInteraction")
    uid = take_id(body)
    server_set = take_server_set(body, ("lastUpdate",))
    items_documents, found = item_documents(body, "InteractionItem_FVO")
    data, documents = parse_documented(
        InteractionCreate, body, DOCUMENTS, API, "PartyInteraction_FVO", found
    )
    care.choice("direction", data.direction, repo.DIRECTIONS)
    care.choice("status", data.status, repo.INTERACTION_STATUSES)
    related = data.related_channel[0]
    channel = care.channel_of("relatedChannel.0.channel", related.channel)
    period = (
        None if data.interaction_date is None else data.interaction_date.to_range("interactionDate")
    )
    texts = care.new_notes(data.note, [])
    actor = actor_of(request)
    now = clock.now()
    with tx() as conn:
        claim_id(conn, KIND.table, uid)
        customer = care.customer_of(conn, data.related_party)
        _check_relationships(conn, customer["id"], uid, documents)
        links, _ = _items(
            conn,
            customer["id"],
            data.interaction_item,
            items_documents,
            [],
            actor.operator,
            now,
        )
        row = repo.insert_interaction(
            conn,
            uid=uid,
            customer_id=customer["id"],
            direction=data.direction,
            reason=data.reason,
            description=data.description,
            channel=channel,
            channel_role=related.role,
            status=data.status,
            start=None if period is None else period.lower,
            end=None if period is None else period.upper,
            details=without_nulls(documents),
            operator=actor.operator,
            now=now,
        )
        repo.insert_interaction_items(conn, row["id"], links)
        repo.add_notes(conn, KIND, row["id"], actor.operator, now, texts)
        row = with_meta(conn, KIND.table, row, data)
        care.audit(
            conn,
            actor,
            now,
            "interaction_logged",
            customer["id"],
            links,
            {
                "interaction": str(row["id"]),
                "status": row["status"],
                "direction": row["direction"],
                "channel": row["channel"],
                "notes": len(texts),
            },
        )
        new = interaction_body(conn, row)
        check_server_set(server_set, new)
        emit.created(conn, API, RESOURCE, new, at=now)
    return created(listing.select_fields(new, fields))


@router.patch(f"/{RESOURCE}/{{interaction_id}}")
def patch_party_interaction(
    interaction_id: str, body: MergePatchBody, request: Request, tx: Tx, clock: ClockDep
) -> TmfJSONResponse:
    """Adds notes (to the interaction and its items); until it is completed, changes its
    `status`, `description`, `reason`, `interactionDate`, `relatedChannel` and items."""
    fields = listing.retrieve_fields(request, ATTRIBUTES)
    check_type(body, "PartyInteraction")
    server_set = take_server_set(body, ("lastUpdate",))
    items_documents, found = item_documents(body, "InteractionItem_MVO")
    data, documents = parse_documented(
        InteractionPatch, body, DOCUMENTS, API, "PartyInteraction_MVO", found
    )
    not_null(data, "reason", "status", "note", "related_channel", "related_party")
    if data.status is not None:
        care.choice("status", data.status, repo.INTERACTION_STATUSES)
    fields_set = data.model_fields_set
    channel = None
    if data.related_channel is not None:
        channel = care.channel_of("relatedChannel.0.channel", data.related_channel[0].channel)
    period = None
    if data.interaction_date is not None:
        period = data.interaction_date.to_range("interactionDate")
    actor = actor_of(request)
    now = clock.now()
    with tx() as conn:
        uid = parse_id(RESOURCE, interaction_id)
        row = repo.get(conn, KIND, uid, lock=True)
        if row is None:
            raise not_found(RESOURCE, interaction_id)
        before = interaction_body(conn, row)
        check_server_set(server_set, before)
        if data.related_party is not None:
            customer = care.customer_of(conn, data.related_party)
            if customer["id"] != row["customer_id"]:
                raise unprocessable("relatedParty must name the interaction's current customer")
        old = emit.before(conn, API, RESOURCE, lambda: before, kind="StatusChange")
        changes: dict[str, Any] = {
            name: getattr(data, name)
            for name in ("reason", "description")
            if name in fields_set and getattr(data, name) != row[name]
        }
        if data.related_channel is not None:
            role = data.related_channel[0].role
            changes |= {
                column: value
                for column, value in (("channel", channel), ("channel_role", role))
                if value != row[column]
            }
        if "interaction_date" in fields_set:
            start = None if period is None else period.lower
            end = None if period is None else period.upper
            changes |= {
                column: value
                for column, value in (("interaction_start", start), ("interaction_end", end))
                if value != row[column]
            }
        if documents:
            _check_relationships(conn, row["customer_id"], uid, documents)
            details = merge_documents(row["details"], documents)
            if not equal(details, row["details"]):
                changes["details"] = jsonb(details)
        if data.status is not None and data.status != row["status"]:
            changes |= {"status": data.status, "status_change_date": now}
        changes |= meta_columns(data)
        stored = repo.links_of(conn, KIND, [uid])[uid]
        relinked = False
        item_notes: list[Any] = []
        if "interaction_item" in fields_set:
            links, item_notes = _items(
                conn,
                row["customer_id"],
                data.interaction_item,
                items_documents,
                stored,
                actor.operator,
                now,
            )
            kept = [_stored_link(item) for item in stored]
            reshaped = len(links) != len(kept) or not all(map(_same_item, links, kept))
            if reshaped and row["status"] == "completed":
                raise conflict("the interaction is completed: it only takes more notes")
            relinked = reshaped or bool(item_notes)
            if relinked:
                repo.replace_interaction_items(conn, uid, links)
        if changes and row["status"] == "completed":
            raise conflict("the interaction is completed: it only takes more notes")
        texts = care.new_notes(data.note, repo.notes_of(conn, KIND, [uid])[uid])
        added = repo.add_notes(conn, KIND, uid, actor.operator, now, texts)
        if changes or added or relinked:
            row = repo.update(conn, KIND, uid, changes | {"updated_at": now})
        items = repo.links_of(conn, KIND, [uid])[uid]
        noted = [{"note": str(note["id"])} for note in added]
        noted += [{"item": item_id, "note": note_id} for item_id, note_id in item_notes]
        for note in noted:
            care.audit(
                conn,
                actor,
                now,
                "care_note_added",
                row["customer_id"],
                items,
                {"interaction": str(uid)} | note,
            )
        new = interaction_body(conn, row)
        emit.changed(
            conn,
            API,
            RESOURCE,
            old,
            new,
            at=now,
            state="status",
            kind="StatusChange",
            derived=DERIVED,
        )
    return TmfJSONResponse(listing.select_fields(new, fields))

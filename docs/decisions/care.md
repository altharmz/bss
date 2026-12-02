# Customer care: interaction notes and cases (issue #199, epic #182)

Agents record what happened with a subscriber (notes) and track simple cases with a status,
both linked to the account audit log. Design decided following TMF under the human's
standing delegation for epic #182 (the issue's design comment, 2026-11-15). This slice is the
backend; the UI (an Interactions and a Cases tab on the subscriber card, a global Cases
screen) is a separate issue blocked by this one.

## The APIs (vendored, `spec/`)

- **TMF683 Party Interaction v5.0.0**, base `/tmf-api/partyInteractionManagement/v5`: the
  note on a subscriber, one recorded contact (call, chat, email, store visit) with its notes.
  The spec's `servers` URL names no API path (`https://serverRoot`); the base follows the
  pattern of the others (TMF API name + major version).
- **TMF621 Trouble Ticket v5.0.1**, base `/tmf-api/troubleTicket/v5` (its `servers` URL):
  the case. The repo publishes no v5.0.0.

Both: `GET` list and by id, `POST`, `PATCH` (the four PATCH formats), `/hub` (TMF621 also
`GET /hub/{id}`, as its spec defines). Interactions and cases are permanent records.

## Interactions (TMF683)

- `relatedParty` names exactly one party, the customer (role `customer`, a `PartyRoleRef` to
  a Customer); anything else is a 422.
- `direction` is `inbound` or `outbound`; `reason` is free text (required by the spec).
- `relatedChannel` is exactly one channel, named by id: `phone`, `chat`, `email`, `store`,
  `other` (we have no channel resource); its `role` is kept as sent.
- `status` is the spec's example enum `open`, `inProgress`, `completed`, default `completed`
  (most notes are written after the contact). Not a Postgres enum: the spec's type is an
  example, not a constraint.
- `interactionItem[].item` links what the contact was about: a `Product` (the line), a
  `BillingAccount`, a `TroubleTicket` or an `AuditEntry` (by `entity.@referredType`). Each
  must exist and belong to the same customer (an audit entry may name none), else 422. An
  item keeps `id` (the client's, else its number), `reason`, `resolution` and
  `interactionItemType`.
- **An item's own attributes** (#558, migration 0104, columns and `details` of
  `party_interaction_item`): `itemDate` (half-open, as `interactionDate`); `relatedChannel`
  (any number, each one of our channels by id, its role as sent); `relatedParty` (the
  interaction's customer, as a `PartyRoleRef`, in any role, e.g. `caller`: another party is
  a 422, we have no other party to name); `note` (append-only as the interaction's notes:
  the server sets `id`, `author`, `date`); `attachment` (as sent, checked against
  `InteractionItem_FVO` / `_MVO`); `interactionItemRelationship` (`id` names another item of
  the same interaction, never the item itself, else 422).
- **Lifecycle dates of an item** are the server's: `creationDate` is when the item was
  first recorded and stays while a PATCH keeps its `id`; `lastUpdate` is `creationDate`
  until the item changes (any attribute, an added note included), then the time of that
  change. Sending them is allowed only with the item's current values (now for a new item),
  else 422, so a JSON Patch that sends the whole array back works. Items logged before
  #558 got the interaction's `creationDate` for both.
- **Notes are append-only.** `author` is the operator and `date` the clock; a client sending
  them on a new note gets a 422. A PATCH `note` adds the entries that do not name an existing
  note; an entry naming one must repeat it unchanged (a JSON Patch sends the whole array).
- PATCH adds notes and, until the interaction is `completed`, may change `status`,
  `description`, `reason`, and correct the record (#558): `interactionDate` (null removes
  it), `relatedChannel` (still exactly one) and `interactionItem`. A `completed`
  interaction only takes notes, to itself or to its items (409 for anything else); sending
  what is stored is no change. `relatedParty` may be sent but must name the interaction's
  customer (422 otherwise, as for tickets): an interaction never moves to another customer.
  `direction` is not in `PartyInteraction_MVO` (400).
- **A PATCH `interactionItem` replaces the list** (null or `[]`: no items). An item sent
  with the `id` of a stored item is that item: it keeps its `creationDate` and its notes
  (notes it leaves out stay; one it sends must repeat the stored note unchanged); a stored
  item not sent is removed with its notes. Every item is checked again (same customer,
  channels, relationships), so a refused list changes nothing.
- **Permissions and audit of a correction.** Every role that may write care work may correct
  an open interaction (no extra role: users.md, Q2). A correction writes no audit entry of its
  own: it is the `AttributeValueChange` event (the full interaction before and after goes
  to the hubs) and the moved `lastUpdate`; as for tickets, the audit log keeps the actions
  that matter to the customer's history. Each note added to an item writes a
  `care_note_added` entry, its `detail` naming the interaction, the item `id` and the note.
- `attachment`, `externalIdentifier` and `interactionRelationship` (#557), as for ticket
  details below: checked against `PartyInteraction_FVO` on POST and `PartyInteraction_MVO`
  on PATCH, stored as sent in `party_interaction.details` (migration 0103) and returned on
  reads, lists, write responses and events. Attachments take the value and reference forms
  and are not fetched; there is no attachment resource to check a reference against. An
  `interactionRelationship` names another existing interaction of the same customer by UUID
  (`@referredType`, if sent, `PartyInteraction`), never the interaction itself, else 422.
  A PATCH replaces each array sent whole, `[]` keeps an empty array, null removes it, and
  one left out is kept. They are part of the record: a `completed` interaction refuses a
  change to them (409), and sending the stored value again is no change.
- Filters: `id`, `relatedParty.id`, `product.id`, `billingAccount.id` (through the items),
  `status`, `direction`; newest first.

## Cases (TMF621)

- Required by the spec: `description`, `severity` (`minor`, `major`, `critical`),
  `ticketType` (`incident`, `complaint`, `request`). Also `name`, `priority` (`low`,
  `medium`, `high`, `critical`; default `medium`), `requestedResolutionDate`,
  `expectedResolutionDate`, `channel` (as for interactions), `relatedParty` (one customer,
  required), `relatedEntity` (`Product`, `BillingAccount`, `PartyInteraction`, `AuditEntry`,
  same customer), `note` (append-only as above). A PATCH `relatedEntity` replaces the list.
- `status` is the spec's `TroubleTicketStatusType`, the Postgres enum
  `trouble_ticket_status_type` under the enum lock. A ticket is created `acknowledged`
  (sending `status` on POST: only that value, else 422). Transitions, others 409:
  - `acknowledged` -> `inProgress`, `rejected`, `cancelled`
  - `inProgress` -> `pending`, `held`, `resolved`, `cancelled`
  - `pending`, `held` -> `inProgress`, `cancelled`
  - `resolved` -> `closed`, `inProgress` (reopened)
  - `closed`, `rejected`, `cancelled` are final: no change at all (409), an empty patch aside.
- `statusChangeReason` is required for `rejected`, `cancelled`, `pending`, `held` and a
  reopening (422), and refused without a status change. `statusChangeHistory` (every status,
  the first `acknowledged`) and `statusChangeDate` are the server's; `resolutionDate` is set
  at `resolved`, kept at `closed` and cleared by a reopening (a CHECK holds it).
- Filters: `id`, `relatedParty.id`, `product.id`, `billingAccount.id`, `status`, `severity`,
  `ticketType`, `priority`; newest first.

A client may choose the `id` on POST (a UUID), and `@baseType`/`@schemaLocation` are kept,
as on every resource (tmf-api.md, "Nothing dropped or rewritten").

### Ticket details and ownership (#546)

Ticket POST and PATCH validate `attachment`, `externalIdentifier`,
`troubleTicketCharacteristic` and `troubleTicketRelationship` against the vendored
create and modify schemas respectively. Attachments accept the schema's value and
reference forms, including optional embedded content. The API stores the supplied
documents and performs no retrieval of attachment URLs. Ticket relationship IDs must
refer to another existing ticket owned by the same customer. References are directional.

PATCH replaces each supplied array in full. An empty array is returned as an empty
array, an explicit null removes the attribute, and an omitted attribute is preserved.
Lists, item reads, write responses and events use the same representation. Migration
0098 adds `trouble_ticket.details` with an empty object for existing tickets.

The ticket has one permanent customer. PATCH accepts a `relatedParty` list naming
that same customer with role `customer` and returns the canonical reference. A
confirmation alone leaves the ticket and audit log unchanged. A missing, different
or additional customer in a supplied list, a different role, and removal of the
list return 422. The external self-care principal can supply ticket details on create
with the same checks and audit attribution as any other self-care ticket.

### Ticket specifications (#545)

TMF621 exposes `troubleTicketSpecification` for create, list, retrieve, patch and delete.
Authenticated operators can read specifications. Administrators and authorized service
principals can write them. Lists support field selection, paging and equality filters
for `id`, `name`, `lifecycleStatus` and `version`, newest first. The MCP connector exposes
the same five operations. `name` is required on
create. The service sets `creationDate` and `lastUpdate`. It validates
`specCharacteristic`, `relatedParty` and `validFor` against the vendored schema, and
stores them as documents. These fields describe the template and have no effect on
ticket validation or lifecycle.

Ticket POST and PATCH take an optional `troubleTicketSpecification` reference by UUID.
Reads include the current target name, version and href. A malformed or missing target
returns 422. An explicit null on PATCH clears the link on a mutable ticket. A ticket
without a link omits the field. Deletion returns 204 for an unused specification and 409
while any ticket refers to it, including final tickets. Migration 0096 adds the
specification table and a nullable, indexed foreign key on tickets. Reference writes
lock the target FOR KEY SHARE and deletion locks it FOR UPDATE.

### External self-care (#536)

The `selfcare` principal can create tickets for the signed-in customer. The external
self-care app checks customer ownership, and BSS checks that the related entities belong
to the ticket's customer. Ticket updates and hub operations require a different credential.

Operators can identify self-care tickets in the customer's audit history by the
`ticket_opened` entry's operator `selfcare` and its ticket ID. This records the
authenticated creator independently of the ticket's channel. The same transaction records
`selfcare_tmf_write` with the ticket ID and the customer login ID when supplied. The TMF621
Create event identifies `selfcare` as its source.

## Link to the audit log

Both directions. A case or an interaction can reference an `account_audit` entry (the action
the customer calls about); its `href` is the audit read filtered to it
(`/internal/v1/security/audit?id=<id>`, a filter added for this). Every interaction logged,
case opened, case status change and note added writes one `account_audit` row: actions
`interaction_logged`, `ticket_opened`, `ticket_status_changed`, `care_note_added`, outcome
`done`, verification `none`, the operator, the customer, the product and billing account when
the resource is about exactly one (a product's account counts), and `detail` with the
interaction or ticket id, the note id, or the status from/to (a status change's reason is the
entry's `reason`). These actions raise no customer security alert (`audit_since` leaves them
out).

## Data (migration 0080)

`party_interaction`, `party_interaction_item`, `party_interaction_note`, `trouble_ticket`,
`trouble_ticket_related_entity`, `trouble_ticket_note`, `trouble_ticket_status_change`. A
link row has one column per kind and a CHECK that exactly the one its `entity_type` names is
set. Customer, product, billing account and the other care resource are foreign keys; the
audit reference has none (the log outlives what it describes). Notes and status changes are
append-only (triggers). Rolling back removes the care audit entries too (the old CHECK would
not hold them).

## Events and MCP

Hub events as the specs name them: Create, AttributeValueChange, StatusChange (their state
event; `emit` takes the name), and TMF621's `TroubleTicketResolvedEvent` at `resolved`.
Specifications also emit those three standard change events and Delete. A change to a
ticket's specification reference emits AttributeValueChange. A status change alone
(with its date, reason, history, resolution date) is only a
StatusChange; a note or another attribute is an AttributeValueChange. TMF683's spec names
the status change payload schema `PartyInteractionStatusChange` (no `Event`): the tests map
it. MCP tools: list, get, create, patch for both resources and the hubs; the resource tools
are allowlisted in the UI/MCP parity check until the UI issue; the hubs are on the
Integrations screen.

Tests: `tests/care/test_care.py`; the gap lock records the deliberate exclusions above as
accepted deviations.

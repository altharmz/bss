## Behaviour and deviations

- A `partyInteraction` is one recorded contact with a customer (docs/decisions/care.md):
  `relatedParty` is exactly the customer (role `customer`), `relatedChannel` exactly one
  channel by id (`phone`, `chat`, `email`, `store`, `other`), `direction` `inbound` or
  `outbound`, `status` `open`, `inProgress` or `completed` (the default).
- `interactionItem[].item.entity` is a `Product`, `BillingAccount`, `TroubleTicket` or
  `AuditEntry` (by `@referredType`) of the same customer (422 otherwise). An item keeps `id`,
  `reason`, `resolution`, `interactionItemType`, `itemDate`, `relatedChannel` (our channels),
  `relatedParty` (the interaction's customer, any role), append-only `note`, `attachment` and
  `interactionItemRelationship` (another item of the same interaction). The server sets an
  item's `creationDate` and `lastUpdate`; they may be sent only with their current values.
- Notes are append-only: the server sets `id`, `author` (the operator) and `date`. PATCH adds
  notes and, until the interaction is completed, changes `status`, `description`, `reason`,
  `interactionDate`, `relatedChannel` and `interactionItem` (the list is replaced; an item
  keeping its `id` keeps its `creationDate` and notes). A completed interaction only takes
  notes (409). `relatedParty` must stay the interaction's customer (422).
- `attachment`, `externalIdentifier` and `interactionRelationship` (another interaction of
  the same customer) are kept as sent. DELETE is 405.
- Every interaction logged and every note added writes an account audit entry
  (`/internal/v1/security/audit`).
- Lists filter by `id`, `relatedParty.id`, `product.id`, `billingAccount.id`, `status` and
  `direction`, newest first.

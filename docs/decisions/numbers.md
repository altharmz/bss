# Numbers: carrier pools, port-in and port-out (issue #189, epic #182)

Numbers come from the carrier by area code, customers bring their own (port-in) and
leave with it (port-out). Design approved by the human's standing delegation. Pool,
porting and transfer PIN workflows use `/internal/v1`. The
[TM Forum Open API directory](https://www.tmforum.org/open-digital-architecture/open-apis?type=map)
lists TMF685 Resource Pool Management, TMF716 Resource Reservation and TMF689 Resource
Portability. Those APIs are outside the vendored set covered by the
[BSS TMF policy](tmf-api.md#following-tmf-2026-10-17).
The carrier is a placeholder: `BSS_NETWORK_ADAPTER=stub` (default,
[network.md](network.md)); the interface and the stub are in `app/integrations/network/`.
The UI half (issue #214, 189b) is in [ui.md](../ui.md). The numbers themselves stay TMF639 resources
([prepaid.md](prepaid.md#n3-subscriber-number-inventory-api-2026-10-20)); the API never
contacts the carrier, the billing worker does (`app/worker/ports.py`, called in every
prepaid dispatch after the network commands and the payments).

## Data (migration 0056)

| Column / table | Meaning |
|---|---|
| `subscriber_number.origin` | `manual` (default, TMF639), `pool`, `port_in` |
| `subscriber_number.area_code` | NPA for pool and port-in numbers (11 digits starting with 1), else null |
| `port_request` | one port: `direction` in/out, `state` (`submitted`, `pending`, `rejected`, `completed`, `cancelled`), `number_value`, `subscriber_number_id` (null for a port-out of a number the BSS does not hold), port-in data (`carrier_account_number`, `billing_zip`, names, `transfer_pin`), `carrier_reference`, `submissions`, rejection code and reason, backoff, port-out: product, account, termination `product_order_id`, `answered_at` |
| `number_transfer_pin` | `pin_hash`, `expires_at`, `used_at`, `revoked_at`, per product and number |

The losing carrier's PIN (`port_request.transfer_pin`) is kept only until the carrier has
accepted the submission and is then cleared; no API returns it. A **Number Transfer PIN** (ours,
for port-out) is generated on request, shown **once** in the response, stored only as a hash
(sha256 over the PIN id and the PIN; a 6-digit PIN is not brute-force proof against a database
leak, which is why it is short-lived and single use) and listed as metadata. A newer PIN revokes
the older one. It is valid for `BSS_NUMBER_TRANSFER_PIN_DAYS` (default 7, optional, no deployment
step) and single use. Generating one needs a session (the internal API) and an active or
suspended product with a current number; it is not an MCP tool (`scope.yaml` excluded).

## Number pool

`POST /internal/v1/number/pool {areaCode, count}` (NPA `[2-9]XX`, 1..100) calls the adapter's
`request_numbers`; the numbers are created as unlocked `msisdn` resources (origin `pool`) with a
TMF639 create event. Stub: `1<NPA>5550100`..`0199`, the range reserved for fiction (100 per area
code, then 409). Synchronous, like eSIM generation (an operator request that changes no line); a
real adapter may make it asynchronous. A carrier failure is 503. A crash between the carrier's
answer and the commit leaks the numbers on the carrier side; a real integration should reserve
with an idempotency key (a later issue, #203).

### Automatic pool assignment on add orders (issue #524)

A TMF622 `add` item for an offering whose specification requires `msisdn` asks for a
pool number by omitting the MSISDN from `product.realizingResource`. It may omit the
whole list or supply an IMSI separately. An explicit MSISDN or an unrecognized reference
follows the existing reference validation. A draft picks its number when submitted.

The order takes the oldest unlocked pool MSISDN across all area codes. It must be free of
overlapping claims and out of quarantine at the order's effective start. The order excludes
numbers explicitly requested by its other items and numbers already picked for its items.
It skips rows locked by other transactions and holds the selected row through order
acceptance and assignment. The accepted item's `product.realizingResource` includes the
selected number. If stock is unavailable, the order is stored as `rejected` with
`numberUnavailable` on the affected item, and no number is assigned.

A TMF679 qualification check uses the same rule in its dry run. The qualification query
continues to list offerings that require the caller to supply a resource input.

## TMF639 resource metadata (issue #549)

MSISDN and IMSI resources point to built-in, versioned specifications. Each reference
includes the stable kind ID, a display name, version `1.0` and an href to the TMF634
`/tmf-api/resourceCatalog/v5/resourceSpecification/{id}`, which serves the specification
read-only (#644; before it, an internal `GET /internal/v1/resourceSpecification/{id}`, now
removed; a write that echoes that old href is still accepted). The two definitions live in
code (`app/api/resource_inventory.py`, `SERVER_CHARACTERISTICS` declares what the server sets
on each kind) and apply to both new inventory and existing rows
([tmf-api.md](tmf-api.md#tmf634-resource-catalog-2026-12-05-606)).

On POST, a client may supply a UUID and echo its canonical relative resource href.
Without an ID the server generates one. PATCH accepts the current ID and href as
assertions and returns 422 for a mismatch. A duplicate client UUID returns 409.

On create, `name` and `value` may be omitted. An omitted name has no effect on
allocation. A resource without a value is inventory only and reports
`usageState: idle` and `allocationStatus: unavailable`. Explicit order claims reject
it, and automatic number assignment selects carrier pool records, which must have a
value. Typed SIM stock and port-in records also retain that requirement. A PATCH may
set the first value, after which it is immutable. The existing per-kind digit
checks and uniqueness key apply, and a duplicate returns 409. An explicit null for
`name` or `value` is invalid.

## Port-in (the design gate)

1. `POST /port/in {number, carrierAccountNumber, transferPin, billingZip, firstName, lastName}`
   creates the number in inventory (origin `port_in`) and a request `submitted`. The worker submits
   it with an idempotency key (request id and submission count) -> `pending` (the carrier's
   reference is kept); on a later wake-up it reads the answer: `completed`, or `rejected` with the
   carrier's code and reason. Temporary errors retry with the network backoff; after
   `network_max_attempts` the request is `rejected` (`networkUnavailable`).
2. **No temporary number in the BSS; the order completes on port completion.** The line's
   activation order claims the ported number like any inventory number. Its `activate` network
   command is **held** (not sent, not counted as an attempt) while the number is a port-in without
   a completed port request (`network_commands.due`); the existing gate keeps the order
   `inProgress` and posts nothing until the network confirms, so the line is created and charged
   when the port completes. A temporary number during the port is the carrier's own feature, not
   tracked here. `activate` carries `portedIn: true`.
3. A number whose port-in is rejected or cancelled cannot be claimed by a new order (a rejected one
   can, to wait for its resubmit); until completion only a network line can claim a ported number
   (`numberUnavailable` otherwise).
4. `POST /port/{id}/resubmit` (only `rejected`) takes the corrected data and the PIN again ->
   `submitted`, `submissions` + 1 (a new idempotency key). `POST /port/{id}/cancel` cancels an
   open port-in unless an order holds the number (409: cancel the order). Cancelling an order
   cancels its open port-in (`_network_blocks_cancel`). The carrier is not told of a cancellation by
   the stub; a real adapter should.
5. `GET /port` (filters `direction`, `state`, `number`) and `GET /port/{id}`.

## Port-out

The carrier reports a port-out request (`adapter.port_out_requests()`; the stub's
`inject_port_out`; a real carrier may push to a webhook that records the same request). Each is
recorded once by its reference and **decided in one transaction**:

- number unknown -> `numberUnknown`; no line (no current claim, or the product is not active or
  suspended, or ends) -> `lineNotActive`; the PIN is not the line's current one, or was used ->
  `pinInvalid`; it expired -> `pinExpired`.
- **valid:** the PIN is marked used, the product ends through an order (a `delete` item dated
  today, placed through the order engine with `OrderRequest.network=False`: the carrier moves the
  line itself, so **no `deactivate` is sent**), the number is released by that order and then
  **locked** (a ported-away number must never be assigned again; TMF639 shows
  `administrativeState: locked`), the request is `completed` with the order linked. If the order
  engine rejects the termination the request is `rejected` (`terminationRefused`) and nothing else
  changes.
- Either way the answer (approve, or reject with reason) goes through
  `adapter.answer_port_out(key, reference, approved, reason)` with a key derived from the request;
  until the carrier acknowledges it (`answered_at`) the worker sends it again on every tick.
- The BSS ends the line when it approves (the port date is today); the carrier's later completion
  is not modeled separately.
- The carrier's wrong Number Transfer PINs are not counted. The account PIN that guards issuing one,
  the port-out lock and the audit are in [accounts.md](accounts.md#account-security-pin-verification-locks-and-audit-issue-193-epic-182) (#193).

## Stub test values

Port-in: PIN `000000` -> rejected `pinMismatch`, billing ZIP `00000` -> `zipMismatch` (read on
the poll, so the request is `pending` first); a number ending `0001` stays pending until
`adapter().complete_port_in(number)`, ending `0002` fails temporarily on submit until
`adapter().recover(number)`. Network commands keep their own rules (MSISDN endings `0000` refused,
`0001` temporary until `recover`). `inject_port_out(reference, msisdn, pin)` queues a port-out;
`port_answers` keeps what we answered.

## Not in this slice

Carrier-side cancellation of a port-in, a webhook receiver for port-out, a separate port-out
completion date, reserving pool numbers with a hold period.

## Tests

`tests/resources/test_number_porting.py`: pool by area code in TMF639 and refusals; port-in happy path
(activation held until completion, ported number sent), rejection with reason and resubmit with
corrected data, pending until the carrier completes, temporary errors then `networkUnavailable`,
order cancellation cancelling the port, non-network offerings refused, the PIN never stored or
listed and replaced by a newer one, PIN expiry, port-out valid (product ended by an order, no
deactivate, number locked, carrier answered once) / invalid / expired / unknown / used, and an
unacknowledged answer resent with the same key.

## Numbers are attached only by an order that claims them (2026-11-25, issue #477)

A product's `realizingResource` is a TMF637 document, stored as sent (tmf-api.md, slice 9a);
for a product whose specification lists `msisdn`/`imsi` it is served from the product's claims
instead. Two paths stored a number with **no claim**: an add order for an offering whose
specification lists neither (accepted, the reference kept as a document) and a product PATCH
(the modify order's `numberNotRequired` even told the caller to "edit this product's unchecked
resource documents through product inventory", which is what the MCP agent did). The Products
list then showed the digits while the number stayed free in the inventory and the card, the
billing account list and its search, which read claims, found nothing.

- **Refused now.** A reference to a subscriber number or IMSI on a product that takes none:
  an add or modify order is rejected `numberNotRequired`, a PATCH is a 409, both with
  "add the resourceSpecification to the product specification and order the product with the
  number" (`NOT_SOLD_WITH_NUMBERS`, `app/ordering/numbers.py`). References to other resources
  stay ordinary documents. No legacy path is added (an existing product that takes no numbers
  does not get one: the human cleans the old test data).
- **Cleanup:** `python -m app.number_refs` lists every product's number reference that no claim
  of that product backs; `--apply` removes them (other documents stay) as an ordinary product
  change with its TMF637 event. Run in the app container on the VPS by the human.
- **UI:** the Products detail shows each held number as `MSISDN`/`IMSI` digits (plus the SIM's
  ICCID) linking to `/numbers?value=…&kind=…`, which Numbers now reads; the Subscriber number
  dialog shows digits, never the resource id, and a product holding a number its specification
  does not list says so instead of "does not use subscriber numbers".
- Tests: `tests/resources/test_number_refs_need_a_claim.py`, `Products.test.tsx`,
  `Numbers.test.tsx`.

## TMF639 reported resource states

The TMF639 v5 `LogicalResource_FVO` (POST) and `LogicalResource` (PATCH) schemas
validate resource state metadata. The inventory API accepts reports from authorized
clients, including attributes whose TMF descriptions reserve writes to the
reporting system in the underlying management model.

| Field | Owner | Stored value |
|---|---|---|
| `alarmStatus` | Inventory client | Array of TMF639 alarm enums, including an empty array |
| `availabilityStatus` | Inventory client | TMF639 availability enum |
| `controlStatus` | Inventory client | TMF639 control enum |
| `lifecycleState` | Inventory client | TMF639 lifecycle enum |
| `operationalState` | Inventory client | TMF639 operational enum |
| `proceduralStatus` | Inventory client | TMF639 procedural enum |
| `unknownStatus` | Inventory client | Boolean, including `false` |

These optional fields use the existing `subscriber_number.attrs` object. An absent
or null field on POST is unset. PATCH replaces a supplied value as a whole,
preserves omitted fields and clears fields supplied as merge-patch null or removed
by JSON Patch. Reads omit unset fields, including for previously created records.
Values outside the pinned schemas give 422. Changes emit
`ResourceAttributeValueChangeEvent` through the existing outbox.

The fields describe reported inventory state. The order lifecycle owns number
assignments. The server derives `usageState` and `allocationStatus` from assignment
dates and quarantine rules. The existing administrative lock and SIM lifecycle
continue to govern availability and provisioning.

# Event notifications: TMF hubs, events, delivery (2026-10-17)

The approved plan of 2026-10-17 (three slices, all 17 `/hub` operations, real delivery).
The specs' `/listener/*` operations are the client's side - what a subscriber
implements to receive events - so they stay out of the coverage count's reach by
design: this service creates hubs and sends to them, it never listens. Coverage after
slice 1: 122/129 operations of the vendored specs (94.6%); the seven left are excluded
by decision (TMF637 product writes, billingCycleSpecification writes, PATCH productOrder).

## Slice 1: hubs (subscriptions)

- **Operations:** `POST /hub` and `DELETE /hub/{id}` in all eight APIs, `GET /hub/{id}`
  in TMF629 (the only spec that has it). 201 with the hub; TMF676 is v4, so its hub is an
  `EventSubscription` (`id`, `callback`, `query`; no `href`, no `@type`, no Location),
  the others a v5 `Hub` with `href` and Location. DELETE: 204, no query parameters (400).
  Handlers are written out per API (`create_hub_<api>`, `delete_hub_<api>`,
  `get_hub_customer`; `app/api/hub.py`) - the function name is the operationId and the
  MCP tool name, and must be unique.
- **Storage:** migration `0017`, `event_subscription` - one table for every API's hubs
  (`api`), `callback`, `query` as sent, `event_types` parsed from it, `subscribed_at`
  (clock), `deleted_at`. DELETE marks it deleted (kept for slice 3's deliveries); a
  deleted hub, or another API's, is a 404 - a hub id belongs to the API that made it.
- **Query:** only `eventType=A` or `eventType=A,B`, each a listener event of the hub's
  own API (`app/events/types.py`, checked against `spec/` by a test), no duplicates.
  Anything else is a 400 naming the supported form. No query: every event of the API.
  Names we never emit (InformationRequired, JeopardyAlert, Milestone, ProductBatch,
  ErrorMessage, billingCycleSpecification changes) are valid but receive nothing.
- **Callbacks** (`app/events/callbacks.py`): an absolute http(s) URL without
  credentials or fragment (422 otherwise). **Outside `APP_ENV` dev and test** - and the
  VPS runs `staging` - it must be `https` and its host must resolve only to public
  addresses: `ipaddress.is_global`, not multicast, IPv4-mapped IPv6 unwrapped first. So
  no loopback, RFC 1918, Docker networks, link-local and cloud metadata
  (169.254.169.254), CGNAT (100.64/10), ULA, unspecified. The service shares the host
  with a VPN server and the `shared` network with other services; a callback is an
  outbound request on behalf of whoever created the hub. Checked on POST (422) and,
  in slice 3, again before every delivery.
- **MCP:** 17 tools; creating and deleting hubs needs the write scope, `get_hub_customer`
  is read.
- Tests: `tests/tmf/test_api_hub.py`. Negative proofs, each reverted: without the
  `is_global` check, all twelve private/special address cases and the staging API test
  fail; without the `api` filter in `hubs.get_live`, another API deletes a hub that is
  not its own.

## Slice 2: events (the outbox)

- **Storage:** migration `0018`: `event` (api, event type, resource, resource id,
  `occurred_at` from the clock, `payload` jsonb exactly as sent, `seq` identity for the
  order within a transaction) and `event_delivery` (one per event and subscription:
  `pending`/`delivered`/`failed`/`dropped`, attempts, `next_attempt_at`, last error).
  **Transactional:** a write stores its events in its own transaction
  (`app/events/emit.py`), so an event exists exactly when the change committed. **Only
  when wanted:** with no live hub wanting the event type nothing is stored, and the body
  is not even built (`emit.before` / lazy builders) - a write nobody listens to costs one
  small query.
  **Since #731 (2026-12-24) this holds only for the worker's changes:** a change made in a
  request is stored whether or not a hub wants it ([Attribution](#attribution-2026-12-24-731)).
- **Fan-out at write time:** one delivery per live hub of the API that wants the type; a
  hub created later never receives older events. DELETE /hub drops its pending ones.
- **Envelope:** v5 `Event`: `id` = `eventId`, `eventTime` = `timeOccurred`,
  `eventType`, `event: {<resource>: body}`, `@type` = the event type. TMF676 and TMF654 (v4):
  `eventId`, `eventTime`, `eventType`, `event`. The body is the resource as the API
  answers it (a Delete: as it was just before). Stored with `tmfjson` and sent as the
  stored JSON text, so money stays an exact number (never a float).
- **What emits what:**
  - every TMF POST: `<Resource>CreateEvent`; every DELETE: `DeleteEvent`;
  - every PATCH compares the body before and after: the state attribute changed
    (`lifecycleStatus`, `status`, `state`) gives a `StateChangeEvent`, any other
    attribute (lastUpdate aside) an `AttributeValueChangeEvent` - both, or none for a
    no-op PATCH;
  - orders: one `ProductOrderCreateEvent` with the final state (processing is
    synchronous), a `ProductCreateEvent` per add item, a `ProductStateChangeEvent` per
    delete item; a cancellation: `CancelProductOrderCreateEvent`,
    `ProductOrderStateChangeEvent`, and its products' StateChange; DELETE of a rejected
    order: `ProductOrderDeleteEvent`;
  - bills: `CustomerBillCreateEvent` once a bill is issued (its `new -> validated ->
    sent` steps are internal and emit nothing - `record_bill_state(notify=False)`),
    then a `CustomerBillStateChangeEvent` for every state change after that
    (settlement by payments, runs, refunds; hold/release);
  - the worker: `ProductStateChangeEvent` for every status flip, and
    `CustomerBillOnDemandStateChangeEvent` when it finishes a request;
  - the internal price change (`POST /internal/v1/productOffering/{id}/priceChange`,
    since #905, 2026-12-28): in its transaction a
    `ProductOfferingPriceAttributeValueChangeEvent` for the ended price, a
    `ProductOfferingPriceCreateEvent` for the successor and a
    `ProductOfferingAttributeValueChangeEvent` for the offering, because its
    `productOfferingPrice` list changed, as a PATCH of that list emits. It emitted nothing
    before, as it is not a TMF write; but it changes TMF620 resources, so a hub's copy of
    the catalog went stale and "who repriced this?" had no answer. **TMF620 hubs now receive
    these three for every price change.** They are sent when the change is made, not when
    the new price starts: `validFor` says when that is;
  - **not emitted:** the specs' InformationRequired, JeopardyAlert, Milestone,
    ProductBatch, ErrorMessage and billingCycleSpecification StateChange events
    (billingCycleSpecification Create, AttributeValueChange and Delete are emitted since
    its writes exist, 2026-10-17); the entries an
    importJob creates (only its `ImportJobCreateEvent`); a billing account's
    `accountBalance` moving because of charges or payments (not a change of the account).
- **Imports:** `app/events` never imports `app.api` at module level - the API modules
  import it, and importing the package loads all of them (a circular import otherwise).
- Tests: `tests/tmf/test_events.py` - every stored payload is validated against its
  listener's request schema in `spec/`. Negative proofs, each reverted: without the state
  comparison a customer's status change arrives as an AttributeValueChange; without
  `notify=False` an issued bill's first event is a StateChange of an internal step.

## Slice 3: delivery (the worker)

- **Step 6 of every wake-up** (`app/worker/loop.py`): `deliver.process` sends due
  deliveries, each in its own short transaction holding its row (`FOR UPDATE SKIP
  LOCKED`), until none is due or `DELIVERY_BUDGET` (20 s, measured on the worker's clock)
  has passed - not a fixed count (#603, 2026-12-04: 50 per wake-up held a burst of a few
  hundred changes back for minutes). The budget is checked before each send, so the
  steps after it still run every minute; a slow callback (5 s timeout) costs at most
  four sends of a wake-up, and the rest stay due, untried. **Fair across hubs:** each
  round takes the oldest due delivery of every hub in turn (oldest first across hubs;
  `repo.due(skip_hubs=...)` leaves out the hubs already served in the round), so one
  subscriber's backlog never delays another's events. Not done: waking the worker on a
  new event (`LISTEN/NOTIFY`) - the one-minute wake-up stays. Old deliveries and events are deleted by the worker's
  housekeeping since #282 (2026-11-11): a delivery 30 days after it finished, an event
  13 months after it happened (#731; 90 days once no delivery referred to it before)
  ([data-model.md](data-model.md#retention-2026-11-11-282)).
- **The POST** (`app/events/deliver.py`, standard library only - no new dependency):
  the stored JSON, `Content-Type: application/json`, `User-Agent: bss-events/1`, 5 s
  timeout, redirects never followed. 2xx: delivered. Anything else - a status, a timeout,
  a refused connection - is retried after 1 min, 5 min, 30 min, 2 h and 12 h; the sixth
  failure makes it `failed` (last error kept, 1000 characters).
- **Outside dev and test the callback is checked again just before the POST** and the
  TCP connection goes to the checked address (`_PinnedHTTPSConnection`; SNI and the
  certificate are still verified for the host name). So a host that resolves to a
  private address by the time of the send - DNS rebinding - is refused and retried,
  never connected to.
- **New traffic:** on the VPS this means outbound HTTPS from the worker container to the
  hubs' callbacks (none until somebody creates a hub). No inbound port changes.
- Tests: `tests/worker/test_event_delivery.py` (a local listener on a thread). Negative proofs,
  each reverted: connecting to the host name instead of the checked address, and
  skipping the check before the send, each fail their test. The burst, fairness and budget
  tests (300 deliveries in one wake-up; another hub's newer event among the first 20
  sends; a timing-out callback stopped at four) fail on the old 50-per-wake-up loop.

## TMF638 service events (2026-12-04, issue #595)

TMF638 `POST /hub` and `DELETE /hub/{id}` (v5 `Hub`, no `GET /hub/{id}`: the spec has
none) join the shared hubs (`create_hub_service`, `delete_hub_service`), so TMF638 hubs are
on the Integrations screen, in MCP and in the operator list. Services stay read-only:
lifecycle commands remain product orders ([network.md](network.md#mobile-line-service-inventory-issue-432)).

- **Only a confirmation emits.** The derived service changes when the network confirms a
  command, so `app/worker/network.py` emits in the transaction that marks the command
  `confirmed` (holding its row, after the state check that makes a confirmation happen
  once): `emit.service_before` before the confirmation, `emit.service` after it and after
  what the confirmation applies there (the activated SIM, the new E911 address).
- **What:** a confirmed `activate` is a `ServiceCreateEvent` (the service as GET answers
  it, `active`): before it the line exists only as an accepted order, and its `designed`
  state is not announced. Every other confirmed command (`suspend`, `restore`,
  `deactivate`, `change_profile` of any purpose, `swap_sim`, `update_e911`) compares the
  service before and after: the `state` differing gives a `ServiceStateChangeEvent`, any
  other attribute an `AttributeValueChangeEvent` (profile, MSISDN/IMSI/ICCID, E911 address
  and pool characteristics, supporting resources), both or none. `startDate` and `endDate`
  only follow the state.
- **Nothing for:** a refused command (it changes nothing on the network; a refused
  activation's service turns `terminated` with the aborted product, whose
  ProductStateChangeEvent already tells it), a temporary error, an exhausted or cancelled
  command. A retried command is confirmed once, so it emits once. `ServiceDeleteEvent` (a
  service is never deleted) and `ServiceOperatingStatusChangeEvent` (no `operatingStatus`)
  are valid hub names that receive nothing.
- Tests: `tests/resources/test_service_events.py` (payloads validated against the listener
  schemas, delivery to a local listener).

## TMF644 privacy events (2026-12-04, issue #600)

TMF644 `POST /hub` and `DELETE /hub/{id}` (v5 `Hub`; the spec has no `GET /hub/{id}`) join
the shared hubs (`create_hub_privacy`, `delete_hub_privacy`), so TMF644 hubs are on the
Integrations screen, in MCP and in the operator list. The only write is recording a
marketing consent agreement
([notifications.md](notifications.md#tmf644-marketing-consent-issue-434)), so every event
comes from `create_privacy_agreement`, in its transaction, from facts it stores:

- **The new agreement:** `PartyPrivacyAgreementCreateEvent` (the agreement as GET answers
  it, its period open).
- **The agreement it supersedes** (the customer's latest on the same purpose): its
  `agreementPeriod` gains the `endDateTime` derived from the new row, so it is a
  `PartyPrivacyAgreementAttributeValueChangeEvent` with that body. Recording the same
  choice again still supersedes it.
- **The profile:** the customer's first decision is a `PartyPrivacyProfileCreateEvent`;
  later ones compare the profile before and after, so a changed choice or a newly recorded
  purpose is a `PartyPrivacyProfileAttributeValueChangeEvent` and a repeated choice sends
  none.
- **Never sent** (valid hub names): Delete (agreements are append-only and a customer with
  consent rows cannot be deleted), StatusChange (no agreement or profile `status` is
  returned), and every `PartyPrivacyProfileSpecification` event (the specification is
  built in and never changes).
- Retries are the shared delivery's: an event is stored once with its deliveries, and a
  failed delivery resends the same payload and event id. Tests:
  `tests/care/test_privacy_events.py` (payloads validated against the listener schemas,
  delivery and a retry to a local listener).

## TMF669 party role events (2026-12-05, issue #640)

TMF669 `POST /hub` and `DELETE /hub/{id}` (v5 `Hub`; the spec has no `GET /hub/{id}`) join
the shared hubs (`create_hub_party_role`, `delete_hub_party_role`), so TMF669 hubs are on the
Integrations screen, in MCP and in the operator list. Party roles and their specifications
are records written only through the TMF669 API
([tmf-api.md](tmf-api.md#tmf669-party-roles-and-tmf672-permissions-2026-12-05-604)), so
every event comes from those handlers, in the writing transaction, with the body GET answers:

- **Create:** `PartyRoleCreateEvent`, `PartyRoleSpecificationCreateEvent`.
- **PATCH** compares the body before and after, as every CRUD resource does
  (`emit.changed`): the state attribute differing is a StateChange (a role's `status`, a
  specification's `lifecycleStatus`, as the issue names; the specification's free-text
  `status` is an ordinary attribute), any other attribute an AttributeValueChange, both
  when both changed, none when nothing did (`lastUpdate` alone is not a change).
- **Delete:** `PartyRoleDeleteEvent`, `PartyRoleSpecificationDeleteEvent`, with the body just
  before the delete. A specification still referred to is a 409 and sends nothing.
- **Derived names do not emit:** a role renders its party's and specification's current name;
  renaming either changes what a role GET answers but is not a write of the role, so it sends
  no `PartyRole` event (the party's or specification's own event says it).
- A refused write (400, 404, 409, 422) rolls back and sends nothing. Tests:
  `tests/tmf/test_party_role_events.py` (payloads validated against the listener schemas,
  delivery to a local listener).

## Operator list of hubs (slice 23)

TMF has no hub list, so operators get `GET /internal/v1/eventSubscription` (ours, read only, live
hubs with their last delivery and failed count). Create and delete stay on each API's `/hub`. See
[frontend.md](frontend.md#slice-23-event-subscriptions-hubs-and-system-panel-2026-10-26).

## Attribution (2026-12-24, #731)

"Who refunded, repriced or changed this?" is answered from the database for 13 months, not
from request logs that rotate away within days (compose.prod.yaml keeps 3 x 10 MB of JSON
log per service). The plan on the issue was approved by the human on 2026-12-24.

- **Columns** (migration 0122): `event.operator` and `event.request_id`, both nullable
  (rows from before have neither). `app/events/emit.py` fills them from
  `logsetup.attribution()`: in a request the `operator` app.auth put on the request state
  (the signed-in user, the MCP principal, `selfcare`) and the X-Request-Id the request log
  line carries; in the worker `worker` and the wake-up's id (`wake-xxxxxxxx`; the pool's
  billing workers have no wake-up id, so theirs is NULL). `RequestLogMiddleware` puts the
  request's state dict in a contextvar (`logsetup.request_state`); app.auth writes the
  operator into that same dict later, so no route passes anything.
- **A request's change is always stored (decided in implementation).** The plan assumed
  every TMF write already stores an event; it did not - an event was stored only when a
  live hub wanted it, so with no hub (the usual case) nothing was recorded. Now
  `emit.wanted` answers "all of them" inside a request: the body is built (and, for a
  PATCH, the body before it, `emit.before`) and the event stored with no deliveries when
  no hub wants it. The worker's changes (billing-run bills, product flips, network
  confirmations, on-demand bills) stay stored only when a hub wants them: the worker is
  their only author, their history is already kept by their own tables
  (`customer_bill_state_change`, `product_status_change`, `network_command`), and building a
  body per account would slow the billing run, which must bill 100k accounts in the night
  window. Cost for a request: one GET's work more for the body (two for a PATCH) and one
  insert, in the write's transaction.
- **Retention:** 13 months by `occurred_at` (`EVENT_MONTHS`), like notifications, whether
  or not a finished delivery still refers to the event (it goes with it, `ON DELETE
  CASCADE`; none is normally left that long, as deliveries go 30 days after they finish).
  Only a pending delivery keeps its event: a pending delivery is never touched.
  `occurred_at` rather than the plan's `created_at` because it is the application clock
  (the business time of the change, what tests and a fake clock control) and is indexed.
- **Reading it:** `GET /internal/v1/changes?resource=<name>&id=<id>` (admin or service
  principal, like the System screens; MCP `list_changes`) lists one resource's changes
  newest first: event type, `occurredAt`, `operator`, `requestId`. The payload stays out
  of the list. Served by `event_resource_idx (resource, resource_id, occurred_at DESC,
  seq)`. The admin UI's *History* panel shows it on
  the cards ([frontend.md](frontend.md#history-panel-2026-12-27-issue-870)).
- **Size at 13 months on the 100k dataset (estimate, not a 13-month run):** a stored event
  measured 0.7-1.8 KB (individual 0.7, customer 0.9, payment 1.1, product order and
  product 1.6, billing account 1.8; mean 1.3 KB per row), about 1.5 KB with its four
  indexes. Assuming three request-made events per subscriber a month (a payment or top-up
  through the API with its bill state change, and one care change), 100k subscribers make
  300k events a month, 3.9M rows in 13 months: about **6 GB**, beside the 4.6 GB the
  100k database holds with three days of usage. Each further request-made change per
  subscriber a month adds about 2 GB. If that is too much, a later change can store an
  audit-only event (no hub) without its payload.
- **Privacy:** event payloads carry customer data as the API returns it, now for 13
  months; the resources themselves are kept forever, and there is no erasure feature
  that the events would undo.
- Tests: `tests/tmf/test_event_attribution.py` (a PATCH by `alice` with its X-Request-Id;
  the changes list and its 400s; worker events with `worker` and the wake-up id; a worker
  change no hub wants stays unstored; `python -m app.worker` names itself), and the
  13-month rule in `tests/worker/test_housekeeping.py` and
  `tests/worker/test_event_delivery.py`. Negative proofs, each reverted:
  without the emit change the first four fail; with the 90-day rule the housekeeping test
  fails (an event 13 months minus a day old without deliveries is deleted).
  `tests/builders/tmf/events.py` `stored()` now reads only events with a delivery - what
  hubs receive - since requests also store attribution-only events.

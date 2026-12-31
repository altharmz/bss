# Network provisioning (issue #183, epic #182)

Every order item that changes a line sends the matching command to the network through an
adapter, and the item completes only when the network confirms (prepaid lines since #183,
postpaid lines since #733: [below](#postpaid-lines-2026-12-29-issue-733)). The network is
a placeholder today: `BSS_NETWORK_ADAPTER=stub` (default; an unknown value fails startup,
`app/config.py`), or `tmf641`, a TMF641 service ordering client
([below](#tmf641-client-adapter-2026-12-23-issue-661)). The interface, the stub and the
client are in `app/integrations/network/`; a real T-Mobile integration is a later issue and
keeps this contract.

## What is a line

An offering is a **network line** when its product specification declares network profile
characteristics. Items on other offerings send nothing and behave as before. Existing
products get no command on deploy; only new order items are sent.

## Network profile (no new table)

Held as TMF620 characteristics (`app/network/profile.py`), edited in the catalog:
`productSpecCharacteristic` entries named `dataAllowanceMb`, `dataCapMb`, `throttleKbps`,
`voiceMinutes`, `smsCount` (integers of zero or more) and the flags `hotspot`,
`international`, `voicemail`, `wifiCalling` (0 or 1: the vendored TMF620 schema does not
validate boolean values; `wifiCalling` since #201, [below](#e911-address-issue-201)). The values listed are what offerings may use, the default first. Profile values may
be **narrowed per offering** with a `prodSpecCharValueUse` entry of the same name holding
one of the specification's values; the command takes the offering's **effective** values
(default, narrowed). Both writes are validated (400). The profile is copied into the command
at acceptance and sent unchanged: a later catalog edit never alters a command already made.
T-Mobile enforces caps and throttling; the BSS only sends the profile.

**Roaming and international (issue #200):** the flag `roaming` (the line may roam outside the
US) and the allowances `roamingDataMb`, `roamingMinutes`, `roamingSmsCount` (while roaming) and
`internationalMinutes` (calls from the US to non-US numbers), integers of zero or more.
`profile.combine` adds them up and switches the flags on, like the others. T-Mobile blocks or
bills usage beyond the profile; the BSS sends only the profile.

## Commands

`network_command` (migration 0052): one per order item, `id` = idempotency key
(uuid5 of the item and the kind). Since #200 (migration 0084) an add-on pass item can also
have one `purpose = passEnd` command: the change_profile on the day the pass ends before its
plan period ([prepaid.md](prepaid.md#roaming-and-international-passes-2026-11-16-issue-200)). Kinds: add -> `activate`, suspend -> `suspend`, resume ->
`restore`, terminate -> `deactivate`, offering change -> `change_profile` (the new
offering's profile), IMSI change -> `swap_sim` ([sim.md](sim.md)), a new E911 address on a Wi-Fi
calling line -> `update_e911` ([below](#e911-address-issue-201)). A number-only modify sends none. Each is due on the order's date. The
worker (`app/worker/network.py`, called first in every prepaid dispatch) sends the due ones;
the request (line identifiers MSISDN/IMSI/ICCID from the product's number claims, the
profile, a TMF641-shaped `serviceOrderItem`: add / modify / delete) is built once and
retained; every retry resends it unchanged. Outbound shape follows TMF641 Service Order;
no public API is added ([below](#tmf641-as-a-test-oracle-2026-12-04-issue-592)).

## TMF641 as a test oracle (2026-12-04, issue #592)

TMF641 Service Ordering **v4.2.0** (the latest release, no v5) is vendored in `spec/` for
validation only: no route serves it and `docs/api` does not list it (`tests/contract.py`
`ORACLE_SPEC_FILES`). `tests/resources/test_network_tmf641.py` builds the request of every
command kind and purpose through `line_request` and checks its `serviceOrderItem` against
`ServiceOrderItem`, also refusing any attribute the schema does not declare; a kind or
purpose the database allows without a case fails the test. The check found two gaps, fixed
in the builder (`service_order_item`): the item has the required `id` (`"1"`, the one item of
its order) and `service.state` is left out when a command sets none (`change_profile`,
`update_e911`) instead of `null`, which `ServiceStateType` refuses. Requests already retained
keep their old shape: they are resent unchanged. The other request fields (`msisdn`,
`profile`, ...) are the adapter's envelope, not TMF641. TMF640 stays unvendored.

The BSS consumes TMF641 from the network partner and does not serve it (#607,
[tmf-api.md](tmf-api.md#tmf641-service-ordering-boundary-2026-12-06-607)): asynchronous
answers are #660 ([below](#asynchronous-answers-2026-12-07-issue-660)), the TMF641 client
adapter #661 ([below](#tmf641-client-adapter-2026-12-23-issue-661)), which also reads the
vendored spec at run time to check the order it sends.

## Answers

- **Confirmed**: the command is `confirmed`.
- **Accepted** (the network finishes later): the command is `acknowledged` and is polled,
  never sent again, until the network says `completed` (confirmed) or `failed` (refused);
  [below](#asynchronous-answers-2026-12-07-issue-660).
- **Temporary error** (transport, unknown outcome): the worker retries with backoff
  (1, 5, 15, 60 minutes), the item stays `inProgress`. After `network_max_attempts` (5)
  the command is `exhausted`: nothing is sent automatically; the internal
  `POST /internal/v1/network/command/{id}/retry` (409 in any other state) returns it to
  `pending` with the same key and request.
- **Refusal** is final: no retry, the fix is a new order. The item and the order become
  `failed` with a `networkRefused` error (the network's reason, its code in `message`);
  a refused activation leaves the product `aborted`.

## Gating (how the order waits)

The order keeps its `order` prepaid command; the worker posts it only when every network
command of the order is confirmed (`gate`). An `acknowledged` command is not confirmed, so its order waits like
one not sent yet. Status changes of lines always go through the
dated-command path (`schedule_statuses`), even when dated today, so they wait too.
Terminations are applied at acceptance as before but credits are posted only after the
confirmation. An offering change at a renewal on a line no longer completes at once: a
`profile_changes` order command, due on the renewal date, completes the items after
`change_profile` is confirmed, and the renewal does not apply the retained change before
that answer (`_renewal_blocked`).

## Refusal leaves the product as before the order

Nothing is posted before the confirmation, so a refusal only undoes acceptance
(`refuse_order`, in the command's transaction): the hold is released and the number claim
cancelled; **suspend / restore** drop the retained status change; **change_profile** drops
the retained offering change (and releases its hold); **deactivate** restores the product
(no termination date, status and number release back) so billing is never ended; a refused
**activate** ends the product at its start date (`aborted`, zero billable days) with no
funded interval, charge or bill to reverse. The dated start is kept: the ordered date, never
the confirmation date, is the product start, and billing follows dates.

## Asynchronous states (issue #426, 2026-11-28)

Decided following TMF under the standing delegation.

- **Product `aborted`** (TMF637: provisioning failed) when the network refuses an
  activation, with a ProductStateChangeEvent. `cancelled` stays for a withdrawal
  (cancelProductOrder). Billing excludes both (data-model.md); the UI labels it Aborted.
  The vendored spec spells the value `'aborted '`; the service sends `aborted`, and the
  contract checker compares enum values after `strip()` as the enum lock does
  (spec/README.md).
- **`pendingActive`**: a prepaid line from acceptance until the network confirms its
  activation, then `active` with a ProductStateChangeEvent; the order's `inProgress ->
  completed` or `-> failed` raises a ProductOrderStateChangeEvent.
- **No `partial`**: a multi-line order stays all or nothing, and one refused line fails
  every item and the order. A purchase is reserved by one hold and posted by one prepaid
  command for the whole order (prepaid.md), and the lines were ordered together; letting
  the confirmed lines go live would split the hold and the posting per line and leave the
  customer with half of what they asked for. TMF622 allows but does not require
  `partial`. The refused line's item carries the `networkRefused` error; the fix is a new
  order.

## Postpaid lines (2026-12-29, issue #733)

Until #733 postpaid orders sent nothing: a postpaid line was never activated, and dunning
suspended it in the BSS only. The human decided to suspend for real, for new lines only.

- **What is sent:** the commands a prepaid order sends, with the same worker, retries, backoff,
  operator Retry and late answers.
- **New lines only, no backfill.** Every new line is activated. A change or an end sends a
  command only when the network confirmed the line's activation (`network_commands.activated`);
  an older line gets none and its orders complete at once, as before. The UI marks such a line
  *Not on the network* (`onNetwork: false` in the account's product list).
- **How the order waits.** There is no prepaid command: the TMF622 order stays `inProgress`
  with everything recorded and nothing in effect (a new line is `pendingActive`, a status
  change not applied, an offering change not announced, a new SIM `reserved`). After the
  network pass of each wake-up, `app/worker/postpaid.py` settles the orders the network has
  answered: all confirmed, everything takes effect and the order completes; one refused,
  everything is undone and the order fails (`networkRefused`). An order is all or nothing.
  Settling has its own transaction, after the answers are stored: it locks the order first, as
  a cancellation does, so the two never wait for each other.
- **Dated orders** wait for their date and settle that day; they completed at once before.
- **Billing holds by itself.** A run sees a product, its end or its offering change only once
  the order that made it completed ([billing-core.md](billing-core.md)), so there is no new
  billing rule: an unconfirmed line is not charged, a refused one never is, and after a late
  confirmation the next run bills from the ordered date. Charges continue while suspended.
- **One open order per product:** another change or end is rejected (`networkOrderOpen`) until
  the network has answered or the open order is cancelled.
- **Cancellation:** possible until the network accepted a command of the order; it undoes the
  same things as a refusal. Afterwards 409: place a new order to change it back.
- **Wi-Fi calling is sent as off (safety).** It needs an E911 address, and only prepaid lines
  record one ([below](#e911-address-issue-201)); without it an emergency call over Wi-Fi would
  carry no location. Add-ons and devices also stay prepaid-only.
- **Index:** `product_order_in_progress_idx` (migration 0123, partial) finds the open orders.

## Cancellation

`cancelProductOrder` cancels the order's unsent network commands (`cancelled`); an order
whose command the network already confirmed or accepted (`acknowledged`, or `exhausted`
waiting for its final answer: #660), or an offering change waiting for its
`change_profile`, is refused (409).

## Stub test values

The line's MSISDN ending `0000`: refused. Ending `0001`: temporary error until
`adapter().recover(msisdn)`. `adapter().refuse_kinds` refuses a command kind for every line.
A command carrying an E911 address with postcode `00911` (also `00911-xxxx`): refused
`e911AddressInvalid`. Delayed answers (#660, opt-in; every other line is answered at once):
ending `0003`, the command is `acknowledged` (reference `SO-<key>`), the first status
question answers `inProgress` and the second `completed`; ending `0004`, the same but
`failed` (`stubFailed`).
The stub answers a repeated key with the first answer.

## Asynchronous answers (2026-12-07, issue #660)

Decided on #607 under the human's delegation
([tmf-api.md](tmf-api.md#tmf641-service-ordering-boundary-2026-12-06-607)), following the
port-in pattern (`submit_port_in`, `port_in_status`). Migration `0110`.

- **Interface.** `send(key, command, request)` returns a `CommandStatus`: `completed`, or an
  open TMF641 `ServiceOrderStateType` (`acknowledged`, `pending`, `held`, `inProgress`, or a
  cancellation state) with the network's `reference`. `command_status(key, reference)` answers
  `completed`, `failed` (with `code` and `reason`) or an open state; an adapter maps the
  provider's other final states (`rejected`, `cancelled`, `partial`) to `failed`.
  `NetworkRefused` and `NetworkTemporary` keep their meaning on both calls. An answer outside
  the contract (an unknown state, or accepted without a reference) is an unknown outcome:
  retried like a temporary error.
- **State.** `network_command.state` gains `acknowledged` (sent, accepted, not final), with
  `provider_reference`, `provider_state` (the last state the network reported) and
  `acknowledged_at`. Existing rows and states are unchanged.
- **Worker.** Each wake-up first asks the state of every `acknowledged` command not backing off
  (`poll_accepted`), then makes and sends the due ones. A final answer runs exactly the path of
  an answer to a send: confirmation (SIM activation, E911 address, TMF638 events; the order's
  gate then posts, `pendingActive` -> `active`) or refusal (`refuse_order`, `networkRefused`
  with the network's code). An open answer is recorded and changes nothing (`held` and
  `pending` too). A temporary error while asking backs off as for a send (same attempts
  count and `network_max_attempts`) and never resends the request. A command still open
  `network_answer_timeout_hours` (default 24) after acceptance is `exhausted`; the operator
  retry then returns it to `acknowledged` with the same key and reference (the timeout starts
  over) instead of resending it.
- **Cancellation and refusal of siblings.** An accepted command (`acknowledged`, or `exhausted`
  with a reference) is never cancelled: `cancelProductOrder` refuses the order (409; TMF641
  `cancelServiceOrder` is a later decision), and when another command of the order is refused
  the accepted one is still polled and its answer recorded, as a sibling confirmed before the
  refusal is today.
- **Usage bars** (`usage_bar`, [usage.md](usage.md#barring)) are not polled: an accepted bar
  counts as sent and a `failed` answer as a refusal.
- **Read.** The internal API, MCP and the admin UI show `acknowledged`, `providerReference`,
  `providerState` and `acknowledgedAt`; `state=acknowledged` filters the list.

## TMF641 client adapter (2026-12-23, issue #661)

Decided on #607 under the human's delegation
([tmf-api.md](tmf-api.md#tmf641-service-ordering-boundary-2026-12-06-607)); the details below
under the same delegation. `app/integrations/network/tmf641.py`, `BSS_NETWORK_ADAPTER=tmf641`
([operations.md](../operations.md#network-adapter)). No migration.

- **The order sent.** `send` posts a TMF641 v4.2.0 `ServiceOrder_Create`: `externalId` = the
  command key, `requestedStartDate` = the command's due date at 00:00 in `BILLING_TZ` (sent in
  UTC), `serviceOrderItem` = the retained item. The item's `serviceCharacteristic` already
  holds the profile, the E911 address and the pool; the adapter adds the line identifiers the
  `mobileLine` specification declares (`msisdn`, `imsi`, `iccid`; a `swap_sim` names the SIM
  the line moves to, as the service will be). The envelope (`msisdn`, `profile`, `simType`,
  `portedIn`, ...) is not sent, nor `relatedParty`. `simType` and `portedIn` stay out until
  the partner's documents say it needs them: TMF633 does not declare them.
- **Due date in the request.** `line_request` adds `dueDate` to the retained request, so the
  adapter keeps the `send(key, command, request)` contract; a request retained before #661
  has none and is sent without `requestedStartDate` (optional in TMF641). Usage bars have no
  due date.
- **Validated before sending** against the vendored `ServiceOrder_Create` with
  `app/api/specschema.py` (TMF641 joins its spec list; still no route serves it). A body that
  does not conform is a BSS bug: nothing is sent and the worker records it as an unknown
  outcome (retried, then `exhausted` with the problems as `lastError`).
- **Idempotency.** TMF641 has no key and the adapter cannot tell a first send from a resend
  after a lost answer (the attempt count is not part of the contract), so **every** send first
  asks `GET /serviceOrder?externalId=<key>` and adopts an order found; only orders whose
  `externalId` matches count (a provider may ignore the filter). One extra read per command
  buys never posting twice.
- **States.** `completed` confirmed; `failed`, `rejected` and a 400 or 422 answer to the POST
  refused with the code of the first `errorMessage` (of the `Error` body for the POST), else
  `networkRefused`; `cancelled` and `partial` refused with the state as the code; the open
  states stay open. A transport error, a timeout, a 5xx, any other status, an answer that is
  not JSON or not a service order (no `id`, an unknown state) is `NetworkTemporary`.
  `command_status` reads `GET /serviceOrder/{id}`; the `ServiceOrderStateChangeEvent`
  listener comes only if the partner pushes.
- **Credentials.** `BSS_TMF641_URL` (the API root, https outside dev and test, checked at
  startup), `BSS_TMF641_TOKEN` (a bearer token, the common TMF Open API scheme; empty sends
  none) and `BSS_TMF641_TIMEOUT` (seconds, default 10). Set by name only in `.env.example`;
  compose passes none of them: enabling the adapter is the human's (#203).
- **Service ordering only.** The other operations of the interface are not TMF641: numbers,
  porting, eSIM profiles and the device check raise `NetworkTemporary` (the device is then
  recorded `unknown`), the usage and port-out feeds are empty. A partner that offers them
  gets an adapter for them when its interface is known.
- **Tests.** `tests/resources/test_network_tmf641_adapter.py` runs the adapter against a fake
  TMF641 provider on a local thread (`tests/builders/resources/tmf641_provider.py`) that
  validates every body it gets and every order it answers against the vendored schema;
  `tests/resources/test_network_tmf641.py` checks the whole order of every command kind and
  purpose.

## Device (issue #194)

Activation records the device and refuses one that does not work on the network. Design
approved by the human's standing delegation (decided following TMF). The UI is issue #225
([frontend.md](frontend.md#device-ui-2026-11-14-issue-225)).

- **IMEI** = 15 digits with a Luhn check digit (`app/network/device.py`). An invalid value is a
  422 at the API (`invalidImei` in the order engine). It is **optional**: orders without one behave
  as before; a device is accepted only on a prepaid network line (`deviceNotApplicable`).
- **TMF637 mapping.** The IMEI is a `productCharacteristic` named `imei` (`StringCharacteristic`).
  Orders alone write it: an **add** item carries it next to `simType`; a **device change** is a
  `modify` item whose only content is the `imei` characteristic (no offering, status or
  realizingResource, `deviceChangeAlone`; migration 0063 widens the item check constraint for it).
  It completes at acceptance, sends no network command and ignores the requested start date. The
  product shows the current `imei`, `deviceCompatibility` (`compatible` | `unknown`) and, for a
  warning, `deviceReasons`: derived from `product_device`, never from what an order sent.
- **History.** `product_device` (migration 0063): one row per device a line has had (IMEI,
  compatibility, reasons, `checked_at`, `started_at`, `ended_at`, the order items that recorded and
  ended it). One open row per product (unique partial index); a change closes the open row and
  inserts the next, so the old device is kept. `GET /internal/v1/device?product.id=` lists it
  (newest first); also the MCP tool `list_devices`.
- **Network adapter** `check_device(imei) -> DeviceCheck(result, reasons)` on the interface:
  `compatible`, `incompatible` or `unknown`, with reasons (bands, lock, VoLTE). It is a read-only
  question asked while the order is validated (not a durable command: nothing changes outside the
  BSS). `NetworkTemporary` counts as `unknown`. **Incompatible** rejects the order with
  `deviceIncompatible` and the reasons; nothing is created or sent. **Unknown** is allowed and
  stored as a warning (also echoed on the order item as `deviceCompatibility` / `deviceReasons`).
  `GET /internal/v1/device/check?imei=` (and MCP `check_device`) asks without storing. It stays
  next to TMF679, which runs the same check inside an order's dry run ([qualification.md](qualification.md#the-device-check-stays)).
- **Stub fixture:** TAC (first 8 digits) `35000000`-`35999999` compatible, `99000000`-`99000099`
  incompatible (band 71, carrier lock, VoLTE), `98000000`-`98999999` temporary error (recorded
  unknown), anything else unknown.
- **Not in this slice:** a mandatory IMEI at activation (a later setting if wanted);
  a real device database (#203).

## E911 address (issue #201)

US rules (Kari's Law, RAY BAUM'S Act) require a dispatchable location for 911 calls made over
Wi-Fi. The carrier routes them, so the MVNO registers an address per line. Design approved on
the issue (the human's delegation, decided following TMF); the UI is #384; the real T-Mobile
field mapping comes with #203. Migration `0085`. Code: `app/network/e911.py` (validation,
shape), `app/ordering/e911.py` (order rules), `app/worker/network.py` (send, confirm).

- **Which lines.** A line whose effective profile has `wifiCalling = 1` needs an address. For an
  add-on pack, the plan line's combined profile counts.
- **Where it lives.** TMF637 `product.place`: one `RelatedPlaceRefOrValue` with role
  `e911Address` and a `GeographicAddress` (`streetNr`, `streetName`, `streetSuffix`, `city`,
  `stateOrProvince`, `postcode`, `country`, `geographicSubAddress`). It is stored normalized
  (trimmed, `country` US, without `@type`) in `product.e911_address` (jsonb, null), not in the
  product's documents. On a network line the product's `place` is derived from the column and
  is never what an order sent.
- **Validation** (TMF622 add or modify item, and TMF637 POST /product of a network line): as
  the service address ([taxes.md](taxes.md#service-address-design-approved-2026-11-05)): US
  only, a state or territory code, a ZIP or ZIP+4, `streetName` and `city` non-empty
  (`streetNr` and `streetSuffix` optional, never empty). An invalid address is a 422 naming the
  path (`productOrderItem.0.product.place.0.place.postcode`). Another role, or more than one
  place, is a 400: we implement only this role. `place` on a delete or noChange item is a 422.
- **Add.** The address sent is stored on the new product. A Wi-Fi calling line without one takes
  the billing account's service address, **copied, not linked** (`street1` becomes `streetName`,
  `street2` a `geographicSubAddress` name; a later service address change leaves it). With
  neither, the order is rejected `e911AddressRequired`. A line without Wi-Fi calling stores an
  address sent (customers may pre-register) and the network gets it only once the line's
  profile enables Wi-Fi calling.
- **An offering change or an add-on pack** that enables Wi-Fi calling on a line without an
  address copies the service address the same way at acceptance, or is rejected
  `e911AddressRequired`. An add-on item cannot carry a place (`e911NotApplicable`).
- **Sent to the network.** `activate` and `change_profile` to a Wi-Fi calling profile carry the
  line's address as `e911Address` in the request and as a TMF641 `serviceCharacteristic`
  named `e911Address`. The request is built at the first send and retained, so every retry sends
  the same address.
- **A change** is a TMF622 **modify** item whose only content is `product.place` (anything else
  with it is a 422; an order mixing it with other kinds of items is rejected `e911ChangeAlone`).
  Its requested start date is ignored, as for a device change. On a Wi-Fi calling line it makes
  an `update_e911` command (TMF641 modify, the line's current profile and the new address), due
  today, with the same gating, retry, `exhausted` and operator retry rules. The worker stores the
  new address when the network confirms; the order's `e911_changes` command then completes the
  items. A refusal fails the order (`networkRefused`, the network's code in `message`) and leaves
  the old address ([refusal rule](#refusal-leaves-the-product-as-before-the-order)).
  `cancelProductOrder` cancels a change the network has not confirmed. On a line without Wi-Fi
  calling the change is stored at acceptance and the order completes at once, with no command.
  In an order with both kinds of lines, the lines without Wi-Fi calling take theirs at
  acceptance and a later cancellation does not undo them.
- **Protected action.** A change is audited like a contact change: it needs the account PIN of a
  protected customer (`X-Account-Pin`; refusals as for a SIM swap) and writes an `account_audit`
  row with action `e911_changed`, which raises the `security_e911_changed` alert
  ([accounts.md](accounts.md#sensitive-actions)). An address given at activation or copied
  from the service address is not a change and is not audited.
- **Postpaid** products and offerings that are no network line take no address
  (`e911NotApplicable`); on other products TMF637 `place` stays a plain document. TMF637 PATCH
  of `place` on a network line is a 409: the address changes only through an order.
- **Read.** TMF637 `product.place` returns the role and the address.
  `GET /internal/v1/billingAccount/{id}/products` adds `e911Address` (the stored address or null)
  and `wifiCalling` (the offering's flag); a change the network has not confirmed is a
  `pendingChanges` entry of kind `e911` with the new address (#384,
  [frontend.md](frontend.md#e911-address-ui-2026-11-22-issue-384)).

## Data pool commands (2026-11-20, issue #379)

The account data pool ([usage.md](usage.md#pooled-data-2026-11-20-issue-379)) reaches the
network as fields on each member's profile commands. Migration `0089`.

- **Fields:** a member's `activate` and `change_profile` carry `dataPoolId` (the billing account
  id) and `dataPoolMb` (the pool size on the due date), at the top of the request and as
  TMF641 `serviceCharacteristic`s of the same names. They are computed at the first send and
  retained with the request, so a retry sends the same size. `network_command.data_pool`
  keeps `{id, mb, periodStart}`.
- **Pool changes:** each wake-up (`sync_pools`, before the due commands) looks at the
  accounts with a live line on a pooled offering. A live member that was told another size
  or period, or nothing yet while it is active on the network, gets one `change_profile`
  with purpose **`dataPool`**: its current profile (plan and live add-ons), the new pool
  fields, due today, and sent by the same wake-up. It belongs to no order
  (`product_order_id` and its item are null; the internal API shows `productOrder: null` and
  `purpose`), so it gates nothing. The same retry, `exhausted` and operator-retry rules
  apply. A refusal is recorded and final.
- **When:** a line joins (its own activate carries the size, and the others are told), an add-on adds
  data, or a pool period starts. A line that leaves changes nothing until the next period,
  because its share stays. A member whose own activate or change_profile is due and unsent
  is skipped: it carries the size when it is sent.
- **Once:** the id is uuid5 of the member, the period start and the size. The size never falls
  inside a period, so each size is told once, and an unsent older size is cancelled when a
  newer one is made.

## Mobile-line service inventory (issue #432)

TMF638 v5 derives one customer-facing `mobileLine` service per product with retained
network commands. A pack that changes its parent line's profile uses the parent's
service. The product UUID is the service ID. TMF637 derives a `realizingService`
reference for those products, including pending and historical lines.

The latest confirmed command is chosen by effective date, then confirmation time,
creation time and ID. Activate, restore, profile change, SIM swap and E911 update map
to `active`, suspend maps to `suspended`, and deactivate maps to `terminated`. A
line starts as `designed`. A refused activation leaves an aborted product and a
`terminated` service. `startDate` and `endDate` come from activation and deactivation
confirmations respectively.

The latest confirmed request supplies the profile, MSISDN, IMSI, ICCID, E911 address
and data pool fields it carried. For a confirmed SIM swap the target IMSI and ICCID
take precedence. The line's assignment history resolves those identifiers to
TMF639 resource references, including after deactivation. The billing account
identifies the related customer. `serviceSpecification` refers to the built-in
`mobileLine` specification that TMF633 serves read-only (`href`, `version` `1.0`; #642,
[tmf-api.md](tmf-api.md#tmf633-service-catalog-2026-12-05-605)). It is defined in
`app/api/service_catalog.py` next to this view, and its `specCharacteristic` declares every
characteristic the view can return (a test fails when a new profile name or identifier is not
declared).

The view uses existing data and needs no migration. Service writes return 405.
Product orders and their resulting network confirmations drive the lifecycle.
Since #595 a TMF638 hub receives the service's Create, StateChange and
AttributeValueChange events when the network confirms a command
([events.md](events.md#tmf638-service-events-2026-12-04-issue-595)).

## Not in this slice

The admin UI (network profile editor, network step and state on order and product, Retry
button) is issue 183b (#205, [frontend.md](frontend.md#network-provisioning-ui-2026-11-09-issue-205)); later slices add commands (SIM swap is #186, number pool, porting, usage feed; the
device check is a query, below).

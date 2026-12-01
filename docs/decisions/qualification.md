# Product offering qualification: one eligibility check before an order (2026-11-28, issue #429)

Before this, eligibility was checked in several places: the device check
(`GET /internal/v1/device/check`, [network.md](network.md#device-issue-194)), service-address and
E911 rules inside the order, prepaid funds and the multi-line tier only in the firstCharge
quote, and number availability in the number picker. A bad combination showed up only when
the TMF622 order came back `rejected`. TMF679 is the TMF answer to that: one question, "can
this account get this offering, with this device, number and address?", answered before the
order is placed. Design decided under the standing delegation (the plan in the issue,
approved by the human 2026-11-28). This slice is the backend and the MCP tools. The UI (the
Add product dialog shows the answer before Submit) is #527.

## The API (vendored, `spec/`)

**TMF679 Product Offering Qualification v5.0.0**, base
`/tmf-api/productOfferingQualification/v5` (its `servers` URL). Both resources,
`checkProductOfferingQualification` and `queryProductOfferingQualification`: `GET` list and by
id, `POST`, `PATCH`, `DELETE`, and `/hub` with `GET /hub/{id}`, as the spec defines them.
API notes: [docs/api/tmf679-product-offering-qualification.md](../api/tmf679-product-offering-qualification.md).

## Which checks: all of the order's, by running the order

**Decision: a check is a dry run of the order engine, not a second set of validators.** The
check items become one TMF622 `OrderRequest` (`app/api/qualification.py`), which
`app/ordering/qualification.py` places with `place_order` inside a savepoint. It reads back
the order's `productOrderErrorMessage` rows and rolls the savepoint back. Each error becomes an
`eligibilityResultReason {code, label}` with the order's code and reason.

- **Why:** the issue asks that every reason that rejects an order has a matching qualification
  reason. A separate list of rules would drift from the order the first time a rule changes.
  Running the engine makes the two identical by construction, including rules that
  live deep in it: devices, E911, number and SIM availability, the SIM swap lock, the add-on
  pack's plan, prepaid funds with tax and the multi-line tier, `numberRequirementDiffers`,
  offering validity and price gaps. A new order rule is a qualification reason the day it
  lands.
- **Nothing stays.** Everything the engine writes is in the request's transaction and is
  undone with the savepoint: the order, products, number claims, prepaid holds, network
  commands, the order's and products' events. Nothing in the order path commits on its own
  or calls out beyond the network's read-only device check (verified when designing:
  no NOTIFY, no second connection). `tests/orders/test_qualification.py` counts those
  tables before and after a check, and checks a prepaid balance is untouched.
- **Locks.** The engine's row locks (the account, the named products, the numbers) are held
  until the request's transaction ends, as an order's are. A check waits for a concurrent
  order on the same account and sees its outcome, and an order waits for a running check. A
  check is one short transaction, so that is acceptable.
- **No PIN.** The request carries no actor, so the agent's PIN screening is skipped. A PIN
  authenticates an order and says nothing about eligibility, and a dry run must not count
  PIN attempts. `ORDER_ONLY` in `app/ordering/qualification.py` lists the order refusals a
  qualification never gives, with their reasons: the four PIN codes, and `portOutLocked`,
  which only a carrier's port-out meets. The SIM swap lock still applies.
  `tests/orders/test_qualification.py::test_every_order_refusal_is_a_qualification_reason`
  lists every order refusal code (`frontend/src/api/orderErrors.codes.json`, itself locked to
  the engine by `test_order_error_codes.py`) against that table.
- **Mapping an item.** A check item takes exactly what an order item takes: `action` (default
  `add`), `productOffering`, `product` (`id`, `status`, `productCharacteristic` imei/simType,
  `place`, `realizingResource`, `productRelationship`) and `qualificationItemRelationship`
  (as `productOrderItemRelationship`). The TMF622 item parser does the checking
  (`app/api/ordering.py::item_request`, now public), so a malformed item gets the same 4xx a
  malformed order item would. TMF679 has no account field, so the billing account goes in
  `product.billingAccount`, or comes from the product a modify, delete or noChange item names
  (the order's own derivation). `expectedActivationDate` is the order's `requestedStartDate`:
  the items are one order, which starts on one day, so differing dates are a 422.
- **The answer.** An item is `qualified` when no reason names it or the order as a whole
  (an order-level reason such as `insufficientFunds` or `requestedStartDateInPast`
  disqualifies every item). `qualificationResult` is `unqualified` when any reason exists.
  All-or-nothing, as for orders: a qualified item next to an unqualified one would still be
  cancelled in that order.
- **Flags.** `provideResultReason: false` leaves the reasons out. `provideOnlyAvailable: true`
  answers only the qualified items (an unqualified item's nested items go with it).
  `provideAlternative: true` proposes alternates ([below](#item-metadata-alternates-and-search-criteria-2026-12-01-issue-555)).

A check for an add item that omits a required MSISDN checks the pool without reserving a
number. The query continues to treat the number as an input. See
[automatic pool assignment](numbers.md#automatic-pool-assignment-on-add-orders-issue-524).

## Item metadata, alternates and search criteria (2026-12-01, issue #555)

Decided under the standing delegation. Everything here is still the order's dry run: the
alternates are more dry runs, and the one new rule (an item's category) adds a reason the
order cannot have, since an order item names no category.

- **Nested items** (`CheckProductOfferingQualificationItem`, capitalized as the spec has it)
  are the order's nested items: a bundle's members. They are flattened in the order the
  engine lists them, so a member gets the same reasons a nested order item gets
  (`bundleOfferingNotIncluded`, ...). An item without an id is numbered `1`, `2`, ... at
  the top and `<parent>.1`, ... below. Ids are unique across all levels. The answer nests
  them as sent.
- **`category`** (CategoryRef) must exist (422). An item whose offering is outside it, or
  outside all of its subcategories, is unqualified with `offeringNotInCategory`.
- **`promotion`** (PromotionRef) and **`note`** are kept as sent and answered. BSS has no
  promotion catalog (TMF671 is not vendored), so a promotion names something in another
  system. Its id is a string, not a UUID, and it does not change eligibility.
- **`terminationError`** is the server's: one entry `{id, value}` per reason that only says
  an input is missing (`NEEDS_INPUT`). The spec's own example is "unable to proceed because
  incomplete information provided". An item whose every reason is such an input is in state
  `terminatedWithError` (the check could not finish for it), and any other item is `done`.
  The reasons stay in `eligibilityResultReason` as well. When a client sends it, it must equal
  the answer, or the request is a 422 (as with `instantSyncQualification`).
- **Alternates.** With `provideAlternative`, an unqualified top-level add item gets up to
  three (`MAX_ALTERNATES`) `alternateProductOfferingProposal`s. These are Active, sellable
  offerings of the item's `category`, or of its offering's own categories when it names none,
  in name order. For each candidate, the same order is dry-run with the candidate in the
  item's place, and the candidate is proposed when nothing then stands against that item or
  the order. The category is the catalog's only statement of what is alike. An offering in no
  category gets no alternates. Bundles, members and items with nested items are never
  replaced or proposed, because their members would no longer match. No alternate date is
  proposed. Cost: at most `MAX_CANDIDATES` dry runs per unqualified item, and only when asked.
- **The query.** `searchCriteria.category` must exist and narrows the candidates to that
  category's tree (a named `productOffering` outside it lists nothing). Each listed item
  carries the context it was qualified in: `product` (the criteria's, with the account),
  `category` and `promotion` (the criteria's, when sent). A listed item is related to the
  other listed items of its bundle (`bundles` on the bundle, `bundledBy` on the member,
  TMF622's names). Members are sellable by rule, so both appear unless the criteria narrow
  them out. `searchCriteria.qualificationItemRelationship` is kept as sent: the criteria are
  one item, so it can name no other.

Tests: `tests/orders/test_qualification_items.py`. The gap probe seeds a check with
alternates, a nested bundle and a termination error, and a category query that lists a
bundle and its member (`tests/tmf_gaps.py::_qualification`).

## Add product (issue #527)

The dialog checks the selected offering once the order fields are complete. It waits
briefly for edits to settle, discards answers for earlier inputs, and displays each item’s
result with operator wording from `orderErrors.ts` or the server label for an unfamiliar code.
The order remains available under its existing submission rules, including while a check
is pending or has failed. The dialog uses the catalog for the offering picker. A port-in
can be checked once the port request has created the inventory number. A choice of
commitment terms needs the order itself because the check does not take `itemTerm`.

## The query

`queryProductOfferingQualification` lists the offerings a billing account
(`searchCriteria.product.billingAccount`) can get. It qualifies each Active, sellable
offering as an add item, together with the rest of `searchCriteria.product` (a device, an
add-on pack's plan), or only `searchCriteria.productOffering` when one is named. An offering
is listed when nothing stands against it except a missing input that a query cannot supply:
`numberRequired`, `imsiRequired`, `serviceAddressRequired`, `e911AddressRequired`,
`addOnParentRequired` and, since #430, `termRequired` (an offering with several commitment
terms; [catalog.md](catalog.md#commitment-terms-2026-11-28-issue-430)) (`NEEDS_INPUT`).

- **Known limit, recorded:** the engine checks prepaid funds only when nothing else stands
  against the order. A plan that needs a number is therefore listed whatever the balance; the
  check with the number gives the full answer (tested). Offerings that need no input, such as
  add-on packs and plans without a number, are checked for funds by the query too.
- **Cost:** one dry run per offering. The catalog has dozens, so a query qualifies at most 100
  (`MAX_CANDIDATES`). A bigger catalog gets a 422 asking it to name one offering, instead of
  a slow request.

## Sync only, storage and retention

- **Sync only.** Every question is answered in the request that asks it: `state` is `done`
  and `instantSyncQualification` true (a false is a 422, "set by the server"). Nothing in
  the engine is slow enough to need the asynchronous form. The one other state is
  `acknowledged`, a qualification with no question yet ([below](#creation-without-a-question-and-patch-2026-12-01-issue-556)).
- **Stored as answered** in `product_offering_qualification` (migrations 0092, 0102), one
  table for both kinds. The answer items are jsonb as answered; `details` holds what the
  client sent: description, channel, note, relatedParty,
  requestedQualificationCompletionDate, the flags, the question as sent (`question`) and a
  query's searchCriteria as answered. DELETE removes it.
- **No foreign key on the billing account:** a qualification is short-lived, so it never
  blocks deleting an account created by mistake ([tmf-api.md](tmf-api.md#deleting-parties-customers-and-accounts-2026-10-17)).
- **Expiry and retention.** `expirationDate` is the end of the qualification's day
  (BILLING_TZ), because prices, balances and free numbers move after it. A qualification is
  an answer, not a reservation. The worker's housekeeping deletes a row 30 days after
  creation (`app/repository/housekeeping.py`, [data-model.md](data-model.md#retention-2026-11-11-282)).

## Creation without a question and PATCH (2026-12-01, issue #556)

Decided under the standing delegation; the data-model change (migration 0102) was approved
by the human. TMF679 requires neither a check's items nor a query's searchCriteria, and its
`_MVO` lets a PATCH send the question, the flags and the answer.

- **No question: `acknowledged`.** A check posted without items, or a query without
  searchCriteria, is stored in state `acknowledged`: no account, no `qualificationResult`, no
  items, no `effectiveQualificationDate` (nothing was answered). Nothing is qualified, and a
  query without criteria searches nothing (no account to qualify for, and never every
  offering for nobody). Its flags and documents are kept. `expirationDate` is the end of its
  creation day, like any other, and housekeeping removes it after 30 days. *Why not a 422:*
  the spec allows it, and a client can build the question in two steps (POST, then PATCH).
  *Why not `done` with an empty answer:* "qualified" for no items would be an answer
  nobody asked for.
- **A PATCH that sends the question answers it again.** A check's items (replaced whole, a
  merge patch's array) or provide* flags, or a query's searchCriteria (a merge patch of the
  criteria sent before), are a new question. The same dry run as a POST answers it, with the
  same 4xx for the same mistakes. The answer, account, result, items, `qualificationDate`,
  `effectiveQualificationDate` and `expectedQualificationCompletionDate` (`answered_at`, the
  time of this answer) and `expirationDate` (the end of this day) are replaced, and the
  state is `done`. An acknowledged qualification so becomes `done`: a StateChange event,
  together with the AttributeValueChange. The flags alone re-answer the stored question. The
  question is stored as sent, not as answered, so an item hidden by `provideOnlyAvailable` is
  asked about again when the flag is removed. Flags alone on an acknowledged check are
  kept, with nothing to answer. A PATCH of only what describes it (description, ...) keeps
  the answer and its dates.
- **The question cannot be removed:** a null for the items or the searchCriteria is a 422.
  Post a new qualification instead.
- **The answer stays the server's.** `state`, `qualificationResult`, the three dates,
  `instantSyncQualification`, a query's `qualifiedProductOfferingItem`, and an item's
  `qualificationItemResult`, `state`, `eligibilityResultReason`,
  `alternateProductOfferingProposal` and `terminationError` may be sent, as the `_MVO`
  lists them. They must equal the answer the PATCH ends with, else the whole PATCH is a 422
  ("set by the server") and nothing changes. So `{"state": "inProgress"}` is refused, and so
  are items with a `qualificationResult` that contradicts their answer.
- **Nothing else changes.** A re-answer is the same dry run, rolled back:
  `tests/orders/test_qualification_lifecycle.py` checks that orders, products, number
  claims, holds, prepaid and network commands, payments and balance actions are untouched,
  and so is the account balance.
- **Rows from before 0102** kept only their answer, which may have lost items to
  `provideOnlyAvailable`. A PATCH that would re-answer their stored question (flags alone, a
  criteria merge) is a 422 asking for a new qualification. New items, or what describes
  them, are still taken. Such rows are gone within 30 days.

## The device check stays

`GET /internal/v1/device/check?imei=` (and MCP `check_device`) is **kept as it is**. It
answers what the network knows about a device (its compatibility result and reasons) without
an account or an offering. The subscriber's device screen uses it (its Check button). A qualification answers a
different question (may this account order this, with this device) and includes the same
network check through the engine. Folding one into the other would make each worse.

## Deviations (`tests/tmf-gaps.txt`)

None. The item gaps were closed by #555. The PATCH read-only and the POST `requires` lines
were closed by #556.

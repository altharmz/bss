## Behaviour and deviations

- Both tasks are answered synchronously: POST answers 201 with `state` `done` and
  `instantSyncQualification` true (sending false is a 422). The answer is stored and readable
  by id; the worker's housekeeping deletes it 30 days after creation. `expirationDate` is the
  end of the answer's day (BILLING_TZ). Design: docs/decisions/qualification.md.
- A check without `checkProductOfferingQualificationItem`, or a query without
  `searchCriteria`, is created `acknowledged`: no account, result, items or
  `effectiveQualificationDate`, and nothing is qualified or searched. A PATCH that sends the
  question answers it.
- **A check is a dry run of the order engine.** The items are placed as one TMF622 order
  inside a savepoint that is then rolled back, so nothing is written or reserved (no order,
  product, number claim, prepaid hold, network command or event). Each
  `eligibilityResultReason` is a `productOrderErrorMessage` of that order: `code` is the
  order's code, `label` its reason. An item is `unqualified` when a reason names it or the
  order as a whole, and `qualificationResult` is `unqualified` when any item is. The agent's
  PIN is not checked (no PIN codes); a SIM swap lock is.
  An add item with an omitted required MSISDN checks pool availability without reserving a number.
- A check item takes what a TMF622 order item takes: `action` (default `add`),
  `productOffering`, `product` (`id`, `status`, `productCharacteristic` imei/simType,
  `place`, `realizingResource`, `productRelationship`) and `qualificationItemRelationship`.
  The billing account is `product.billingAccount`, or the account of the product a modify,
  delete or noChange item names. `expectedActivationDate` is the order's
  requestedStartDate: one date for all items (422 otherwise), default today. A malformed item
  is the 4xx a malformed order item is.
- `provideResultReason: false` leaves the reasons out; `provideOnlyAvailable: true` answers
  only the qualified items (the result still covers all); `provideAlternative: true` proposes
  up to three offerings of the item's category that the same order would accept.
- **A query** qualifies each Active, sellable offering (at most 100; a bigger catalog names
  one in `searchCriteria.productOffering`) as an add item for the account in
  `searchCriteria.product.billingAccount`, with the rest of `searchCriteria.product` (a
  device, an add-on pack's plan). An offering is listed when nothing but a missing input
  stands against it: `numberRequired`, `imsiRequired`, `serviceAddressRequired`,
  `e911AddressRequired`, `addOnParentRequired`. The engine checks prepaid funds only once
  nothing else stands against an order, so a plan that needs a number is listed whatever
  the balance: check it with the number before ordering.
- PATCH changes what describes a qualification (`description`, `channel`, `note`,
  `relatedParty`, `requestedQualificationCompletionDate`) and keeps the answer. A check's
  items or provide* flags, or a query's `searchCriteria` (merge-patched into the criteria
  sent before), ask again. The question is answered as a POST would answer it, and the answer, account,
  dates and expiry are replaced (`done`). A null question is a 422. The answer attributes
  (state, result, dates, `instantSyncQualification`, `qualifiedProductOfferingItem`, an
  item's result, state, reasons, alternates and termination errors) may be sent, but they
  must equal the answer the PATCH ends with (else 422, and nothing changes). DELETE removes it.
- Events: Create, AttributeValueChange (PATCH) and Delete of both. StateChange is sent when a
  PATCH answers an `acknowledged` qualification.
- Lists filter by `id`, `state`, `billingAccount.id` and, for checks,
  `qualificationResult`, newest first.

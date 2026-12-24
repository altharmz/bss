# TMF666 financial, party and settlement accounts (2026-10-16)

Approved as two slices: financial accounts with the billing account link (4 operations,
migration `0013`), then party and settlement accounts (8 operations, migration `0014`).
Together they complete TMF666's list/retrieve/create/PATCH surface except the two
`billingCycleSpecification` writes. Coverage after slice 1: 71/129 non-listener TMF
operations (55.0%); after slice 2: 79/129 (61.2%). This is endpoint coverage, not full
conformance.

## Financial accounts (slice 1)

TMF666: a financial account "aggregates the amounts of one or more party accounts
(billing or settlement) owned by a given party". So its owner is a **party**, not a
customer: exactly one `relatedParty` with role `owner` (any other or no role is a 422,
nothing stored), `partyOrPartyRole` an existing Individual or Organization (a
contradicting `@referredType` is a 422), answered as a `PartyRef`. The owner was fixed
at creation (`relatedParty` in a PATCH a 400) until slice 5: parties in other roles are
taken, and the owner changes while no account links
([account attributes](#account-attributes-2026-10-18)).

**The link lives on the account, never on the financial account.** A billing account's
`financialAccount` (`FinancialAccountRef`) is accepted on POST and PATCH; PATCH `null`
unlinks. It must exist (422), be owned by the billing account's owner - the
`engagedParty` of its customer (422 otherwise) - and not be `Closed`, unless the link is
unchanged (a repeat of the current link after a close is a 200). The financial account
row is read `FOR SHARE` while linking, so a concurrent close waits for the link to commit.
A database trigger (`billing_account_financial_owner`) refuses a link across owners
whatever writes it. `GET /billingAccount?financialAccount.id=` filters by it.

On the financial account, the link is answered as the derived, read-only
`accountRelationship[]`: `{relationshipType: contains, account: AccountRef}` per linked
account, in creation order (`@referredType: BillingAccount`). Sending
`accountRelationship` is a 400 on POST and PATCH: one place to write a link, no second
source of truth to keep in step.

**Balance**: `accountBalance[]` has one `currentBalance` entry per currency of the linked
billing accounts, ordered by currency: the sum of their balances (the billing account
formula, positive = in credit). No links: an empty list. No currency extension is needed,
and billing accounts in different currencies can share a financial account. Read-only
(400 on input). Billing and the worker never look at financial accounts.

**Other attributes.** `name` (required, nonempty), `description`, `accountType` (free,
nonempty), `state` (`Active` default, `Suspended`, `Closed` - the billing account's enum,
no transition rules, as there), `creditLimit` (Money in its own currency, never negative,
informational, PATCH `null` removes), `lastUpdate` (from `updated_at`; accepted and
ignored on POST like a billing account's, 400 on PATCH). `contact`, `taxExemption`,
`accountBalance` input and every other spec attribute were refused (400); `contact` and
`taxExemption` are documents since slice 5. Filters: `name`,
`state`, `accountType`, `relatedParty.id`.

**Closing** a financial account that still contains accounts is allowed; the links stay
and are still summed. Only new links to it are refused.

**UI**: a *Financial accounts* screen lists owner, state, the balance per currency and the
contained accounts, billing accounts linking to their subscriber card. The subscriber card names
the account's financial account next to its BillingAccount id. **Superseded 2026-10-25 (slice
16):** the screen creates, edits and deletes financial accounts, the subscriber Edit form links
and unlinks one, and the card deletes an account without history (entry below).

Since 2026-10-20, the sidebar shows the financial account total like the other lists,
using `financialAccount?limit=1&fields=id` and `X-Total-Count`. This adds one small
request when the sidebar mounts; loading or failed counts stay blank.
**Superseded 2026-10-21:** the item moves to the sidebar's Billing section without a
count ([frontend.md](frontend.md#sidebar-grouped-by-tmf-area-global-orders-screen-2026-10-21)).

**Migration `0013`**: table `financial_account` (owner `party_id`, `UNIQUE (id,
party_id)` for slice 2's composite foreign key), `billing_account.financial_account_id`
(nullable, indexed; existing accounts stay unlinked) and the owner trigger. Rollback:
`alembic downgrade 0012` drops the links and the table.

## Party and settlement accounts (slice 2)

TMF666's `SettlementAccount` is a specialization of `PartyAccount` with the same
attributes. Both are **records only**: accounts of a party - a partner, a supplier - that
this BSS does not bill and holds no ledger for. They have no `accountBalance` (since
slice 5 it is answered as `[]`, not a zero entry): a zero would be an invented number.
Billing and the worker never read them.

**Same rules as a financial account** for the owner (`relatedParty` role `owner`, an
Individual or Organization, fixed), `name`, `description`, `accountType`, `state`,
`creditLimit` and `lastUpdate`. `financialAccount` is accepted on POST and PATCH (`null`
unlinks) under the billing account's rules: it must exist, have the **same owner** (the
account's own party), and not be `Closed` unless unchanged. The owners are equal by
construction in the database too: a composite foreign key `(financial_account_id,
party_id) -> financial_account (id, party_id)`. A linked party or settlement account
appears in its financial account's `accountRelationship[]` with its own `@referredType`
and href, ordered with the billing accounts by creation; it adds nothing to the balance.
`billStructure`, `paymentPlan`, `paymentStatus`, `defaultPaymentMethod`, `contact`,
`taxExemption` and `accountRelationship` were refused (400) - taken since slice 5, and
the owner is no longer fixed ([account attributes](#account-attributes-2026-10-18)).
Filters: `name`, `state`, `accountType`, `relatedParty.id`, `financialAccount.id`.

**No polymorphic lists (deviation by decision).** Each resource has its own path and
`@type`: `/partyAccount` lists only `PartyAccount`s - not settlement or billing accounts,
which the spec's inheritance would allow - and `/settlementAccount` only
`SettlementAccount`s. A GET or PATCH of one resource's id on the other's path is a 404; a
POST or PATCH naming the other `@type` is a 400. A list mixing resources would answer ids
that belong to other paths, and the billing account would need two shapes.

**UI**: the Financial accounts screen lists contained party and settlement accounts by
name and kind; they are not links. **Superseded 2026-10-25 (slice 17):** they have their own tabs
(entry below).

**Migration `0014`**: enum `party_account_kind` (`PartyAccount`, `SettlementAccount` - ours,
equal to the `@type`) and table `party_account` with `kind`, the same columns as
`financial_account` and the composite foreign key. Rollback: `alembic downgrade 0013`
drops the table and the enum (their data is lost; financial accounts stay).

## Account attributes (2026-10-18)

Slice 5 of ["Following TMF"](tmf-api.md#following-tmf-2026-10-17), the plan approved by
the human (2026-10-18, "go"; the four choices "based on TMF recommendations", read from
the spec's `_FVO`/`_MVO` schemas and its own examples). Migration `0023`. 101 lines left
`tests/tmf-gaps.txt` (476 -> 375): every attribute of `BillingAccount`,
`FinancialAccount`, `PartyAccount`, `SettlementAccount` and `BillingCycleSpecification`
is taken on POST and PATCH and returned; TMF666 has no gap lines left. The three
`billingAccount.ratingType` lines of TMF622, TMF637 and TMF678 closed with it.

- **`relatedParty` is a list of parties in any role**, as the spec's examples have it
  (owner, bill receiver, contact, service provider, employee; its own JSON Patch example
  adds a `contact` to a party account). Exactly one entry has the account's **anchor
  role** - `customer` on a billing account, `owner` on the others - and is resolved to
  our customer or party as before (422 if it does not exist, a contradicting
  `@referredType` is a 422) and answered resolved (href, name). The others are stored as
  sent, in the order sent, checked against `RelatedPartyRefOrPartyRoleRef_FVO`/`_MVO`
  (their references are not resolved, as in slice 4). The anchor stays required -
  billing cannot work without a customer, and the spec's own create examples (a billing
  account with only a `service provider`) are refused for that reason. The anchor entry
  is still validated by our model, so `partyOrPartyRole` needs no `@type` there, while
  the other entries follow the spec (`@type` `PartyRef`/`PartyRoleRef`). A missing or
  second anchor is a 422 naming the roles sent. Accounts stored before `0023` answer their
  anchor alone. The UI finds the customer/owner by role, not position.
- **The anchor changes only while nothing depends on it** (409 otherwise; the rule of
  slice 1's `engagedParty`): a billing account's customer while the account has no
  history (`parties.ACCOUNT_HISTORY`, what DELETE asks; writers that add history lock the
  account, as the PATCH does), a financial account's owner while no account links to it
  (the PATCH takes it FOR UPDATE, links take it FOR SHARE). A billing, party or
  settlement account's link to a financial account must stay with the same owner: a new
  owner with an unchanged link to the old owner's financial account is a 422 - unlink it
  (`financialAccount: null`) or link the new owner's in the same request. (The database
  refuses it too: the owner trigger and the composite foreign key; the check makes it a
  422 instead of a 500.)
- **Documents**: `contact`, `taxExemption`, `paymentPlan`, `defaultPaymentMethod`,
  `paymentStatus`, `accountRelationship` (billing, party, settlement accounts),
  `billStructure` (party and settlement accounts: a record, they are never billed),
  `contact` and `taxExemption` (financial accounts), and a cycle specification's
  `validFor` - stored as sent in a `details` jsonb, checked against the spec at every
  depth (`app/api/specschema.py`), merge patch replaces one whole and `null` removes it.
  Billing reads none of them except a billing account's `taxExemption`: since slice 7
  its certificates exempt the account from a tax type ([billing-core.md](billing-core.md#taxes-2026-10-18)).
  A billing account's `description` and `accountType` are columns, as on the other
  accounts (`accountType` is a list filter).
- **`paymentStatus` is a record**, not derived: both `_FVO` and `_MVO` let a client write
  it, and the spec's examples (`In Arrears`, `In Collection`) name collection states that
  bills cannot tell. Overdue stays display only (bills.md).
- **`ratingType` is `postpaid` (default) or `prepaid`** (since P5a, see
  [prepaid.md](prepaid.md#p5a-enable-prepaid-accounts-2026-10-23)); `null` and other
  values are a 422. A `BillingAccountRef.ratingType` in an order, a product or an
  on-demand bill is accepted only when it equals the account's mode
  (`RatedBillingAccountRef`, `account.check_rated`); TMF676's v4 `AccountRef` has none.
- **`billCycleDay` and `currency` are optional on POST** (`BillingAccount_FVO` requires
  only `name`, `relatedParty`, `@type`). `billCycleDay` defaults to the day of the
  creation date in BILLING_TZ, 29-31 as 28 (anniversary billing); `currency` to the
  `creditLimit`'s unit if one is sent, else `UI_CURRENCY` - that setting is now also the
  server's default currency (no compose change). Both stay in the `BssBillingAccount`
  extension and fixed after creation. Not chosen: deriving the cycle day from
  `billStructure.cycleSpecification` (the spec's example "billingDateShift 20 = the cycle
  for the 20th"): our periods start on `billCycleDay`, not on the 1st.
- **Party and settlement accounts answer `accountBalance: []`** (no ledger); a client may
  send exactly that.
- **Billing cycle specification offsets** are the policy's, from the period start (= the
  bill date, `billingDateShift` 0): `chargeDateOffset` and `creditDateOffset` 0 (a bill of
  D collects the ABRs of runs up to D, billing-core.md), `mailingDateOffset` 0 (issued on
  D), `paymentDueDateOffset` = `BILL_PAYMENT_TERM_DAYS`. Returned on the built-in and
  every stored specification, accepted when sent equal, a 422 otherwise - not stored, so
  a change of the setting changes every specification's answer, as it changes new bills.
- **MCP:** the request models carry `relatedParty` and the documents as untyped fields
  with descriptions; the tool texts say what changes when.

Tests: `tests/tmf/test_api_account_attributes.py` (the spec attributes locked to the
documents, round trips, defaults, ratingType in orders, anchor changes and their 409/422,
the spec's JSON Patch example, cycle offsets), `test_0023_account_details`, the
FinancialAccounts UI test (owner after a contact), the gap lock. Negative proofs: without
the history check a customer change after an order answers 200; without the link check
an owner change answers 500 (the database's refusal); without the payment term check a
specification with another `paymentDueDateOffset` is stored; answering the stored
`relatedParty` without resolving the anchor fails the round trips; the UI taking
`relatedParty[0]` as the owner shows the contact. Rolling back `0023` needs
`alembic downgrade 0022` by hand (drops `details` on four tables and the billing
account's `description`/`account_type`).

## Balance validity (2026-12-01, #553)

A billing account's `currentBalance` entry carries `validFor: {startDateTime: opened_at}`
with no `endDateTime`. The figure is the running total of every ledger entry since the
account opened (payments, ABRs, refunds, balance actions), so its period starts when the
account opened, by the injected clock (`opened_at`, never the database's `created_at`), and
stays open: it holds until the next entry, which nobody knows yet. Every account has
`opened_at` (NOT NULL), so new and existing accounts get the same answer with no migration,
and no read of the wall clock. The amount does not change. Financial accounts keep their
entries without `validFor`: a sum over accounts opened at different times has no single
start, and the spec does not require one there (no gap line).

## UI: financial account writes, linking and billing account delete (slice 16, 2026-10-25)

Built as designed, frontend only;
it replaces "UI: read-only" above. `api/financial.ts`, `screens/FinancialForms.tsx`.

- **Financial accounts screen:** `ui.financialAccounts.new` opens the form (`.form`): name, owner
  (select of individuals and organizations, relatedParty role `owner`), account type, description,
  informational credit limit with its currency (exact decimal token), state. Per row,
  `ui.financialAccounts.edit` PATCHes only the changed fields (a cleared optional field is `null`;
  an owner change sends the owner plus the other related parties as loaded) and
  `ui.financialAccounts.delete` (confirmation `.confirmDelete`) is shown only when
  `accountRelationship` is empty. The server's 409/422 text shows in the dialog with the values kept;
  after an uncertain result the dialog offers Refresh.
- **Linking:** the subscriber Edit form has a **Financial account** select
  (`ui.subscriber.financialLink`) from `financialAccount?relatedParty.id={party}` plus None; it
  sends `financialAccount` (a `FinancialAccountRef`) or `null` in the billing account PATCH.
- **Delete subscriber** (`ui.subscriber.delete`, confirmation `.deleteConfirm`): shown for a
  postpaid account when the products, charges, transactions and bills the card loaded are all
  empty. DELETE with no body, then the Subscribers list. A 409 shows "... - close it instead".
- Tests: `FinancialAccounts.test.tsx` (create, edit, owner refusal, delete availability and
  body), `subscriber/SubscriberCard.account.test.tsx` (link, unlink, 422), `subscriber/SubscriberCard.header.test.tsx` (delete offered/hidden per resource, prepaid,
  409) and `tests/internal/test_ui_requests.py::test_financial_account_writes_and_links_as_the_ui_sends_them`.
- Deviations: Delete is a header button, not a menu item (the header has no menu); the card now
  loads charges and transactions itself and passes them to the history panels (same requests).
  The existing `editBackend` test helper stubs the new financial-accounts list (TEST-CHANGE).


## UI: party and settlement accounts (slice 17, 2026-10-25)

Built as designed, frontend only.
The Financial accounts screen is titled **Accounts** (sidebar, crumb, heading) with tabs
Financial, Party and Settlement; the route stays `/financial-accounts` (the router has no aliases).
`api/financial.ts` takes the account kind (`@type` of the body, resource path); the forms in
`screens/FinancialForms.tsx` serve all three. Party/settlement tabs have no balance column; Delete
is always offered. The form adds the **Financial account** select (the owner's financial accounts
plus None); changing the owner resets it to None, so a stale link to the old owner is never sent.
Create sends `financialAccount` only when chosen; edit sends it (a ref or `null`) only when changed.
- Tests: `PartyAccounts.test.tsx` (lists, both creates with their `@type`, edit/link/unlink bodies,
  owner change with the server's 422, deletes) and
  `tests/internal/test_ui_requests.py::test_party_and_settlement_account_writes_as_the_ui_sends_them`.
- Deviations: none. The sidebar label and heading tests of the financial screen changed to
  "Accounts" (TEST-CHANGE).

## UI: billing settings (slice 18, 2026-10-25)

Built as designed, frontend only.
Route `/billing-settings` (`screens/BillingSettings.tsx`, `api/billing.ts`), sidebar Billing >
Billing settings, three tabs. The built-in `monthly` row is read-only; stored cycle specifications,
bill formats and presentation media have New/Edit (`name`, `description`: the only attributes
the API stores; a cleared description is sent as `null`) and Delete, hidden while the accounts the
screen loaded name the setting. The subscriber Edit form gets a Billing group; `Account` now carries
`billing` (cycle id or null for monthly, format id, media ids) read from `billStructure`, and
`billStructurePatch` sends only what changed (`format: null` clears, `presentationMedia` is the whole
list, the built-in cycle is `{id: monthly}`).
- Tests: `BillingSettings.test.tsx` (lists, read-only built-in, delete hidden when used, bodies for the
  three resources, the server's 409), `subscriber/SubscriberCard.account.test.tsx` (billStructure selection, clear, 422)
  and `tests/internal/test_ui_requests.py::test_billing_settings_writes_and_bill_structure_as_the_ui_sends_them`.
- Deviations: a bill format's name is a select of the two values the API accepts
  (`FormatCreate`), not free text. The existing `editBackend` helper stubs the three new lists
  (TEST-CHANGE); the sidebar link lists in `App.test.tsx` gained `/billing-settings`.


# Account security: PIN, verification, locks and audit (issue #193, epic #182)

Changes that can take over a line need a verified customer, are logged, and the customer is told,
as US CPNI rules and fraud practice expect. Design approved by the human's standing delegation
(decided following TMF: TMF has no PIN, lock or audit API, so this is ours: `/internal/v1/security`
plus the `X-Account-Pin` header on the TMF operations that are sensitive; no new spec). Prepaid
only: postpaid keeps working as before. Migration `0062`. The UI half is issue #226 (193b).

## Verification

- The agent sends the customer's **account PIN** in the header `X-Account-Pin` on the sensitive
  request (TMF or internal; the MCP tools take an optional `account_pin` argument that becomes
  the header). Never in a body or URL. The PIN is 6 to 8 digits, stored with the same scrypt hash
  as user passwords (`customer_pin.pin_hash`), never logged, never in an audit row or a message,
  and **returned by no API** (the status shows only `set`, who and when, the wrong attempts and
  the lockout end). `Actor.pin` is excluded from reprs.
- An agent **sets or resets** it with a recorded reason (`PUT /security/pin/{customerId}`, audit
  `pin_set` / `pin_reset`); no verification is asked, a customer who forgot it cannot give it.
  A reset clears a lockout. The agent's own power to reset is the accepted residual risk: it is
  audited and the customer is alerted.
- **Protected customer**: one with a live product (not terminated, cancelled or aborted) on a
  prepaid account. Onboarding (contact and service address before the first line) therefore
  needs no PIN. A protected customer without a PIN is refused `pinNotSet` until one is set (the
  rollout for existing customers); the human sets them when deploying.
- **Lockout**: `BSS_PIN_MAX_ATTEMPTS` (5) consecutive wrong PINs lock the verification for
  `BSS_PIN_LOCKOUT_MINUTES` (30); while locked the right PIN is refused too (`pinLocked`); a right
  PIN resets the count. A missing PIN is not counted. The lockout writes a `pin_lockout` entry and
  alert. `BSS_ACCOUNT_PIN_REQUIRED` (default true) is the rollout switch: false asks for no PIN
  (verification `notRequired` in the audit), locks and the audit still apply.

## Sensitive actions

| Action | Where | Refused as |
|---|---|---|
| `sim_swap` | TMF622 modify of a prepaid line that changes the IMSI (POST, or a draft's `acknowledged`) | order `rejected` with `productOrderErrorMessage` code `pinRequired`, `pinInvalid`, `pinNotSet`, `pinLocked` or `simSwapLocked` (stored like any refusal; nothing else moves) |
| `number_change` | TMF622 modify that changes the MSISDN of a prepaid line | the same codes |
| `number_transfer_pin` | `POST /internal/v1/port/pin` | 403 with the code (`portOutLocked` too) |
| `contact_change` | PATCH of `contactMedium` (Individual, Organization, Customer) or `contact` (BillingAccount) that changes it, for a protected customer; a party with several protected customers needs the PIN of any one of them | 403 with the code |
| `e911_changed` | TMF622 modify that changes only the E911 address (`product.place`) of a prepaid line (#201, [network.md](network.md#e911-address-issue-201)) | the same codes as `sim_swap` |
| `port_out` | the carrier's request; an approved one is audited, one for a line with the port-out lock is rejected `portOutLocked` | rejected to the carrier |
| `lock_cleared` | `PUT /security/lock/{productId}` clearing a lock | 403 with the code |

Orders placed by the worker (lifecycle, a port-out's termination) carry no actor and are not
agent actions. The order screen runs before validation in the order's transaction, so a refused
attempt's audit entry and wrong-PIN count are stored with the rejected order; the 403 paths do the
check in a transaction of their own so those survive the failed request. A PATCH that leaves the
contact as stored needs no PIN.

## Locks

`line_lock` per line: `simSwap` and `portOut`. While `simSwap` is set a SIM swap order is
rejected `simSwapLocked`; while `portOut` is set no Number Transfer PIN is issued and the carrier's
port-out request is rejected `portOutLocked` (also with a PIN issued before the lock), **whatever
the PIN**. Setting a lock needs no PIN; clearing one does. Default off. A reason is recorded.

## Audit log (`account_audit`)

Append-only (triggers refuse update, delete and truncate; no foreign keys: it outlives what it
describes): at, operator, role, customer, account, product, `action`, `outcome` (`done` or
`refused` with the `reason` code), `verification` (`pin`, `notRequired`, `none`) and a `detail`
document (the order and item, the number, the attribute changed; never a secret). A PIN or lock
change stores the agent's reason as `reason`. Every attempt writes one entry: one for each done
action, one for each refusal. `GET /internal/v1/security/audit` is read only (filters
`id`, `customer.id`, `product.id`, `billingAccount.id`, `action`, `outcome`, `operator`; newest
first). Since #199 it also holds care work (`interaction_logged`, `ticket_opened`,
`ticket_status_changed`, `care_note_added`; [care.md](care.md)), which raises no alert.

## Alerts

The notification worker's `security` detector (docs/decisions/notifications.md) reads the audit
rows (done actions and a port-out a lock stopped; care work excluded) once each, dedupe key `security:<audit id>`,
event types `security_<action>` (`security_port_out_blocked`), SMS and email. Security alerts
ignore the SMS quiet hours. A **contact change is told to the addresses on record before the
change** (kept in the entry's detail), so it cannot redirect its own alert. SIM-swap customers
still get the existing `sim_swap` message when the network confirms; this one tells them at the
request.

## Not in this slice

The UI was delivered by #226 ([frontend.md](frontend.md#account-security-ui-2026-11-14-issue-226)).
Not built: a verification endpoint without an action, per-operator PIN reset permissions, PINs per line, a
lock expiry, and counting the carrier's wrong Number Transfer PINs.

## Tests

`tests/care/test_account_security.py`: PIN stored hashed and in no response, log or audit row, format
and reason; per action (SIM swap, number change, Number Transfer PIN, contact change on a party,
customer and billing account) refusal without, with a wrong PIN and with no PIN set, acceptance
with the right one and exactly one audit entry; draft submission; the switch off; lockout and its
end; locks refusing a swap, the PIN issue and a carrier port-out even with a valid PIN, clearing
needing the PIN; the read-only filtered audit log and its triggers; one alert per done action,
none repeated, the pre-change address for a contact change, no quiet-hours delay.

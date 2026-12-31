# Admin UI (stage 5)

Customer self-care (sign-in, signup, the customer web app) is the separate application
`altharmz/selfcare` ([self-care.md](decisions/self-care.md)); its login card, the Online signups
screen and the `/care/` web app were removed from this UI in #525.

R11 money dialogs use the M Ledger Dialog, account context IDs, currency MoneyFields,
outcome and busy labels, and Balance after computed from loaded figures. Transfer has
Recipient, Amount and Confirm steps; Confirm requires subscriber acknowledgement and
Enter cannot submit. Its before/after KeyValue uses available sender funds and recipient
ledger. Record payment shows Balance and Balance after, allocation Fields, and Refresh
after an uncertain outcome. Prepaid actions retain their existing safe idempotent Retry.

G9 money parity: Top up optionally selects one of the account's active subscriber numbers
(`logicalResource`); vouchers are unavailable. Record payment accepts External reference
(`correlatorId`) and Description, with its date supplied by the business clock. Adjustments
require a reason and refunds require a description before submitting. Zero and negative
amounts say “Amount must be greater than 0” before decimal precision is checked. A hold's
detail shows Holds through as the day before its exclusive end in the business zone.
Record refund in the subscriber Payments header and payment detail reuses the same
account-level refund dialog and request, without a payment reference; closing refreshes
the card or global refund list, including after an uncertain outcome.

A desktop admin console for billing operators: `frontend/` (Vite + React + TypeScript),
built to static files and served by the shared Caddy on the same origin as the API.
The app authenticates operators with sessions; removing Caddy's outer basic-auth prompt
remains deployment slice 3 ([decisions/users.md](decisions/users.md)).
The design handoff it implements is `design-ref/design_handoff_bss_admin/` (a read-only
HTML prototype and README); where the build differs from the design, the decision is
recorded in [decisions/frontend.md](decisions/frontend.md), "Frontend (stage 5)
decisions", and summarised below.

Progress comes from `data-ui` markers in `frontend/src`: run `make progress`
for `.progress/PROGRESS.md` (local report, not committed).
Tested means a passing component test saw the marker on screen (`expectUi`, see "Tests").

## Architecture

| Part | Where | What |
|---|---|---|
| Routing | `frontend/src/app/router.tsx` | a minimal History-API router: `/billing-accounts`, `/billing-accounts/{accountId}`, `/catalog`, `/billing-runs` (not `/billing`, so it can never be confused with the app's `/billing-status`); `/` and the old `/subscribers` and `/subscribers/{accountId}` are replaced by the billing account paths (no history entry); anything else is the not-found page. Deep links work because Caddy answers unknown paths with `index.html` |
| Shell | `frontend/src/app/Shell.tsx` | sidebar (brand, environment tag, navigation "Main" in seven sections from `app/nav.ts`, operator), top bar (breadcrumbs, business date, time zone) |
| System context | `frontend/src/app/context.tsx` | loads `GET /internal/v1/context` before any screen: no date can be shown without the business date and zone |
| API client | `frontend/src/api/client.ts`, `paths.ts`, one module per domain | fetch wrapper; every failure is an `ApiError` whose message is the call ("GET /path -> 503 Service Unavailable"); `getAll` pages by 100; `useResource` = loading / error / ok + retry; `usePolled` = the same, refreshed in the background every few seconds while a predicate on the data holds (a failed refresh keeps the data and stops) |
| Types | `frontend/scripts/gen-types.mjs` -> `src/api/generated/` (git-ignored) | generated from `spec/` (TMF620, 622, 637, 666 and the internal API) on every build, lint and test - never from FastAPI's `/openapi.json` |
| UI kit | `/ui-kit`, `frontend/src/ui/` | Ledger v2 buttons (busy and outcome labels), Field/TextInput/SelectField/DateField/FileField/MoneyField/Checkbox (with label), filter and radio Segmented, live controls gallery including every D4 status via explicit StatusPill kinds, Tag/Flag/Badge variants, neutral-positive Amount figures and copyable Id examples; all status callers use explicit D4 kinds; default/compact/dense selected tables and loading/error/empty/no-results previews; Combobox (empty, selected, disabled; `ui.uikit.combobox`), keyboard Tabs and TabPanel, open Menu with disabled/negative items and separators, structured table range and paging previews; KeyValue definition grid, prepaid/postpaid MoneyStrip, PageHeader slots and titled/untitled Panel previews |
| Money | `frontend/src/format/money.ts` | amounts become integer cents at the edge; no float arithmetic; typed amounts are sent as the validated decimal string as an exact JSON number (`jsonWithAmount`); negatives use U+2212 |
| Dates | `frontend/src/format/dates.ts` | business dates in BILLING_TZ via `Intl`, never the browser's zone; dates sent carry BILLING_TZ's offset *for that date* (`zonedDateTime`) |

**Every list renders through `ListState`** (`frontend/src/ui/states.tsx`): skeleton rows
while loading, an error block naming the failed call with Retry, an empty state, and "No
matches" with Reset filters when filters hide everything (`frontend/src/ui/states.test.tsx`).

## Screens and actions

`data-ui` is the marker the progress tracker looks for; the API column lists every
operation the screen calls (`frontend/src/api/`, one module per domain).

### Shell (`ui.shell`)

Ledger v2 slice 4: the 216 px subtle sidebar has a BSS Admin brand/environment Tag,
28 px navigation items and a hairline active item. The footer trigger
(`ui.shell.operator`) contains login initials, login and role, preserving the operator
menu. The 48 px top bar holds breadcrumbs and the segmented business-date chip
(`ui.shell.businessDate`). Drift uses the context instant in its business zone, with
warning styling and calendar-day ahead/behind wording. No display-name field exists,
so the footer uses the session login and its first two characters.

The failed-run indicator uses the shared failed Badge.

Sidebar with the navigation (no item shows a count; Billing runs shows the red **failed**
badge when the latest run failed, Prepaid commands while a command failed), the
environment (`APP_ENV`) and the signed-in operator and role; top bar with breadcrumbs,
the business date and the UTC offset. The Billing runs screen asks the sidebar to reload
its badge whenever the latest run it shows changes.
API: `GET /internal/v1/context`, `GET /internal/v1/billingRun?limit=1` (the latest run's
status).

The sidebar is one `<nav aria-label="Main">` rendered from the data in `app/nav.ts`, with seven
labelled sections in TMF / ODA domain order (`ui.shell.section.<key>`, #414, #457):

- **Customers**, down the account hierarchy: Parties, Financial accounts, Customers, Billing
  accounts, Products, Orders
- **Catalog:** Product catalog
- **Resources:** Numbers, SIMs, Port requests
- **Billing:** Billing runs (failed badge), Bills, Payments, Dunning
- **Prepaid:** Balances, Prepaid commands (failed badge)
- **Reports:** Prepaid KPIs
- **System**, for an admin only (#467): Integrations, Wholesale, Settings, Users, Logging

A `user` sees no System section; opening one of its URLs shows "Not allowed"
(`ui.system.denied`; Users keeps its own `ui.users.denied`) without a request, and the server
refuses the endpoints behind them with 403 ([users.md](decisions/users.md) U4).

Each item's `title` names its TMF API and resource, or "internal". No item has a count or a
count request (G8; it replaces epic D6's counts). `nav.test.ts` fails when a navigable route
has no nav item or has two. Design and the per-item TMF/DB mapping:
[frontend.md](decisions/frontend.md#sidebar-by-tmf-domain-and-db-area-2026-11-20-issue-414),
reordered by [the account hierarchy](decisions/frontend.md#sidebar-by-the-account-hierarchy-2026-11-25-issue-457),
with [System admin-only](decisions/frontend.md#system-admin-only-with-wholesale-and-settings-2026-11-25-issue-467).

### Logging settings

`/settings/logging` (System, admin only) shows the effective log level (badge), the base
level (`WARNING`, `INFO` or "Default (`<envLevel>`)"), the debug state ("Debug until 14:35:00, 23 min left"
or "off") and the last change (`updatedBy`, time in the business zone), from `GET /internal/v1/logging`.
The base level is a select (Default, INFO, WARNING) with Save, sent as `PUT {baseLevel}` (`null` for Default).
"Debug 15 min", "Debug 30 min" and "Debug 60 min" send `PUT {debugMinutes: n}`; "Stop debug" (shown only while
debug is active) sends `{debugMinutes: 0}`. The time left counts down locally (display only); the screen
re-reads every 30 s and after each PUT. A `user` opening the route gets "Not allowed" (#467); an API
refusal shows in the usual error state. The PUT bodies are pinned in `LoggingSettings.test.tsx` and
`tests/internal/test_ui_requests.py`; the operations are excluded from the MCP parity check.

### Sign-in, operator menu and users

The UI checks `GET /internal/v1/session` before loading the shell, business context or
any screen. An expired session opens `/sign-in`, preserving the requested local path
and query for after sign-in. Initial passwords and admin resets force Change password
before any protected screen. Password changes revoke the current session too, so the
operator signs in again. Passwords stay in form state; server failures clear password
fields and closing a form discards them. No token or password is kept in browser storage.

The sidebar operator menu shows username and role, Change password and Sign out; admins reach
Users in the System section. `/users` lists username, role, active state and last sign-in in the business
time zone. New user sets an initial password and role; Edit sends only changed role and
disabled fields; Reset password forces another first change. Self-disable is unavailable.
The server enforces the last-active-admin rule and displays its rejection in the form.
A non-admin opening `/users` sees Not allowed without a users-list request.

Session and user writes send `X-Bss-Request: 1`. User PATCH bodies use
`application/json`, as the internal specification requires; TMF PATCH continues to use
the existing merge-patch helper. Component tests pin both bodies and headers, with
real-request counterparts in `tests/internal/test_ui_requests.py`.

Browser tests use `tests/e2e_users.py` to prepare random local-only admin and user
identities. The ordinary seed still creates no users. Credentials live only in ignored
`frontend/.e2e/credentials.json`; cleanup disables the fixture users, revokes sessions
and removes that file. The browser exercises forced password change, admin forms,
ordinary-user denial and sign-out as well as the existing billing screens.

### Billing accounts list (`ui.subscribers.list`) - `screens/Subscribers.tsx`

Route `/billing-accounts` (#457; "Subscribers" before, the internal ids keep the old name).
Ledger v2 slice 5: PageHeader shows the filtered count and New billing account action. The
300 px search (Name, BA id or subscriber no.) has an icon and `/` focus shortcut outside
editable fields. Account state and mode filters retain counts; Reset filters appears when
active. Negative balance N stays at the right. The page table shows Name, copyable BA Id,
account StatusPill, Mode, Products, Cycle day (— for prepaid), and Balance plus the currency when all loaded accounts share one, otherwise Balance.
Each amount shows its own account currency. Over limit appears strictly below the negative credit limit. Query-aware
no-results names the active Status and Mode. A row opens the card; reads are unchanged.
The **No service address** chip (`ui.subscribers.noServiceAddress`, #207) lists the prepaid
accounts with live lines and no service address (`serviceAddress=missing`).
API: `GET /tmf-api/accountManagement/v5/billingAccount` (all pages),
`GET /tmf-api/productInventory/v5/product?status=active&fields=billingAccount` (all pages).

### New subscriber (`ui.subscribers.new`) and Edit subscriber (`ui.subscriber.edit`) - `screens/SubscriberForms.tsx`

Ledger v2 slice 3b2b2b2: inline information, warning and validation messages use shared Notes with their existing text and markers.

A subscriber is three TMF resources; a billing account with history cannot be deleted (it
can be Closed). **+ New subscriber** (list header): a person
(given + family name) or an organization (name), the account name (default "<name>
main"), postpaid billing cycle day 1-28 (default 1), optional email and phone contact media, and
an optional credit limit; the currency is the UI currency. Empty contact fields are omitted from
the party body. Three calls in reference order: the party (TMF632), the customer engaging
it with status **Active** (TMF629), the billing account (TMF666, `BssBillingAccount`, the
credit limit as an exact number token). TMF defines no composite operation, so a failure
undoes what was created, newest first: a failed account DELETEs the customer and then the
party, a failed customer the party. If an undo fails too, the error lists the records left
(type, name, id) with a link to Parties. On success the
new card opens. **Edit** (card header) loads the party, customer and account and offers
the names, the customer status (Created / Active / Inactive), the account name, the
account state (Active / Suspended / Closed, with a note that a non-Active account takes no
new orders while its products keep billing) and the credit limit (empty = none). Save
sends merge patches of **only what changed**, party, then customer, then account
(`creditLimit` as an exact token, or `null` to remove it); a failure names what was
already saved. The cycle day and the currency cannot be changed (the backend refuses).
API: `POST/PATCH /tmf-api/partyManagement/v5/{individual|organization}`,
`POST/PATCH /tmf-api/customer/v5/customer`,
`POST/PATCH /tmf-api/accountManagement/v5/billingAccount`.

### Subscriber card (`ui.subscriber.card`) - `screens/subscriber/` (`SubscriberCard.tsx` and one file per tab, #707)

Ledger v2 slice 6a: the identity header has account/customer statuses, a PREPAID or POSTPAID Tag, BA Id, customer number, financial-account and Orders links, and the prepaid daily schedule. Add product is secondary. More actions opens Record payment for postpaid and offers Delete… only for an empty deletable account. Slice 6b1 adds both full-width MoneyStrips and a semantic Account KeyValue summary with the existing Refund action and financial-account link. Prepaid shows the loaded ledger/reserved/available equation, earliest paid-through with a business-date relative hint, shortfall, suspension causes and Commands link; its primary is Top up and Hold replaces the strip label Hold funds. Postpaid shows Balance, strict over-limit warning, cycle/next bill and bill dues, with primary Record payment. Prepaid balance failures render a Note below the strip. Slice 6b2 adds hash-linked Overview, Bills, Payments, Charges, Transactions, Account and prepaid-only Balance actions/Commands tabs. Existing panels remain mounted in hidden panes, preserving eager reads, retries, polling and dialog state. Counts reuse loaded lists; histories display 20+ at the loaded limit. Overview reserves a 320 px rail (400 px at 1536 px) beside its existing products; slice 7a adds Recent activity from the first eight already loaded transactions, with signed amounts, balance after, empty/error states, a prepaid ledger note and an All transactions link selecting its tab. Slice 7b adds compact products with separate Status and Since columns, one ellipsis action menu, and full-width pending-change/Undo sub-rows. Next charge remains a Since caption; Number has no value in the loaded summary, so its lazy dialog remains a menu action. Account summary and Refund live in Account; Bills contains Record payment and Bill now. Accepted watches render in the Overview In progress panel as Accepted, worker/funding/scheduled, and completion/failure steps. They stay mounted through card reloads and tab changes; last-check times use the business zone, and capped watches link to account-filtered Orders or Prepaid commands. Settlement keeps the existing immediate dismissal and toast.


Ledger v2 slice 3b2b2b2: inline information, warning and validation messages use shared Notes with their existing text and markers.

Ledger v2: account/product StatusPill, copyable BA Id in the meta line, and neutral-positive movement Amounts. Product actions use the shared keyboard Menu in a document-body portal, positioned below its trigger or flipped above when needed, and dismissed on scroll/resize; labels and markers stay.

Header with name, state, customer number, billing account (`BA-xxxxxxxx`), customer
status, and **+ Add product** (disabled for a non-Active account, with the reason - the
same rule ordering enforces). Billing account panel: balance, currency, cycle day (and the
next cycle), credit limit, available incl. credit. Active products (offering, code,
specification, start date (Starts for future dates), next charge, price, status note for `created` /
`pendingTerminate`), charge history (period, "N of M" days when prorated, amount) and
transaction history (signed amount, balance after).
API: `GET .../billingAccount/{id}`, `GET /tmf-api/customer/v5/customer/{id}`,
`GET /internal/v1/billingAccount/{id}/products`, `.../charges?limit=20`,
`.../transactions?limit=20`.
**Delete** (`ui.subscriber.delete`, confirmation `ui.subscriber.deleteConfirm`) is in the header for
a postpaid account whose loaded products, charges, transactions and bills are all empty:
`DELETE .../billingAccount/{id}`, then the Subscribers list; a 409 says to close it instead. The
Edit form's **Financial account** select (`ui.subscriber.financialLink`, from
`GET .../financialAccount?relatedParty.id=`) links or unlinks (`financialAccount` ref or `null` in
the PATCH).

### Service address (`ui.subscriber.serviceAddress`) - `screens/ServiceAddress.tsx`

On the card's Account tab, for every account: the address lines or "—", **Set / Edit service
address** (`ui.subscriber.serviceAddress.edit`, form `ui.subscriber.serviceAddress.form`:
street, optional second line, city, state select, ZIP, country US read-only, Account PIN) and
**Remove** (`ui.subscriber.serviceAddress.remove`, a confirmation). A prepaid account without
one shows "No service address: new prepaid lines are refused and charges are taxed at the
flat rate" in the header (`ui.subscriber.serviceAddress.missing`) with a link to the dialog.
Each write is `PATCH .../billingAccount/{id}` `{contact: [...]}` with the whole contact array
(the serviceAddress entry replaced, added or dropped); a 422 shows at the named input; the PIN
goes in `X-Account-Pin` only when typed. After a `serviceAddressRequired` refusal Add product
offers **Set service address…** (`ui.addProduct.serviceAddress`). Tax lines of a charge
(`ui.bills.rateDetail.taxLines`) show in the rate detail and under each renewal history row.
Decision: [frontend.md](decisions/frontend.md#service-address-and-tax-lines-2026-11-15-issue-207).

### Usage tab (`ui.subscriber.usage`) - `screens/UsageTab.tsx`

Prepaid-only tab, before Balance actions, on the subscriber card (`#usage`). It is mounted only while shown, so the card makes no usage request until it is opened. Lines are the account's plan and pay-as-you-go products (a select when there are several). Allowance panel from `GET /internal/v1/usage/summary?product.id=`: the period (end excluded), one bar per kind (data, voice, SMS) with used / included / remaining and the server's percent, a tick at 80%, the `80% reached` and `100% reached` badges from `thresholds`, a Throttled badge, and for a pay-as-you-go line the balance, unrated records and a Barred badge; a kind with nothing included shows only used. Nothing is computed in the UI. Records panel from TMF635 `GET /productUsage?product.id=` (newest first, 25 per page, Previous/Next; Next while the app sends `Link: rel="next"`, #312): time in the business zone, kind, quantity, rating status (`Not rated`, `Rated` or `Rejected`; `ui.subscriber.usage.status`), the first `usageProductPrice` as amount/currency, name and rounding unit when rated (`ui.subscriber.usage.appliedPrice`), and Roaming and Throttled tags. Rated charges and their ledger transactions use the applied usage-price name. The summary and the records fail and retry independently. Read-only: no write request.

### Messages tab (`ui.subscriber.messages`, `ui.subscriber.consent`) - `screens/subscriber/MessagesTab.tsx`

Tab on every subscriber card (`#messages`, before Account), mounted only while shown, so the card makes no message or consent request until it is opened. It is about the account's **customer**: a customer with two accounts sees the same messages and consent on both. Decision: [notifications.md](decisions/notifications.md), [frontend.md](decisions/frontend.md#messages-tab-and-consent-2026-11-14-issue-222).

- **Marketing consent** from TMF644 `GET /partyPrivacyAgreement?engagedParty.id=` shows the latest choice for each channel (SMS, email), with its time, source and operator. It shows "Not opted in" when there is no recorded choice. Opt in / Opt out opens `ui.subscriber.consent.record`, which requires a source of up to 200 characters and posts a TMF644 agreement. The history table shows the latest 100 decisions. Transactional messages need no consent.
- **Messages** from TMF681 `GET /communicationMessage?receiver.party.id=` (25 per page, newest first, Previous/Next by `Link: rel="next"`): time (sent; else "tried" for the last attempt; else "due" for a scheduled one), channel, event (or "Operator message") with a Marketing tag, the address, the state pill (Queued, Retrying, Sent, Cancelled, Failed) with the reason (no marketing consent, no address, cancelled by an operator) and the last error.
- **Detail** (row click, `ui.subscriber.messages.detail`): `GET /communicationMessage/{id}` with the subject, content, receiver, sender, attempts, error and the original of a resend. An unsent message (Queued, Retrying) offers **Cancel message** (`PATCH` `{"@type": "CommunicationMessage", "state": "cancelled"}`); any other offers **Resend** (`POST /internal/v1/notification/message/{id}/resend` with `{}`), disabled without an address.
- **New message** (`ui.subscriber.messages.new`): SMS or Email, Transactional or Marketing, subject (Email only, required) and text; TMF681 `POST` with the customer as `receiver[0].party` (the server takes the address from the customer's contact media), `characteristic` `category`, and the sender `bss admin`. A marketing message without an opt-in comes back `cancelled` / `noConsent` and the toast says "Not sent: no marketing consent".
- Writes: a 4xx shows the server's reason and the action stays available; any other failure asks to check the list first and disables the action. Bodies are pinned in `subscriber/SubscriberCard.messages.test.tsx` and replayed by `tests/internal/test_ui_requests.py::test_messages_and_consent_as_the_ui_sends_them`.

### Security tab (`ui.subscriber.security`) - `screens/subscriber/SecurityTab.tsx`

Tab on every subscriber card (`#security`, after Messages), mounted only while shown, so the card makes no PIN, lock or audit request until it is opened. Like Messages it is about the account's **customer**. Decision: [accounts.md](decisions/accounts.md#account-security-pin-verification-locks-and-audit-issue-193-epic-182), [frontend.md](decisions/frontend.md#account-security-ui-2026-11-14-issue-226).

- **Account PIN** (`ui.subscriber.security.pin`) from `GET /internal/v1/security/pin/{customerId}`: Set or Not set, when and by whom, the reason, wrong attempts and, while locked, the lockout end. The PIN itself is never returned or shown. **Set PIN** / **Reset PIN** (`ui.subscriber.security.setPin`) opens `ui.subscriber.security.pinDialog`: a new PIN (6 to 8 digits, checked before sending) and a reason (3 to 500 characters), `PUT` `{"pin", "reason"}`.
- **Line locks** (`ui.subscriber.security.locks`): one row per live product of the account (not terminated), each from `GET /internal/v1/security/lock/{productId}` (SIM swap and port-out lock, last change, by whom, reason). **Change locks** (`ui.subscriber.security.changeLocks`) opens `ui.subscriber.security.lockDialog`: two checkboxes and a reason, `PUT` `{"simSwap", "portOut", "reason"}` with both flags. The Account PIN field appears only when a set lock is being cleared, and its value goes in the `X-Account-Pin` header.
- **Audit log** (`ui.security.audit`) from `GET /internal/v1/security/audit?customer.id=` (newest first, 25 per page, Previous/Next): when, who, action, outcome (a refusal shows its code), reason (the agent's words for a PIN or lock change), verification and the line. Action and outcome filters (`ui.security.audit.action|outcome`) go to the server. Read only. The same component is in the Parties customer dialog behind **Audit log** (`ui.parties.customerAudit`), which loads it on request.
- **Account PIN field** (`ui.security.accountPin`, `AccountPinField`) on the sensitive dialogs: Subscriber number (number change and Change SIM), Number Transfer PIN (already there), the Parties party edit when the contact media change (email, phone, postal address), and clearing a lock. It is sent only when typed, as `X-Account-Pin`, never in a body or URL, and is cleared after a successful write.
- Refusals: `pinRequired`, `pinInvalid`, `pinNotSet`, `pinLocked`, `simSwapLocked` and `portOutLocked` get operator sentences (`ACCOUNT_SECURITY_ERRORS` in `api/orderErrors.ts`). A rejected order shows them through `orderRefusal`; a 403 shows them through `explain`, because `ApiError` now carries the TMF Error's business `code`. Bodies and the header are pinned in `subscriber/SubscriberCard.security.test.tsx`, `Numbers.test.tsx` and `Parties.test.tsx`, and replayed by `tests/care/test_account_security.py::test_security_requests_as_the_ui_sends_them`.

### Balance actions (`ui.subscriber.prepaid.history`, `ui.subscriber.prepaid.historyDetail`) - `screens/PrepaidHistory.tsx`

The prepaid tab also shows Account total (`ui.subscriber.prepaid.accountTotal`): a KeyValue
for the account's TMF654 accumulated balance, independently loaded by `partyAccount.id`,
with its currency and separate loading/error/retry handling.

Ledger v2 slice 3b2b2b2: inline information, warning and validation messages use shared Notes with their existing text and markers.

Ledger v2: balanceAction StatusPill keeps custom labels; signed Amounts stay neutral for credits.

Prepaid cards only, above Charge history. Lists the account's top-ups, holds, adjustments and
transfers (requested time, action, signed amount, status, note), newest first; the account's
own actions and the transfers it received are merged and de-duplicated. A row opens a dialog
fetched fresh: id, kind, status, amount, dates, reason, description, payment method, hold expiry,
sender and receiver with links to their cards, transfer cost and who pays it, product. Reloads
with the card. Transaction history also lists Adjustment, Reversal, Transfer in/out.
API: `GET /tmf-api/prepayBalanceManagement/v4/balanceActionHistory?partyAccount.id=` and
`?receiverBucket.id=`, `.../balanceActionHistory/{id}`, `.../bucket/{id}` (receiver name).

The dialog also writes (`ui.subscriber.prepaid.cancelTopup`, `cancelAdjustment`, `releaseHold`,
`removeFailed`, `editNote`): Cancel top-up / Cancel adjustment (completed) and Release hold
(created) each ask Yes/No and send `PATCH {topupBalance|adjustBalance|reserveBalance}/{id}`
`{"status":"cancelled"}` (a hold also repeats its `reason`); Remove (failed, any kind) sends
`DELETE .../{id}`; Edit note (not failed, not transfers) sends the status and the changed
`reason`/`description`. A 409 is shown in the dialog; success toasts and reloads the card.

### Deactivate a product (`ui.subscriber.deactivate`)

Ledger v2 slice 3b2b2b2: inline information, warning and validation messages use shared Notes with their existing text and markers.

A destructive button per product with an inline confirm. It places a **TMF622 order with
one delete item, effective today** (no `requestedStartDate`): a started product ends today
(not billed from today); one not started yet is cancelled. A rejected order shows its
reasons.
API: `POST /tmf-api/productOrderingManagement/v5/productOrder`.

### Product actions (`ui.subscriber.productActions`) and pending changes

An applied status change today exposes Undo suspension or Undo resumption in the product
menu (`ui.subscriber.undoStatusChange`), replacing the opposite status action. It cancels
the referenced order with the existing cancelProductOrder request. Future suspensions
retain their pending-line Undo; errors stay beside the product.

Ledger v2 slice 3b2b2b2: inline information, warning and validation messages use shared Notes with their existing text and markers.

**Actions ▾** on a product row lists what the row allows: **Suspend…** (`ui.subscriber.suspend`,
active, no pending status change), **Resume…** (`ui.subscriber.resume`, suspended but not by
funding or the account, no pending status change) and **End on a date…**
(`ui.subscriber.endOnDate`, no end set). Each opens a dialog (`ui.subscriber.productChange`)
with a date and an explanation, and places one TMF622 order: a `modify` item with
`product.status` (suspend, resume) or a `delete` item, `requestedStartDate` noon of the date.
Dates start at today in both modes. A prepaid Suspend/Resume dated later stays `inProgress` until its day (the worker applies it) and adds "Paid days are not extended by a suspension." A rejected order shows
its reasons in the dialog; an `inProgress` one is followed like any prepaid order. Pending
changes (`pendingChanges` of the internal products) show under the product ("Suspends on ...",
"Changes to X on ... (waits for funds)") with **Undo** (`ui.subscriber.undoChange`: a
`cancelProductOrder` of that order; a 409 shows in the row). A funding-suspended prepaid product
shows its shortfall and **Top up** (`ui.subscriber.topUpProduct`). Deactivate stays beside the menu.
API: `POST .../productOrder`, `POST .../cancelProductOrder`,
`GET /internal/v1/billingAccount/{id}/products`.

**Change offering…** (`ui.subscriber.changeOffering`, active or suspended, no end, no pending
offering change; prepaid needs `paidThrough`) opens `ui.subscriber.offeringChange`: pick an
active offering using the current offering's product specification (not the current one),
with its price at the selected change date's business-zone midnight and no catalog reload;
see the first-charge preview for the date, submit one
`modify` item with the new `productOffering` (no status). Postpaid: date from today, default the
next charge date; the old offering is billed until D-1 and the new one from D. Prepaid: the date
is fixed to `max(paidThrough, today)`, the change applies at a funded renewal and shows as a
pending change until then (Undo). API adds `GET /internal/v1/billingAccount/{id}/firstCharge`.

### Bills (`ui.subscriber.bills`), bill dialog (`ui.subscriber.billDetail`), hold/release (`ui.subscriber.billHold`), record payment (`ui.subscriber.recordPayment`) - `screens/Bills.tsx`

Ledger v2 slice 3b2b2b2: inline information, warning and validation messages use shared Notes with their existing text and markers.

Ledger v2: bill StatusPill; hold actions use quiet negative buttons.

The bill lifecycle (docs/archive/bill-lifecycle-design.md section 6). The Billing account panel
adds **Due on bills** (outstanding, with "N overdue · amount" in red and "N on hold") and
**Unused credit**. The **Bills** panel lists the account's bills newest first: bill no.
(`BL-xxxxxxxx`), bill date, due date ("overdue" when due before the business date with
something remaining; "credit note" instead of a date for a negative bill), amount due,
remaining, state pill (settled green, sent / partiallyPaid amber, onHold red, new /
validated blue - existing token colours only). A row opens the **bill dialog**: state,
period, due date, amounts, the charges on the bill, what paid it (payments and credit
notes, automatic or explicit, with the time), its state history (cause and operator), and
**Put on hold** / **Release** with an inline confirm - offered exactly as the server's
`allowedStates` says (release sends the state the allocations imply). A change closes the
dialog, toasts and reloads the card. **Record payment** (header button, any account
state): amount, method (bankTransfer / card / cash / Other with a name), and optionally
**Apply to specific bills** - the open bills (not on hold) with amounts prefilled oldest
first up to the payment, editable; more than a bill's remaining amount, or more than the
payment in total, is refused before anything is sent. Every amount goes out as an exact
JSON number token (`jsonWithAmounts`). The toast says how many bills it paid now, or that
it is kept as credit. The UI never allocates anything itself.
API: `GET .../customerBill?billingAccount.id=` (TMF678, all pages),
`GET /internal/v1/billingAccount/{id}/settlement`, `GET /internal/v1/customerBill/{id}`,
`PATCH /tmf-api/customerBillManagement/v5/customerBill/{id}` (`{"state": ...}`, merge
patch), `POST /tmf-api/payment/v4/payment` (`paymentItem[]` when lettered).

### Refunds and on-demand bills - `screens/AccountActions.tsx`

**Refund unused credit** sits beside Unused credit. Refundable credit is the lesser
of unused credit and positive account balance; the server rechecks it when saving.
The dialog records an already completed payout with amount, method and an optional
description, including for Closed and Suspended accounts. It does not send money.
The card reloads after recording; **Recorded refunds** shows payout dates, amounts,
methods and descriptions, while Transaction history retains **Refund paid out**.

**Bill now** in the Bills heading queues a request, with no amount or date input.
The confirmation explains that processing waits for a successful account run from
tomorrow onward. **Bill requests** shows progress, terminal states and explanations;
**Open bill** opens the resulting bill in the existing dialog. One pending request
disables another submission. Status refreshes every five seconds for up to three
minutes, then offers manual Refresh. Uncertain writes are never automatically retried;
the dialog asks the operator to check the recorded refund or request first.

API: GET/POST `/tmf-api/payment/v4/refund` (`account.id` list filter), GET/POST
`/tmf-api/customerBillManagement/v5/customerBillOnDemand` (`billingAccount.id`
list filter). Both lists read all pages. Markers: `ui.subscriber.recordRefund`,
`ui.subscriber.refunds`, `ui.subscriber.billNow`, `ui.subscriber.billRequests`.

### Add product (`ui.subscriber.addProduct`, `ui.addProduct.saveDraft`, `ui.addProduct.saveDraftChanges`) - `screens/AddProduct.tsx`

Ledger v2 R10: an L Dialog identifies the subscriber, BA id and account mode. Its left column contains a filterable radio list of Active, sellable offerings (name, code, specification and the price valid at the selected start date's business-zone midnight), the optional number pickers (a filtering Combobox of unlocked, available numbers: the number, plus its name when that adds something), start date (min = business date) and funding/credit notes. The dedicated right rail contains the **first-charge preview computed by the backend**. The footer records the business-zone response time as “Preview from the server · HH:MM:SS”; the primary is **Add {offering name}** (**Add product** before selection), with **Adding…** while busy.

The postpaid preview shows amount, period, billable days of period days, price, proration, the following full period, **Balance after unbilled charges and this one** (the account's `settlement` read as `unallocatedCredit − outstanding`, minus this charge; "—" while it loads or fails; also in the Resume and Change offering previews), when it is charged and billed, and a credit-limit warning that never blocks. Confirm places a TMF622 add order; a rejection shows its reasons. The copy follows the end-of-day rule: an order completed today is charged by the run of max(start, tomorrow).

**Commitment** (`ui.addProduct.term`, #430): an offering with several commitment terms
(TMF620 `productOfferingTerm` with a duration) asks for one; Add stays disabled until it is
chosen and the add item carries `itemTerm [{name}]`. An offering with one term shows it as a
note (the server applies it); refusals (`termRequired`, `termUnknown`, `termNotOnPrepaid`)
show their mapped copy.

**Bundle members** (`ui.addProduct.bundle`, #531): a bundle offering (TMF620 `isBundle` with
`bundledProductOffering`) lists its member offerings with a count each, at the default of its
`bundledProductOfferingOption` and limited to its lower and upper limits (at least 1 when the
default is above 0: a member count left out is the server's default). Add stays disabled while
a count is out of range; the add item carries the members as nested add items `1.1`, `1.2`, ...
Member lines take pool numbers (no number field per member). Qualification is not offered for a
bundle: the order checks its members. On the subscriber card each member is listed right under
its bundle (`ui.subscriber.bundleMember`: "Part of ...", no price, no Suspend, Resume, Change
offering, Deactivate or Undo), and the bundle says its actions include them
(`ui.subscriber.bundle`).

On a **prepaid** account (`ui.addProduct.prepaidPreview`) the preview shows period, price, “paid in full in advance”, **Required now** (or **Required on {date}**), Available, Shortfall (only when > 0) and Ledger after (start today only). A shortfall with a start today adds the warning, disables the secondary Add action and makes **Top up {amount} {currency}…** (`ui.addProduct.topUpShortfall`) the primary; it closes this dialog and opens the card's Top-up form with the amount typed in. A future start only shows an information hint and leaves Add enabled because funds are checked on its start date. Save as draft stays available. Prepaid copy says Paid from the balance on <date> and omits the cycle day.
API: `GET /tmf-api/productCatalogManagement/v5/productOffering?lifecycleStatus=Active&isSellable=true`,
`GET .../productOfferingPrice?priceType=recurring`,
`GET /internal/v1/billingAccount/{id}/firstCharge?productOffering.id=&startDate=`,
`POST .../productOrder` (`requestedStartDate` = noon of the date in BILLING_TZ).

### Product catalog (`ui.catalog.list`) - `screens/Catalog.tsx`

Ledger v2 slice 3b2b2b2: inline information, warning and validation messages use shared Notes with their existing text and markers.

Ledger v2: lifecycle StatusPill and quiet negative destructive actions.

Ledger R9: counted PageHeader, keyboard Tabs and lifecycle groups in In design → Active → Retired order with filtered counts and sellability hints. Columns show offering/name/code, lifecycle, recurrence, price in the UI currency and Updated (unavailable → “—”). Every `isSellable=false` row also has a **Not sellable** Tag (`ui.catalog.notSellable`), regardless of lifecycle. Search by code or name and counted lifecycle segments reuse loaded rows. Specification and validity remain accessible on each row. A Note explains the one-way lifecycle.
The L offering detail shows lifecycle progress, price figure, KeyValue attributes and a compact Prices table; existing edit/delete move into the header Offering actions Menu. Activate…/Retire… and Change price… retain their confirmations and requests. No transition dates are invented. Specifications, Categories, Catalogs and Import/export use page tables and existing list states; job statuses use catalogJob pills.
API: `GET .../productOffering`, `GET .../productSpecification`,
`GET .../productOfferingPrice?priceType=recurring` (all pages).

### Specifications tab (`ui.catalog.specifications`), `ui.catalog.newSpecification`, `ui.catalog.editSpecification`, `ui.catalog.deleteSpecification` - `screens/Specifications.tsx`

Ledger v2 slice 3b2b2b2: inline information, warning and validation messages use shared Notes with their existing text and markers.

Ledger v2: lifecycle StatusPill and quiet negative destructive actions.

Second tab of the Catalog screen: specifications with status, brand, version, the number of
offerings using each and the last update; search by name or brand. **+ New specification**
and a row's dialog edit name, description, brand, version, product number and the lifecycle
(forward step only); Delete is offered only when no loaded offering uses it (the server's 409
still shows). **New offering** has **New specification...**, which preselects the new one.
API: `POST|PATCH|DELETE .../productSpecification` (merge patch of changed fields only).

G4b: **Requires a subscriber number** stores the `msisdn` resource-specification reference.
After the server refuses a requirement change on an ordered specification, the checkbox
returns to its saved state and becomes read-only, with the server message shown in place.
Characteristics have name, string/integer/boolean value type, description, configurable,
and comma-separated values (first is default); add/remove rows in the same editor.
They are descriptive documents with no ordering behaviour. Predefined boolean values
are unavailable because the catalog API rejects that subtype's values; boolean metadata
is stored without a value list. Existing unrelated references and untouched documents stay.

Product's Subscriber number dialog explains when its offering does not use numbers.
New subscriber explains that the product added after account creation asks for a number
when required. Transfer refusal explains why only products requiring numbers can send.
The disposable numbered prepaid transfer browser scenario is written in
`frontend/e2e/numbered-transfer.spec.ts` for execution in R16.


### Categories and Catalogs tabs (`ui.catalog.categories`, `ui.catalog.catalogs`) - `screens/Classification.tsx`

Ledger v2 slice 3b2b2b2: inline information, warning and validation messages use shared Notes with their existing text and markers.

Ledger v2: lifecycle StatusPill; category indentation uses a runtime CSS variable.

**Categories** is a tree by parent (roots first, indented) with status, offering count and
subcategory count; search by name. **+ New category** (`ui.catalog.newCategory`) and a row's dialog
(`ui.catalog.editCategory`) edit name, description, parent (the select leaves out the category and
everything below it), lifecycle (forward step only), validity (an end needs a start) and the
offering membership (a checkbox list; a changed membership is sent as the whole array). Delete
(`ui.catalog.deleteCategory`) is offered without subcategories and offerings; the server's 409
(catalog membership) still shows. **Catalogs** lists name, type, status and root category names;
**+ New catalog** (`ui.catalog.newCatalog`) / edit (`ui.catalog.editCatalog`) take name, description,
type, lifecycle, validity and the root categories (roots only); Delete (`ui.catalog.deleteCatalog`)
is always offered.
API: `POST|PATCH|DELETE .../category`, `.../productCatalog` (merge patch of changed fields only).

### Import / export tab (`ui.catalog.jobs`) - `screens/CatalogJobs.tsx`

Ledger v2 slice 3b2b2b2: inline information, warning and validation messages use shared Notes with their existing text and markers.

Ledger v2: quiet negative destructive actions and CSS-based form styling.

One list of import and export jobs (newest first): kind, status, created, completed and the first
line of the error log; a row opens the job (`ui.catalog.job`, full error log, Download for a
succeeded export, Delete). **Export...** (`ui.catalog.export`) takes a scope (Everything or one
catalog) and offers **Download** (`bss-catalog-<date>.json`) and **Copy as import** on success.
**Import...** (`ui.catalog.import`) takes a `.json` file or pasted JSON (checked: valid JSON,
at most 1,000,000 bytes) and shows a failed job's whole error log in the dialog
(`ui.catalog.errorLog`). Delete (`ui.catalog.deleteJob`) removes the record only: "Nothing it
imported is undone." No polling: a job finishes within its request.
API: `GET|POST|DELETE .../importJob`, `.../exportJob`.

### Offering detail (`ui.catalog.offeringDetail`), lifecycle step (`ui.catalog.lifecycle`), change price (`ui.catalog.changePrice`)

Ledger v2 slice 3b2b2b2: inline information, warning and validation messages use shared Notes with their existing text and markers.

The detail dialog shows the offering and its recurring prices. The lifecycle button offers
**only the next forward step** (In Design -> Active -> Retired) with an inline confirm
(the rule itself is the backend's). **Change price** appears only when the offering has an
open-ended price in the UI currency; it calls the atomic price change, and its copy says
existing products pick up the new price from their next billing period starting on or
after the date, new orders from the date.
API: `PATCH .../productOffering/{id}` (`application/merge-patch+json`,
`{lifecycleStatus}`), `POST /internal/v1/productOffering/{id}/priceChange`.

The dialog also loads `GET .../productOffering/{id}` and shows description, sellable, code,
specification and categories. **Edit offering** (`ui.catalog.editOffering`) patches only the
changed fields among name, description, sellable, validity, code (the `offeringCode` entry;
other identifiers are sent as loaded), specification and categories (checkbox list). **Delete**
(`ui.catalog.deleteOffering`, inline confirm) is offered for an In Design offering with no
attached price; the server's 409 shows. **Add price…** (`ui.catalog.addPrice`) takes a one-time
charge on any kind, monthly recurring on a plan, or Usage on pay as you go. Usage selects KB/MB/GB,
second/minute or message, a positive block amount producing whole bytes/seconds/messages, and a
price per block; an overlapping price of the same kind and currency is refused. Every type takes a
positive amount in the UI currency and a valid-from date of today or later; it POSTs the price,
then PATCHes the offering with every existing price reference plus the new one. Pay-as-you-go
usage prices are listed in the detail (`ui.catalog.usagePrices`). A price line opens the price
dialog (`ui.catalog.priceDetail`): edit name, description and amount (`ui.catalog.editPrice`; a
409 points to Change price); usage type and rounding unit stay fixed (`ui.catalog.usageUnit`), with
the amount labelled Price per block. **End price**
(`ui.catalog.endPrice`, from tomorrow) and **Delete** (`ui.catalog.deletePrice`). API:
`GET|PATCH|DELETE .../productOfferingPrice/{id}`, `POST .../productOfferingPrice`,
`PATCH|DELETE .../productOffering/{id}`, `GET .../category`.

### New offering (`ui.catalog.newOffering`)

Ledger v2 slice 3b2b2b2: inline information, warning and validation messages use shared Notes with their existing text and markers.

Modal: explicitly labelled code (upper-cased), name, description, Sellable (default on),
specification, Categories multi-select loaded from TMF620, price and recurrence, valid from,
valid to (inclusive in the UI, sent as the next midnight). Creating is **two TMF620 calls**, as
the spec models it: the price first, then the In Design offering referencing it and carrying the
new attributes; if the second fails the unattached price stays (it can never price anything) and
the error is shown. API: `GET .../category`, `POST .../productOfferingPrice`,
`POST .../productOffering`.

**The write requests are pinned on both sides**: component tests assert the exact bodies
(`frontend/src/screens/*.test.tsx`), and `tests/internal/test_ui_requests.py` replays the same
bodies against the real API.

### Network provisioning (`ui.network.commands`, `ui.network.command`, `ui.network.retry`, `ui.network.refused`, `ui.network.acknowledged`, `ui.catalog.networkProfile`, `ui.catalog.offeringNetworkProfile`) - `screens/NetworkCommands.tsx`

Issue #205 ([decisions](decisions/network.md)). A *Network* section in the order and product dialogs lists the network commands of that order or product (kind, state pill, due, attempts, last attempt, next attempt, last error, refusal code); it is absent when there are none. **Retry** only on an `exhausted` command; a refused one shows that it is final. A command the network accepted (`acknowledged`, #660) shows the network's state, reference and acceptance time and says it is not sent again; an exhausted one the network had accepted says that Retry asks again. The specification dialog's *Network profile* section edits the eight profile characteristics; the offering edit dialog narrows each declared value.

**Postpaid lines (issue #733)** wait for the network too. The order watch
(`ui.subscriber.networkOrderWatch`, `screens/PrepaidOrderWatch.tsx`) follows the order itself,
which has no prepaid command: waiting for the network, completed, or refused with the network's
reason. A postpaid line the network never activated is marked **Not on the network**
(`ui.subscriber.notOnNetwork`) on its product row: suspending it changes the BSS only.

### Multi-line prepaid (`ui.catalog.multiLineTiers`, `ui.subscriber.multiLineDiscount`, `ui.subscriber.dataPool`) - `screens/Catalog.tsx`, `screens/MultiLine.tsx`, `screens/UsageTab.tsx`

Issue #380, the UI of multi-line discounts (#196) and pooled data (#379). Decision:
[frontend.md](decisions/frontend.md#multi-line-prepaid-ui-2026-11-21-issue-380).

- **Catalog:** a plan's offering detail has a **Multi-line discounts** group
  (`ui.catalog.multiLineTiers`): its `discount` prices with `unitOfMeasure.units = lines`, by
  minimum lines ("3+ lines · −10.00 USD per line / month · from …"). A plain discount (no
  unit) is not a tier and is not listed. A tier opens in the price dialog, which shows its
  minimum lines (`ui.catalog.multiLineTiers.lines`) and edits name, description and amount like
  any price. **New tier…** (`ui.catalog.multiLineTiers.new`) opens Add price on **Multi-line
  discount** (also offered in its Charge type on a plan), with **Minimum lines** (a whole number,
  2 or more, checked before sending) and **Amount off per line**. The POST carries
  `recurringChargePeriodType` = the plan's (its open recurring price in the UI currency) and
  `unitOfMeasure {amount: N, units: "lines"}`; the reference PATCH keeps every attached price.
- **Specification:** the `dataPool` flag is a row of the network profile section, 0 or 1 like
  the other flags; the server refuses it (422) for an offering without a monthly price.
- **Subscriber card:** "Multi-line −$5.00" (`ui.subscriber.multiLineDiscount`) next to a
  renewal history row's amount (`renewalHistory[].discount`) and as **Discount** on the
  prepaid first-charge quote (`firstCharge.discount`), both from the server. The Usage tab opens
  with a **Data pool** panel (`ui.subscriber.dataPool`) when a plan line is pooled: used of
  included with the percent, left, members and the pool period, from the first plan line whose
  usage summary has a `pooled` entry (read line by line). A pooled line's data bar is titled
  "Data · shared pool" and says whose pool it is (`ui.subscriber.usage.pooled`). A failed pool
  read shows a note; Retry is the Allowance panel's.
- **Rates and bills:** the bill document's line already reads "Plan X (multi-line discount
  −$5.00)". A rate whose TMF678 `description` names the tier shows "Multi-line −$5.00" on its
  row (`ui.bills.multiLineDiscount`) and in its detail (`ui.bills.rateDetail.multiLineDiscount`).
- No new MCP tool: catalog price writes and the usage summary already have one. Bodies are
  pinned in `Catalog.test.tsx` and `Catalog.specifications.test.tsx` and replayed by
  `tests/internal/test_ui_requests.py::test_multi_line_tier_and_data_pool_as_the_ui_sends_them`.

### Percentage discounts (`ui.catalog.percentageDiscounts`, `ui.product.priceAlteration`, `ui.orders.priceAlteration`, `ui.subscriber.percentageDiscount`) - `screens/Catalog.tsx`, `screens/OfferingEdit.tsx`, `screens/PriceAlteration.tsx`

Issue #577, the UI of TMF620 percentage discounts (#532). Decision:
[frontend.md](decisions/frontend.md#percentage-discounts-ui-2026-12-02-issue-577); rules:
[catalog.md](decisions/catalog.md#percentage-discounts-2026-12-02-issue-532).

- **Catalog:** a plan's offering detail has a **Percentage discounts** group
  (`ui.catalog.percentageDiscounts`) beside the multi-line tiers, from the same single read of
  its `discount` prices: "10% off · 1,290.00 USD / month · from …", naming the recurring price
  it alters by either side of the link (the discount's `relyOn`, or the recurring price's
  `discountedBy`). **New percentage discount…** (`ui.catalog.percentageDiscounts.new`) opens
  Add price on **Percentage discount** (also in its Charge type on a plan with a recurring
  price): **Percentage off** (0 < p <= 100, at most 2 decimals, checked before sending) and
  **Discounted price** (`ui.catalog.percentageDiscounts.relyOn`, the offering's recurring prices
  that have not ended, the UI currency's open one first); no amount. The POST carries
  `percentage` as an exact number and `popRelationship [{id, relationshipType: relyOn}]`; valid
  from today it sends no `validFor` (the server starts it now), a later day that day's midnight.
  The reference PATCH keeps every attached price and is where the server checks the link.
- **Price dialog:** a percentage discount shows its percentage
  (`ui.catalog.percentageDiscounts.percentage`), the price it alters
  (`ui.catalog.percentageDiscounts.alters`, read by its `relyOn` id) and that it is frozen once
  it has priced a charge (`ui.catalog.percentageDiscounts.frozen`). Its field is **Percentage
  off, %** (a PATCH of `percentage`); the server's 409 adds "end it and add a new discount".
- **Product page:** "Price today" adds the discount of TMF637 `productPrice[0].priceAlteration`
  (`ui.product.priceAlteration`): "10% discount −1.29 USD / month (name)". The price stays the
  full price.
- **Order dialog:** under the items, "Discount on Basic 10: 10% discount −3.00 USD / month
  (name)" for each item whose TMF622 `itemPrice` has one (`ui.orders.priceAlteration`), the
  discount valid on the requested start date.
- **Add product:** the first-charge quote shows **Percentage discount** "12.5% −$8.13"
  (`ui.subscriber.percentageDiscount`, `firstCharge.percentageDiscount`) beside the multi-line
  **Discount**.
- No new MCP tool or endpoint: the price and offering writes are the ones Add price already
  sends. Bodies are pinned in `Catalog.percentageDiscounts.test.tsx` and replayed by
  `tests/internal/test_ui_requests.py::test_percentage_discount_as_the_ui_sends_it`.

### Roaming and international passes (`ui.catalog.passDays`, `ui.catalog.usageZone`, `ui.subscriber.buyAddOn.passEnd`, `ui.subscriber.usage.zone`, `ui.subscriber.passes`) - `screens/Catalog.tsx`, `screens/OfferingEdit.tsx`, `screens/PrepaidPlans.tsx`, `screens/UsageTab.tsx`

Issue #383, the UI of roaming and international passes (#200). Decision:
[frontend.md](decisions/frontend.md#roaming-and-international-passes-ui-2026-11-22-issue-383).

- **Specification:** the network profile section has five more rows: **Roaming** (0 or 1),
  **Roaming data (MB)**, **Roaming minutes**, **Roaming SMS count** and **International
  minutes**, written like the other profile documents.
- **Offering:** the edit dialog of an add-on has **Pass length (days)** (`ui.catalog.passDays`),
  a whole number from 1 to 30 checked before sending, or empty for an add-on that lasts the
  plan's period. It is the `passDays` productOfferingCharacteristic, sent after the kind in the
  same PATCH; changing the kind away from add-on drops it. The detail shows "Add-on · 7-day pass".
- **Usage prices:** Add price on a usage price has **Zone** (`ui.catalog.usageZone`): Domestic
  (the default, sent as nothing), Roaming or International, sent as TMF620
  `prodSpecCharValueUse` `usageZone`; the overlap check runs per kind, zone and currency. The
  usage price list and the price dialog show the zone, which never changes afterwards.
- **Buy add-on:** the quote is asked with `parentProduct.id` = the plan, and shows **Pass
  length** "7-day · ends 2026-10-08" or **Lasts** "the plan period · ends …"
  (`ui.subscriber.buyAddOn.passEnd`), from the quote's `addOn`. The end is exclusive, like
  every product end on the card.
- **Product rows:** a pass add-on's facts read "Add-on · 7-day pass · plan PRD-… · ends …"; a
  plan row lists its **Live passes** with their end dates (`ui.subscriber.passes`), from the
  products' `passDays`.
- **Usage tab:** the domestic bars stay at the top; a **Roaming** and an **International**
  section (`ui.subscriber.usage.zone`) follow, each with its own bars, only when the summary
  lists that zone (the server lists it when it has an allowance or usage). A record to a
  non-US number carries an **International** flag.
- No new MCP tool: catalog writes, add-on orders and the usage summary already have one. Bodies
  are pinned in `Catalog.test.tsx`, `Catalog.offering.test.tsx` and
  `Catalog.specifications.test.tsx` and replayed by
  `tests/internal/test_ui_requests.py::test_roaming_passes_as_the_ui_sends_them`.

### E911 address (`ui.addProduct.e911`, `ui.subscriber.e911`, `ui.subscriber.e911.edit`, `ui.subscriber.e911.form`) - `screens/E911Address.tsx`, `screens/AddProduct.tsx`, `screens/subscriber/ProductRow.tsx`, `screens/subscriber/Dialogs.tsx`

Issue #384, the UI of the E911 address of Wi-Fi calling lines (#201). Decision:
[frontend.md](decisions/frontend.md#e911-address-ui-2026-11-22-issue-384).

- **Catalog:** the specification's network profile has a **Wi-Fi calling** (0 or 1) row, written
  like the other profile flags; an offering narrows it with the other profile selects.
- **Add product:** on a prepaid account, an offering whose `wifiCalling` is 1 (the offering's
  narrowed value, else the specification's default) shows an **E911 address** group
  (`ui.addProduct.e911`). **Same as service address** is checked when the account has one, with
  the fields shown read-only: the item then sends no place and the server copies the service
  address. Unchecked, the fields (prefilled from the service address) are sent as
  `product.place` (one `RelatedPlaceRefOrValue` of role `e911Address`, a US
  `GeographicAddress`). Without a service address the box is off and disabled and the address
  is required. A 422 shows at its input; `e911AddressRequired` has its refusal copy.
- **Product row:** a prepaid line (not an add-on pack, whose plan line keeps the address) with
  Wi-Fi calling or an address shows **E911:** and the address in one line, or "no address
  registered" (`ui.subscriber.e911`).
- **Edit E911 address…** (`ui.subscriber.e911.edit`) on a started prepaid line with Wi-Fi
  calling or an address, unless a change already waits, opens a dialog
  (`ui.subscriber.e911.form`) with the address fields and the **Account PIN**: a modify item
  whose only content is `product.place`, the PIN as `X-Account-Pin` when typed. On a Wi-Fi line
  the order waits for the network (followed like other accepted prepaid orders); elsewhere it
  completes at once.
- **Pending change:** until the network confirms, the row's pending-change line reads "E911
  address changes to … when the network confirms", with **Undo** (cancels the order), from
  `pendingChanges` kind `e911`.
- No new MCP tool: the order tools already carry `product.place`. Bodies are pinned in
  `subscriber/SubscriberCard.e911.addProduct.test.tsx`, `.e911.test.tsx` and `Catalog.specifications.test.tsx` and replayed by
  `tests/resources/test_e911.py::test_e911_address_orders_as_the_ui_sends_them` and
  `tests/internal/test_ui_requests.py::test_network_profile_and_narrowing_as_the_ui_sends_them`.

### Products (`ui.products`, `ui.products.status`, `ui.products.accountChip`) - `screens/Products.tsx`

Ledger v2 slice 3b2b2b2: inline information, warning and validation messages use shared Notes with their existing text and markers.

Ledger v2: explicit product StatusPill.

R12: PageHeader with filters; `PRD-` and `ORD-` Ids; M detail Dialog with KeyValue and a compact order-items table.

Route `/products` (sidebar Products). TMF637 `product` over every status: server filters status and
`?account=` chip, client filters offering and number. The subscriber search (`ui.products.subscriberSearch`,
#455) sets the chip; the caption says the page is cross-subscriber. Columns: product, offering, subscriber, status,
start, end, number. A row opens the product page (#458, below), which replaced the detail
dialog. Read-only; orders alone change products. Slice 21.

### Product page (`ui.product`, `ui.product.header`, `ui.product.overview`, `ui.product.charges`, `ui.product.usage`, `ui.product.history`) - `screens/ProductPage.tsx`

Route `/products/{id}` (#458), off the sidebar with Products active; a Products row and the product
name on the billing account card (`ui.subscriber.productLink`) open it. Crumbs: Products › offering.
Reads `GET product/{id}` (TMF637), the billing account and the card's
`GET /internal/v1/billingAccount/{id}/products` (this product's price, identities, pending changes,
plan and add-ons; an ended product is not among them and shows no actions).

- **Header:** offering name, `PRD-` id, the line's MSISDN ("—" without one), status pill, start and
  end dates, the billing account link, and the card row's ⋯ menu (`productMenuExtra` in
  `ProductActions.tsx`, shared with the card) opening the card's dialogs with their requests:
  change offering, suspend/resume (and its Undo), end on a date, deactivate, subscriber number
  (also the SIM swap), Number Transfer PIN, device, E911 address. Add-on purchase and top-up stay
  on the card: they need the account's balance.
- **Overview** (`ui.product.overview`): price today, next charge, paid through (prepaid), specification,
  ordered and created dates, the commitment term (`ui.product.commitment`, #430: name and length,
  the last committed day, what ending the product today costs before tax, from the products view's
  `commitment`), the plan facts and renewal history (prepaid), pending changes
  (`ui.product.pendingChange`), the plan of an add-on or the add-on packs of a plan
  (`ui.product.related`), the numbers and SIM (`ui.products.resource`, digits linking to Numbers,
  #477), the device (`ui.products.device`) and the network commands.
- **Charges** (`ui.product.charges`): `GET appliedCustomerBillingRate?product.id=` read whole (one
  product's rows), newest first, 25 a page; a billed charge's bill number opens the bill dialog
  (`ui.product.charges.bill`).
- **Usage** (`ui.product.usage`): the card Usage tab's allowance summary and usage records for this line.
- **History** (`ui.product.history`): the TMF637 order items with Open in Orders
  (`ui.products.orderItems`), then `GET /internal/v1/product/{id}/history`: status changes with
  their cause, offering changes and number and SIM assignments with their dates and order, 20 a page.
  Below them, for administrators, the History panel (next section), open.
- No balance: money stays on the billing account. Tabs other than Overview load on first open.
  Reads are pinned in `ProductPage.test.tsx` and replayed by
  `tests/internal/test_ui_requests.py::test_product_page_reads_as_the_ui_makes_them`.

### History panel (`ui.changes`) - `screens/ChangeHistory.tsx`

Who changed a resource, and when (#870): on the customer dialog, the billing account card's Account
tab, the product page's History tab, the offering detail and the price dialog. Administrators only;
a `user` sees no panel. **Show history** (`ui.changes.toggle`) reads it on request (on the product's
History tab it is open at once): time, change in words (the event type in its tooltip), operator
and request id (its start; a click copies the whole id, which finds the request's log line), newest
first, 20 a page (`ui.changes.previous|next`). Dialogs put the operator and request id under the
change. **Change price** shows on the offering, on the price it ended and on the new one.
API: `GET /internal/v1/changes?resource=&id=`.

### Orders (`ui.orders`, `ui.orders.accountChip`, `ui.orders.detail`, `ui.orders.items`, `ui.orders.cancellations`, `ui.orders.command`, `ui.orders.errors`) - `screens/Orders.tsx`

Ledger v2 slice 3b2b2b2: inline information, warning and validation messages use shared Notes with their existing text and markers.

Ledger v2: explicit order StatusPill.

R12: PageHeader with the state filter; `ORD-` Id; L detail Dialog with KeyValue, compact items (PRD- Ids, Amount prices) and cancellations tables; details and cancel forms use Field.

Route `/orders`. The list is read-only, the dialog writes (slice 10, below). TMF622 `productOrder` pages of 50, newest first as the app serves them (#312), Next while `Link: rel="next"` follows; no total is shown. Existing rows stay mounted during paging; only the first load shows a skeleton. After a write only the changed order is read again (deleted rows are removed), alongside the existing navigation count refresh. State
filter, opening on **Unfinished** (`ui.orders.unfinished`, #455: draft, acknowledged, inProgress, failed;
`?state=all` or `?state=<state>` in the URL), `?account=<id>` chip (the card's "Orders" link
`ui.subscriber.orders`, with `state=all`, or the subscriber search `ui.orders.subscriberSearch`); the
caption says the page is cross-subscriber. Columns: order id,
subscriber (links to the card), state, item actions, requested start, created, completed or
cancelled. A row opens the dialog: header fields, items (action, offering, product, state,
tax-included price), `productOrderErrorMessage`, the order's `cancelProductOrder` rows, and for an
`inProgress` order with a prepaid command a link to `/prepaid-commands?account=`.

Items read Suspend/Resume <product>, Change <product> to <offering>, Change number of <product>, Add <offering>, or End <product>. Snapshot names take precedence; only the open dialog resolves missing product names through one TMF637 GET per distinct product. Target status appears beside item state. Save details reloads the order, keeps the dialog and edit panel open, resets the saved fields and shows “Details saved” in the footer state slot (`ui.orders.detailsSaved`). Write bodies are unchanged.

Dialog writes (`ui.orders.cancel`, `ui.orders.editDetails`, `ui.orders.submitDraft`,
`ui.orders.editDraft`, `ui.orders.deleteDraft`, `ui.orders.draftViaApi`; design section 10): **Cancel
order** (completed, draft, inProgress) posts `cancelProductOrder` with the order and an optional
reason, a 409 shows its reasons; **Edit details** PATCHes only the changed fields of description,
category and priority (0 highest; a cleared one is sent as null); on a **draft**: **Submit** PATCHes
`state: acknowledged` (completed, inProgress followed by the order watch above the list, or
rejected with its reasons in the dialog), **Edit draft** (one `add` item only; other shapes show
"Edit this draft through the API") reopens Add product prefilled and PATCHes `productOrderItem` and
`requestedStartDate`, **Delete** (also on rejected orders) sends DELETE. After an uncertain
result (no response or 5xx) the dialog says it is unsure and offers Refresh.

### Prepaid commands (`ui.prepaidCommands`, `ui.prepaidCommands.accountChip`, `ui.prepaidCommands.detail`, `ui.prepaidCommands.retry`) - `screens/PrepaidCommands.tsx`

Ledger v2 slice 3b2b2b2: inline information, warning and validation messages use shared Notes with their existing text and markers.

Ledger v2: command StatusPill uses the `command` kind mapping (Queued, Completed, Failed (technical)). Slice 13: the table is `density="dense"`, ids are `Id` (`CMD-`, `BA-`, `ORD-`, `PRD-`, `BL-`), and the detail is a `Dialog` (M) with a `KeyValue` list. The Id copies on click and does not open the row.

Route `/prepaid-commands`, sidebar Prepaid > Prepaid commands with a red badge while any command is
`failedTechnical`. Lists the internal prepaid command journal (id, kind, account, state, due date,
attempts, next retry, result), 50 per page, filtered by state and by `?account=<id>` (a removable
chip; the card's "Commands" link, `ui.subscriber.prepaid.commands`, sets it, and so does the account
search `ui.prepaidCommands.accountSearch`, #466). A row opens every
field and the `needs_topup` block (`ui.prepaidCommands.needsTopup`); **Retry** appears only for
`failedTechnical` (POST `.../retry`, no body; a 409 is shown).

### Parties (`ui.parties`, `ui.parties.individuals|organizations|customers`) - `screens/Parties.tsx`

Ledger v2 slice 3b2b2b2: inline information, warning and validation messages use shared Notes with their existing text and markers.

Ledger v2: separate party and customer StatusPill kinds.

Route `/parties`, sidebar **Customers > Parties** (no count request). Two tabs: Individuals and
Organizations (name, status, number of customers, linked billing accounts). Route `/customers`,
sidebar **Customers > Customers** (`ui.customers`, `screens/Customers.tsx`, #457): the customers
(name, status, engaged party, billing accounts) and the same customer dialog. Each list has a name
search and a status filter, so a party or customer without a billing account is reachable. **New individual** and **New organization**
create a party with its type-specific status, optional birth date and email/phone/postal contact
media. Subscriber links go to the card. A row opens the record read with GET
(`ui.parties.individual|organization|customer`). **Edit** (`ui.parties.edit`) patches changed
identity, status, contact media, identification and external-reference fields; a party dialog also
offers **New customer**, defaulting its name to the party and status to Active. Customer edit still
changes name and status alone. The customer dialog lists its billing accounts
(`ui.parties.customerAccounts`), each with an inline-confirmed **Delete**
(`ui.parties.deleteAccount`; the server's 409 shows on the row), and **Add billing account**
(`ui.parties.addAccount`, also in the subscriber card's More actions, `ui.subscriber.addAccount`):
the account step of New subscriber (`ui.account.new`: mode, name, cycle day and credit limit for
postpaid) for that customer. **Delete** (`ui.parties.delete`, a confirmation) is offered unless
the loaded data shows a dependency: a party with customers or owning a financial, party or
settlement account; a customer with billing accounts shows **Remove billing accounts first**
(`ui.parties.removeAccountsFirst`, scrolls to the list) instead; the server's 409 still shows. After an uncertain result the dialog offers Refresh. API:
`GET|POST|PATCH|DELETE .../individual|organization|customer`,
`GET .../billingAccount?fields=name,relatedParty`, and
`GET .../financialAccount|partyAccount|settlementAccount?fields=relatedParty`.

### Party roles (`ui.partyRoles`, `ui.partyRoles.specifications`) - `screens/PartyRoles.tsx`

Route `/party-roles`, sidebar **Customers > Party roles** (title "TMF669 partyRole"), next to
Parties (#649). TMF669 party roles are records: a person or organization in a role other than
customer; they gate nothing. Two sections (Segmented **Roles** | **Specifications**):

- **Roles** (`ui.partyRoles.list`): name, `@type` (PartyRole, Supplier, Producer, Consumer,
  BusinessPartner), role, status, the engaged party (a link to Parties) and the specification,
  50 per page, newest first. Filters on the server: `@type` (Segmented), status (exact, as the
  API filters) and engaged party (a party search Combobox, `ui.partyRoles.partyFilter`, cleared
  by its x). **New party role** and a row open one dialog (`ui.partyRoles.form`; a row reads the
  role by id): name, `@type` (a select on create; read-only after, it cannot change), role,
  status (free text: TMF669 defines no values), engaged party (the party search), specification
  (a select of the specifications, None clears it: `partyRoleSpecification: null`) and
  description. Create sends the type, `engagedParty` (`PartyRef` with its `@referredType`) and
  only the filled free-text fields; Save sends a merge patch of the changed fields, a cleared one
  as null. **Delete** in the dialog asks inline (`ui.partyRoles.deleteConfirm`, Yes / No): nothing
  references a role, 204. A party engaged by a role is still offered Delete on Parties; the
  server's 409 shows there.
- **Specifications** (`ui.partyRoles.specifications`): name, version, lifecycle status, status,
  description. **New specification** and a row open the dialog (`ui.partyRoles.specificationForm`,
  read by id): name (required), description, version, lifecycle status and status, free text.
  **Delete** asks inline; while a role refers to it the server's 409 shows in the dialog.

400/409/422 text shows in the dialog and the values stay; after an uncertain result it offers
Refresh (the Financial accounts dialogs' write state). API: `GET|POST|PATCH|DELETE
/tmf-api/partyRoleManagement/v5/partyRole|partyRoleSpecification`, `GET /internal/v1/party`
(the party search).

### Financial accounts writes (`ui.financialAccounts.new|edit|delete`) - `screens/FinancialForms.tsx`

Ledger v2 slice 3b2b2b2: inline information, warning and validation messages use shared Notes with their existing text and markers.

The Financial accounts screen has **+ New financial account** (name, owner chosen through a
filtering Combobox of individuals and organizations, account type, description, informational
credit limit and currency, state), a row
**Edit** (merge patch of changed fields, owner editable, the server refuses while accounts link)
and **Delete** (only when nothing is linked; confirmation). Server refusals show in the dialog;
after an uncertain result it offers Refresh. API: `POST|PATCH|DELETE .../financialAccount`,
`GET .../individual|organization`.

### Accounts: party and settlement tabs (`ui.accounts.party|settlement`) - `screens/FinancialAccounts.tsx`

Ledger v2 slice 3b2b2b2: inline information, warning and validation messages use shared Notes with their existing text and markers.

Ledger v2: account StatusPill and neutral-positive Amount figures.

The Financial accounts screen is now **Accounts** (route `/financial-accounts`, kept) with tabs
**Financial** (above), **Party** and **Settlement**. A party or settlement tab lists name, owner,
type, state and financial account (no balance: they have no ledger) with **+ New party|settlement
account**, row **Edit** and **Delete** (always offered; the server's refusal still shows). The form
is the financial-account form plus a **Financial account** select of the owner's financial accounts
(plus None; a new owner resets it). Markers `ui.accounts.party|settlement` with `.new`, `.form`,
`.edit`, `.delete`, `.confirmDelete`, `.financialLink`. API: `GET|POST|PATCH|DELETE
.../partyAccount|settlementAccount`, `GET .../financialAccount?relatedParty.id=`.

### Prepaid lifecycle (issue #218)

The subscriber product row shows the server's `lifecycle.state` (active, grace or suspended)
and its next transition action and business date. Null or absent lifecycle projections show
no lifecycle detail. Lifecycle-caused suspension has an explicit label. Dates and actions
come from `GET /internal/v1/billingAccount/{id}/products`; the browser derives no policy.

Route `/settings/prepaid-lifecycle`, the **Prepaid lifecycle** tab of System > Settings (#467;
`/prepaid-lifecycle` is replaced by it; `ui.billingSettings.lifecycle`, the marker kept its
name when the Billing settings tab became a screen in #414 and a Settings tab in #467), loaded from
`GET /internal/v1/lifecycle/settings`. Edit changes grace days (0–365), suspension days
(0–3650), number aging days (0–3650), and pay-as-you-go zero-balance days (0–365).
Save sends only changed integer durations in a JSON PUT to the same endpoint. Zero is valid.
The page explains that policy changes apply to transitions not yet taken and number aging
is fixed at deactivation. Refusals retain values; uncertain writes require Refresh before
another attempt. Successful saves reload the settings. Read failures offer Retry.
Tests: `LifecycleSettings.test.tsx`, `subscriber/SubscriberCard.overview.test.tsx`, and the lifecycle settings
request replay in `tests/internal/test_ui_requests.py`.

### Billing settings (`ui.billingSettings.cycles|formats|media`) - `screens/BillingSettings.tsx`

Built-in Monthly's Used by count includes loaded accounts without a cycle specification reference.

Ledger v2 slice 3b2b2b2: inline information, warning and validation messages use shared Notes with their existing text and markers.

Ledger v2: built-in settings use an attribute Tag; destructive actions use quiet negative buttons.

Route `/settings/billing` (also `/settings`; `/billing-settings` is replaced by it), the
**Billing settings** tab of System > Settings (#467, admin only), three inner tabs: **Cycle specifications**,
**Bill formats**, **Presentation media**. Each lists name, description and how many loaded billing
accounts use it, with **+ New ...**, row **Edit** and **Delete**. Delete is hidden while a loaded
account names the setting; the server's 409 still shows in the dialog. The built-in `monthly`
specification is shown read-only. Cycle specifications and media take `name` and `description`; a
bill format's name is one of `JSON detailed` / `JSON summary` (a select: the API stores only those).
The subscriber **Edit** form has a **Billing** group (`ui.subscriber.billingGroup`) with selects for
the cycle specification and bill format and checkboxes for the media, sent as only the changed parts
of `billStructure` in the billing account PATCH (media as a whole list, the built-in cycle as id
`monthly`). Markers `ui.billingSettings.<tab>` with `.new`, `.form`, `.edit`, `.delete`,
`.confirmDelete`. API: `GET|POST|PATCH|DELETE .../billingCycleSpecification|billFormat|
billPresentationMedia`, `PATCH .../billingAccount/{id}`.

### Bills (`ui.bills`) - `screens/GlobalBills.tsx`, `screens/BillLinks.tsx`

Both bill lists and the shared detail label the original bill amount **Total**, including
settled bills; **Remaining** continues to identify the unpaid amount in details.

Ledger v2 slice 3b2b2b2: inline information, warning and validation messages use shared Notes with their existing text and markers.

Ledger v2: bill StatusPill; hold actions use quiet negative buttons.

Reads plus the existing bill dialog. Route `/bills`, sidebar Billing > Bills (no count): tabs **Bills** |
**Bill cycles**. Bills: bill no., subscriber (link), billing date, state, total, kind (`runType`:
onCycle/offCycle); filters: state (server), account chip (`?account=<id>`, sent as `billingAccount.id`,
`ui.bills.accountChip`; the account search `ui.bills.accountSearch` sets it, #466) and a billing date applied client side. A row opens the bill dialog (hold/release as
on the card), whose **Related** section (`ui.bills.links`) has **Bill cycle** (`GET billCycle/{id}`,
`ui.bills.cycleDetail`) and **Rates** (`GET appliedCustomerBillingRate?bill.id=`; a row opens
`ui.bills.rateDetail`, the raw GET). The Bill cycles tab lists `GET billCycle` (name, billing date, payment
due) with the same date filter and a detail dialog. API: `GET .../customerBillManagement/v5/customerBill|billCycle|
appliedCustomerBillingRate`.

### Bill PDF and delivery (`ui.bills.pdf`, `ui.bills.delivery`) - `screens/Bills.tsx`

Issue #386. The bill dialog (on the card and on the Bills screen) opens with a line holding
the **PDF** link, which opens the bill's TMF678 `billDocument` url in a new tab (`pdf` in
`GET /internal/v1/customerBill/{id}`, url and size; a bill issued before the PDFs says "No
PDF"), and the delivery: the newest email that carried the bill's PDF with its state (queued,
sending, sent, failed, cancelled), time and reason, and how many emails there were (resends),
or "Not emailed". It reads `GET .../communicationMessage?billingAccount.id=&attachment.id={bill
id}-pdf&offset=0&limit=5`; a failed read offers Retry. Tests: `Bills.test.tsx`.

### Dunning (`ui.dunning`, `ui.billingSettings.dunning`, `ui.subscriber.dunning`) - `screens/Dunning.tsx`, `screens/DunningSettings.tsx`

Issue #386 ([dunning.md](decisions/dunning.md)). Route `/dunning`, sidebar Billing > Dunning:
tabs **In dunning** (a **Last step** filter on the server: No step yet, First reminder, Second
reminder, Suspended) and **Deactivation candidates** (suspended more than 60 days; ended by an
operator). Columns: subscriber (link to the card's Bills tab), overdue since (O), past due, last
step (with a Candidate tag), suspended since; oldest O first, paged with Previous/Next
(`ui.dunning.previous|next`). Both tabs take an account filter (#466): the account search
(`ui.dunning.accountSearch`) or a `?account=<id>` link sets the removable chip (`ui.dunning.accountChip`).
API: `GET /internal/v1/dunning/accounts?step=&deactivationCandidate=true&billingAccount.id=`.

Settings has a **Dunning settings** tab (`/settings/dunning`, `ui.billingSettings.dunning`; an inner
Billing settings tab before #467): the days after O of the
first reminder, the second reminder and the suspension, the minimum past due (in the system
currency) and when they last changed. **Edit dunning settings** (`.form`) shows its errors at
the field (whole days 0-365, each step later than the one before, an amount of 0 or more with
at most 2 decimals) and sends only the changed fields in `PATCH /internal/v1/dunning/settings`,
the minimum as an exact number token; the server's refusal shows in the footer.

The postpaid card's Bills tab starts with the **Dunning** panel (`ui.subscriber.dunning`): in
dunning since O with the amount past due, the steps taken and the next step with their dates, or
"Not in dunning"; an Exempt tag and the number of lines suspended by dunning. **Exempt from
dunning** (`.exempt`) is a checkbox that stays as the server says until the confirmation
(`.exemptConfirm`, an optional reason recorded in the account audit) is saved: `PATCH
/internal/v1/billingAccount/{id}/dunning` `{exempt, reason?}`. API: `GET` of the same path.
Tests: `Dunning.test.tsx`, `BillingSettings.test.tsx`, `Bills.test.tsx`, the replays in
`tests/internal/test_ui_requests.py`.

### Payments (`ui.payments`, `ui.subscriber.payments`) - `screens/Payments.tsx`

Ledger v2 slice 3b2b2b2: inline information, warning and validation messages use shared Notes with their existing text and markers.

Ledger v2: payment StatusPill for payments and refunds.

Reads only. The subscriber card has a **Payments** panel (`ui.subscriber.payments`: date, amount,
method, status, reference = `correlatorId`, else `authorizationCode`, else `name`), newest first,
above Recorded refunds; a row opens the payment read with `GET /payment/{id}`
(`ui.payments.detail`: total, net, tax, method, references, and the bills it paid). Route
`/payments`, sidebar Billing > Payments (no count): tabs **Payments** | **Refunds**, a status filter
(`done`, the only status), an account chip (`?account=<id>`, sent as `account.id`,
`ui.payments.accountChip`; the account search `ui.payments.accountSearch` sets it, #466) and From/To dates applied client side to the loaded rows (business dates).
Subscribers link to their cards. API: `GET .../payment/v4/payment|refund?account.id=&status=` (paged
100 at a time), `GET .../payment/{id}`.

### Balances (`ui.balances`, `ui.balances.buckets|topups|adjustments|holds|transfers`, `ui.balances.bucketDetail`) - `screens/Balances.tsx`

Ledger v2 slice 3b2b2b2: inline information, warning and validation messages use shared Notes with their existing text and markers.

Ledger v2: bucket and balanceAction StatusPill retain the action-specific note labels.

Reads only, TMF654. Route `/balances`, sidebar Prepaid > Balances (no count). Tabs **Buckets** |
**Account totals** | **Top-ups** | **Adjustments** | **Holds** | **Transfers**. Account totals
lists `accumulatedBalance` records independently of buckets and opens `GET accumulatedBalance/{id}`
in a KeyValue detail; both show the returned currency. The account filter applies to totals;
they have no status filter. The other tabs each have a status filter
(`ui.balances.status`; buckets: active, suspended, expired; actions: created, completed,
cancelled, failed) and an account chip (`?account=<id>`, `ui.balances.accountChip`, sent as
`partyAccount.id`; the account search `ui.balances.accountSearch` sets it on every tab, #466). Buckets: `GET bucket` joined with `GET accumulatedBalance` by account
(Subscriber, Remaining, Reserved, Total, Status); a row opens the bucket detail
(`ui.balances.bucketDetail`: `GET bucket/{id}` and `GET accumulatedBalance/{id}`). The action tabs
list `topupBalance`, `adjustBalance`, `reserveBalance`, `transferBalance` (a transfer's receiver is
named through `GET bucket/{receiverBucket}`); a row opens the kind's GET in the Balance action
dialog of the subscriber card (`ui.subscriber.prepaid.historyDetail`), with its actions. Postpaid
accounts have no bucket and never appear.

### Integrations (`ui.integrations`, `ui.integrations.list|new|form|events|delete|confirmDelete`) and System (`ui.system`) - `screens/Integrations.tsx`

Ledger v2 slice 3b2b2b2: inline information, warning and validation messages use shared Notes with their existing text and markers.

Ledger v2: delivery and health StatusPill use their actual states.

Route `/integrations`, sidebar System > Integrations, admin only (#467). Lists the live hubs
from `GET /internal/v1/eventSubscription` (API, callback, events, subscribed, last delivery,
failed count). New subscription: API (all ten), callback URL, event checkboxes of that API
(`api/hubs.ts`, checked against the server's list); it POSTs `{callback, query?}` to the API's
`/hub`. Delete confirms, then DELETEs the hub's own path; a refusal (422 for a callback the server
will not use) shows in the dialog. The System panel (`ui.system`, `ui.system.health|billingStatus|schema`)
reads `/healthz` and `/billing-status` (a 503 body is shown) and links the BssBillingAccount schema
in a new tab.

### Billing runs (`ui.billingRuns.list`, `ui.billingRuns.catchUp`, `ui.billingRuns.retry`, `ui.billingRuns.previous|next`, `ui.billingRuns.waitsFor`) - `screens/BillingRuns.tsx`

Ledger v2 slice 3b2b2b2: inline information, warning and validation messages use shared Notes with their existing text and markers.

Ledger v2 R8: PageHeader shows the nightly schedule and a secondary catch-up date input/action. A failed latest run has the only page primary, Retry N failed (Retry run for whole-run failure). The latest band (`ui.billingRuns.latest`) shows counts, charged amount, duration, running progress, failure Note and the next business-zone run/countdown. Compact history selects inline Outcomes (`ui.billingRuns.outcomes`), with Failed / Waiting / Billed / All, account card links, copyable IDs, reasons, tries and finished times. Initial selection is latest; use Accounts or a history row to load outcomes, preserving the existing lazy requests. Run details is a disclosure. Tables wrap at 1280 and sit side by side when space allows. Requests, catch-up/refusal behavior and polling remain unchanged.

Stage 4, slice g, from [archive/stage4-design.md](archive/stage4-design.md) section 7. **The worker alone
bills; this screen reads runs and queues requests** for it.

- **Title row**: "Nightly at `BILLING_RUN_AT` UTC+3" (from the context), and
  **Catch up to** a date (default and maximum: the due date - today from
  `BILLING_RUN_AT` on, else yesterday, Q5) with the **Catch up** button. The toast names
  the dates the worker will run, in order ("Catch-up queued: 3 dates, 2026-09-28 –
  2026-09-30"), or says nothing was due.
- **Gap warning** (Q4): when the latest run is older than the day before the due date, a
  note says the worker will not bill the gap on its own and which dates a catch-up bills.
- **Two kinds of `failed`** (#876): with `failureKind` `accounts` the run shows **Completed
  with errors** in the warning tone with "221 of 222 billed", in the latest band and the
  history; with `run` it stays a red **Failed**.
- **Note** in the latest band: N of M accounts not billed, or the run itself failed (no
  later date until it succeeds). The header owns the primary retry. A run with only waiting
  accounts left offers no Retry anywhere: the band and its history row say how many wait and
  for which run date, a link that opens that run's outcomes (`ui.billingRuns.waitsFor`).
- **Latest run** panel: date, status, trigger (catch-up / retry) and attempt tags, short
  run id, Start / End / Duration (times in BILLING_TZ) / Charges / Amount in the UI
  currency; a progress bar ("N of M accounts") while running; the error when failed;
  **Accounts** opens the run. The panel remains while older history pages are viewed.
- **Run history** (`GET /billingRun?offset=0&limit=20`, newest first): date, status, trigger,
  duration, failed count, charged amount and quiet **Retry** on every failed row that has
  something to retry (Q3).
  Raw error stays in the trigger tooltip. The footer shows the current range and 20-row
  Previous / Next pages. A row selects outcomes; the selection clears after a page change
  unless its run is on the new page (a poll never clears it). Queueing a retry or catch-up returns to the first page
  so polling can observe the resulting run.
- **One run** (inline section): started / finished / last progress, account counts, charges per
  currency and the error in Run details; per-account outcomes filtered by Failed / Waiting / Billed /
  All (the first non-empty of failed, blocked), each account linking to its card, with
  the error or a link to the earlier run a blocked account waits for (an `InconsistentState`
  account also says a retry gives the same result until the data or the code is fixed); secondary Retry for an older failed selection.
- **Polling**: every 5 s while a run is running, or while a request queued from this
  screen has not been carried out - i.e. until a run started at or after the request's
  `requestedAt` (server clock) has finished. After 3 minutes it stops waiting and says the
  worker has not picked the request up (locally nothing runs the worker on its own: `make
  worker-once`). A failed refresh keeps the data, stops polling and offers Retry. While
  waiting, Catch up and Retry are disabled; a refusal (409 a retry already queued, 422 a
  date not due yet) shows the server's message. Polling stops for good 30 minutes after the
  screen opened or last queued a request (a 100k daily run takes about 22 minutes); the
  screen then says "Stopped checking after 30 minutes; the list may be out of date" with
  **Refresh**, which reads the list and watches for another 30 minutes. A hidden tab sends
  no polls and refreshes once when shown again (all polled screens, `api/usePolled.ts`).

API: `GET /internal/v1/billingRun?offset=0&limit=20`, `GET .../billingRun/{id}`,
`GET .../billingRun/{id}/accounts?status=&limit=100`, `POST .../billingRun/catchUp`
(`{"upTo": "YYYY-MM-DD"}`), `POST .../billingRun/{id}/retry` (no body).

## Differences from the design handoff

| Design | Built | Why |
|---|---|---|
| Subscriber = customer; status Active / Inactive | a billing account; the account's real state Active / Suspended / Closed | the account carries balance, cycle day and products, and ordering checks its state |
| "Registered" column | "Cycle day" | TMF629/666 have no creation date; `created_at` is the database's clock |
| Weekly recurrence | monthly only | billing supports monthly only |
| "Charged on confirmation" | charged by the run of max(start, tomorrow) | end-of-day rule of the billing run |
| Deactivate = PATCH product status | a TMF622 delete order | orders are the only way to end products |
| Proration in the browser | the backend's dry run (`firstCharge`) | the UI never computes a charge |
| Billing runs: "Run manually" for a cycle date | **Catch up to** a date: the worker runs every missing date up to it, in order | the stage 4 note wins over the handoff (Q11): a date is never billed out of order |
| Billing runs: "Re-run" (latest run) | **Retry**, on every failed run with something to retry (header, row, outcomes) | Q3: any failed run can be retried; one with only waiting accounts has nothing to retry (#876) |
| Billing runs: "Scheduled daily at 02:00", "Cycle date", "last 14 days" | `BILLING_RUN_AT` (00:30) from the context, "Run date", "last 14 runs" | the run time is configuration; the list is the 14 newest runs |
| Billing runs: "manual" tag | "catch-up" / "retry" trigger tags and "attempt N" | the API reports the trigger and the attempt |
| Billing runs: per-account detail | a run dialog with failed / blocked / ok accounts | stage 4: isolation is per account |
| Statuses the design lacks (`created`, `pendingTerminate`, Suspended, Closed, ...) | explicit D4 families with shape and label | Ledger v2 |

## Tests

Subscriber numbers: `/numbers` provides inventory search, creation, state details,
assignment links, lock/unlock and Delete number (`ui.numbers.delete`, a number never assigned; the
server refuses one with history). Add product requires a number when the selected
offering's specification requires `msisdn`. New subscriber optionally continues to
this product step after creating the account. A product's Subscriber number dialog
shows the effective number's digits (`ui.subscriber.numberValues`, #477) and submits changes
through a modify order; a product holding a number its specification does not list gets a
warning instead of "does not use subscriber numbers". The picker
shows currently available unlocked stock; the server checks dates and quarantine.

Numbers and porting (issue #214, [numbers.md](decisions/numbers.md)): **Request numbers** on
`/numbers` asks the carrier for 1 to 100 numbers of an area code (`POST /internal/v1/number/pool`;
the carrier running out is a 409 shown in the dialog). `/ports` lists the port requests
(`GET /internal/v1/port`, filtered on the server by direction, state and number) with state and the
carrier's reason; the detail offers **Correct and resubmit** for a rejected port-in (the losing
carrier's Number Transfer PIN is asked again, only the changed fields are sent) and **Cancel
port-in** for an open one (the server refuses while an order holds the number). A product's
**Number Transfer PIN…** item (active or suspended products) generates a PIN
(`POST /internal/v1/port/pin`): shown once with its expiry and a Copy button, never shown again;
the optional Account PIN field goes out as the `X-Account-Pin` header only, and a prepaid line's
403 (`pinRequired`, `pinInvalid`, `portOutLocked`...) is shown as the server's text. Add product,
for an offering that needs a number, offers **Port in the subscriber's number**: it creates the port
request (`POST /internal/v1/port/in`), then orders with the number it made; a retried order reuses
that request. A port-in cannot be saved as a draft (the request is created when the order is
placed). Requests are pinned in `PortRequests.test.tsx` and `subscriber/SubscriberCard.addProduct.test.tsx` and replayed
in `tests/resources/test_number_porting.py`.

SIMs (issue #209, [sim.md](decisions/sim.md)): `/sims` lists the IMSI resources through TMF639
with filters by state, type and batch (`simState`, `simType`, `batchNumber`), **Import CSV**
(`POST /internal/v1/sim/batch`, `text/csv`, batch and type in the query; refusals keep the
dialog open with the server's row list) and **Generate eSIMs** (`POST /internal/v1/sim/esim-generate`).
A SIM's detail shows its assigned product and, for an eSIM that is reserved or active, the
activation code as text and a QR (`qrcode-generator`, encoded in the browser; a stocked profile
never shows it, the server withholds it). The same block shows in a product's Subscriber
number dialog. Add product offers **A specific SIM in stock** (the IMSI picker),
**Any physical SIM** or **Any eSIM**, which sends the `simType` product characteristic instead
of an IMSI. **Change SIM** is the swap: the order waits for the network, the order watch
follows it, and a refusal changes nothing. The three stock operations are not MCP tools
(`scope.yaml`), so no parity entry is needed.

Devices (issue #225, [network.md](decisions/network.md#device-issue-194)): a prepaid product's
**Device…** item opens the line's current device (IMEI, whether the network confirmed it works,
the reasons of an unconfirmed one) and its history (`GET /internal/v1/device?product.id=`,
newest first). **Check device** asks the network about a typed IMEI and stores nothing
(`GET /internal/v1/device/check?imei=`). **Change device** (active or suspended lines) places a
modify order whose item carries only the `imei` characteristic; `deviceIncompatible` refuses it
with the network's reasons and an unconfirmed device is accepted with the warning in the toast.
Add product, for a prepaid line with a SIM, has an optional **Device IMEI** field (the add item's
`imei` characteristic, kept in a draft); the same warning follows the order. Both inputs check
15 digits and the Luhn digit before enabling the buttons; the server checks again
(`invalidImei`). The product page shows the current device from the TMF637 characteristics.
Requests are pinned in `ProductDevice.test.tsx` and `subscriber/SubscriberCard.addProduct.prepaid.test.tsx` and
replayed in `tests/resources/test_device.py`.

`make web-test`: vitest, run twice - in UTC and with `TZ=America/New_York` - so every
request body is proven independent of the browser's zone. `make web-lint`: tsc, eslint,
prettier. `make web-e2e`: Playwright against the built UI and the seeded local stack,
failing on any console error or 5xx (`frontend/e2e/smoke.spec.ts`; it also
opens Billing runs and one run). Billing data is read-only except the prepaid test, which
tops up and orders for Robert Taylor on the disposable seeded stack. It runs by hand and
weekly in CI (`.github/workflows/e2e.yml`, #711); `E2E_REPORT=<dir>` also writes
Playwright's HTML report there, with the error context of each failed test.

- **Every request a component test makes must be stubbed** (`src/test/fetch.ts`): an
  unmatched one rejects (the UI shows a network error) *and* fails the test after it ends
  (`src/test/setup.ts`). Before, a missing stub only rendered an error, and whether that
  rendered before an assertion decided the test - the cause of the flaky App.test
  "recovers on Retry" (2 of 5 runs on master). `pending` stubs a load whose answer the
  test does not care about.
- **`expectUi(id)`** (`src/test/expectUi.ts`) asserts the element with `data-ui="<id>"` is
  on screen and records the id on the test; `make progress` runs vitest with
  `scripts/ui-tested-reporter.mjs`, which lists the ids of the tests that **passed**, and a
  ui item is "tested" when its id is among them. An id that is not a ui item in
  `scope.yaml` fails `make progress`.
- **Polling tests** fake only `setTimeout` (`vi.useFakeTimers({ toFake: ['setTimeout',
  'clearTimeout'] })`) and wait with their own `until` helper: Testing Library's
  `findBy`/`waitFor` hang under a fake `setTimeout` (their wrapper drains with a
  `setTimeout(0)`).

Ledger v2 slice 1 applies the warm-grey palette and nine-step type scale through shared
tokens and temporary aliases to every screen. `make web-shots` captures read-only seeded
pages at 1280 and 1600 px in `frontend/.shots/`; layout changes follow in later slices.

Ledger v2 slice 3a applies shared 36/32/28 px table rows, sticky headers, keyboard row activation and selection, and left-aligned list states. Skeleton bars appear after 200 ms while retaining row height. Query-aware no-results states list the search and active filters.

Ledger v2 slice 3b2b2a adds optional actions and a six-second lifetime to the shared
bottom-left success toast. UI kit previews the toast and provides a live Show toast control.

Ledger v2 slice 3b2a adds stable failure times in the business time zone to shared list
errors (bootstrap errors omit the time while context is unavailable). UI kit previews
info, warning and negative Notes, including bold verdicts and mono server codes.

Shared Ledger foundations: every existing PageTitle now uses PageHeader title/count typography; Panel headers use the 44 px Components geometry. Screen requests and actions are unchanged.

Ledger v2 slice 3b2b2b1 applies shared S/M/L Dialog geometry to every Modal caller,
including context, close control, body spacing and footer. Legacy widths map at 440/620
to 400/560/760 px. UI kit previews all sizes and the step header; D7 write-state changes
are completed in slice 3b2b2b2.

Ledger v2 slice 3b2b2b2 migrates all legacy note callers, including nested catalog forms, product actions, subscriber forms and prepaid write/watch panels. Shared Footer shows negative Refused notes and warning unsure notes with the failed call; unsure replaces the write action with primary Refresh. Busy disables Cancel and shows the primary spinner, and shared-footer editable forms disable their fields. UI kit previews all four write states. The current ApiError exposes no server code, so live refusals omit it; Footer supports an optional presentation code, shown in the gallery and component test.

### GUI review G1b: dialog reachability (B2)

All Dialog/Modal screens keep their header and footer within the viewport, with only
the body scrolling. This includes Edit subscriber's loaded form and billing media,
financial account forms, Users native forms, category/catalog edits, New offering and Add product. Order
metadata's Save details also stays in the footer; Enter saves those details while draft
Submit remains available. Number forms retain their existing button appearance. Enter
from a single-line input activates the enabled footer primary; textarea, destructive,
disabled, destructive End/cancel panels and transfer-confirm actions are excluded.
No request bodies or markers change.

TMF622 writes in Add product, Edit draft, product status/end, offering/number change and
Orders retain refused outcomes in their open dialog. The shared write footer shows
“Refused.”, an operator explanation and the server code; unknown codes retain the
server reason. Deactivate opens the existing End on a date dialog prefilled with today;
confirming today preserves the immediate delete request. Same-day status Undo remains
tracked in G2b.

Subscriber-card refreshes preserve open dialogs and entered values. Product changes,
subscriber-number changes and balance-action details are owned outside list rows using
stable ids. Writes pause background polling and defer card reloads until their requests
finish; a confirmation that resolves without a request shows “Not sent. Try again.”
Subscriber create/delete, offering create/delete and order POSTs refresh sidebar counts.

G5 subscriber card: Customer no. identifies the customer; future products show Starts <date>. Next charge is the first future run that writes a charge, including an uncharged first prorated period. Overview lists account-scoped draft, acknowledged and in-progress orders above Products, with the requested-start offering price for drafts and Open to the existing order dialog. Prepaid Add product says Paid from the balance on <date>, hides cycle-day context, and disables immediate activation on a server-preview shortfall. Resume at or after paid-through likewise loads the preview and offers the existing Top up handoff. New prepaid subscriber forms hide cycle day and retain the API-required default of 1.

Ledger v2 slice 14 (visual only): Users, Integrations/System, Sign-in, Change password and Not found
use the shared primitives. Users is a page table with "New user" in the page header and a "Not
allowed" page for non-admins; Sign-in and Change password are a 400 px Panel column on
`--color-bg-subtle` with a `--type-page` title; Not found is a PageHeader, a sentence and a link to
Subscribers. `legacy-tokens.css`, `PageTitle` and `Modal` are removed. The operator menu has a Theme
choice (System / Light / Dark, remembered in localStorage); the dark palette follows the system
setting unless a choice is made.

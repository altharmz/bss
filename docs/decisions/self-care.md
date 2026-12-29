# Self-care: the separate application and its BSS credential

Index: [README.md](README.md). Related: [users.md](users.md#external-self-care-principal-521)
(the `selfcare` credential), [tmf-api.md](tmf-api.md#versioned-bss-operations-for-self-care-522)
(the money operations under `/tmf-api/bss/v1`), [payments.md](payments.md) (TMF670 card
details from a token, #523), [care.md](care.md) (tickets opened by the app, #536).

**Customer self-care is its own application**, `altharmz/selfcare` (`~/projects/selfcare`),
decided by the human on 2026-11-28 (#428). Its brief, plan and decisions live in that
repository: customer identity and sign-in, signup with the identity check, and the customer web
app. It serves TMF910 plus its own API to its UI, and reaches the BSS only through its TMF APIs
under the `selfcare` credential, never `/internal/v1`. The BSS stays a TMF BSS: add no
self-care features here.

## What the BSS provides

- The restricted principal (#521, [users.md](users.md#external-self-care-principal-521)): a
  method-and-path allowlist in `app/selfcare_principal.py`, checked before any transaction;
  every TMF write it makes is audited as `selfcare_tmf_write` (no customer security alert).
- **One customer per request (#732)**: the app names it in `X-Bss-Customer-Id` and the BSS
  checks ownership ([users.md](users.md#requests-bound-to-one-customer-732)).
- Card top-up, auto top-up, the first-charge quote and the transaction history without
  `/internal/v1` (#522); card details from a TMF670 token (#523); a pool number assigned on a
  TMF622 order (#524); allowance usage (#427); TMF621 tickets (#536).
- **Resource reads (#542).** The credential can list and retrieve TMF639 resources. The app
  reads resource IDs from the session customer's products to display line numbers and eSIM
  activation codes. For sign-in by phone number, it filters the TMF639 list by `value` (the
  MSISDN), finds the product through TMF637 `realizingResource.id`, and verifies that the
  product's billing account belongs to the customer for the login. `GET /numberOwner` replaces
  that search (#732). The TMF639 credential scope
  covers only the two resource GET routes.

## The built-in self-care is removed (2026-11-30, #525)

Before the app existed the BSS had its own self-care (#195 logins and sessions, #376 the
customer API, #377 online signup, #378 the web app), off by default
(`BSS_SELF_CARE_ENABLED`). Once the app worked end to end, #525 removed it:

- `/self-care/v1` and its contract `spec/self-care/`, `app/care/`, the signup worker step
  (`app/worker/signup.py`), the identity adapter (`app/integrations/identity/`, setting
  `BSS_IDENTITY_ADAPTER`), the customer branch of `app/auth.py` and the settings
  `BSS_SELF_CARE_ENABLED`, `BSS_CARE_SESSION_IDLE_SECONDS`, `BSS_CARE_SESSION_ABSOLUTE_SECONDS`.
- The operator side: `/internal/v1/customer/{id}/careLogin` and `/internal/v1/careSignup*`,
  their six MCP tools, the subscriber card's Self-care login panel, the Online signups screen
  (`/signups`), and the customer web app `frontend/care/` with its Vite entry and browser test.
- **Migration `0097`** drops `customer_login`, `customer_session`, `customer_login_code`,
  `care_signup` and `identity_check` with their rows, and the audit values only the built-in
  self-care wrote: the actions `care_sign_in`, `care_locked`, `care_password_changed`,
  `care_top_up`, `care_card_saved`, `care_card_removed`, `care_auto_top_up`, `care_add_on` and the
  verifications `password+code`, `code`, `session`. Their audit entries are deleted with the
  logins they name (the immutability trigger is disabled for that statement only, as the earlier
  downgrades did): the narrowed CHECKs could not hold otherwise, and the entries would point at
  logins that no longer exist. `selfcare_tmf_write` is the app's and stays. Moving existing
  logins to the app (an export of `customer_login` without sessions or codes) is the human's,
  before the deploy. The downgrade brings the tables and values back, empty.
- Notification messages already logged with the old self-care event types (`care_sign_in_code`
  and the like) stay in the log as history; nothing creates new ones.
- Customer care (TMF621 tickets, TMF683 interactions, migration 0080) is operator-facing and
  stays ([care.md](care.md)).

The removed design is in git history (this file before #525, and migrations 0081, 0087, 0088).

# Payment gateway: saved cards, card top-ups, auto top-up (issue #185, epic #182)

A subscriber keeps a card on file and tops up the prepaid balance by card, once or
automatically, through a gateway adapter. `BSS_PAYMENT_ADAPTER` is `stub` (the default, which
every environment runs) or `stripe`, [in test mode](#stripe-in-test-mode-922); an unknown value
fails startup (`app/config.py`). The interface and the adapters are in
`app/integrations/payment/`. The keys and a public webhook URL are created by the human. The design was approved on the issue; the UI is issue 185b.

## No card number, ever (PCI)

The BSS holds only a **gateway token**, brand, last four digits and expiry. Tokens come from
the gateway's client-side form (the self-care app); the admin UI and tests use stub tokens.
The brand, digits and expiry are the gateway's answer for the token (#523). A card number or security code is a 400: `cardNumber`, `number`, `pan`, `cvv`,
`cvc`, `cvv2`, `securityCode` and `nameOnCard` are refused by name, and so is a token that
looks like a card number (13 to 23 digits, spaces or dashes). The token is stored in
`payment_method.gateway_token` and never returned by any API.

## Saved cards: TMF670 (v4, vendored)

`/tmf-api/paymentMethod/v4/paymentMethod` (list, get, create, patch, delete). TMF670 has no
v5 release; v4.0.0 is vendored from `tmforum-apis/TMF670_PaymentMethods`. Only
`tokenizedCard` exists (another `@type` is 422). Attributes: `name`, `description`,
`isPreferred`, `account[]` (exactly one billing account), `brand`, `cardType`,
`lastFourDigits`, `expirationDate`, `token` (create only); `status` and `statusDate` are
read-only (400).

- **The gateway tells the card (#523).** A create needs only `@type`, `name`, `account` and
  `token`: the brand, last four digits and expiry are the gateway's answer to `card(token)`,
  never the caller's, so neither an operator nor the external self-care app (which has no
  gateway adapter, #428) can claim them. A token the gateway rejects is 422 `cardRejected`
  and saves nothing; an expiry in the past (from the gateway) is 422. `brand`,
  `lastFourDigits` and `expirationDate` may still be sent, but each must equal the gateway's
  answer (brand ignoring case, expiry as the same instant): a different value, or a value the
  gateway does not tell, is 422 `cardMismatch`. Refused rather than ignored: a caller that
  believes it saved another card is told at once instead of finding a different card listed.
  `cardType` still comes from the caller (the gateway's `Card` does not carry it).
- **Stub test tokens.** The stub knows `tok_visa` (visa 4242), `tok_mastercard` (4444),
  `tok_decline` (visa 0002, declined on charge) and `tok_fail` (visa 0341, fails temporarily)
  and rejects any other token. A test token plus `_` and any suffix (`tok_visa_7f3a…`) is a
  new token for the same test card, as a real gateway issues one per entry; the admin UI's
  "Add card" picks a test card and sends such a token, so the same test card can be saved
  more than once and an unknown outcome is retried with the same token (409 then says it
  was saved). `tokenType`, `issuer`, `validFor`, `relatedParty`,
`relatedPlace` and `authorizationCode` are not implemented (400, like any unknown
attribute: the spec's other payment method types are out of scope). The same token twice on
an account is 409.

- **Default card** = `isPreferred`; the first card of an account is the default, a later one
  only when it says so; making one preferred unmakes the other (one default per account, a
  partial unique index). Deleting the default promotes none.
- **PATCH** changes `name`, `description` and `isPreferred` only; a card's token, brand,
  digits and expiry never change (delete and save the new card).
- **DELETE** is a soft delete (`status removed`): charges already made keep their reference.
  The card is no longer listed or usable; 409 while a charge with it is pending or sent.
- TMF670 has a hub (`POST /hub`, `DELETE /hub/{id}`, v4 EventSubscription) and emits
  `PaymentMethodCreateEvent`, `PaymentMethodAttributeValueChangeEvent` and
  `PaymentMethodDeleteEvent` like every other API (the spec's listener events are all
  subscribable).

## Gateway commands

`payment_command` (migration 0054): one per card top-up or automatic top-up. `gateway_ref`
is the one gateway charge that may ever take its money ([below](#prepare-store-confirm-920)).
States: `pending` (to prepare, or retried after a temporary error), `sent` (the reference is
stored; its confirmation may have been asked for and its result is awaited), `confirmed`,
`declined` (final), `exhausted` (it could not be prepared; no money was taken), `cancelled`
(reserved).
Kind `refund` exists in the table and the adapter has `refund(key, gateway_ref, amount)`,
but nothing creates or sends a refund command in this slice (adapter only).

The adapter contract: `card(token)` tells the card behind a token (brand, last four, expiry;
`CardRejected` for a token the gateway does not accept), so TMF670 saves a card from the token alone
(#523; the self-care app does it through TMF670, [self-care.md](self-care.md)); `prepare(key, token, amount, currency)` creates the charge without taking money and returns
its reference; `charge(ref)` takes the money, at most once per reference (both raise
`PaymentDeclined` for a final refusal and `PaymentTemporary` when the answer is unknown);
`result(ref)` returns `succeeded`, `declined` (with a reason), `unconfirmed` (no money was
asked for) or `None` while undecided. A real gateway's webhook will only prompt the same read
(#923).

The worker (`app/worker/payments.py`, called in every prepaid dispatch right after the
network commands) does, per wake-up: start automatic top-ups; submit the due `pending`
charges (-> `sent`); read the result of the charges that were `sent` **before this wake-up**
(the stub therefore confirms on the next one). Temporary errors while preparing retry with
backoff (1, 5, 15, 60 minutes) and the command is `exhausted` after `payment_max_attempts`
(5); the internal `POST /internal/v1/payment/command/{id}/retry` (409 in any other state)
returns it to `pending` with the same request. The request (token, amount, currency) is built
when the command is made and never changes.

### Prepare, store, confirm (#920)

Approved by the human on 31 December 2026. Before it, a charge was one call repeated with the
command's id as idempotency key. That is safe only while the gateway remembers the key: Stripe
may forget one after 24 hours, and a later retry would then charge again.

- **The order is the guarantee.** The worker prepares the charge (no money), commits its
  reference with the state `sent`, and only then confirms that reference. A crash before the
  commit leaves a prepared charge that nobody confirms; a crash after it leaves a reference to
  read. `tests/prepaid/test_payment_charge_steps.py` stops the worker at each step.
- **An unclear answer is not a failure.** After the confirmation was asked for, the money may
  be taken, so the command stays `sent` whatever the number of errors, and its result is read
  on every wake-up. It is confirmed again, with the same backoff, only when the gateway says
  `unconfirmed`. The price: a gateway that is down leaves commands `sent` until it is back;
  `BssQueueStuck` reports them. Only `exhausted` commands can be retried by an operator, and
  those took no money.
- **No gateway call in a transaction.** Each step reads the command, calls, then locks it and
  records only if it is still in the state (and awaits the charge) that was read. A command
  another worker handled meanwhile is left alone, and what was prepared for it is never
  confirmed. Saving a card (`card(token)`) asks the gateway before its transaction begins.
- **A card that needs the customer present** is a decline: nobody is there to answer the bank.
  The adapter must cancel the charge so that it cannot succeed later.
- **Commands from before the change** have no reference. A `sent` one is prepared again and an
  `exhausted` one on its retry. That is safe because only the stub was ever deployed with the
  old contract, so none of them took money. No migration: `gateway_ref` was there, nullable.
- **Rejected:** a fresh idempotency key on each retry (it charges twice when the first answer
  was lost); searching the gateway by the command's id (Stripe's search can lag by a minute or
  more, so "not found" proves nothing).

### Stripe in test mode (#922)

`app/integrations/payment/stripe.py`, slice B of the design approved on #920.

- **One PaymentIntent per command**, created unconfirmed with the command's id in its metadata
  (`bss_command`, for the reconciliation), confirmed `off_session`, read by its id. Its
  customer is read from the PaymentMethod.
- **No idempotency keys.** For a day Stripe replays the first answer of a key, a 500 included,
  and later forgets it. The stored PaymentIntent is what prevents a second charge. A repeated
  `prepare` or a card saved after a lost answer can leave an unconfirmed PaymentIntent or an
  empty Customer at Stripe, which take no money.
- **A refusal is final only once the PaymentIntent is cancelled.** Stripe returns a refused one
  to `requires_payment_method`, from where it could be confirmed again. When the cancellation
  gets no answer the command stays `sent` and the next read cancels it; when Stripe refuses to
  cancel because the money was taken, the charge succeeded.
- **The reason** is Stripe's code and message, without the `decline_code`: Stripe asks not to
  tell a customer that a card is reported lost or stolen.
- **Amounts** go in the currency's minor unit by Stripe's list (none for JPY and others, two
  decimals that must be 00 for ISK and UGX). An amount that is not exact is declined before any
  request, and so is a three-decimal currency (KWD and others), which the list does not explain.
- **One Customer per saved card**, without a name, email or id of ours. A removed card stays
  attached at Stripe; detaching it is not part of this slice.
- **Test mode only.** Startup and the adapter take `sk_test_` and `rk_test_` keys only, and an
  answer with `livemode: true` is an error.
- **A gateway that does not answer** ends the worker's pass over the charges after three calls
  in a row: each costs the whole timeout, and network commands, usage and renewals wait behind
  them. Saving a card then is a 503 `gatewayUnavailable` with `Retry-After`, nothing saved.
- **No SDK.** Seven requests and a list over the standard library, as in the TMF641 adapter; the SDK would
  add dependencies and its own retries with keys of its own.
- **Tests.** `tests/prepaid/test_payment_stripe.py` runs against our fake, which keeps state and
  needs no account or network. `make stripe-shapes` sends every kind of request to Stripe's own
  `stripe-mock` (pinned; no state), which checks it against the published OpenAPI; it needs the
  image, so it is not in the suite. Run it when the adapter or the pinned version changes.

### Stripe's webhook (#923)

`POST /internal/v1/payment/stripe/webhook` (`app/internal/stripe_webhook.py`), slice C of the
design approved on #920. It makes the BSS read a charge at once, not on the worker's next
wake-up.

- **Off without `BSS_STRIPE_WEBHOOK_SECRET`** and with any adapter but `stripe` (404). The
  human creates the endpoint at Stripe and its public URL. It needs the events
  `payment_intent.succeeded`, `payment_intent.payment_failed`, `payment_intent.canceled` and
  `payment_intent.requires_action`; any other is accepted and ignored.
- **The signature is the only authentication.** HMAC-SHA256 over the raw body, at most five
  minutes old, compared before the body is parsed. Several signatures are allowed, as Stripe
  sends while a secret is replaced. No session, CSRF header or service credential applies.
- **An event is never believed, only followed.** The command is found by the id in the
  PaymentIntent's metadata, so no index on `gateway_ref` and no migration; its stored
  reference must be that PaymentIntent. Then the PaymentIntent is read at Stripe and recorded
  by the worker's own step (`record_result`) under the command's lock. Repeated, reordered and
  replayed events therefore record nothing new, and no event ids are stored.
- **It never confirms a charge.** One that is still unconfirmed is left to the worker.
- **No transaction is open** while Stripe is asked. When it does not answer the webhook is a
  503, so Stripe sends the event again.
- **Polling stays**, so a lost webhook only delays.
- **Rejected:** recording from the event (order and duplicates would matter); only waking the worker
  (a wake-up does its other work first).

### Reconciliation with Stripe (#924)

`python -m app.payment_reconciliation [--days 7]` (`make stripe-reconcile`), slice D of the
design approved on #920. Read-only on both sides: it lists, reads and prints.

- **Stripe to BSS.** Every PaymentIntent of the period with a `bss_command` in its metadata.
  Money taken must be on the PaymentIntent that command stored, for its amount and currency,
  and recorded as its payment. The command is looked up whatever its age.
- **BSS to Stripe.** Every command of the period that is `sent` or `confirmed`. One whose
  PaymentIntent was not in the list is read by its id, so an edge of the period, or a BSS
  clock that differs from Stripe's, is no difference.
- **Waiting is not a difference** for an hour after the PaymentIntent was created; the worker
  reads a charge on every wake-up.
- **It reports and never repairs.** A difference means a fault in the flow above or a change
  by hand at Stripe; a person decides which side is right.
- **Not compared:** refunds made at Stripe (#920 leaves them out) and fees. Money counts as
  taken by `amount_received`, which a refund does not lower.
- **It asks Stripe whatever `BSS_PAYMENT_ADAPTER` is**, so it also works after a switch back.
  Commands charged by the stub are counted apart.
- **The stub refuses a reference that is not its own.** Before, it told the worker that such a
  charge was unconfirmed and then that it succeeded, so after a switch back a charge still
  `sent` at Stripe would have raised the balance without anyone asking Stripe.
- **No screen, API or schedule.** Every environment runs the stub; a command is enough until
  one does not.

## Card top-up

`POST /internal/v1/billingAccount/{id}/cardTopup {amount: Money, paymentMethod?: {id},
idempotencyKey}` (prepaid accounts only, 409 otherwise; no default card, expired card or
closed account: 409; a card of another account or one that does not exist: 422). The API
**never charges and never changes the balance**: it stores the command (202). The balance
rises only when the gateway confirms: in one transaction under the account lock the worker
records a TMF676 payment (`paymentMethod` name "visa card ending 4242") and the TMF654
top-up (`balance_action`, completed, `paymentMethod` reference to the TMF670 card,
`isAutoTopup` true for an automatic one) and marks the command `confirmed` with their ids.
A **decline** records the gateway's reason on the command (`declineReason`, shown by the
internal API and MCP) and changes nothing: no payment, no top-up. The same
`idempotencyKey` on the same account is the same command (200 with the first one; 409 when
the amount or card differ), so a repeated request never charges twice; the key's uniqueness
is a database index.

## Scheduled TMF654 top-ups (issue #550)

The worker queues the first installment as soon as the instruction is due, starting at its
acceptance instant. Weekly and fortnightly dates are seven and fourteen days apart. Monthly
dates use the original day and time in UTC, clamped to the last day of each shorter month.
Due dates stay anchored after a delay. A schedule queues one installment at a time, so past
due installments are worked in order on subsequent wake-ups.

A `scheduled_topup` payment command identifies one instruction and installment ordinal.
The unique pair prevents a second command, and retries send the same command ID to the
gateway. Gateway confirmation records the payment and receipt and advances the instruction
in the same transaction. On the final successful installment the instruction becomes
`completed`. A terminal decline, a closed account, or an unusable card at queue time ends
the instruction as `failed`. A temporary failure uses the existing backoff. An exhausted
command pauses the schedule until an operator retries it or cancels the instruction.
Cancellation stops further queueing. A command already queued still runs to resolution,
so a gateway charge in progress can settle and appears as a separate receipt. The account's
threshold-based auto top-up and renewal charge rules run independently.

## Auto top-up

Opt-in per account, `PATCH /internal/v1/billingAccount/{id}/autoTopup {enabled, threshold,
amount}` (design said PUT; PATCH keeps the MCP generator's POST/PATCH rule and sends the same
partial document: turning it off keeps the values). Prepaid accounts only; turning it on
needs both, `threshold` > 0 and `amount` at least the threshold (422), so one top-up always
ends the shortfall and cannot loop. Columns on `billing_account`: `auto_topup_enabled`,
`auto_topup_threshold`, `auto_topup_amount`, `auto_topup_changed_at`.

Each wake-up, for every enabled prepaid account with a usable default card, no automatic
charge in flight and a spendable balance (`funding.load`) below the threshold, the worker
makes one `auto_topup` charge of the set amount. At most one is in flight: a partial unique
index on `payment_command (billing_account_id) WHERE purpose = 'auto_topup' AND state IN
('pending', 'sent')`. A **declined or exhausted** automatic charge is not repeated until the
balance or the settings change (a payment received after it, or a change of the rule, lets
the next wake-up try again). No default card: nothing is made.

## Renewal charges (issue #187)

A third purpose, `renewal`: the card charge for a plan renewal the balance cannot pay, made
for exactly the shortfall when the account's auto top-up setting (auto-pay) is on and it has a
usable default card. It follows the same states, retries and confirmation (payment and TMF654
top-up, `isAutoTopup` true) and is linked to the renewal command. See
[prepaid.md](prepaid.md#plans-renewal-add-ons-and-fees-2026-11-05-issue-187).

## Not in this slice

The admin UI (payment methods on the subscriber card, "Top up by card", auto top-up
settings: issue 185b), refunds to the card, and a gateway webhook endpoint (#923). Decimal and the injected clock apply as everywhere: amounts are `numeric(12,2)`,
only `app/clock.py` reads the time.

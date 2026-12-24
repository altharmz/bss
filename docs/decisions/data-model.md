# Data model and cross-cutting domain decisions

## Indexed text limits (2026-12-13, #716)

PostgreSQL B-tree entries have a byte limit. Migration 0113 guards externally supplied
text keys with validated length checks. At 255 characters even four-byte UTF-8 input
fits the current keys. Existing tighter domain rules still apply. The migration validates
existing rows without truncating names or identifiers. A longer value stops the migration.

`tests/schema/test_indexed_text.py` compares the migrated schema with the documented
exceptions for generated keys and finite domains. A new indexed text column needs a
length check or a reason there. The parent check on usage records covers its partitions.

## Currency label rename (2026-10-20)

The human requested RUB renamed to USD everywhere, without conversion. USD is now
the UI and new-account default. Migration `0031` relabels stored currency columns
and nested Money documents, including historical charges, quotes, event payloads
and base64 JSON bill documents;
all numerical amounts stay unchanged. Other currencies stay unchanged. Foreign key
checks are deferred during the atomic relabel and their original timing restored.
Conflicting price timelines cause the migration to fail rather than discard records.
Downgrade keeps USD labels because original USD and renamed RUB cannot be distinguished.
Design references and past migrations remain immutable. Test examples use USD, with
GBP replacing previous USD examples where a distinct second currency is needed.

The first deployment rolled back because recorded refunds reject all updates.
The human approved correcting `0031` after it reached master: the migration disables
only `refund.refund_immutable` within its transaction and restores it before commit.
The regression fixture includes a payout and checks both its unchanged amount and
the restored rejection of subsequent edits.

Refund/bill-delivery milestone (2026-10-16): the balance rule below is extended by
subtracting completed cash payouts (`refund`), separately from negative refund ABRs.
On-demand bills are also written only by the billing owner, from posted ABRs.
See [billing-completion.md](billing-completion.md) for the approved semantics.

Index: [README.md](README.md).

## Domain model & decisions

- **SID for the database, TMF Open API v5 for the surface** (TMF676 Payment only exists
  as v4, so v4 there). Specs live in `spec/`, pinned by commit; see `spec/README.md`.
- **Orders are the only way to create or terminate products.** `product.created_by_item_id`
  is NOT NULL; termination records `terminated_by_item_id`.
- **Inventory-only products** (#547, migration `0099`): a TMF637 product recorded without a
  billing account or an offering lives in `inventory_product`, never in `product`. Billing,
  prepaid and provisioning read only `product`, so the boundary of billing eligibility is
  the table: a row is chargeable once an add order created it. `inventory_product_incomplete`
  forbids a row with both references; ids are unique across the two tables
  ([tmf-api.md](tmf-api.md#inventory-only-products-2026-12-01-issue-547)).
- **Only the billing run writes ABRs** (`applied_customer_billing_rate.billing_run_id` is
  NOT NULL).
- **ABR rules are scoped by `charge_type`** (migration `0047`). `recurring` and `refund`
  require a product and an offering; a `oneTime` rate (a prepaid transfer's fee, TMF678
  `appliedBillingCharge`) has neither, carries a unique `balance_action_id` as its
  identity (one fee per transfer), is positive and covers one day (`abr_fee_scope`,
  `abr_fee_amount`). `abr_one_per_start` and `abr_grant_identity` ignore null products
  (NULLs are distinct), which is right: a fee is unique by its action. Code that joins an
  ABR to its product or offering must use a left join. A `penalty` rate (#430) is the early
  end of a commitment: product and offering set, positive, one day, one per product
  ([billing-core.md](billing-core.md#early-termination-penalty-2026-11-28-issue-430)).
- **Bundle members** (#531, migration `0095`): `product.bundle_product_id` links a member to its
  bundle; members are never billed (`load_products` leaves them out) and follow the bundle's
  suspension, resumption and end through items of the same order
  ([catalog.md](catalog.md#bundles-2026-11-30-issue-531)).
- **Half-open ranges everywhere.** `valid_for` is `tstzrange [start, end)`, NULL upper =
  open-ended (TMF TimePeriod without endDateTime). Billing periods are `daterange [start,
  end)`. `product.termination_date` is exclusive. Billability is driven by dates, not
  status: `start_date <= d < termination_date`, excluding only `cancelled`/`aborted`.
- **Enums verbatim from the spec**, camelCase included (`pendingActive`). One exception
  rule: values are compared after `strip()` - upstream `ProductStatusType` has the typo
  `'aborted '`, stored as `aborted`. `tests/schema/test_enum_lock.py` locks TMF-derived enums
  against `spec/`. Where the spec field is a free string we define our own enum ("ours,
  not TMF" in the migration); casing: if the spec gives example values, use their exact
  spelling (`In Design`, `Active`), otherwise lowerCamel.
- **No balance column.** Balance = payments (`done`) - sum of all ABRs; refunds are stored
  negative, so they already count as credits. Since 2026-10-18 an ABR counts with its
  taxes (`amount + tax_amount`).
- **Money** is `numeric(12,2)` / `Decimal`, never float (locked by
  [Schema conventions](#schema-conventions-2026-12-23-725)). One currency per billing account,
  enforced by composite FKs to `billing_account (id, currency)`. Taxes: a price's tax
  items, applied per ABR since 2026-10-18 ([billing-core.md](billing-core.md#taxes-2026-10-18)).
- **Injected clock.** Nothing in `app/` may call `datetime.now()`, `date.today()`,
  `datetime.utcnow()` or `time.time()` except `app/clock.py` (a test greps for it).
  "Today" for billing is the date in `BILLING_TZ` (default `Europe/Istanbul`). Repository
  functions take `now`/`today` as arguments.
- **`bill_cycle_day` 1..28** with calendar-aligned billing periods (no month has fewer
  than 28 days, so every cycle day exists every month).
- **Exclusion constraints** (prices, ABRs, bills) forbid overlapping ranges, not just equal
  ones. `ON CONFLICT` with a conflict target does not work with exclusion constraints;
  only a bare `ON CONFLICT DO NOTHING` does.
- **Out of scope for now:** taxes, `modify` items and cancelProductOrder. A `modify` item
  is still storable - order processing rejects it with a reason instead of the schema
  raising an IntegrityError. **cancelProductOrder came into scope on 2026-10-17**
  ([tmf-api.md](tmf-api.md#order-cancellation-and-deleting-rejected-orders-2026-10-17)).
  **Taxes came into scope on 2026-10-18** ([billing-core.md](billing-core.md#taxes-2026-10-18)).
- **Stage order:** 1. schema + repository (done) -> 2. TMF Open API backend (done) -> 3.
  billing core (done) -> 4. worker with the daily run (deployed with slice f, `dcbedeb`,
  2026-10-05; slice g, the Billing runs screen, built on `cloud/billing-runs-ui`, not yet
  deployed) -> 5. frontend. Bill and ABR
  endpoints are read-only; the worker's daily run writes them through `bill_account`
  (see ["Billing worker"](worker.md#billing-worker-stage-4-in-progress)).
- **Rounding:** banker's rounding (`ROUND_HALF_EVEN`) to 2 decimals, applied once per ABR,
  never on intermediate values.
- **Billable days:** the activation day is billed, the termination day is not. This is the
  existing half-open `[start_date, termination_date)`: a product terminated "today" has
  `termination_date = today`, so today is not charged. A product activated and terminated
  on the same day is charged 0 days.
- **`frontend/`** is a separate directory built to static files and served by the shared
  Caddy.
- Stage 1 runs the migration as a NOSUPERUSER database owner in a test, like vps-infra's
  `make add-db` does; `btree_gist` works because it is a trusted extension (PG13+).

## Retention (2026-11-11, #282)

Several tables grew with subscribers x time and had no retention: at the 100k target
`usage_record` gains 2M rows a day and `billing_run_account` 100k. The design was
approved by the human on 2026-11-09; the growth inventory of the 100k dataset
(`make loadtest-growth`) is in the PR.

- **Kept forever** (financial or legal record, never deleted): `applied_customer_billing_rate`,
  `customer_bill` and its state changes and allocations, `payment`, `refund` and its
  sources, `tax_transaction`, `balance_action` and reversals, every `funding_*` table,
  `usage_charge`, every `prepaid_*` table, `payment_command`, `product*`, `party`,
  `customer`, `billing_account`, `account_audit`, `app_user_audit`, `billing_run`, and the
  non-ok rows of `billing_run_account` (they drive `blocked`).
- **Deleted by the worker's housekeeping** (`app/repository/housekeeping.py` RULES):

  | Table | Rule |
  |---|---|
  | `billing_run_account` | `ok` rows of completed runs with `run_date` more than 90 days back; the counts stay on `billing_run` (#284). The accounts list of such a run is then empty |
  | `app_session` | absolute (`expires_at`) or idle expiry more than 1 day past |
  | `idempotency_key` | `created_at` more than 30 days back, tombstoned or not. A scheduled top-up's retained key survives housekeeping. |
  | `event_delivery` | finished (not pending) more than 30 days ago |
  | `event` | `occurred_at` more than 13 months back and no pending delivery refers to it: events record who made each change ([events.md](events.md#attribution-2026-12-24-731), #731; until then 90 days once no delivery referred to it) |
  | `worker_request` | done more than 90 days ago |
  | `notification_message` | created more than 13 months ago; one that a kept resend refers to (`resend_of`) stays until the resend goes |
  | `product_offering_qualification` | created more than 30 days ago; each expired at the end of its own day ([qualification.md](qualification.md), #429) |
  | `allowance_bucket_key` | period ended before yesterday: the derived bucket left the current view ([usage.md](usage.md#allowance-buckets-and-consumption-reports), #714) |
  | `sign_in_attempt` | already self-cleaning (#288) |
  | `usage_record` | partitions older than 13 months are dropped ([usage.md](usage.md#partitions-2026-11-11-282)) |

- **Housekeeping** (`app/worker/housekeeping.py`, step 8 of the wake-up): from 04:00 to
  05:30 BILLING_TZ (after the run, the 02:15 backup and the 03:00 reboot), only in the
  worker that owns billing, never while a billing run is `running`. Batches of at most
  5000 rows, one transaction each, oldest first, 100 ms apart; each logs its table and
  count. It stops at 05:30 and continues the next day. **Added in implementation:** a
  wake-up gives it at most 45 s (`TICK_BUDGET`), so the usage feed and the event
  deliveries keep their one-minute cadence during a long first clean-up; a table with
  nothing left costs one indexed query per wake-up. Indexes for the batches (migration
  0076): `idempotency_key (created_at)`, `event_delivery (finished_at)` of finished
  deliveries, `notification_message (created_at)` and `(resend_of)`. Migration 0077 (#310)
  replaces `notification_message (created_at)` with `(created_at DESC, id)`, which the
  batch reads backwards.
- **`idempotency_key` stays protected:** its trigger still refuses every delete except in a
  transaction that set `bss.housekeeping = 'on'` (only the housekeeping does).
- **The old event purge is gone:** `deliver.purge` deleted an event with its deliveries 30
  days after they all finished. Deliveries and events now follow the two rules above.
- **Autovacuum:** `autovacuum_vacuum_scale_factor = 0.02` and
  `autovacuum_analyze_scale_factor = 0.01` on `billing_run_account`, `app_session`, `event`,
  `event_delivery`, `idempotency_key` and every `usage_record` partition.

## Indexes for hot paths, list sorts and references (2026-11-14, #310)

From the EXPLAIN review of the 100k load-test dataset and the SQL plan sweep (#327);
migration 0077, each index EXPLAINed before and after in the PR.

- **What gets an index:** a query the worker runs every wake-up or for every billed
  account; an admin list's exact `ORDER BY` (a mixed `created_at DESC, id` needs
  `(created_at DESC, id)`; `DESC, DESC` reads `(created_at, id)` backwards); and every
  foreign key whose parent can be deleted or whose PATCH guard asks whether it is
  referenced. Partial where the query's own condition is selective (a state, a kind, a
  non-null reference).
- **A wider index replaces a narrower one** when it serves the old queries too:
  `event_delivery (subscription_id)` became `(subscription_id, last_attempt_at DESC, id
  DESC)` and `notification_message (created_at)` became `(created_at DESC, id)`.
- **Presence guards ask EXISTS:** `is_referenced` (`app/repository/_sql.py`) stops at the
  first row. `count_references` stays for the delete guards, whose 409 names the counts.
- **Not indexed:** the Balances screen's status filter (computed from the account state:
  the join, not an index, decides it) and the product-by-number semijoin (an existing
  index; the planner's join choice). The numbers list no longer sorts by value.

## Queries an index alone could not fix (2026-11-15, #311)

From the same EXPLAIN review (100k dataset); migration 0079, each query EXPLAINed before
and after in the PR.

- **The latest grant of a product** is the grant no later grant of the product follows
  (`entitlement.LATER_GRANT`: later by first day, then authorization, then the
  superseding grant before the one it supersedes, then id). A superseding grant may start
  on the superseded grant's first day and, under a test clock, share its authorization
  time, so every "latest grant" `ORDER BY` now ends with the same two tiebreaks: one total
  order, never an arbitrary pick. The renewal producer
  and the plan-expiring detector read the grants ending by today or in the notice window
  (`funded_interval (upper(period))`) and keep the latest of them, instead of a
  DISTINCT ON over every grant. The producer still reads every grant ended by today, so
  it grows with the grant history, but without the sort; a bound needs renewal state
  stored on the grant, a data-model change left for later.
- **A uuid filter is compared as a uuid.** `_sql.conditions` is the one typed filter
  builder (`select_page`, the TMF654 balance-action lists, the resource inventory); the
  inventory's derived states are text. A renewal's grant is looked up by `id = ANY(uuid[])`.
- **`/metrics` queue counts** put each condition in WHERE (`metrics.queue_query`), so a
  partial index answers it; 0079 adds the missing ones for the failed rows.
- **Not changed:** `/metrics` products by status (100 ms on 115k products, every 30 s;
  an index-only scan of a status index was no faster), the billing runs list (stored
  counts since #284: 0.3 ms) and the resource list's `allocationStatus`/`usageState`
  filters, which derive the state of every number before filtering (3.4 s at 115k
  numbers): that needs the state stored or a different filter shape.

## Schema conventions (2026-12-23, #725)

`tests/schema/test_conventions.py` checks the schema after `alembic upgrade head` and
requires the breaks it finds to equal `tests/schema/conventions-allow.txt`, where each line
carries a `# reason` (the pattern of `fk-unindexed.txt`, #680). The file is empty: migration
0120 fixed the two breaks the first run found.

- **Every table has a primary key.** `sign_in_attempt` (0069) was the only one without; it
  gets `id bigint GENERATED ALWAYS AS IDENTITY`, since a throttle key may make two attempts
  at the same instant, so `(key, at)` is no key. The throttle's queries are unchanged.
- **No `timestamp without time zone`, `real` or `double precision`** (arrays of them too):
  instants are `timestamptz`, amounts and quantities `numeric`. None existed; the test keeps
  it so.
- **Every `numeric` has a scale.** Money is `numeric(12,2)` (a few totals `numeric(14,2)`),
  quantities `numeric(18,3)`. `prepaid_funding_shortfall.required` and `.available` (0042)
  were unscaled; 0120 makes them `numeric(12,2)` with `USING round(x, 2)`, a no-op since
  they are computed from cent amounts. An explicit scale of 0 (`numeric(10)`) counts as a
  scale.
- **Partitions** are checked on their parent, whose columns and primary key they inherit.
  Views are not checked: their columns follow the tables'.

## Legacy float applied taxes (2026-12-24, #797)

Before #515 (2026-11-27) a replayed charge could store `applied_tax[].taxAmount` as a
binary float (`-3.0199999999999998712...` for `-3.02`), so its applied taxes no longer add
up to its `tax_amount` (make reconcile's `line_tax`: 526 refund lines in `seed100k`).
**Decision: a data migration (0121)**, not only a repaired dataset: production may hold
such lines (a refund replayed before #515), and every restored dump is migrated to head
(`make loadtest-restore`, `make lab-restore`).

- It repairs a line only when its applied taxes do not add up to `tax_amount`, at least one
  of them is a JSON number with more than two decimals, and the parts rounded to cents add
  up exactly to `tax_amount`. Each such part is rounded; other keys and the order stay.
- Any other line that fails `line_tax` is left alone and counted in a warning in the
  migration's log, so no money is invented to make a line add up.
- It is idempotent (a repaired line adds up, so a rerun finds nothing). The update fires
  the line's triggers (`updated_at`, the account review mark) like any change.
- The downgrade is a no-op: the float values are not worth restoring.

## Foreign keys without an index (2026-12-12, #680)

`tests/schema/test_fk_indexes.py` lists every foreign key no index covers, after `alembic
upgrade head`, and requires the set to equal `tests/schema/fk-unindexed.txt`, where each
line carries a `# reason`. A new foreign key comes with an index or a reason; a line that no
longer matches fails too. Migration 0111 indexes the twelve the first run found that needed
one.

- **Covering:** an index on the child (not an expression index; partial only with a
  predicate of `<fk column> IS NOT NULL` alone) whose leading columns are the foreign key's
  columns in any order, or some of them whose referenced parent columns are a unique key of
  the parent. The second clause covers the same-account composites: `(billing_account_id,
  customer_bill_id) -> customer_bill` is served by an index on `customer_bill_id`, since
  the bill's id is its primary key and equality on it finds exactly that bill's children.
  The strict rule alone listed 76 foreign keys, 50 of them such composites.
- **Index or reason:** an index when the parent row can be deleted (the DELETE's foreign
  key check, and the delete guard's reference count, scan the child otherwise) or when a
  query or list filter looks children up by the parent. Otherwise a reason: the parent is
  never deleted and its key never changes, and reads go child to parent. Soft deletes
  (a removed card) are status updates and count as never deleted.
- **Partitioned tables** are checked on the parent; its partitions inherit the foreign key
  and the index.

## Work queues of the parallel worker (design, 2026-12-20, #781)

**Status: approved (2026-12-20, on #781); `billing_run_queue` built in #782 (migration
0117), `review_queue` in #783 (migration 0118).** The design and its reasons
are in [worker.md](worker.md#parallel-billing-run-and-prepaid-review-design-2026-12-20-781).
Two tables are added. No existing table changes.

- **`billing_run_queue (run_id, billing_account_id, enqueued_at)`**, `PRIMARY KEY (run_id,
  billing_account_id)`, `run_id REFERENCES billing_run`. A row means an account still to
  process in a running daily run. `start_run` inserts the rows under the run's lock. A
  drainer deletes its row in the account's transaction, so the claim commits with the
  outcome or rolls back with it. No foreign key to `billing_account`: a member's delete
  would have to lock the queue row the worker already holds, a lock-order deadlock. The
  worker finds the account gone and drops the row instead. The table is transient: it
  is empty between runs, except for a run that failed as a whole, whose unprocessed
  accounts wait in it for the retry. It has `autovacuum_vacuum_scale_factor = 0.01`.
- **`review_queue (pass, billing_account_id, generation)`**, `PRIMARY KEY (pass,
  billing_account_id)`, `pass` the enum `review_pass` (`lifecycle`, `entitlements`),
  `generation` from a sequence, one per enqueued pass. A row means a prepaid account the
  full review must still evaluate in that pass. It has no foreign key, for the same
  reason.
- **`billing_run`'s stored counts** keep their columns. They move from every outcome
  write to the coordinator's recount: every 5 s while a run is running, and exactly at
  close. A deviation from #284's "outcome counts move with the outcome row", and the
  reason is in worker.md.
- **Foreign key indexes** (#680): `billing_run_queue.run_id` is covered by the primary
  key's leading column, and `review_queue` has no foreign key, so
  `tests/schema/fk-unindexed.txt` does not change.

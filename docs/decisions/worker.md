# Billing worker (stage 4)

The [refund/bill-delivery milestone](billing-completion.md) adds durable on-demand
requests after the ordinary request queue, and JSON document snapshots at bill
issue. Both paths keep the billing ownership lock and account row locks. Monthly
runs exclude offCycle documents when finding cycle anchors; settlement excludes
credit consumed by cash payouts.

Index: [README.md](README.md). The design note is
[docs/archive/stage4-design.md](../archive/stage4-design.md); operations: [docs/billing-worker.md](../billing-worker.md).

## Billing worker (stage 4, in progress)

`app/worker/`, from `docs/archive/stage4-design.md` and the stage 4 planning decisions (Q1-Q14,
recorded below). What exists so far (slice b: b1, b2, b3; slices c, h, d, e):

- **Ownership** (`db.py`): one connection per worker (W1: autocommit, `connect_timeout`
  10, keepalives 30/10/3, `lock_timeout` 30s); the session advisory lock on it says who
  owns billing - the lock and the work fail together. The worker and API pool share a JSON
  loader that reads fractions as Decimal, preserving stored tax amounts and rates when a
  later run validates earlier charges (#510).
- **`start_run`** (`runs.py`): ownership first (`RunInProgress` otherwise); then new /
  `AlreadyCompleted` / reopened (failed, attempt + 1) / taken over (running, owner gone).
- **One date, account by account** (`process.py`, `DateRun.step()`): members = accounts
  opened before 00:00 of the date (`opened_at`, injected clock), in id order. Per account
  **one transaction** - its charges and its `billing_run_account` row commit together
  (proven: a failure between them leaves neither, and a takeover bills it exactly once):
  an unresolved earlier failure -> `blocked` (waits for that run); `BillingError` ->
  `failed`; else `ok`. Accounts already ok in the run are never processed again.
- **"Completed" means every member is ok**: `billing.finish_run` refuses (`RunNotComplete`)
  while a member is failed, blocked or has no row; otherwise the run closes `failed` with
  `failure_kind=accounts` ("N of M accounts not billed (...)") and later dates go ahead.
- **Retry** (`retry_run`): only the run's failed accounts; an account that succeeds is
  then billed for its blocked later dates in order, reopening one run at a time (Q2), and
  stops at the next failure (later blocked rows then wait for that run). Proven against
  a control database: the account ends with exactly the charges and bills of a run where
  nothing failed (a charge on Dec 1 and a refund on Dec 3, not one reduced charge).
- **Whole-run failure** (slice b3): anything but an account's `BillingError` - the
  database gone, `LockNotAvailable`, a bug - aborts the run (`RunAborted`). If the
  connection still works the run is marked `failed`, `failure_kind=run`; a dead worker
  cannot mark it, so it stays `running` and its lock dies with the connection (takeover).
  **No later date is billed** while a run failed as a whole (`HeldBack`), and the
  scheduled retry of that date waits **5 min, 15 min, then hourly** from `finished_at`
  (`NotYet`, `plan.retry_time`); an operator's retry or catch-up is not held to the
  backoff. Accounts already ok are never billed again.
- **`LockNotAvailable` is necessarily run-level**: an account's outcome row has a foreign
  key to its `billing_account` row, so recording any outcome for a locked account needs
  the same lock - proven when a mutation that classified it as an account failure still
  aborted the run. The negative proof that counts is "skip the locked account and go on",
  which the test catches.
- **Takeover**: after a death between accounts or a dropped connection the successor's
  `start_run` takes the run over (attempt + 1, `started_at` = now: the attempt's start, as
  on a reopen) and bills only the accounts without an ok row; while the owner is alive a
  rival gets `RunInProgress`.
- **Status flips** (slice c, `products.flip_statuses`, run by `bill_date` at the start of
  each run, in its own transaction, before billing, inside the whole-run failure
  handling): `created`/`pendingActive` -> `active` once `start_date` <= run date,
  `pendingTerminate` -> `terminated` once `termination_date` <= run date, only for
  products whose order (creating, resp. terminating) completed before 00:00 of the run
  date; blocked accounts included (statuses follow dates, D-W5); every other status
  untouched; idempotent. The due products are locked `ORDER BY id FOR UPDATE` first,
  like `lock_products` in ordering, so a delete order and the flips only wait for each
  other (Q8) - with mismatched orders the test gets a real `DeadlockDetected`. The
  visibility cut-off cannot decide anything for API-made data (a product due by D whose
  order completed on D starts on D and is active at once), so it is tested with orders
  completed at 23:59:59 and 00:00:00.
  Review C (2026-10-19): a `created` product can already have a scheduled end. At its
  start it becomes `pendingTerminate`, or `terminated` when a catch-up run has reached
  the end too. The terminating order must also be visible before the run's cutoff;
  an end placed after that cutoff does not affect that historical flip.
- **The request queue** (slice h, `queue.process_requests`): the internal API only inserts
  `worker_request` rows; the owner takes them oldest first (marks picked, carries out,
  marks done; each no earlier than the step before it, since the api's clock and a pinned
  worker clock can differ by days, #824). catchUp runs `plan.catch_up_dates` in order with the `catchUp` trigger
  (stops at a whole-run failure); retry: `retry_run` for an accounts failure, the date
  again (trigger `retry`, no backoff) for a whole-run failure, nothing if no longer
  failed. A request that raises is still marked done (logged) so the queue cannot
  block; a picked request of a dead worker is picked again. **Ties of `requested_at`
  are broken by `created_at`** (insertion order): ordering by the random id carried out
  two requests of the same instant in random order - 14 of 20 runs of the test failed
  before the fix, 20 of 20 passed after.
- **The schedule** (slice d, `plan.scheduled`, `loop.tick`): a date is due at
  `BILLING_RUN_AT` (00:30), not 00:00 (Q5); before that only up to yesterday. A wake-up
  bills on its own: a run that failed as a whole (its date only, after the backoff); a
  run left `running` (its worker was killed or stopped - the 03:00 reboot, a deploy) is
  resumed first and taken over; then every date after the latest run up to the due date
  **if they lie in the automatic window (the due date and the day before, Q4)** - an older
  missing date is a gap: nothing is billed, a warning says "catch up from the admin UI"
  (billing past it would leave it impossible to replay in order); first start ever: the
  due date only (D-W15). Before a new scheduled date the runs that failed because of
  accounts are retried once (D-W17); then the dates; then the queue.
- **The process** (`python -m app.worker`, `--once` for one wake-up): refuses to start
  (exit 2) unless `BILLING_RUN_AT` is strictly between 00:00 and 02:00 (D-W13) and unless
  `WORKER_FAKE_NOW` is unset or `APP_ENV=test` (Q14). Wakes every 60 s; SIGTERM/SIGINT
  finish the account in hand, leave the run `running` (not failed), close the connection
  (the lock goes with it) and exit 0 (D-W11); SIGKILL leaves nothing half-written and the
  next worker takes the run over. The liveness file (`WORKER_LIVENESS_FILE`, default
  `/tmp/worker-alive`) is touched every wake-up and after every account of every path -
  scheduled, catch-up, and the retries, which have no stop checkpoint - through the
  heartbeat (`DateRun(on_account=...)`, called in `step()`; `0d463e0`), for slice f's
  healthcheck. `tests/worker/test_worker_heartbeat.py` proves it scaled in time (threshold 1 s,
  0.3 s per account, every run longer than the threshold): one heartbeat per account and
  no gap over the threshold in all four paths; without the call all four fail. Proven on real processes on a pinned clock (`tests/worker/test_worker_signals.py`).
  **Found by the SIGKILL test:** the first planner only looked at dates after the latest
  run, so a run left `running` was never resumed - fixed by resuming the earliest
  unfinished run first.
- **`GET /billing-status`** (slice e, `app/status.py`): the external monitor's freshness
  signal, unauthenticated (a Caddy carve-out like `/healthz`), so the body is exactly
  `{date, status, ageSeconds}` of the latest run - no amounts, names or counts (a strict
  schema with `additionalProperties: false` checks every response in the tests). The
  expected date is today once the local time (BILLING_TZ) is past `BILLING_RUN_AT` + 2 h
  grace, else yesterday (D-W19). Latest run: failed -> 503 `failed`; running -> 200
  `running` for under 2 h since `started_at` (a takeover restarts it), 503 after or once
  its date is before the expected date (a worker that keeps dying cannot hold 200);
  completed on or after the expected date -> 200 `ok`,
  earlier -> 503 `stale`; no run at all -> 503 `{"date": null, "status": "none",
  "ageSeconds": null}` (Q6). `ageSeconds` counts from `finished_at`, else `started_at`.
  **Not part of `/healthz`**: a late run never marks the app unhealthy (tested). Not in
  any spec; an unknown query parameter is a 400. Negative proofs: failed read as
  completed, running never overdue, grace removed, an extra body field.
  **By design, it is 503 while the worker catches up an older date after downtime**
  (503 `running` on a late date, 503 `stale` between dates) until the run of the
  expected date: the external monitor alerts during every catch-up - billing is behind.
  The deploy's check and `make smoke` accept 503 `running`/`stale` (shape only), so they
  do not fail on it (`docs/billing-worker.md`, "Billing status").
- **Test pitfalls found here**: `pg_locks` is cluster-wide - count advisory locks of the
  current database only (parallel tests hold their own); `pg_terminate_backend(pid)`
  returns before the backend exits - use `pg_terminate_backend(pid, 5000)`.
- **The seed** bills each day through `bill_date` on a worker connection; every seeded run
  is completed with one ok row per member.
- **Deployment** (slice f): `worker` in `compose.prod.yaml` only - same image,
  `python -m app.worker`, `restart: unless-stopped`, `stop_grace_period: 60s` (D-W11),
  256m / 0.25 CPU, read-only with `/tmp` tmpfs, no ports or alias, the app's environment
  (`APP_ENV`, `LOG_LEVEL`, `DATABASE_URL`; `BILLING_TZ`/`BILLING_RUN_AT` passed to neither,
  so both use the same defaults). **Healthcheck (Q13)** replaces the image's `/healthz`
  probe: `/tmp/worker-alive` younger than 180 s; a worker that cannot reach the database
  stops touching it and goes unhealthy. It is `find -mmin -3` in bash, no Python (see
  "Healthchecks" under [Conventions](infra.md#conventions)). `deploy.sh`
  waits for **both** `app` and `worker` healthy (90 s) and checks `/billing-status` on
  the VPS: 200 must say `ok` or `running` (a run younger than the 2 h grace - e.g. the
  one the deploy's own worker restart left for its successor to take over), 503 one of
  `stale|failed|running|none`, anything else fails (body printed - date, status, age
  only); `make smoke` checks the same locally (proven: without `stale` in the set it
  failed on the local 503 stale). Both call `scripts/billing-status-check.sh`; its cases
  (`scripts/test-billing-status-check.sh`, run by `make test`) cover every answer of
  `app/status.py` both ways - proven: with 200 = `ok` only (the earlier rule, doc finding
  #1) both 200 `running` cases fail, with any status on a 200 five reject cases fail. Locally there is no
  long-running worker: **`make worker-once`** (D-W14). **The first deploy starts billing
  on the VPS**: no runs yet -> the due date only (D-W15).

## Resolved questions

Moved from CLAUDE.md's old "Open questions".

- **Stale billing runs and `start_run` semantics: resolved in stage 4 slice b1.**
  `app/worker/runs.py` `start_run` takes ownership first (a session advisory lock on the
  worker's own connection, `app/worker/db.py`; another live owner -> `RunInProgress`
  before anything is read), then: no run -> new; completed -> `AlreadyCompleted` (a
  no-op); failed -> reopened (attempt + 1); running -> taken over (its owner is gone:
  the lock dies with the connection; attempt + 1, trigger kept). The repository only
  writes rows (`insert_run`, `lock_run`, `reopen_run`, `take_over_run`);
  `BillingRunConflict` is gone.
- **`APP_ENV` unset means `prod`** (`app/config.py`, since slice b1): the worker's clock
  override (`WORKER_FAKE_NOW`, Q14) needs an explicit `APP_ENV=test`. compose always sets
  it (`dev` locally); **`compose.prod.yaml` sets `staging`** for app and worker - decided
  in slice f (2026-10-05): `vps-test` is a verification host, so it stays `staging`.

## Account review (2026-11-09, #292)

The prepaid lifecycle (`process_lifecycle`), entitlement (`observe_entitlements`) and
low-balance/grace notification (`events._accounts`) passes locked and evaluated every
prepaid account on every tick. Measured on the load-test seed: about 9 ms per account per
pass, so at 70k prepaid accounts one pass alone would take about 10 minutes, on a worker
that wakes every minute. The design was approved by the human on 2026-11-09:

- **When an outcome can change.** The outcome of these passes changes only with the
  business date (grace, suspension, deactivation and plan expiry are date-granular) or with
  the account's money and products.
- **Change marks.** Triggers (migration 0068) mark a prepaid account in `account_review`
  whenever a row those passes read changes. The tables are: payments, balance actions and
  reversals, allocations, bills, ABRs, grants, holds and their sources, funding sources and
  consumptions, refunds, prepaid commands and shortfalls, usage charges and bars, products
  and their status changes, order items and offering changes, and the account row. They are
  triggers rather than calls in each write path, so no path can forget. Postpaid accounts
  are never marked.
- **Which accounts a tick evaluates.** Every prepaid account (a full sweep) on the first
  tick of a business date and after a change of the lifecycle settings or of
  `NOTIFY_LOW_BALANCE` / `NOTIFY_EXPIRING_DAYS`. Otherwise only the marked ones. The date
  and settings of the last sweep are one row in `account_review_sweep`. It lives in the
  database, so a restart needs no sweep of its own.
- **Clearing the marks.** Each mark carries a version from a sequence. After all three
  passes, the tick deletes the marks at the versions it read. A change made during the tick
  has a newer version and is evaluated on the next one, so "at most one tick later". A tick
  stopped by SIGTERM deletes nothing and records no sweep.
- **The passes keep their rules.** Only the set of accounts they look at changes (a full
  review in set-based statements since #404, below).
  `accounts=None` (tests and direct calls) still means a full review of every account.

## Stored run counts (2026-11-11, #284)

The runs view counted, for every run on the page, the accounts opened before its date and
its `billing_run_account` rows by status: about 4M rows for a page of 20 daily runs at
100k subscribers, growing with subscribers and runs. The design was approved by the human
on 2026-11-09:

- **Stored on `billing_run`** (migration 0075): `member_count`, `ok_count`, `failed_count`,
  `blocked_count`, `NOT NULL DEFAULT 0`. A prepaid command run keeps zeros. The migration
  backfills them from the existing rows, and `member_count` from the members' definition.
- **`member_count` is written when the run starts.** `start_run` stores it
  (`billing.count_members`) in the transaction that creates, reopens or takes over the run.
  `insert_run`, `reopen_run` and `take_over_run` do not name the column: the migration
  tests build data at old schema versions through them. Members are the accounts opened before 00:00 of the run date
  in BILLING_TZ, so a new run, a reopen and a takeover all count the same set.
- **Deleting a member account** (DELETE billingAccount, only one without history) takes it
  out of `member_count` of every daily run it belongs to, in the deleting transaction
  (`billing.forget_member`). Without this the stored count would stay one too high: the
  worker skips a deleted account and `close_run` no longer counts it. Nothing else needs
  it: an account with history cannot be deleted, so no completed run is touched. The
  delete holds the account `FOR UPDATE` and then writes the run row, the same order as
  the worker's outcome write. A `start_run` counting at the same time either sees the
  delete committed or is followed by the decrement. This step was added in
  implementation, as the consequence of "stored counts equal the live recount".
- **Outcome counts move with the outcome row** (superseded by #782 while a run runs:
  [the coordinator's recount](#as-built-billing-782)). `record_outcome` is one statement: the old
  status (if any), the upsert of the row, and one `UPDATE billing_run` that decrements the
  old status, increments the new one and sets `heartbeat_at`. The separate `touch_run`
  went into it, so there is still one `billing_run` write per account (tested by counting
  statements). The worker holds the account's lock, so the old status cannot change
  underneath.
- **The view reads only the stored columns** (`total` = `member_count`). `finish_run` and
  `close_run` still decide "completed" from the rows (`outcome_gaps`), not the counts.
- **The accounts of a run** (`GET .../billingRun/{id}/accounts`) were already ordered by
  `billing_account_id` within the run, which is the primary key's order; the order did
  not change. The issue's `X-Total-Count` part no longer applies: #312 (decided by the
  human 2026-11-10) removed list counts in favour of `Link rel=next`.
- **The consistency check** (`tests/run_counts.py`) recounts live and compares, in tests
  only: after a clean run, an accounts failure, a retry that fixes it and releases the
  blocked accounts, a takeover after a killed worker, and a member deleted mid-run.

## Billing run capacity (2026-11-11, #283)

The issue's decisions were approved by the human on 2026-11-09: measure first, then
optimize the single-account path, and build parallel billing only if one process at
one CPU still does < 19 accounts/s.

- **Measured, not parallelized.** The baseline on the 100k dataset at `cpus: 1` was
  58.2 accounts/s, so the run takes 29 min of the 90 min budget. Step 3 (owner process,
  `BILLING_PROCESSES` children over a queue, the `pg_locks` owner check) was not
  triggered and is not built. `compose.prod.yaml` therefore gets no `BILLING_PROCESSES`
  variable: a setting that does nothing would mislead. The worker limits from the
  environment came with #288. The numbers are in
  [billing-worker.md](../billing-worker.md#capacity).
- **One account lock per account.** `DateRun.process` locks the account
  (`billing.lock_account`, the core columns `FOR UPDATE`; None = deleted since the run
  listed it) and passes the `Account` to `bill_account(account=...)`. `load_state`
  locks only when it gets no account. Other callers of `bill_account` and
  `load_account` are unchanged.
- **Unresolved failures read once per run.** `DateRun` reads every account's earliest
  failed earlier run once, at construction (`billing.earliest_failures_before`, on
  the partial index `billing_run_account_unresolved`). The answer holds for the whole
  run: outcomes are written only by the worker that owns billing, one run at a time,
  and this run's outcomes are on its own date, never before it. A retry builds a new
  `DateRun` per reopened date, so it reads the map again after the previous date
  changed it.
- **Results unchanged** is proven by the same digest of ABRs, bills and outcomes
  before and after on the 100k run (`loadtest/billing-digest.sql`) and by the existing
  worker suite. The statement shape is pinned by `tests/perf/test_worker_run_cost.py`.
- **Left as is:** the savepoint around `bill_account` (a `BillingError` must undo
  the account's writes but keep its `failed` row), the `running_run FOR SHARE` per
  account, and `has_balance_ledger`'s `to_regclass` (older-schema migration tests
  need it). Together they are about 4 of the 17 statements. With the 3.7x margin they
  are not worth the risk.

## Housekeeping (2026-11-11, #282)

Step 8 of the wake-up, from 04:00 to 05:30 BILLING_TZ, in the worker that owns billing and
never while a run is `running`: the usage_record partitions (made ahead, dropped after 13
months) and the deletion of rows past their retention, in batches of 5000 rows per
transaction, at most 45 s per wake-up. The rules and the reasons are in
[data-model.md](data-model.md#retention-2026-11-11-282) and
[usage.md](usage.md#partitions-2026-11-11-282).

## Per-account round trips (2026-11-14, #305)

The 100k seed's statement statistics (2026-11-10) named the per-account repeats. Each
item was measured before and after on the 100k dataset with `make loadtest-round-trips`
([billing-worker.md](../billing-worker.md#round-trips)). Nothing billed or decided
changes; only repeated reads go.

- **The schema check is remembered per connection.** `billing.has_balance_ledger` asks
  `to_regclass('funding_consumption')` once per connection and remembers only a yes. The
  tables never go away under a live connection. An older schema (the migration tests
  before 0045) is asked every time, so the same connection sees 0045 once it is applied.
  This reverses the "left as is" of #283: a set of connections is all it takes.
- **The prepaid passes read the settings once per pass.** `process_lifecycle` and the
  notification detector read `prepaid_lifecycle_setting` before their account loop, not
  per account. A change made during a pass applies from the next pass, at most one tick
  later. Before, the accounts later in the pass already saw it. Transitions are tried
  once per business date anyway.
- **One read of the account row per account and pass.** The passes lock the whole row
  (`billing.load_account_row`, `SELECT * ... FOR UPDATE`) instead of locking the core
  columns and reading the row again. `funding.load(locked=row)` takes the locked row
  rather than locking it a third time.
- **The notification detectors batch their lookups.** The detectors that look back over
  every line (`_lifecycle`, `_usage`, `_sim_swaps`, `_security`, `_renewals`) read the
  line numbers (`recipients.line_numbers`) and the latest grants
  (`entitlement.latest_grants`) in one statement each. Before, they read them per
  event, already-notified events included, about 21k statements a pass at 100k.
- **A run reads each offering's prices once.** `DateRun` keeps a `RunPrices` that
  hands `bill_account` the recurring prices of the offerings it has met. This is
  exact, not a cache that can go stale. The run of D prices only at midnights up to
  00:00 of D, and it starts after that (NotYet otherwise). Every price change takes
  effect at or after the moment it is made ([catalog.md](catalog.md): a price never
  starts in the past, an attached price is never in the past, an ordered offering's
  prices only get their validFor ended, and a price that priced nothing is on no
  product of the run). Other `bill_account` callers read the prices as before.
- **The balance ledger check runs once per account and transaction** (migration 0078).
  `balance_ledger_bounds` notes each checked account in the transaction-local setting
  `bss.ledger_checked` and skips an account it has checked. A statement-level BEFORE
  trigger on the same eleven tables empties the note at the start of every write
  statement. So a row written after a check (after `SET CONSTRAINTS ... IMMEDIATE`, as
  the transfer path and the tests do) is checked again, and a check always sees the rows
  written before it. A rolled-back savepoint takes its notes with it, which can only add
  a check. `balance_ledger_check` itself is unchanged.
- **Already done before this issue:** the heartbeat is part of the outcome write
  (`record_outcome`, #284), not a statement of its own. The usage feed stores a batch of
  500 records in about 12 statements (`ingest_batch`, #281/#329). The one-record
  `ingest` stays for TMF635 POST, one record per request.

## Full review in set-based statements (2026-11-24, #404)

On the 100k load-test dataset the first wake-up of every business date took 26 to 30
minutes after #340, nearly all of it the full review of #292 (above): lifecycle,
entitlements and the low-balance/grace detector each locked and evaluated every prepaid
account, about 5, 3 and 7 statements an account, 1.5M statements in all, to change almost
nothing. The usage feed and every notification waited for it.

- **A full pass first finds, in a few statements, the accounts where it can change
  something, and evaluates only those** under their locks with the per-account code as
  before. The finding queries restate the per-account rules in SQL and may only find more
  accounts than the rules act on, never fewer; the per-account code still decides. A
  marked account (a tick that is not a full review) is evaluated as before: its money or
  products just changed.
- **Lifecycle** (`DUE` in app/worker/lifecycle.py): a line the lifecycle suspended that is
  funded again (resume); an unfunded line whose suspension (`grace_days` after its first
  unfunded day) or, once suspended, deactivation (`grace_days + suspension_days`) is due;
  a pay-as-you-go account whose zero-balance date must be set or cleared. The
  pay-as-you-go balances are read first in one statement (`funding.spendable_many`). An
  unfunded line in grace, or suspended and waiting for its deactivation date, is not
  evaluated on those days: nothing is due for it.
- **Entitlements** (`_STALE_STATUS` in app/worker/prepaid.py): the accounts with a product
  whose effective status is not its stored one. `entitlement.EFFECTIVE_STATUS` is
  `effective_state` in SQL; a test compares the two on every combination of the inputs
  that decide it. The per-product check reads only the status (`entitlement.status`), not
  the shortfall `view` adds.
- **Low balance and grace** (`_UNTOLD` in app/notify/events.py): the accounts with an event
  not told yet, by the same dedupe keys: below the threshold with no message for the
  latest credit, or a line in grace with no message for its first unfunded day. The
  balances are read in one statement. This is the "fetch only what is new" of the other
  detectors (#340); `existing_events` stays the guard.
- **Accepted:** the finding queries read balances without the account locks, as #340's
  date-only retry does. A payment that lands after them marks the account, and the next
  tick evaluates it.
- **Measured** on the 100k dataset, the first wake-up of a business date, old and new code
  on the same restored dump: 28.6 min / 1.50M statements before, 6.7 min / 0.20M after
  (8.7 min on the next date with the default command budget); the three passes 24 min ->
  3.9 min. Products, lifecycle attempts, zero-balance dates and messages hash the same
  ([loadtest-results.md](../loadtest-results.md#midnight-full-review-404)).

## Worker liveness in metrics (2026-12-13, #692)

Docker healthchecks restart nothing, and the alerts that would notice a dead or hung
worker indirectly fire late: `BssBillingRunStale` after 26 h, `BssQueueStuck` after 1 h and
only when something is queued. A worker stuck on one statement after the midnight run went
unseen until the next night (it has `lock_timeout` 30 s but, by design, no
`statement_timeout`).

- **No worker endpoint and no schema change.** `DbCollector` (app/metrics.py) reads the
  worker's session from the database it shares with the app, in the same read-only
  scrape transaction, cached 30 s with the other database series; on a failed read only
  `bss_db_up 0` is exported, as before.
- **`bss_worker_connected`**: 1 when a granted advisory lock on `OWNERSHIP_KEY` exists in
  this database (`pg_locks`, classid/objid/objsubid as `holds_ownership` reads it), else 0.
  The worker takes the lock at every tick and never releases it, so 0 means no worker
  process, or one that cannot reach the database. Filtering on the database keeps each
  test clone (and any other database on the server) apart.
- **`bss_worker_active_statement_seconds`**: the age of the oldest `active` statement of a
  `bss-worker` session (`application_name` from `CONNECTION`) in this database, measured on
  the database's clock (`clock_timestamp() - query_start`), 0 when idle. `pg_stat_activity`
  shows another session's state and query start only to the same role (or
  `pg_read_all_stats`); the app and the worker use one role.
- **Alerts** in `ops/monitoring/alerts.yml` and `grafana-cloud-rules.yaml`, both critical:
  `BssWorkerDown` (connected 0 for 10 min: a restart or a 03:00 reboot stays below it) and
  `BssWorkerStalled` (over 1800 s for 5 min: above the longest statement of the daily run
  at 100k, [loadtest-results.md](../loadtest-results.md)). Applying the Grafana rules
  stays the human's step (`make grafana-rules-apply`).
- **Tests** (tests/ops/test_metrics.py): connected follows the lock (a connection without
  the lock is 0, the lock 1, closing it 0); an idle worker is 0, a `pg_sleep` on another
  application's connection is still 0, one on a worker connection shows its age.

## Queues and the usage feed in metrics (2026-12-15, #721)

`QUEUES` (app/metrics.py) left out two work queues of the worker, and nothing showed that the
network's usage feed stopped: `process_usage` logs an unreachable feed and returns, so
usage stops being rated without a signal.

- **`usage_bar`**: pending `state = 'pending'` (never exhausted: temporary errors retry
  forever), age from `created_at`. Failed = `refused` **while it is still the line's
  barring state** (no later non-cancelled command, as `usage_bars.latest` reads it) on a
  product that is not terminated, cancelled or aborted. A refusal is final and its row
  stays `refused` for ever; plain `state = 'refused'` would keep `BssQueueFailed` firing
  after the operator dealt with it (a later restore supersedes it) or after the line ended.
- **`port_request`**: pending = `direction = 'in' AND state IN ('submitted', 'pending')`,
  no failed count (a rejection is the carrier's answer). The direction keeps port-outs
  out: one is inserted `pending` and decided in the same transaction. `port_request_work_idx
  (direction, state)` serves it.
- **`bss_usage_last_record_age_seconds`**: now minus `max(created_at)` of `usage_record`,
  over every partition rather than the current one (a month's first records would otherwise
  read as a stall, and a late event lands in an older partition). No series before the
  first record. Migration 0115 adds `usage_record_created_idx (created_at)`: without it the
  read scans a month of usage under the scrape's 2 s timeout, and a timeout drops every
  database series. `created_at` only grows, so each insert appends to the right edge of the
  tree; #718's dropped indexes were random-order ones. 0115 also adds
  `usage_bar_refused_idx` for the failed count.
- **`BssUsageFeedStalled`** (warning, both rule files): the age above 3 h for 5 min while
  `sum(bss_products{status="active"}) > 0`. Deviation from the issue: `bss_products` has
  only a `status` label (no `rating_type`), and postpaid usage is rated from the same feed,
  so any active product gates it. `BssQueueStuck` and `BssQueueFailed` cover the two new
  queues unchanged.
- **Step durations** (#704): `Tick.durations` maps each step of `tick()` to its seconds on
  the monotonic clock, timed by one context manager so a stop still records the step it
  interrupted; the wake-up log line carries it, and a step over 60 s logs a WARNING. The
  log line is the only channel: no worker metrics endpoint (a scrape target needs the
  worker liveness design first).

## Parallel billing run and prepaid review (design, 2026-12-20, #781)

**Status: approved (2026-12-20, on #781); the billing part built in #782
([as built](#as-built-billing-782)), the prepaid review in #783
([as built](#as-built-prepaid-review-783)), KEDA's scaling in #784
([as built](#as-built-keda-784)).**
Implementation: #782 (billing), #783 (prepaid review), #784 (KEDA). Platform decisions:
K-09 and K-15 in [platform.md](platform.md). This design extends the parallel step that
#283 approved and did not build (owner process, `BILLING_PROCESSES` children over a
queue, [above](#billing-run-capacity-2026-11-11-283)): the owner becomes the
coordinator, the children become a pool of billing workers in their own processes or
pods, and the queue is a table. It was checked against `app/worker/` at efd8806 and the
invariants in [billing-core.md](billing-core.md).

### What must not change

- **One transaction per account**: the account's charges, bills, settlement and outcome
  row commit together or not at all (stage 4, slice b2).
- **Per-account date order**: an account is billed for D only after D-1. Blocked and
  retry semantics (Q2, D-W17) stay as they are.
- **"Completed" means every member is ok**, decided from the outcome rows
  (`outcome_gaps`), never from the counts.
- **The account lock serialises billing against the API** (`lock_account FOR UPDATE`,
  `lock_timeout` 30 s). A lock held past the timeout is still a whole-run failure.
- **One worker, the same results**: with no pool the run processes the accounts in id
  order on one connection, as today, and the billing digest
  (`loadtest/billing-digest.sql`) is the same.

### Roles

- **Coordinator**: today's worker (`python -m app.worker`), kept single by the
  ownership advisory lock. It plans dates, starts, reopens and takes over runs, runs
  the status flips, puts a run's accounts in the queue, and closes the run. It also
  does everything else in the wake-up (requests, prepaid, dunning, notifications,
  deliveries, housekeeping). **It always drains the queue itself as well**: it is the
  in-process billing worker. So a run finishes with no pool at all. That is the Compose
  case, and the Kubernetes case when the pool is at 0 or KEDA is missing.
- **Billing worker (pool role)**: `python -m app.worker --role pool`. It takes no
  ownership lock and does nothing but claim and process queued accounts (billing first,
  then review accounts, below). It looks for work every 2 s when idle, using two
  index-only reads. It has its own connection with `application_name`
  `bss-billing-worker`, `lock_timeout` 30 s and `idle_in_transaction_session_timeout`
  60 s.
- **The standby coordinator** (the second `worker` replica on Kubernetes) stays passive.
  It backs off while it does not hold the lock and does not drain, so "N workers" in
  every measurement means the coordinator plus N-1 pool workers.
- **Compose**: the compose files do not change. The worker runs the coordinator role,
  which drains alone, so it behaves as it does today. **Kubernetes**: a separate
  `billing-worker` Deployment (same image, `--role pool`) with its ServiceAccount and a
  NetworkPolicy to the database only. It has fixed replicas until #784; under KEDA from
  #784 on.

### The billing queue

A new table, `billing_run_queue`:

| Column | |
|---|---|
| `run_id` | `uuid NOT NULL REFERENCES billing_run` |
| `billing_account_id` | `uuid NOT NULL`, **no foreign key** (reason below) |
| `enqueued_at` | `timestamptz NOT NULL DEFAULT now()` |
| | `PRIMARY KEY (run_id, billing_account_id)` |

- **A row is an account still to process in a running run.** The queue is a separate
  table, not a `pending` status on `billing_run_account`. The outcome rows, their
  constraints, the partial index `billing_run_account_unresolved`, the internal API, the
  UI and the retention rules stay as they are.
- **Enqueue happens in `start_run`'s transaction**, under the run's `FOR UPDATE` lock, for
  a new run, a reopen and a takeover alike. A new run or a takeover enqueues the members
  without an `ok` outcome (`INSERT ... SELECT ... ON CONFLICT DO NOTHING`), the same set
  `DateRun` processes today. A retry's reopen enqueues only the accounts it retries
  (`only`). The run lock means no pool transaction is in flight while the set is read,
  because every pool transaction holds the run in `KEY SHARE` (below). An account that
  is being committed `ok` therefore cannot be enqueued again. 100k rows are one
  `INSERT ... SELECT` of about a second.
- **No foreign key to `billing_account`.** Deleting a member account (only one without
  history) would otherwise have to lock its queue row. The worker holds the queue row
  and then waits for the account, while the delete holds the account and would wait for
  the queue row: a deadlock. Without the key, the worker finds the account gone
  (`lock_account` returns None, as today) and removes the row. `forget_member` is
  unchanged.

### One account, in one transaction

Every drainer, coordinator or pool, runs the same step:

1. `SELECT ... FROM billing_run WHERE id = $run AND status = 'running' FOR KEY SHARE`.
   This is the guard that `bill_account`'s `running_run` gives today, taken first so
   that the run's lock always comes before the account's. No row means the run is no
   longer running: stop claiming from it.
2. **Claim**: `DELETE FROM billing_run_queue WHERE (run_id, billing_account_id) =
   (SELECT ... WHERE run_id = $run AND billing_account_id > $last ORDER BY
   billing_account_id LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING billing_account_id`.
   When nothing is found after `$last`, it searches again from the start. `$last` is the
   drainer's previous claim. The keyset keeps a claim from scanning the index entries of
   rows that are already gone, and one drainer alone claims in id order, as today.
3. `lock_account`, the blocked check, `bill_account`, `record_outcome`: today's
   `DateRun.process`, unchanged.
4. Commit. The deleted queue row, the charges and the outcome become visible together.

**The claim is the transaction, so no lease is needed.** Until commit, the deleted row is
locked: other drainers skip it (`SKIP LOCKED`) and every other session still sees it.
When the drainer dies mid-account (SIGKILL, a lost pod, a dropped connection), its
transaction rolls back and the row is back in the queue, unlocked, with nothing of the
account written. PostgreSQL notices a dead client at once when the kernel closes the
socket. It notices a vanished peer (a lost node) through
`idle_in_transaction_session_timeout` (60 s) on the pool's sessions, and through
server-side TCP keepalives (`tcp_keepalives_idle` 60, `interval` 10, `count` 3, set in
the CloudNativePG Cluster: a Kubernetes-only parameter, Compose unchanged). Those two
settings are the "lease expiry" #782 tests. Nothing in the account transaction may wait
longer than the 60 s on anything but the database. A tax engine call inside
`bill_account` must keep a client timeout below it; #782 checks every call path for
this.

`BillingError` still records `failed` inside the same transaction: the savepoint around
`bill_account` rolls back the account's writes, and the claim and the outcome stay.

### Contention found in today's code

- **`running_run` takes `FOR SHARE`, and `record_outcome` updates `billing_run` in the
  same transaction.** With two drainers, both hold `SHARE` on the run and then both want
  its row for the update (`FOR NO KEY UPDATE` conflicts with `SHARE`): a deadlock on every
  pair of concurrent accounts. The guard becomes `FOR KEY SHARE`, which conflicts only
  with `FOR UPDATE`. `finish_run` already locks the run `FOR UPDATE`. `fail_run` (through
  `_end_run`) and `start_run` (`lock_run`) do too, so ending, reopening or taking over a
  run still waits for the accounts in flight, and no outcome is ever written into a run
  that is not running. #782 reproduces the deadlock with `FOR SHARE` as the negative
  proof.
- **The run's stored counts and heartbeat** (`ok_count`, `failed_count`,
  `blocked_count`, `heartbeat_at`, #284) are one row that every account would update.
  Even without the deadlock, the drainers would queue on that row for every commit.
  **`record_outcome` no longer writes `billing_run`.** The coordinator recounts the run's
  outcome rows by status (one scan of the run's primary-key range, about 20 ms at 100k)
  and stores the counts with `heartbeat_at`. It does this every 5 s while it waits for
  the queue to drain, and in the transaction that closes the run. **Deviation from #284**:
  while a run is running, its counts in the runs view may be up to 5 s behind; once it
  is closed they are exact, and `tests/run_counts.py` still compares them with a live
  recount. `member_count` is unchanged (`start_run`, `forget_member`).
- **Per-drainer state**: the blockers (`earliest_failures_before`) and `RunPrices` are
  read once per drainer and per `(run, attempt)`. Both stay exact for the reasons #283
  and #305 give: there is still one running run at a time, and only it writes outcomes.
  A retry's reopen increments `attempt`, so a drainer reads the blockers again after an
  earlier date changed them.

### The coordinator's run

`bill_date` becomes: `start_run` (with the enqueue), `flip_statuses` (as today, before
waiting), then **drain**. The coordinator claims and processes accounts as above until
a claim finds nothing. Then, once a second, it does three things: it tries to claim
again (a crashed pool worker's account comes back), it refreshes the counts every 5 s,
and it honours the checkpoint. It stops when the run's queue is empty, then calls
`close_run`. The flips may overlap the pool's first accounts on a takeover. That is
harmless: billing follows dates and takes no product locks, and the flips are
idempotent.

- **Date order across runs**: there is at most one running daily run. The coordinator
  starts D+1 only after D is closed, and a takeover resumes the earliest unfinished run
  first, as today. The pool claims only from a `running` run. A run that failed as a
  whole keeps its queue rows but is not `running`, so nobody claims from it, and
  `HeldBack` stops later dates.
- **Retry** (`retry_run`, `_redo`): a reopen enqueues the failed accounts, the pool
  helps, and the coordinator closes the run. The later blocked dates are retried one run
  at a time, exactly as today.
- **Whole-run failure**: an error other than `BillingError` in a drainer (a lock past
  `lock_timeout`, a bug) rolls back that account, and the drainer marks the run `failed`
  with `failure_kind 'run'`, as the worker does today. `fail_run` waits, through
  `FOR UPDATE`, for the accounts already in flight. Every other drainer's next step 1
  finds the run no longer running. The coordinator sees it and raises `RunAborted`.
  Unprocessed accounts stay queued for the scheduled retry after its backoff. A pool
  worker whose connection breaks marks nothing: its account goes back to the queue and
  the run goes on. That is more lenient than today, where a broken connection leaves the
  run to a takeover.
- **A billing worker crashing mid-account**: its account rolls back and is claimed again
  by another drainer, the coordinator included. Nobody is billed twice: the account's
  writes were not committed. Even a repeat would write nothing (`bill_account` is
  idempotent within a run, and `abr_no_overlap` stays as a constraint).
- **The coordinator failing over mid-run**: its connection, and with it the ownership
  lock, goes away. The pool keeps draining. The standby takes the lock at its next tick
  (13.7 s in `worker-failover`), and `unfinished_run` and `start_run` take the run over
  (attempt + 1, `started_at` = now). The enqueue adds nothing, because the queued rows
  are still there and the ok accounts are excluded. The new coordinator drains with the
  pool and closes the run. As with every takeover, the bills issued after it carry the
  new attempt's `started_at`. The digest has no wall times.

### SIGTERM and the grace period

- **Pool**: SIGTERM finishes the account in hand (its transaction), stops claiming,
  closes the connection and exits 0. A kill before that only rolls back that account.
  **Correctness never depends on the grace period**, which only spares repeated work.
- **Coordinator**: as today (D-W11). It finishes the account in hand and stops between
  accounts with `Stopped`. The run stays `running`, and the pool keeps going until the
  next coordinator takes it over.
- **Grace period**: an account can wait up to `lock_timeout` (30 s) for its lock and
  then take its billing time. The pool's `terminationGracePeriodSeconds` starts at 60 s,
  the same as the worker's `stop_grace_period`. Each drainer logs its longest account
  per run, and #784 sets the grace to at least the longest measured account plus 30 s.

### The metric `bss_billing_accounts_due`

`DbCollector` (app/metrics.py) exports the number of queue rows of `running` runs, in the
scrape's read-only transaction and cached 30 s with the other database series:

    SELECT count(*) FROM billing_run_queue q JOIN billing_run r ON r.id = q.run_id
     WHERE r.status = 'running'

A claimed account's row is deleted only at commit, so the scrape still sees it. The
count is therefore **unclaimed plus claimed but not finished**, as K-15 requires, and it
reaches 0 only when no account transaction is open. A run that failed as a whole counts
0 until it is reopened. `bss_worker_active_statement_seconds` also covers
`bss-billing-worker` sessions. No new endpoint and no worker scrape target: the series
comes through the api's `/metrics`, like the other worker series (#692).

### The full prepaid review

The first wake-up of a business date runs the three passes of #292/#404 over every
prepaid account. Two of them run per account under the account lock and parallelise the
same way as billing: **lifecycle** (`process_lifecycle`, 105-126 s at 100k) and
**entitlements** (`observe_entitlements`, 18-20 s).

- **Per-account claims instead of account ranges**. Rejected: ranges of account ids per
  worker. A range outlives a transaction, so claiming it needs a lease with renewal and
  expiry, or a session lock per range. Either one adds a second claim mechanism next to
  billing's, along with its failure cases. A per-account queue row claimed inside the
  account's own transaction is released by the rollback, as in billing. With ids
  claimed in keyset order, each drainer still works through contiguous stretches of the
  id space.
- **Table `review_queue`**: `pass` (enum `review_pass`: `lifecycle`, `entitlements`),
  `billing_account_id` (no foreign key, for billing's reason), `generation` (bigint from a
  sequence, one per enqueued pass), `PRIMARY KEY (pass, billing_account_id)`.
- **Only the full sweep uses it.** The coordinator runs each pass's finding query (`DUE`,
  `_STALE_STATUS`), which takes a few statements, at the same point of the wake-up as
  today. It enqueues the accounts found and drains them with the pool. Then it waits
  for the pass's queue to empty before the next step. So lifecycle is complete before
  `process_commands`, and entitlements is complete before dunning, as today. A tick that
  evaluates only marked accounts keeps today's in-process loop: a few accounts, not
  worth a queue or a scale-out.
- **The per-account step**: claim (`DELETE ... FOR UPDATE SKIP LOCKED RETURNING`), then
  `load_account_row`, then the pass's per-account code (`_account`, the entitlement
  loop), then commit. The settings are read once per drainer and per `generation`
  (#305's "once per pass"). `today` comes from the clock per account, as it does now.
- **The pool's order of work**: billing queue rows first (money, and the 90-min window),
  then review rows.
- **Stop and failure**: a killed drainer's account rolls back and is claimed again, so
  no account is evaluated twice and none is skipped. A SIGTERM'd coordinator stops as
  today: `account_review.finish` is not called and no sweep is recorded, so the next
  tick sweeps again. Rows left in the queue are evaluated by whoever claims them: each
  pass decides under the account lock from current data and records its effects with
  the existing dedupe (lifecycle attempts, `existing_events`), so a repeat changes
  nothing.
- **The metric**: `bss_review_accounts_due` (the queue's rows). #784 adds it as a second
  trigger of the ScaledObject, so the pool is still up for the review that follows the
  00:30 run.
- **Not parallelised**: the low-balance and grace detector (part of
  `process_notifications`, 84-92 s at 100k) finds its events in set-based statements and
  sends messages through the provider. `produce_renewals` (105-223 s) runs on every
  tick and is not part of the review. Both stay in the coordinator. The review
  (`docs/review/`) reports them from the 100k measurements if they are the next limit.

### Connection budget

Each pool pod opens 2 connections: its worker connection and the log-level poller, the
same as the worker. At `max_connections` 150 the budget is already full: the api at its
maximum of 5 uses 147 of 147 (K-15, #780). **`max_connections` becomes 160** in the
Cluster, and `pool_max_replicas` (scripts/lab_manifests.py) is derived like
`api_max_replicas`: the whole pool pods left after the api at its maximum, the workers
and the others, less the rollout's extra pod. At 160 that is (157 - 147) / 2 - 1 =
**4 pool workers**, enough for the 1, 2 and 4 worker measurements (coordinator plus 0, 1
and 3 pool workers) and one spare. The budget test fails when the pool's replicas, or
from #784 its ScaledObject's maximum, exceed it. Compose is unchanged: one worker, which
drains alone.

### Schema change (migration in #782 and #783)

- #782: `billing_run_queue`, with its primary key as the only index. It has
  `autovacuum_vacuum_scale_factor = 0.01`, because it gains and loses 100k rows a run.
  The foreign key to `billing_run` is covered by the primary key. No change to
  `billing_run` or `billing_run_account`.
- #783: `review_queue`, `review_pass` and the generation sequence.
- The details are in [data-model.md](data-model.md#work-queues-of-the-parallel-worker-design-2026-12-20-781).

### Test plan

**#782, database tests** (two or more connections on one test database):

- A claim skips a row another transaction holds, and takes the next one in id order.
  One drainer claims in exactly the order of `run_members`.
- A claim held by a connection that is terminated (`pg_terminate_backend(pid, 5000)`),
  or that stays idle in its transaction past `idle_in_transaction_session_timeout`
  (shortened in the test), comes back to the queue unbilled: the lease expiry.
- The enqueue at a takeover waits for an account in flight, then excludes it once it is
  committed `ok`, and excludes every other ok account. A reopen for a retry enqueues
  only the retried accounts.
- `finish_run` and `fail_run` wait for an account in flight. After `fail_run`, a
  drainer's step 1 claims nothing.
- Two drainers on one run produce no deadlock. With `running_run` back on `FOR SHARE`
  and the outcome write updating `billing_run`, the same test gets
  `DeadlockDetected`: the negative proof.
- A queued account deleted before its claim leaves no outcome and no queue row, and the
  run completes.
- The stored counts equal the live recount at close (`tests/run_counts.py`), after a
  clean run, an accounts failure, a retry, a pool kill and a coordinator takeover.
- `bss_billing_accounts_due` counts an unclaimed row and a claimed row whose transaction
  is still open. It drops only at commit and is 0 for a run that failed as a whole.
- The statement shape is pinned again (`tests/perf/test_worker_run_cost.py`): one
  drainer may add at most 2 statements per account, the claim and the run's `KEY SHARE`,
  and loses the `billing_run` update.
- A migration test for `billing_run_queue`.

**#782, process tests** (real `python -m app.worker` processes on a pinned clock, as in
`tests/worker/test_worker_signals.py`):

- **Digest equality at 1, 2 and 4 workers**: the coordinator alone, then with 1 and 3
  pool processes. Each runs the same dated run on the same seed data, and the billing
  digest (ABRs, bills, outcomes) equals the single-process run of today's code. The run
  includes an account that fails (`BillingError`), a blocked account and a deleted one.
- **Billing-worker kill**: a pool process is held inside an account's transaction (a
  test-only pause after the claim) and SIGKILLed. The run completes, every member has
  exactly one outcome, no account has two charges of one period, and the digest is
  equal.
- **Coordinator failover**: the coordinator is SIGKILLed mid-run with the pool running.
  A second worker takes the run over (attempt 2), the run completes, and the digest is
  equal.
- **SIGTERM**: a pool process finishes the account in hand and exits 0, and the account
  is ok.
- **Compose behaviour**: the existing `tests/worker/` suite passes unchanged except for
  the statement count and the counts timing above. `make up`, `make smoke` and
  `make mcp-smoke` pass.
- **The lab**: the daily run of `seed100k` with 1, 2 and 4 workers gives equal digests
  and records the preliminary throughput. A coordinator variant of `worker-failover`
  completes with an equal digest. `make reconcile` passes after each.

**#783**:

- **Prepaid-review outcome equality at 1, 2 and 4 workers** on the seed data, then on
  100k in the lab: product statuses, lifecycle attempts, `balance_zero_since`, emitted
  events and queued messages hash the same as a one-process review. These are #404's
  comparison set.
- **A killed drainer mid-review**: no account is evaluated twice (one attempt row and
  one event per transition) and none is skipped (the hash is equal).
- A marked-only tick still runs in process. A stopped full review records no sweep.
- The review's timings at 1, 2 and 4 workers on 100k are recorded, and
  `make reconcile` passes.

**#784** builds on these: the metric's in-flight count above, the ScaledObject's bounds
against `pool_max_replicas`, scale-in during open transactions, and the fallback when
the metric is missing.

### As built (billing, #782)

The billing part is built as designed: migration 0117 (`billing_run_queue`), the claim in
`DateRun.process` (`app/worker/process.py`), the coordinator's `drain`, the pool in
`app/worker/pool.py` (`python -m app.worker --role pool`), `bss_billing_accounts_due`, and
the `billing-worker` Deployment ([lab.md](../lab.md#the-billing-worker-pool)). The
operation is in [billing-worker.md](../billing-worker.md#the-billing-queue-and-the-pool).
What differs from the design, and why:

- **`fail_run` did not wait for the accounts in flight.** The design says `fail_run`
  locks the run `FOR UPDATE` through `_end_run`; it did not. Its status `UPDATE` takes
  `FOR NO KEY UPDATE`, which does not conflict with the drainers' `FOR KEY SHARE`, so a
  run could have been failed under an account in flight, and its outcome written into a
  run that was no longer running. `_end_run` now takes `SELECT ... FOR UPDATE` first, for
  `finish_run` and `fail_run` alike (`test_fail_run_waits_for_the_account_in_flight...`).
- **The recount runs throughout the coordinator's drain, not only while it waits.** With
  no pool the coordinator never waits, so a recount only "while it waits" would leave the
  counts and `heartbeat_at` at zero for the whole run. It recounts every 5 s, between its
  own accounts as well. `_end_run` also recounts, so a run failed as a whole has exact
  counts too.
- **A retry never drops queued rows, and a takeover queues every member not ok.** The
  design has a retry's reopen queue "only the accounts it retries". As built it adds them
  to whatever is still queued: a run that failed because of accounts has nothing queued
  (unchanged behaviour), and the unprocessed accounts of a run that failed as a whole are
  processed with the retried ones instead of closing without an outcome. When a retry
  finds the run running (its owner gone: `_redo` reaching a later date that is still
  running), `start_run` takes it over and queues every member not ok, not only the
  retried account; the old `DateRun(only=...)` would have closed it with the others
  missing.
- **A takeover processes the blocked and failed accounts again**, as `DateRun` did: their
  outcome row is replaced and `attempts` counts it. An ok account is never processed
  again (the process tests check `attempts` = 1 for every ok outcome).
- **The pool reconnects on any error that left its connection broken**, not only on
  `OperationalError`: the idle-in-transaction timeout arrives as
  `IdleInTransactionSessionTimeout`, an `InternalError`. A whole-run failure is marked
  only while the connection works. `mark_failed` counts a run that another drainer has
  ended meanwhile as marked.
- **The tax engine check**: the only tax adapter is the in-process stub
  (`app/integrations/tax`, `BSS_TAX_ADAPTER=stub`, any other value fails startup), and
  nothing else in `bill_account` leaves the database. No call path can wait the 60 s of
  `idle_in_transaction_session_timeout`. A real tax engine must keep its client timeout
  below it.
- **The billing-worker kill test holds the account's row lock** instead of a test-only
  pause after the claim, as `test_worker_signals.py` does: the billing worker waits
  inside the account's transaction after its claim, and no test hook is added to the
  worker.
- **The process tests start from a run whose worker is gone.** One dataset is built with
  the run of Dec 2 started (its accounts queued, one account deleted before any claim)
  and cloned per case, so the digests of the cases compare the same ids. Every case
  therefore begins with a takeover (attempt 2), and the coordinator failover ends at
  attempt 3. The pool's accounts are counted from its log, so "1, 2 and 4 workers" is
  shown to be parallel, not only equal.
- **The statement shape** (`tests/perf/test_worker_run_cost.py`): a blocked account
  costs 4 statements (was 2), a billed one 14 and 15 (was 12 and 13): exactly the claim
  and the run's `FOR KEY SHARE`, and no `billing_run` write.
- **Measured on the lab** ([lab-experiments.md](../lab-experiments.md#the-parallel-billing-run-782)):
  the daily run of `seed100k` (100,000 accounts) took 1,750 s with the coordinator alone,
  990 s with one billing worker and 668 s with three, with equal digests; killing the
  coordinator at 10 % left the billing worker billing until the standby took over 13 s
  later, and the run completed with the uninterrupted run's digest.
- **Not changed, noted**: before a new scheduled date the coordinator retries the runs
  that failed because of accounts (D-W17), also while a later run is unfinished, so two
  daily runs can be running at once for the length of a retry, as before #782. The pool
  drains the earliest running run first.

### As built (prepaid review, #783)

The review part is built as designed: migration 0118 (`review_pass`, `review_generation`,
`review_queue`), the drainer and the coordinator's `full_pass` in `app/worker/review.py`,
the per-account steps `lifecycle.review_account` and `prepaid.entitlement_account`, the
billing workers claiming review accounts once no billing account is claimable
(`app/worker/pool.py`), and `bss_review_accounts_due`. The operation is in
[billing-worker.md](../billing-worker.md#the-full-prepaid-review-in-the-pool). What
differs from the design, or was left open by it, and why:

- **Every full pass goes through the queue, not only the tick's.** `process_lifecycle`
  and `observe_entitlements` with `accounts=None` (the full sweep, and the tests and
  direct calls that ask for a full pass) enqueue and drain; with a list of accounts (a
  marked-only tick) they keep the in-process loop. One path for "full" means the whole
  prepaid suite, which takes every transition through full reviews, runs the queued path
  on one connection, where it must give today's results.
- **An account deleted after it was found has nothing to review.** The claim drops its
  row and the pass does nothing; before, the in-process loop's `load_account_row` raised
  `LookupError` and failed the wake-up. A queue row without an account must not keep a
  drainer failing on it.
- **A stopped review's rows take the next enqueue's generation.** The enqueue is an
  upsert: a row still queued gets the new generation, and a row claimed by an open
  transaction is waited for and queued again. The next full review's finding query
  decides what it needs; a second evaluation of an account changes nothing.
- **An error in a review account in a billing worker** (a bug, a lock past
  `lock_timeout`) rolls the account back into the queue, is logged, and the billing worker
  looks again after its idle 2 s. There is no run to fail: the coordinator claims the same
  account while it waits for the queue and fails its wake-up with the error, as the
  in-process pass did, and the next wake-up reviews again (no sweep was recorded).
- **The products acted on** (`process_lifecycle`'s result) are the ones this process
  acted on: all of them without a pool, as before.
- **The billing worker's idle look** is now `run_with_queue` and one existence read per
  review pass (at most three index reads every 2 s), not two.
- **The review digest** (`loadtest/review-digest.sql`) is #404's comparison set without
  what is new in every run: an event keeps the resource id only for a product, and a
  message keeps its account, product, event, channel and the kind of its dedupe key (the
  rest of the key can be the id of a lifecycle attempt or a command made in the run).
- **The kill test holds the account's row lock**, as #782's does: the coordinator waits
  inside the held account's transaction after its claim and is SIGKILLed; the billing
  worker then claims the account, waits on the same lock and is SIGKILLed; the next
  coordinator reviews it once. No test hook is added to the worker.
- **The lab measurement** (`make lab-experiment NAME=review-scale`) restores the dump with
  the worker held at 0 replicas and starts it once the billing workers are Ready, so the
  first wake-up's full review is measured with the pool in place from its start.
- **Measured on the lab** ([lab-experiments.md](../lab-experiments.md#the-parallel-full-prepaid-review-783)):
  the full review of `seed100k` on 20 December, whose lifecycle pass found 2,284 accounts,
  took 113 s for the lifecycle pass with the coordinator alone, 78 s with one billing
  worker and 58 s with three (the entitlement pass found none, about 1 s), with equal
  review digests and `make reconcile` unchanged. The messages of the date are not part of
  the lab comparison: the later prepaid-command step's 60 s budget (#340) makes them
  depend on the wall clock. The process tests compare them, on a dataset the budget does
  not cut.

### As built (KEDA, #784)

KEDA scales the `billing-worker` Deployment from 0 to `pool_max_replicas` (4) on both
metrics, as designed; the platform details are under K-15 in
[platform.md](platform.md#k-15-keda-scales-the-billing-worker-pool), the operation in
[lab.md](../lab.md#autoscaling). Nothing in `app/` changed: the metric's in-flight count
(#782's `test_accounts_due_counts_queued_and_claimed_accounts_until_commit`) is what makes
scale-in safe. What differs from the design, or was left open by it, and why:

- **The grace period stays 60 s.** The design asked for at least the longest account
  measured plus 30 s; the slowest account any drainer logged in
  `make lab-experiment NAME=billing-autoscale` (three runs) was 1.551 s, so 60 s
  exceeds it plus `lock_timeout` (30 s); terminated billing workers stopped in about 7 s. `POOL_SLOWEST_ACCOUNT` in `scripts/lab_manifests.py`
  records it, and a test keeps the grace above it plus `lock_timeout`.
- **The fallback does not apply to a pool at 0** (a KEDA limit: an HPA at 0 replicas
  computes no metric). With the metric lost while the pool is at 0, the pool stays at 0
  and the coordinator drains a run alone, the case the design already requires to work.
- **The metric's loss in the experiment is made with Prometheus**, not the app: the api
  never exports a stale value (`DbCollector` drops the database series on an error), so
  a stale sample can only come from Prometheus itself, after a restart without the
  target.

## Worker memory (2026-12-20, #683)

The 3-hour soak of November (`docs/loadtest-results.md`, "soak") saw the worker's memory grow
in a straight line, 26 MiB an hour, and production kills it at `mem_limit: 256m` with no
signal before. Nothing exported the worker's memory: it has no endpoint (#692), and
`docker stats` is not monitoring.

- **The reading** (`app/worker/memory.py`): the resident set from `/proc/self/statm`
  (resident pages times the page size) and the container's limit from the cgroup
  (`memory.max`, v1's `memory.limit_in_bytes` as a fallback; `max`, v1's huge value or no
  cgroup = no limit). RSS and not the cgroup's usage, as the issue asks: the cgroup also
  counts page cache the kernel reclaims before it kills, and the worker writes no files.
- **Through the database, on the poller's connection.** Each worker process upserts one
  row of `worker_memory` (migration 0119) every `LOG_POLL_SECONDS` (15 s) from the log
  level poller's thread (`logsetup.DbLevelSource(report=...)`): that thread already has its
  own autocommit connection and runs independently of the wake-up, so a 30-minute wake-up
  or a billing worker's drain still reports, and no connection is added to the lab's
  budget (157 of 157). Writing from the wake-up itself was rejected: nothing would be
  written during the long wake-ups, which are when the memory peaks. A worker endpoint
  stays rejected (#692: a scrape target per worker and a port per process).
- **Keyed by the writing session's backend pid.** The scrape joins `pg_stat_activity` on
  the pid and this database, so a dead worker's row is never exported (it is deleted by the
  next report of any worker) and nothing needs a lease; a reading older than 5 minutes (a
  poller that stopped) is not exported either. With `LOG_POLL_SECONDS=0` the poller and
  so the report are off.
- **Series**: `bss_worker_memory_rss_bytes{role,host}` and
  `bss_worker_memory_limit_bytes{role,host}` (no limit, no series), `role` coordinator or
  pool, `host` the host name (the container ID under Compose, the pod name on Kubernetes).
  Not `instance` or `pod`: the scrape sets those to the api's target, and Prometheus renames
  a clashing exported label to `exported_instance`. Every api pod exports the same rows, so
  lab dashboards take `max`.
- **`BssWorkerMemoryHigh`** (warning, both rule files): RSS over 80 % of the limit for
  5 minutes, per worker process: 205 MiB at production's 256m. A warning and not critical:
  it gives time to act (a restart, a larger limit), and the kill itself restarts the worker
  (`restart: unless-stopped`). An unlimited worker has no limit series and never fires.
- **`WORKER_MALLOC_TRIM`** (`settings.worker_malloc_trim`): glibc's `malloc_trim(0)` after
  each wake-up of the coordinator and once at the end of each burst of a billing worker's
  work (the first idle look after steps that worked), never between idle looks. ctypes on
  the C library; a libc without `malloc_trim` (musl) skips it. On by default:
- **The soak's decision** (`make loadtest-worker-soak`, 20 December, 9 h, the worker alone
  with the feed at the peak, four variants side by side on clones of one dump;
  [loadtest-results.md](../loadtest-results.md#worker-memory-683)): the memory levels off
  in every variant, 241 to 252 MiB RSS from the second hour to the ninth, so November's
  growth was not a leak and needs no allocation tracing. `malloc_trim(0)` after each
  wake-up kept it flattest (0.4 MiB an hour over the last 3 hours, 3.6 without; the
  container 222 MiB at the end against 260) with the same wake-up times (median 190.8 s
  against 193.1 s), so `WORKER_MALLOC_TRIM` defaults to true, in the code rather than the
  image or entrypoint: one place for Compose, the lab and tests, and `false` turns it
  off. `MALLOC_ARENA_MAX=2` was rejected: no gain over the trim alone, the worker has only
  two threads.
- **The limit, not the allocator, is the risk**: the long wake-ups peak at 276 to 288 MiB
  RSS, above production's `mem_limit: 256m`; the recommendation is `WORKER_MEM=512m`
  ([production sizing](../loadtest-results.md#production-sizing-recommendation)), the
  human's change on the VPS.

## Other work during a billing run (2026-12-29, #911)

Approved by the human on 29 December 2026.

**Why.** The wake-up's steps run one after another, so a daily run held up every later one. In
the 100k billing night of #862 (Compose, one worker) the run took 1,646 s and the usage feed
fell 1,721 s behind, against a target of 300 s; prepaid renewals, restorations,
notifications and event deliveries waited as long. `billing-night` reported the lag and did
not judge it.

**Decision: the coordinator pauses its drain** between two accounts, about once a minute, and
does the other steps on the same connection (`RunPause`, `app/worker/loop.py`; the operation is
in [billing-worker.md](../billing-worker.md#other-work-during-a-long-run)).

- **What must not change stays as it is**: one owner, one transaction per account, the date
  order, and "the lock and the work fail together". No transaction is open in a pause. The
  pool goes on billing meanwhile.
- **The bills are the same.** The run bills what is visible before its date, and postpaid
  billing reads no usage; what a pause changes, an API request could already change during a
  run. A test compares the billing digest of one dataset with and without pauses.
- **Only the marked accounts.** The full review of a date can take minutes at 100k and has its
  own queue, which billing workers serve only when no billing account is claimable. It
  stays after the run, and a pause records no sweep.
- **Billing keeps at least half of the time**: the next pause waits as long as the last one
  took. The feed's 120 s and the commands' 60 s budgets hold in each pause.
- **An error in a pause is not the run's failure.** It is logged; the run goes on.
- **Rejected: a second connection, thread or process for the other work.** Ownership is a
  session lock that about 20 places check on their own connection. Splitting it would give
  up what makes a takeover safe and cost memory and connections. It is worth
  another look only when one worker cannot do both in time, well above 100k accounts.
- **Rejected: a pause every N accounts.** An account's time depends on the host; the feed's lag
  is a matter of time.
- **Measured on 31 December 2026**, the same night at 100k with the pauses: a lag of at most
  124 s, the run in 1,606 s ([results](../loadtest-results.md#compose-against-kubernetes-at-100k-862)).

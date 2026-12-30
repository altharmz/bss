# Billing worker (stage 4)

The worker runs the billing core ([domain.md](domain.md#billing)) once a day, account by
account, survives crashes, reboots and deploys without double-billing, isolates failing
accounts, and carries out the operator's catch-up and retry requests. Code:
`app/worker/`; design: [archive/stage4-design.md](archive/stage4-design.md) (the decisions Q1-Q14 and
D-W*). Every capability below is a `worker.*` item of
[progress/scope.yaml](progress/scope.yaml), proven by tests marked
`@pytest.mark.capability(...)`. Run `make progress` for `.progress/PROGRESS.md`
(local report, not committed).

In production it is the `worker` service of `compose.prod.yaml` (same image as the app,
`python -m app.worker`). Locally there is no long-running worker: `make worker-once` runs
one wake-up. On Kubernetes a pool of billing workers can drain a run beside it
([below](#the-billing-queue-and-the-pool)).

## The wake-up

The process (`app/worker/__main__.py`) wakes at least every 60 s, re-reads the clock and
does whatever is due - the same decision whether the date just turned, the machine was
suspended or the worker was down. One wake-up (`app/worker/loop.py`, `tick`):

1. **ownership**: if another live worker owns billing, back off;
2. **plan** the dates due on their own (`app/worker/plan.py`, `scheduled`);
3. before a new scheduled date, **retry once** the runs that failed because of accounts
   (D-W17);
4. bill the planned **dates in order**, trigger `scheduled`;
5. carry out the UI's **queued requests**.

```mermaid
flowchart TD
  wake([wake-up, every 60 s]) --> own{owns the advisory lock?}
  own -- no, another worker does --> backoff([back off])
  own -- yes --> plan[plan: due dates]
  plan --> held{a run failed as a whole?}
  held -- yes --> retry_held[only its date, after the backoff]
  held -- no --> gap{older dates missing?}
  gap -- yes --> warn[log the gap, bill nothing automatically]
  gap -- no --> acc[retry runs failed by accounts once]
  acc --> dates[bill each due date in order]
  retry_held --> queue
  warn --> queue
  dates --> queue[process queued requests]
  queue --> wake
```

### Other work during a long run

A billing run does not hold up the rest of the wake-up (#911). Between two accounts, once a
run has gone on for 60 s (`PAUSE_SECONDS`), the coordinator does the steps from the prepaid
renewals to the event deliveries on its own connection, then goes on billing (`RunPause` in
`app/worker/loop.py`). It holds for scheduled dates, catch-ups and retries.

- **In a pause** the per-account passes look at the marked accounts only, and dunning only
  restores. **After the run** come the other billing requests, the date's full review,
  dunning's steps and the housekeeping.
- **The next pause comes no sooner than the last one took**, so billing keeps at least half
  of the time. A run shorter than a minute has no pause.
- **An error in a pause** is logged and the run goes on; the wake-up meets it again after the
  run. A lost connection ends the run as anywhere else: it stays running for a takeover.
- **Logs**: `billing paused for S s for the other work: {step: seconds}` for each pause, and
  `pauses` in the wake-up line. The `billing` or `requests` duration includes its pauses.
- The run's stored counts and `heartbeat_at` stand still during a pause.

Proven by `tests/worker/test_worker_run_pause.py`.

### Step durations

The wake-up log line (`wake-up: Tick(...)`) ends with `durations`: each step's name and
the seconds it took (monotonic clock, rounded to milliseconds), in the order run -
`billing` (account retries and the due dates), `requests`, `prepaid_renewals`,
`lifecycle`, `prepaid_commands`, `entitlements`, `dunning`, `notifications`,
`deliveries` (hub callbacks) and `housekeeping`. A step a stop interrupted is included; a
step never reached is not, and a backed-off wake-up has none. A step over 60 s
(`SLOW_STEP_SECONDS`) also logs a WARNING `slow worker step <name>: <s> s`: one wake-up
runs the steps in sequence, so a slow step delays every later one (#603), except that a
billing run pauses for them ([above](#other-work-during-a-long-run)). No metrics
endpoint for the worker. Proven by `tests/worker/test_worker_step_durations.py`.

## Schedule and due dates

| Rule | Code | Proven by |
|---|---|---|
| The run of date D is due at `BILLING_RUN_AT` (default 00:30, BILLING_TZ), not at 00:00: the margin covers orders that completed before midnight but committed after it (Q5). Before that, only up to yesterday is due | `plan.last_due` | `tests/worker/test_worker_schedule.py::test_the_run_of_a_date_starts_at_0030_not_at_midnight`, `::test_the_clock_is_read_in_billing_tz` |
| The worker refuses to start (exit 2) unless `BILLING_RUN_AT` is strictly between 00:00 and 02:00 (D-W13: after midnight, before the backup and the 03:00 reboot) | `app/worker/runtime.py` (`check_run_at`) | `::test_the_worker_refuses_a_run_time_outside_its_window`, `::test_run_times_inside_the_window`, `tests/worker/test_worker_signals.py::test_the_worker_refuses_to_start` |
| **Automatic window (Q4):** a wake-up bills every date after the latest run up to the due date only if they all lie in the due date and the day before. An older missing date is a **gap**: nothing is billed (billing past it would make it impossible to replay in order) and a warning says "catch up from the admin UI" | `plan.scheduled` | `tests/worker/test_worker_schedule.py::test_what_a_wake_up_bills_on_its_own`, `::test_after_the_reboot_yesterday_and_today_are_caught_up_in_order`, `::test_an_older_gap_is_reported_and_never_billed_silently` |
| First start ever (no run at all): the due date only - its run catches up every earlier period of every product (D-W15) | `plan.scheduled` | `tests/worker/test_worker_schedule.py::test_what_a_wake_up_bills_on_its_own` |
| A run left `running` (its worker was killed or stopped: the reboot, a deploy) is resumed first | `plan.scheduled`, `billing.unfinished_run` | `tests/worker/test_worker_schedule.py::test_a_run_left_running_is_resumed_first`, `::test_a_wake_up_resumes_a_run_left_running` |
| A run that failed as a whole holds the schedule: only its date is tried, after its backoff | `plan.scheduled`, `process.bill_date` | `tests/worker/test_worker_schedule.py::test_a_whole_run_failure_holds_the_schedule_until_its_retry` |
| The test-only clock override `WORKER_FAKE_NOW` is refused unless `APP_ENV=test` (Q14); `APP_ENV` unset means `prod` | `app/worker/runtime.py`, `app/config.py` | `tests/worker/test_worker_runtime.py` |

## Ownership and takeover

One worker owns billing at a time, by a **PostgreSQL session advisory lock** (key
`0x62737301`) taken on the worker's own dedicated connection (`app/worker/db.py`). All the
work runs on that same connection, so **the lock and the work fail together**: a dead
connection frees the lock at the moment the work stops. The connection is autocommit,
with `connect_timeout` 10 s, TCP keepalives 30/10/3 and `lock_timeout` 30 s (W1;
`tests/worker/test_worker_runs.py::test_the_worker_connection_settings`).

`start_run` (`app/worker/runs.py`) takes ownership first (another live owner ->
`RunInProgress`, before anything is read), then the date's `billing_run` row decides:

| Row | Result |
|---|---|
| none | insert a `running` run (`new`) |
| `completed` | nothing to do (`AlreadyCompleted`) |
| `failed` | reopen it: attempt + 1, failure cleared |
| `running` | its owner is gone (we hold the lock): **take it over**, attempt + 1, trigger kept, `started_at` = now (the attempt's start, as on a reopen) |

Proven by `tests/worker/test_worker_runs.py::test_no_run_yet_starts_one`,
`::test_a_completed_run_is_a_noop_not_an_error`, `::test_a_failed_run_is_reopened`,
`::test_a_running_run_whose_owner_is_gone_is_taken_over`,
`::test_a_second_worker_backs_off_and_writes_nothing`, and the failure cases in
`tests/worker/test_worker_failures.py::test_a_takeover_after_a_death_between_accounts`,
`::test_a_dropped_connection_frees_the_lock_for_a_takeover`,
`::test_no_takeover_while_the_owner_is_alive`. A takeover is safe because accounts
already `ok` in the run are never processed again and `bill_account` is idempotent.

## One date, account by account

`DateRun` (`app/worker/process.py`) processes the run's **members** - the accounts opened
before 00:00 of the date (`billing_account.opened_at`, from the injected clock), any
state, in id order (`tests/worker/test_worker_process.py::test_an_account_opened_at_the_run_dates_midnight_is_not_a_member`).
**Per account, one transaction**: its charges and its `billing_run_account` row commit
together or not at all (`::test_charges_and_outcome_commit_together`).

| Outcome | When |
|---|---|
| `ok` | `bill_account` succeeded |
| `failed` (with the error) | `bill_account` raised a `BillingError` (`MissingPrice`, `InconsistentState`); nothing written for the account |
| `blocked` (waits for a run) | the account has an unresolved failure on an earlier date: nothing billed, it waits for that run |

**"Completed" means every member is ok**: otherwise the run closes `failed` with
`failure_kind = accounts` and the error "N of M accounts not billed (...)", and **later
dates go ahead** for the other accounts (`::test_completed_when_every_member_is_ok`,
`::test_not_completed_while_a_member_is_not_ok`,
`::test_a_run_with_a_failed_or_blocked_account_closes_failed`,
`::test_a_failed_account_blocks_only_itself_and_catches_up_in_order`).

## The billing queue and the pool

Since #782 a run's accounts go through a queue, `billing_run_queue`
([decisions/worker.md](decisions/worker.md#parallel-billing-run-and-prepaid-review-design-2026-12-20-781)).
`start_run` fills it under the run's `FOR UPDATE` lock: the members without an `ok`
outcome for a new run, a takeover or the reopen of a run that failed as a whole, and only
the retried accounts for a retry's reopen. Every **drainer** then runs the same step, in
one transaction per account:

1. the run `FOR KEY SHARE` while it is `running` (no row: the run ended, stop);
2. the **claim**: `DELETE ... FOR UPDATE SKIP LOCKED RETURNING` of the next queued
   account after the drainer's previous claim, else the first;
3. the account's lock, the blocked check, `bill_account` and the outcome, as above;
4. commit: the queue row, the charges and the outcome become visible together.

The claim is the transaction, so there is no lease. A drainer that dies rolls back: its
account is back in the queue, unbilled, and another drainer bills it.

| Role | Command | What it does |
|---|---|---|
| coordinator | `python -m app.worker` (the default `--role coordinator`) | the worker of this page: plans, starts, takes over and closes runs, and **always drains the queue itself** |
| billing worker | `python -m app.worker --role pool` | no ownership lock; claims and processes queued accounts of the earliest running run, looks again every 2 s when nothing is claimable; `--once`: until nothing is claimable |

- **Compose is unchanged**: one worker, the coordinator, drains alone and bills the
  accounts in id order on one connection, as before. The compose files run no pool.
- **Kubernetes**: the `billing-worker` Deployment runs the pool beside the two `worker`
  replicas ([lab.md](lab.md#the-billing-worker-pool)). "N workers" means the coordinator
  plus N-1 billing workers.
- **The coordinator's wait**: when its claim finds nothing while accounts are still in
  flight in the pool, it looks again every second (a crashed billing worker's account
  comes back), honours SIGTERM and touches the liveness file. It closes the run when the
  queue is empty.
- **Stored counts**: an outcome no longer updates `billing_run`. The coordinator
  recounts `ok_count`, `failed_count`, `blocked_count` and `heartbeat_at` from the
  outcome rows every 5 s while a run runs, and exactly when it closes. The runs view can
  be up to 5 s behind a running run (a deviation from #284 recorded in
  [decisions/worker.md](decisions/worker.md)).
- **Whole-run failure in a billing worker**: any error but `BillingError` on a working
  connection marks the run failed (`run`), as in the coordinator; every drainer stops
  claiming from it and the unprocessed accounts wait in the queue for the retry. A lost
  connection marks nothing: the account goes back to the queue and the run goes on.
- **Its connection**: `application_name` `bss-billing-worker`, `lock_timeout` 30 s and
  `idle_in_transaction_session_timeout` 60 s, so a vanished billing worker's claim comes
  back within a minute. Nothing in an account's transaction waits on anything but the
  database: the only tax engine is the in-process stub (`BSS_TAX_ADAPTER=stub`), and the
  account path makes no network call.
- **Logs**: each drainer logs its share of a run, "billed N accounts of the run of D
  (attempt A), the slowest in S s"; the billing worker's grace period (60 s) stays above
  the slowest measured plus `lock_timeout` (#784).
- **Scaling (#784)**: on Kubernetes KEDA runs 0 to 4 billing workers on the accounts due
  and the review accounts due, keeps at least 2 (never fewer than it has) when the metric
  is missing or stale, and goes back to 0 five minutes after the queues empty
  ([lab.md](lab.md#autoscaling)). Scaling in is safe: a stopped billing worker finishes
  the account in hand, a killed one rolls it back into the queue.
- **Metric**: `bss_billing_accounts_due`, the queued accounts of running runs, counting a
  claimed account until its transaction commits ([operations.md](operations.md)).

Proven by `tests/worker/test_billing_queue.py` (claims, the lease expiry by a terminated
session and by the idle-in-transaction timeout, the enqueue at a takeover and a retry,
closing waits for the accounts in flight, no deadlock between drainers and the
`FOR SHARE` deadlock as the negative proof, a deleted account),
`tests/worker/test_billing_pool.py` (real processes: the digest equal with 1, 2 and 4
workers, a billing worker killed inside an account, the coordinator killed mid-run,
SIGTERM) and `tests/perf/test_worker_run_cost.py` (two statements more per account, no
`billing_run` write).

## The full prepaid review in the pool

Since #783 the full prepaid review (the first wake-up of a business date, #292/#404) is
drained the same way. Its two per-account passes under the account lock, **lifecycle**
and **entitlements**, find their accounts in a few set-based statements as before; the
coordinator then puts them in `review_queue` (one row per pass and account, a
`generation` per enqueue) and drains the queue itself (`app/worker/review.py`). Every
drainer runs, in one transaction per account: the claim (`DELETE ... FOR UPDATE SKIP
LOCKED RETURNING`, keyset after its previous claim), the account's lock, the pass's
per-account code, commit. A drainer reads the pass's settings once per generation.

- **Order of the wake-up is unchanged**: the coordinator waits until a pass's queue is
  empty (looking again every second while billing workers hold the last accounts), so
  lifecycle is complete before the prepaid commands and entitlements before dunning.
- **Billing workers** claim review accounts only when no billing account is claimable,
  lifecycle before entitlements. An error in a review account (on a working connection)
  rolls it back into the queue and is logged; the billing worker looks again after 2 s.
  The coordinator meets the same account and fails its wake-up, as before #783.
- **A tick that evaluates only the marked accounts** keeps the in-process loop.
- **Stop and crash**: a killed drainer's account rolls back into the queue. A SIGTERM'd
  coordinator stops between accounts and records no sweep, so the next wake-up reviews
  again; the rows left are evaluated by whoever claims them, which changes nothing a
  second evaluation would not (lifecycle attempts are one per product, action and date;
  a status already changed emits nothing).
- **Logs**: each drainer logs "reviewed N accounts of the <pass> pass (generation G), the
  slowest in S s".
- **Metric**: `bss_review_accounts_due`, the queue's rows, a claimed account counted until
  its transaction commits ([operations.md](operations.md)).
- **Compose is unchanged**: the coordinator drains alone, in id order, on one connection.

Proven by `tests/worker/test_review_queue.py` (claims, skip, wraparound, a terminated or
idle-in-transaction drainer's account back in the queue, the coordinator waiting for the
pool's account, a stopped pass, a deleted account, billing before review, a marked-only
tick in process, a stopped full review recording no sweep) and
`tests/worker/test_review_pool.py` (real processes: the review digest equal with 1, 2 and
4 workers, the coordinator and then a billing worker killed inside an account).

## Failure kinds and backoff

| Kind | Cause | Effect |
|---|---|---|
| `accounts` | some accounts failed or are blocked | the run is `failed`; later dates are billed for everyone else; the failed accounts wait for a retry |
| `run` | anything but an account's `BillingError`: the database gone, `LockNotAvailable` (a row lock held past 30 s), a bug | the run is aborted (`RunAborted`) and marked `failed` if the connection still works; a dead worker cannot mark it, so it stays `running` and the next owner takes it over. **No later date is billed** while it is failed (`HeldBack`) |

- The scheduled retry of a run that failed as a whole waits **5 min, then 15 min, then
  hourly** from `finished_at` (`plan.retry_time`; `NotYet` before that). An operator's
  retry or catch-up is not held to the backoff
  (`tests/worker/test_worker_failures.py::test_the_backoff_is_5_15_then_hourly`,
  `::test_a_run_level_error_fails_the_run_and_later_dates_wait`,
  `::test_the_scheduled_retry_waits_for_its_backoff_then_the_dates_go_on`,
  `::test_an_operator_retry_is_not_held_to_the_backoff`, `::test_a_second_failure_waits_longer`).
- `LockNotAvailable` is necessarily run-level: an account's outcome row has a foreign key
  to its `billing_account` row, so recording any outcome for a locked account needs the
  same lock (`::test_a_lock_timeout_is_a_whole_run_failure`).

## Retry rules

`retry_run` (`app/worker/process.py`) retries **only the run's failed accounts** (accounts
blocked on an earlier date stay blocked until that date is fixed). An account that now
succeeds is then billed for its blocked later dates **in order, reopening one run at a
time** (Q2), and stops at the next failure, where its later blocked rows are re-pointed
to wait for that run. The account ends with exactly the rows a run without the failure
would have written (`tests/worker/test_worker_process.py::test_a_failed_account_blocks_only_itself_and_catches_up_in_order`,
`::test_retrying_a_later_run_leaves_accounts_blocked_on_an_earlier_date`,
`::test_a_catch_up_stops_at_the_next_failure_and_later_dates_wait_for_it`,
`::test_only_a_failed_run_can_be_retried`).

Who retries:

- the **schedule**: before a new scheduled date, every run failed because of accounts is
  retried once (D-W17; `tests/worker/test_worker_schedule.py::test_failed_accounts_are_retried_once_before_the_new_date`);
  a run failed as a whole is retried on its date after the backoff;
- the **operator**: `POST /internal/v1/billingRun/{id}/retry` queues a retry of any failed
  run (409 if not failed or already queued).

## Catch-up

`POST /internal/v1/billingRun/catchUp {upTo}` queues a catch-up; **the API never bills**
(`app/internal/billing_runs.py`). `upTo` after the business date, or today before
`BILLING_RUN_AT`, is a 422. The answer names the dates (`plan.catch_up_dates`): a run that
failed as a whole first, then every date after the latest run up to `upTo`, in order; no
run at all -> just `upTo` (D-W15). Nothing due -> 200 `{dates: []}` and nothing queued.
A run that failed because of accounts is not rerun by a catch-up - its accounts come
back through a retry (`tests/worker/test_worker_queue.py::test_catch_up_dates`,
`::test_catch_up_is_refused_before_the_run_is_due`,
`::test_catch_up_queues_a_request_and_says_which_dates`,
`::test_a_catch_up_request_runs_the_dates_in_order`,
`::test_a_catch_up_puts_a_run_failed_as_a_whole_first`).

## Request queue

`worker_request` rows are inserted by the internal API and carried out by the owner
(`app/worker/queue.py`), **oldest first** (`requested_at`, ties broken by insertion
order): mark picked, carry out, mark done.

| Kind | What the worker does |
|---|---|
| `catchUp` | every date of `catch_up_dates` in order with trigger `catchUp`; stops at a whole-run failure |
| `retry` | a run failed because of accounts: `retry_run`; failed as a whole: the date again (trigger `retry`, no backoff); no longer failed: nothing |

A request that raises is still marked done (logged), so one bad request cannot block the
queue; a request picked by a worker that died is picked again; only the owner processes
requests (`tests/worker/test_worker_queue.py::test_a_request_that_raises_is_done_and_does_not_block_the_queue`,
`::test_a_request_picked_by_a_worker_that_died_is_picked_again`,
`::test_only_the_owner_processes_requests`, `::test_a_retry_request_retries_only_the_failed_accounts`,
`::test_a_retry_request_reruns_a_run_failed_as_a_whole`,
`::test_a_retry_of_a_run_fixed_in_the_meantime_does_nothing`).

## Status flips

At the start of each run, in its own transaction, before billing
(`app/worker/process.py`, `flip_statuses`; `app/repository/products.py`):
`created`/`pendingActive` -> `active` once `start_date` <= run date, and
`pendingTerminate` -> `terminated` once `termination_date` <= run date - only for products
whose order (creating, resp. terminating) completed before 00:00 of the run date, blocked
accounts included (statuses follow dates, D-W5); every other status untouched;
idempotent. The due products are locked `ORDER BY id FOR UPDATE` first, like ordering's
locks, so a delete order and the flips only wait for each other (Q8)
(`tests/worker/test_worker_flips.py::test_flips_follow_the_dates`,
`::test_only_orders_completed_before_midnight_count`,
`::test_other_statuses_are_never_touched`, `::test_a_blocked_accounts_products_are_flipped_too`,
`::test_flips_and_a_delete_order_never_deadlock`). The flips are cosmetic for money;
they make TMF637 and the UI show the right status.

## Billing status

`GET /billing-status` (`app/status.py`) is the external monitor's freshness signal,
**unauthenticated** (a Caddy carve-out like `/healthz`), so the body is exactly
`{date, status, ageSeconds}` of the latest run - no amounts, names or counts.

The **expected date** is today once the local time (BILLING_TZ) is past `BILLING_RUN_AT`
+ 2 h grace, else yesterday (D-W19). The latest run decides:

| Latest run | HTTP | `status` |
|---|---|---|
| none at all | 503 | `none` (`date` and `ageSeconds` null) |
| `failed` | 503 | `failed` |
| `running` for less than 2 h since `started_at` | 200 | `running` |
| `running` for 2 h or more, or its date is before the expected date | 503 | `running` |
| `completed`, on or after the expected date | 200 | `ok` |
| `completed`, earlier | 503 | `stale` |

**A takeover restarts the grace.** `started_at` is the start of the current attempt
(first start, reopen or takeover), so a run whose worker died - a deploy, the 03:00
reboot - gets the full 2 h from the takeover, not from the dead worker's start
(`::test_the_grace_of_a_taken_over_run_counts_from_the_takeover`). Because of that, a
worker that keeps dying and being taken over would never let the grace run out; a
`running` run of a date before the expected date is therefore 503 regardless, which
bounds such a loop to about a day (`::test_a_run_taken_over_again_and_again_is_overdue_once_its_date_is_late`).

**503 while an older date is caught up after downtime - by design.** After an outage
the worker bills the missed dates in order, oldest first (the automatic window, or an
operator's catch-up). While it works on a date before the expected date, the latest run
is that date: `running` reads 503 `running` (its date is late, whatever its age), and
between two dates the last completed one reads 503 `stale`. Only the run of the expected
date turns it 200 again. So **the external monitor alerts during every catch-up**; that
is the signal working, not a fault - billing *is* behind until the catch-up reaches the
expected date. The deploy's remote check and `make smoke` accept 503 `running`/`stale`
(they check the answer's shape only, `scripts/billing-status-check.sh`), so a deploy
during a catch-up does not fail on it.

`ageSeconds` counts from `finished_at`, else `started_at`. It is **not part of
`/healthz`**: a late run never marks the app unhealthy. An unknown query parameter is a
400. Proven by `tests/ops/test_billing_status.py` (all ten tests, including a strict
schema with `additionalProperties: false` on every response).

## Capacity

Measured on 2026-11-11 (#283), with `make loadtest-billing-run DATE=2026-11-05 CPUS=1`
([loadtest.md](loadtest.md#measuring-a-billing-run)). The setup is the 100k dataset
restored into the local load-test stack, with the worker at `cpus: 1` inside the
4-CPU SUT cpuset `4-7`. The run is the daily run of 2026-11-05: 100,000 members, all
`ok`, 1,353 ABRs and 1,061 bills.

| Code | Wall time | Accounts/s | Queries per account | CPU (worker / postgres) |
|---|---|---|---|---|
| before #283 | 1,719 s (28.6 min) | 58.2 | 19.4 | 42 % / 49 % |
| **after #283** | **1,402 s (23.4 min)** | **71.4** | **17.4** | 38 % / 49 % |

- **The budget:** the run starts at 00:30 and must end before the 02:15 backup. The
  target is 100k accounts in < 90 min, at least 19 accounts/s. One process at one CPU
  does about 3.7 times that, so 100k accounts use about a quarter of the window. The
  approved parallel design (`BILLING_PROCESSES`) was therefore not built. Production
  runs one worker process.
- **The run is latency bound, not CPU bound.** Neither container uses its CPU. A
  profile spends 85 % of the time in `psycopg` waiting for the database. Each account
  makes about 13 queries, plus `BEGIN`, a savepoint and a `COMMIT` that waits for its
  WAL flush. What scales it is fewer round trips per account, not more CPU. The
  outcome write (`record_outcome`, #284) is the costliest statement, at 0.58 ms.
- **What #283 changed:** the worker takes the account's row lock once and hands the
  locked account to `bill_account`, which no longer locks it a second time. The
  accounts' unresolved earlier failures (for `blocked`) are read once per run
  (`billing.earliest_failures_before`), not once per account. Both runs gave the same
  results digest (`loadtest/billing-digest.sql`: ABRs, bills and outcomes without ids):
  abrs `fc08396b`, bills `3ec7d204`, outcomes `a5529ca7`. Proven by
  `tests/perf/test_worker_run_cost.py`.

## Round trips

Measured on 2026-11-14 (#305) with `make loadtest-round-trips DATE=2026-11-05`
([loadtest.md](loadtest.md#round-trips)) on the 100k dataset
(`seed100k-settled-20261114`), before and after the change, on the same rows. It counts
every statement psycopg sends, transaction control included. The decisions are in
[decisions/worker.md](decisions/worker.md#per-account-round-trips-2026-11-14-305).

| Path | Before | After | What went |
|---|---|---|---|
| billed account (daily run, 2,000 accounts) | 17.17 | **15.17** | the schema check; the price read (once per offering and run) |
| swept account (lifecycle, entitlements, notifications; 2,000 prepaid accounts) | 60.96 | **41.94** | the schema check (3), the settings read (2), the second account read (3), the line-number lookups of the look-back detectors (10.6 -> 1.3, the notifications really made) |
| usage record, feed batches of 500 | 0.024 | 0.024 | already batched (#281) |
| usage record, one by one (TMF635 POST) | 8.48 | 8.48 | not changed: one record per request |
| ledger checks per prepaid transaction (a hold placed and released) | 3.0 | **1.0** | the repeated `balance_ledger_check` of one account at commit |

The swept figure includes the notification detectors that run once per pass over the
whole database. Over fewer accounts the per-account number is higher (66.8 at 500).

## Heartbeat and liveness

The liveness file (`WORKER_LIVENESS_FILE`, default `/tmp/worker-alive`) is touched on
every wake-up and **after every account of every path** - scheduled, catch-up and the
retries - through the heartbeat (`DateRun(on_account=...)`), and while the coordinator
waits for the pool's last accounts. The run's `heartbeat_at` is the coordinator's
recount, every 5 s while the run runs (#782; it was every account before). The production healthcheck
(`compose.prod.yaml`) is `find /tmp/worker-alive -mmin -3` in bash (no interpreter start):
older than 180 s or missing -> `unhealthy` after 3 probes, which includes a worker that
cannot reach the database. Healthchecks are informational only: nothing restarts an
unhealthy container. Proven by `tests/worker/test_worker_heartbeat.py` (one heartbeat per
account, no gap over the threshold, in all four paths; without the call all four fail).

## Memory

Every worker process (the coordinator, its standby, each billing worker) writes its
resident set and its container's limit to `worker_memory` every `LOG_POLL_SECONDS` over the
log level poller's connection; the app's `/metrics` exports the live ones as
`bss_worker_memory_rss_bytes` and `bss_worker_memory_limit_bytes`, and
`BssWorkerMemoryHigh` fires at 80 % of the limit (#683, `ops/monitoring/README.md`). After
each wake-up, and when a billing worker's burst of work ends, the worker trims the C heap
(`malloc_trim(0)`; `WORKER_MALLOC_TRIM=false` turns it off). Measured: the memory levels
off at about 245 MiB RSS with the feed at the peak, peaks near 290 MiB in long wake-ups
([loadtest-results.md](loadtest-results.md#worker-memory-683)), so production needs
`WORKER_MEM=512m`. Proven by `tests/worker/test_worker_memory.py` and
`tests/ops/test_metrics.py`.

## Stopping

- **SIGTERM / SIGINT** (what `docker compose stop`/`up` send): the worker finishes the
  account in hand, leaves the run `running` (not failed), closes its connection - which
  releases the lock - and exits 0 (D-W11). `stop_grace_period: 60s` is far longer than
  one account takes (`tests/worker/test_worker_signals.py::test_sigterm_finishes_the_account_in_hand_and_stops`,
  `tests/worker/test_worker_schedule.py::test_the_checkpoint_stops_between_accounts`).
- **SIGKILL** leaves nothing half-written (one transaction per account), and the next
  worker takes the run over (`tests/worker/test_worker_signals.py::test_sigkill_leaves_nothing_half_written_and_the_next_worker_takes_over`).
  This test found a real bug: the first planner never resumed a run left `running`.
- `--once`: one wake-up, then exit; exit 1 if that wake-up failed
  (`::test_once_bills_the_due_date_and_exits`).
- **A billing worker** (`--role pool`) on SIGTERM finishes the account in hand, stops
  claiming, closes its connection and exits 0; the run stays `running` for the
  coordinator to close (`tests/worker/test_billing_pool.py::test_sigterm_lets_a_billing_worker_finish_the_account_in_hand`).
  A kill only rolls back the account in hand, so correctness never depends on the grace
  period.

## Operator view

The internal API exposes the runs (`GET /internal/v1/billingRun`, `/{id}`,
`/{id}/accounts?status=`) and accepts catch-up and retry requests
([api/internal.md](api/internal.md)). The admin UI's Billing runs screen (latest run,
history, failed badge, catch-up and retry buttons) uses them.

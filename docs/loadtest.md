# Load test: the local stack, the dataset and the k6 runbook

The load-test programme (#281-#289) runs entirely on the workstation (changed by the human
on 2026-11-09; no VPS is involved). This page covers the stack and the dataset generator
(#289), and the k6 scenarios with their runbook (#281, [below](#the-k6-scenarios-281)).
The recorded results are in [loadtest-results.md](loadtest-results.md).

## The stack

`compose.loadtest.yaml` adds its own services next to the dev stack of the task worktree.
They are applied only by `scripts/task-compose --loadtest`, which the `make loadtest-*`
targets use:

| Service | What | Limits |
|---|---|---|
| `lt-db` | postgres 16, `max_connections=80`, `shared_buffers=1GB` (2GB did not fit the limit: [results](loadtest-results.md)), `pg_stat_statements`, fsync on, its own volume `lt_pgdata` | 3g |
| `lt-app` | the runtime image (no reload), `APP_ENV=test` | 3.0 CPU, 1536m |
| `lt-worker` | the billing worker, same image | 3.0 CPU, 1024m |
| `lt-mcp` | the MCP connector, same image | 0.5 CPU, 256m |
| `lt-tools` | one-off commands (migrations, the generator), the dev image with the sources mounted read-only; writes only `loadtest/out/` | not pinned |
| `lt-k6` | k6 1.3.0, the official image pinned by digest (Grafana's GHCR copy), started per scenario by `make loadtest` | `LOADTEST_K6_CPUS` (default `8-9`), 2g |
| `lt-scrape` | scrapes lt-app's `/metrics` every 15 s during a scenario (`loadtest/scrape.py`) | `LOADTEST_K6_CPUS`, 256m |

The system under test (`lt-db`, `lt-app`, `lt-worker`, `lt-mcp`) shares one cpuset,
`LOADTEST_SUT_CPUS`, which defaults to `4-7`: 4 logical CPUs, both threads of cores 2 and
3 (`lscpu -e`), emulating a 4-core host. k6 and the scraper get `LOADTEST_K6_CPUS`,
which defaults to `8-9` (both threads of core 4), a 2 vCPU load generator that does not
overlap the SUT. CPUs 0-3 and 10-11 stay free for WSL and the other containers. Set either variable in the
environment of the `make` call to move a set, then recreate the containers
(`make loadtest-down loadtest-up`).

The services publish no host ports and use their own database, so `make up`, `make test`
and the pre-commit hook (all on the dev `db`) neither see nor disturb them. Plain
`task-compose` calls report the `lt-*` containers as orphans; that warning is harmless.

| Target | What it does |
|---|---|
| `make loadtest-up` | builds the images, starts `lt-db`, migrates it, starts the rest |
| `make loadtest-down` | stops and removes the `lt-*` containers; the database volume stays. `make finish-task` does this itself (and deletes the volume) |
| `make loadtest-ps` / `make loadtest-logs` | status and the last 5 minutes of app and worker logs |
| `make loadtest-reset` | empties the database (drop, create, migrate) |
| `make loadtest-secret` | creates the operators' password file (once) |
| `make loadtest-seed N=...` | builds the dataset (below) |
| `make loadtest-dump NAME=...` / `make loadtest-restore NAME=...` | save the database to `~/.local/share/bss/loadtest/<NAME>.dump`, outside every worktree, or replace it from there and migrate. This is how another task's worktree gets the dataset |
| `make loadtest-growth` | rows and bytes per table (a partitioned table with its partitions) and rows per month of the growing tables (#282); also saved to `loadtest/out/` |
| `make loadtest-pg-stats-reset` / `make loadtest-pg-stats` | reset `pg_stat_statements`; print the top 20 statements and save them to `loadtest/out/` |

## Measuring a billing run

`make loadtest-billing-run DATE=<run date> [CPUS=1]` (#283, `loadtest/billing_run.py`,
run on the host) measures the daily run of DATE on the restored dataset. The run of the
day before must exist and DATE must have no run. Restore first: the measurement writes
the run.

1. It resets `pg_stat_statements`.
2. It recreates `lt-worker` with `cpus` = CPUS (`LOADTEST_WORKER_CPUS`) and its clock
   pinned to DATE 00:31 (`LOADTEST_WORKER_FAKE_NOW`, i.e. `WORKER_FAKE_NOW`; the
   overlay's `APP_ENV=test` allows it). The worker bills DATE on its own.
3. Every 5 s it reads the accounts done and samples `docker stats` of `lt-worker` and
   `lt-db`. Wall times are the host's, since the worker's own timestamps come from the
   pinned clock.
4. When the run ends it stops `lt-worker`, whose wake-up would go on with the queue and
   the prepaid sweep. It writes `loadtest/out/billing-run-<time>.json` with the wall
   time, accounts/s, queries per account, the top 10 statements, the CPU split,
   `lscpu -e` and the digest of the run's results (`loadtest/billing-digest.sql`). Two
   runs of one date on the same dump must give the same digest.

The results are in [billing-worker.md](billing-worker.md#capacity).

## Controlled runs

A measurement that is compared with another (Compose against the lab, N workers against
one, before and after a change) is a **controlled run** (K-17 in
[decisions/platform.md](decisions/platform.md), #786): it starts from a copy of a frozen
template of the dataset, on a pinned business date, and its revision, images,
configuration and start state are written to a **run manifest** that is stored with its
results. A run without a manifest is not used in the review.

```sh
make loadtest-up                                             # the images of this checkout
make loadtest-bench-prepare DATASET=10k DATE=2026-12-21      # the load-test stack
make lab-bench-prepare DATASET=10k DATE=2026-12-21           # the lab (docs/lab.md)
make loadtest-bench-compare A=<manifest> B=<manifest> [VARY=platform]
```

| Dataset | Dump (`~/.local/share/bss/loadtest/`) | What it is |
|---|---|---|
| `10k` | `seed10k-20261221.dump` | `make loadtest-seed N=10000 DAYS=35 USAGE_DAYS=7 PROCESSES=4`, stopped after day 31 as the 100k dataset was (`SEED_ARGS="--stop-after N"` on the rerun): 31 simulated days, 16 November to 16 December, the last three with usage |
| `100k` | `seed100k-lab-settled-20261219.dump` | the 100k dataset settled on the lab on 19 December ([lab-experiments.md](lab-experiments.md)) |

`DUMP=<name>` uses another dump for the dataset; `AT=HH:MM` starts the worker's clock at
that time of the business date instead of 00:31 (#789). **`make loadtest-bench-prepare`**
(`loadtest/bench.py prepare`, run on the host):

1. stops `lt-app`, `lt-worker` and `lt-mcp`;
2. the first time (or with `FRESH=1`, or when the dump's SHA-256 changed) restores the dump
   with `make loadtest-restore`, which migrates and analyzes it, and freezes the database
   as the template `bench_<dataset>`: renamed, marked `IS_TEMPLATE`, closed to sessions
   (`ALLOW_CONNECTIONS false`) and commented with the dump's name and SHA-256;
3. drops the stack's database and creates it again from the template
   (`CREATE DATABASE ... TEMPLATE bench_<dataset> STRATEGY FILE_COPY`, timed), then runs
   the migrations (none, unless the checkout is newer than the template);
4. measures the **start state** before anything runs on it: the exact rows of every table
   (`loadtest/bench-state.sql`) and `make reconcile`'s checks and billing digest (of the
   latest daily run that billed an account), hashed
   together;
5. starts `lt-app`, `lt-worker` and `lt-mcp` with the worker's clock on the business date
   (`LOADTEST_WORKER_FAKE_NOW`: DATE at 00:31 in the billing time zone, as
   `make loadtest-billing-run` pins it) and checks it in the running container;
6. writes `loadtest/out/bench-compose-<dataset>-<time>/manifest.json` with the
   reconciliation beside it.

The **run manifest** records:

| Field | What |
|---|---|
| `revision` | the commit of the checkout (`-dirty` with uncommitted changes); on the lab, the commit Argo CD is pinned to |
| `images` | the bss image's reference, id and content (a SHA-256 of its layers and configuration); on the lab also the web image, both registry digests and the commit they were built from |
| `configuration` | a SHA-256 of what configures the run: on Compose each service's command, environment (secret values replaced by whether they are set, the business date left out), cpuset and limits, from `docker inspect`; on the lab the rendered manifests of the pinned commit |
| `dataset` | the dataset, its dump and the dump's SHA-256, the template and when it was frozen |
| `business_date` | the date and the worker's pinned clock |
| `template_copy` | the copy's seconds (and with the drop) |
| `start` | the rows per table, the reconciliation's checks, the billing digest and their SHA-256 |
| `host`, `resources`, `tools` | the CPU model and count, memory, kernel and Docker; the cpusets and limits (Compose) or the nodes and their containers (lab) and k6's cpuset; the tool, chart and PostgreSQL versions and the k6 image |

**`make loadtest-bench-compare A= B= [VARY=<field>]`** prints every field side by side and
exits non-zero ("REFUSED") when the two runs differ in anything but `VARY` and what it
implies, so a difference between their results has one cause:

| `VARY` | May also differ |
|---|---|
| none | nothing: two runs of one setup |
| `revision` | `images`, `configuration` (a commit brings its own) |
| `platform` | `configuration` (Compose and the lab are configured differently); the images are then compared by the bss image's content: with Docker's containerd image store every build gets its own id (the digest of its index and attestations), but one build's layers and configuration are the same in the lab registry and on the stack |
| `dataset` | `start` |
| `configuration`, `images`, `business_date`, `start` | nothing else |

Notes:

- The template stays in the stack's database volume for the next prepare (a second
  prepare only copies); `make finish-task` deletes the volume with it.
- The business date is set on the containers `make loadtest-bench-prepare` starts. A later
  `make loadtest-up` recreates them on the system clock; prepare again instead.
- The copy needs the dataset's size twice on the disk: the template and the copy.
- The 10k dump also holds an empty daily run of 21 December: the stack's worker ran it on
  the empty database when `make loadtest-up` started it before the seed, and a billing run
  cannot be deleted (`billing_run_identity_retained`). It bills nobody; the start state's
  digest is of the latest run that billed an account (16 December), and a business date
  after 21 December (`DATE=2026-12-22`) keeps every run in the past.
- `CREATE DATABASE ... TEMPLATE` of the 100k database is used once per prepare, not many
  times over (#404: many copies at once crashed `lt-db`), and with `FILE_COPY`, which
  copies the files after a checkpoint instead of writing every page to the WAL.

Measured on 21 December 2026 (#786, revision `43f3c6b`, the stack on cpuset `4-7`):

| Dataset | The template (restore, migration, freeze) | The copy (`FILE_COPY`) | With the drop | Start state |
|---|---|---|---|---|
| 10k (542 MB) | 80 s | 5.8 s, 3.5 s, 4.1 s | 12.6 s, 9.6 s, 15.3 s | `daaca850`: 1,204,202 rows in 114 tables, every check passes |
| 100k (4.1 GB) | 437 s | 26.0 s | 31.7 s | `ed73e5f5`: 11,590,974 rows in 114 tables, every check but `line_tax` (#797) |

Each start state is the one the lab prepares from the same dump
([lab.md](lab.md#measurement-mode)), and `make loadtest-bench-compare VARY=platform` of the
10k runs of both found them comparable: the same revision, the same bss image content,
the same dataset, business date and start state, only the configuration differing. The
platforms' PostgreSQL differs in its patch release (16.15 in `postgres:16-alpine`, 16.16
in CloudNativePG's image), recorded under `tools`.

## API benchmark (#791)

The benchmarks of the Architecture and Performance Review compare Compose with the lab on
identical terms ([decisions/platform.md](decisions/platform.md#k-17-controlled-measurements),
#791). The API benchmark runs a k6 scenario as repeated controlled runs on each platform:

```sh
make loadtest-up                                                  # the images of this checkout
make loadtest-bench-api SCENARIO=steady DATASET=10k DATE=2026-12-22 RUNS=3   # the stack
make lab-bench-api SCENARIO=steady DATASET=10k DATE=2026-12-22 RUNS=3 REVISION=<commit>  # the lab
make bench-summary NAME=api-steady-10k RUNS="loadtest/out/bench-*-10k-*/steady-*"
```

**`make loadtest-bench-api SCENARIO=steady|stress|smoke|soak|billing-night DATASET= DATE=
[DUMP=] [RUNS=3] [DURATION=]`** (`loadtest/run.py --bench-dataset`) runs, RUNS times:

1. `make loadtest-bench-prepare` ([controlled runs](#controlled-runs)): a fresh copy of
   the dataset's template, the start state measured, lt-app, lt-worker and lt-mcp started
   on the business date with the usage feed off;
2. the wait for the worker's first wake-up (on `10k` and DATE=2026-12-22 the daily run of
   all 10,000 accounts, the full review and the day's prepaid commands: about 8 minutes);
3. 120 s of `docker stats` with no load: the stack's idle cost;
4. the scenario as `make loadtest` runs it (nothing recreated), with the samplers;
5. `make reconcile`, which must hold against the start state: every check that passed at
   the start passes, a known finding (#797) does not grow (`reconcile-after.json`, the
   check `reconciles`);
6. the report (`report.json`, `report.md`) in `<manifest dir>/<scenario>-<time>/`, with the
   whole stack's CPU and memory (`platform_total`) and the idle cost beside the groups and
   the containers.

`soak` and `billing-night` (#862) are the whole system's, so they keep the usage feed of
`make loadtest` (the peak, and the night's rate). The worker's clock then starts at 01:00 on
DATE and runs, as in [usage ingestion](#usage-ingestion), and the wait before k6 includes a
feed that has caught up. The night's daily run is timed on the host's clock.

`DUMP=` starts both platforms from another dump of the dataset. At `100k` use one settled on
DATE (`make lab-bench-prepare SETTLED=1`, then `make lab-dump`): from the default dump the
first wake-up on a pinned clock renews every prepaid account, about 90 minutes per run.

Run nothing else on the machine meanwhile, and keep the lab's node containers off the
stack's and k6's CPUs (`docker update --cpuset-cpus 0-3 <node>` for each `k3d-bss-lab-*`
container but the registry, and back to `0-11` afterwards), or stop the lab
(`make lab-stop`). A running lab must also be idle: `make lab-bench-release` puts its worker
back on the real date, and on the `100k` database it then renews prepaid accounts for hours
(about 0.9 CPU), so keep the lab prepared, on a settled date, while Compose is measured
(#862). The checkout must stay clean: the manifest records `-dirty` otherwise.

On a workstation, someone using it or Windows entering or leaving standby changes the speed
of every CPU during a run. #862 started a run only with Windows in standby and its own
processes under one CPU, recorded both beside each run, and set aside runs by a rule fixed
beforehand ([review/data/README.md](review/data/README.md#862s-campaign)).

The lab's side, `make lab-bench-api`, is in [lab.md](lab.md#api-benchmark).

**`make bench-summary NAME=<benchmark> RUNS="<run dir> ..." [BY=<field>]`**
(`loadtest/summary.py`) reads each run's `report.json` and the `manifest.json` beside it
(a run without one is refused) and writes `docs/review/data/<NAME>/summary.json` and
`summary.md`: per platform and dataset, the median with the minimum and maximum over the
runs of p50, p95 and p99 per request group, the requests a second, the errors, and the CPU
and memory per component, the whole system and its idle cost. With `BY=` (a number each
run's report records under `scale`, such as the api's replicas) it adds the scaling
efficiency: the throughput with N divided by N times the throughput with the smallest N,
counting answered requests only (an overloaded api's instant 503 is no throughput) or, for
`make lab-bench-scale`, accounts a second. A stress run adds a row per load step. When every
set is one run, the summary says that no figure has a measured spread.
A steady run's groups are computed from k6's CSV over the steady window, from 60 s after
the first paced request to the last (the cold start and the sign-ins left out, on both
platforms alike); its verdict is the window's targets and the reconciliation, with the
whole run's verdict and errors beside it. A steady run's own `report.json`, `report.md` and exit
code give the same verdict (#953): `window` holds the window's groups, `whole_run` the whole
run's verdict and errors, `groups` its figures. The summary copies each run's manifest, report, k6
summary (without setup's session cookies) and reconciliations under
`docs/review/data/<NAME>/runs/`; the names of the workstation's other containers become
their count. What is there: [review/data/README.md](review/data/README.md).

## Usage ingestion

`make loadtest-ingest RATE=<records/s> [MINUTES=60] [BACKLOG=<seconds>] [DATASET=100k]
[DUMP=<dump>] [DATE=2026-12-19] [AT=19:00]` (#789, `loadtest/ingest.py`, run on the host) measures how much of the
network's usage feed the worker stores, on a [controlled run](#controlled-runs):

1. It prepares the run with `loadtest/bench.py prepare` (the database copied from the
   dataset's frozen template, the start state and `make reconcile` measured, the manifest
   written) with the feed in the worker's environment, so the feed's settings are part of
   the run's configuration hash: `BSS_STUB_USAGE_RATE` set so that the pinned peak hour
   (`BSS_STUB_USAGE_HOUR=20`) gives RATE, and `BSS_STUB_USAGE_BACKLOG=BACKLOG`, which
   starts the generator that many seconds before the clock, so its first call makes a
   backlog of them at once (an intake outage to drain; the stub keeps at most 1M records
   waiting and drops the rest, counted).
2. The worker's clock starts at DATE AT (`make loadtest-bench-prepare AT=`) and runs
   (`WORKER_FAKE_CLOCK=running`; a clock that stands still would never end the feed
   step's 120 s budget, and the generator, which runs on the worker's clock, would make
   nothing; the worker refuses a usage rate on a fixed clock). The records are dated on
   the business date. The defaults fit the `100k` dataset: its last billed date, 19
   December, at 19:00, after its recorded history (the lab's last writes are at 18:58;
   a clock before them fails the wake-up: "command decision precedes recorded history").
   So the run bills nothing and the date's full review is already done: the wake-ups are
   the feed and what it marks.
3. It resets `pg_stat_statements`, snapshots the block counters of the database and of
   the `usage_record` indexes, and samples `docker stats` of `lt-worker` and `lt-db`
   every 15 s for MINUTES.
4. It saves the worker's log, the top statements and the counters, stops `lt-app`,
   `lt-worker` and `lt-mcp`, counts the run's records (by the generator's id prefix,
   which the worker logs: every record stored once, numbered without a gap) and runs
   `make reconcile`: every check that passed at the start must pass, a legacy finding
   (`line_tax`, #797) may not grow.
5. `report.md` and `report.json` beside the run manifest
   (`loadtest/out/bench-compose-<dataset>-<time>/`): records stored per second (whole run
   and per 5 minutes), the feed lag (p50, p95, max, last, from the worker's `stub usage
   load:` lines, logged at each batch it asks for), the backlog's drain time (the first
   batch that finds less than 500 waiting), the wake-ups and the feed step's share,
   CPU of the worker and the database, block reads per stored record and per
   `usage_record` index, and the top 10 statements. `REPORT=<run dir>` rebuilds it.

Each run writes to the database: the next one prepares a fresh copy. The worker starts
with the prepare, a minute before the measured window: a backlog is made by its first feed
call, so its size and drain time are counted from that call. The results are in
[loadtest-results.md](loadtest-results.md#usage-ingestion-789).

## Worker memory soak

`make loadtest-worker-soak NAME=<dump> HOURS=8 [VARIANTS=default,arena2,trim,arena2-trim]`
(#683, `loadtest/worker_soak.py`, run on the host) soaks the worker alone, one process per
allocator variant at the same time, so every variant shares the same disturbances:

1. It stops `lt-app`, `lt-worker` and `lt-mcp` and restores the dump into one database per
   variant in `lt-db` (`soak_<variant>`), migrated and analysed. Not `CREATE DATABASE ...
   TEMPLATE`: copying the 100k database in one statement stalled `lt-db` past its 3 s
   healthcheck, and a backend crashed with it each time (20 December).
2. It starts one `lt-worker` container per variant (`compose run`: the image, limits and
   cpuset of `lt-worker`) with the stub feed at the soak's rate (23 records/s pinned to the
   peak hour, 70 a second) and the variant's environment: `default` (glibc as built),
   `arena2` (`MALLOC_ARENA_MAX=2`), `trim` (`WORKER_MALLOC_TRIM=true`: `malloc_trim(0)`
   after each wake-up) and `arena2-trim`.
3. Every 30 s it records each worker's resident set from its own report (`worker_memory`)
   and its container's memory (`docker stats`) to `samples.jsonl`.
4. After HOURS it saves each worker's log, removes the containers and the databases and
   writes `report.md` and `report.json` in `loadtest/out/worker-soak-<time>/`: RSS per hour,
   the slope over the last 3 hours, the peak, and the steady wake-ups' median and p95
   (the catch-up wake-ups, a billing run or a full review, apart). `REPORT=<dir>` rebuilds
   the report from the saved files.

The results are in [loadtest-results.md](loadtest-results.md#worker-memory-683).

## Round trips

`make loadtest-round-trips DATE=<run date> [ACCOUNTS=2000] [RECORDS=5000] [LEDGER=500]`
(#305, `loadtest/round_trips.py`, run in `lt-tools`) counts the statements of the
worker's per-account paths on the restored dataset: per billed account (the daily run
of DATE, one account per step), per swept account (the lifecycle, entitlement and
notification passes over the first ACCOUNTS active prepaid accounts), and per usage
record (the feed's batches and the one-record path). It also counts the
`balance_ledger_check` calls per prepaid transaction. It stops `lt-app`, `lt-worker`
and `lt-mcp` first and runs in one transaction that it rolls back, so the dataset stays
as it was and the code before and after a change is measured on the same rows. The run
of DATE-1 must exist and DATE must have no run. The report, with the 25 most frequent
statements of each path, goes to `loadtest/out/round-trips-<time>.json`. The results
are in [billing-worker.md](billing-worker.md#round-trips).

## Reconciliation

`make reconcile` (#773, `loadtest/reconcile.py`) proves the financial integrity of a
database after any run: that no money was lost, duplicated or misallocated. Every
benchmark, parallel billing run and failure experiment ends with it.

| Command | Database |
|---|---|
| `make reconcile` | the load-test database (`lt-db`), run in `lt-tools` |
| `make reconcile STACK=dev` | the task's dev database (the `make seed` data), run in `oneoff` |
| `make reconcile RECONCILE_URL=postgresql://user:password@host:5432/db` | any PostgreSQL database the `lt-tools` container reaches (with `STACK=dev`: the `oneoff` container) |
| `python -m loadtest.reconcile --url ...` | the same without make, from any shell with the project's Python environment; the URL falls back to `BSS_RECONCILE_URL`, then `DATABASE_URL` |

Options: `DATE=YYYY-MM-DD` picks the daily run of the billing digest (default: the latest
daily run) and `EXPECT=loadtest/out/reconcile-<time>.json` names an earlier report whose
digest this run must equal. `RECONCILE_URL` reaches the container through the
environment, so make never prints it, and the report names only the host, port and
database, never the user or password.

**How it runs.** All checks run in one `REPEATABLE READ, READ ONLY` transaction, so they
see one snapshot and write nothing: the worker or a k6 scenario may run beside it, and
the report records `read_only: true`. Each check is one set-based query over the whole
database that returns its violations; none is a pass. The terminal gets one line per
check (result, violations, seconds) with up to 10 sample violations under a failed one,
`loadtest/out/reconcile-<time>.json` gets the full report, and the exit status is 1 when
any check fails (2 without a database URL). A finding is not fixed by the suite: it
becomes its own issue.

| Check | What it proves |
|---|---|
| `usage_charges` | Every rated usage record has exactly one charge (`usage_charge`, keyed by the record), on the record's own account and product; every charge whose record is still kept belongs to a rated record; a charge that names a line names a usage line of the same account and rating pass. |
| `balance_ledger` | The prepaid ledger of every prepaid account passes `balance_ledger_check`, the function behind the ledger's deferred constraint triggers: no payment, credit note or credit source is used beyond its amount, every source matches the balance action that introduced it, every action's consumption and reversal match its effect. One DO block calls it per account and counts the accounts that fail. |
| `bill_totals` | Every bill collects at least one line (ABR), and its amount due is exactly the sum of its lines with their tax (`amount + tax_amount`). |
| `line_tax` | Every line's `tax_amount` is exactly the sum of its applied taxes (`applied_tax`). |
| `allocations` | No bill is allocated more than it is due, and no payment, credit note or credit source is used beyond its amount by allocations, payouts, outstanding funding holds and prepaid consumption together, for every account, postpaid ones included. |
| `bill_states` | Every issued bill's state is what its allocations make it: a credit note or zero bill is `settled`; a positive bill is `sent` with nothing allocated, `partiallyPaid` with part of it, `settled` when paid in full. A bill on hold is left to the operator. |
| `billing_outcomes` | At most one billing outcome per account and date (over every run of the date) and at most one on-cycle bill per account and bill date. |
| `funding_holds` | Every prepaid funding hold holds exactly the sum of its sources; a converted hold was released at its conversion, its converted bills are settled and due exactly the held amount, and each held source was allocated exactly once, in full, from the same payment, credit note or credit source. |
| `billing_digest` | The billing digest (`loadtest/billing-digest.sql`, the counts and md5 of one daily run's lines, bills and outcomes) goes into the report. With `EXPECT`, it must equal that report's digest for the same date: the proof that a changed code path (parallel billing, a failure experiment) billed exactly what the old one did. |

Most of these rules are also enforced when the data is written (constraints and deferred
constraint triggers). The suite checks the stored result independently of that path, so
it still proves the data after triggers were bypassed, a restore, a migration or a new
write path such as parallel billing.

**Tests.** `tests/ops/test_reconcile.py` builds a small dataset through the API and the
worker (a prepaid plan bought from the balance, rated pay-as-you-go usage, a postpaid
bill partly paid), checks that every check passes there and that the transaction refuses
a write, and plants one fault per check (with the triggers off) to see exactly that check
fail.

**Results.** On the `make seed` dataset every check passes in 0.1 s. On the restored
100k dataset the suite takes about 100 s (the ledger check 95 s) and every check but
`line_tax` passed: 526 legacy refund lines (#797), which migration 0121 repairs; on
`seed100k-lab-settled-20261219` restored at 0121 every check passes. Details in
[loadtest-results.md](loadtest-results.md#reconciliation-773).

## The dataset

`make loadtest-seed N=<subscribers> [PROCESSES=4] [DAYS=90] [USAGE_DAYS=30]` runs
`python -m loadtest.seed` in `lt-tools` against `lt-db`. It stops `lt-worker` first: the
generator owns billing while it runs. Start the worker again with `make loadtest-up`
afterwards.

**How it works.** The generator works like `make seed` (`tests/seed.py`), at scale. The
FastAPI app runs in process behind a FixedClock that moves forward. The worker's own
functions run in the same process on one worker connection with the same clock. Day 0 is
today - DAYS. Every day has these steps:

1. The billing run of the date at 00:30 (`bill_date`).
2. The day's new subscribers between 08:00 and 20:00. The first min(30, DAYS) days create
   all N, in `PROCESSES` parallel processes, each with its own app and connection pool.
3. At 20:00, the day's recurring top-ups, plan changes and terminations, and the payment
   of every bill dated 10 days earlier.
4. One worker tick at 23:00 (completes prepaid purchases, renewals, rating, and the rest of
   the worker's work).
5. In the last USAGE_DAYS days, at 23:30, 20 usage records per active line through the
   stub network's feed.

It ends with yesterday's run, so `lt-worker` carries on with today.

**Speed-ups (approved by the human 2026-11-09).** With `PROCESSES` > 1, each usage day is
split by line between the creation processes. Each one stores its lines' records with the
feed's own `ingest` (`app/network/usage.py`), on its own connection, in transactions of one
feed batch (500). With one process the records go through the stub network and the
worker's feed step, as the tests run it. A test checks that both give the same rows. While
the generator runs, the database is set to `synchronous_commit = off`
(`--no-fast-commit` turns that off). A crash then loses only the last commits, which the
rerun redoes. The setting is reset at the end, so the load tests run with the default.

**The 100k dataset** is `make loadtest-seed N=100000 DAYS=35 USAGE_DAYS=7`. The human
chose this shape on 2026-11-09 instead of 90 / 30 days: the approved shape was estimated at
about 145 h on the workstation. It gives 30 days of creation, 5 days with all 100k
subscribers, 35 daily runs and 7 days of usage.

**The mix** for subscriber `lt-<n>` is decided by `(seed, n)` alone:

- 70 % prepaid, 30 % postpaid; 15 % have a second line; each line is Mobile S (80 %) or
  Mobile L.
- Every account has a US service address. All postpaid accounts and half of the prepaid
  ones have a saved card.
- Prepaid accounts top up at activation; 60 % of them top up again every 30 days.
- 90 % of postpaid subscribers pay each bill 10 days after its date.
- 2 % of lines change plan and 1 % are terminated. A prepaid plan change is dated at the
  renewal, so it needs no funds held.
- Usage is 60 % data, 25 % voice and 15 % SMS.
- Numbers are `1302...`, clear of the stub network's test suffixes.
- The users are `lt-admin` (admin) and the operators `lt-op-01`..`lt-op-20` (role
  `user`), all with the password in `~/.config/bss/loadtest/operator-password`
  (`make loadtest-secret`). The file is outside every worktree, and the generator sets
  the password through the real first-sign-in password change.

**Resuming.** Each finished day is a row in `loadtest_progress`. The parameters are in
`loadtest_config`. Both tables are created by the generator, never by a migration. A
rerun with the same parameters continues at the first unfinished day and redoes it
without duplicates:

- parties, customers, accounts, numbers and cards are found by name before they are
  created;
- orders, payments and top-ups carry an Idempotency-Key;
- usage records have a fixed network id.

Other parameters, or a database holding data the generator did not create, are refused.
It refuses any `APP_ENV` but `test`.

**Profiling.** `SEED_ARGS="--stop-after 1 --profile loadtest/out/day.prof"` runs one more day and writes a cProfile of the main process. With `PROCESSES=1` that covers everything.

Each simulated day ends with `ANALYZE`. The tables grow from empty, and plans made on stale statistics, cached in the generator's long sessions, scanned whole tables. `make loadtest-restore` analyzes too, since `pg_restore` leaves no statistics.

**Report.** `loadtest/out/seed-report.json` holds the seconds per phase, the counts, the
rates (subscribers/s, billed accounts/s, usage records/s, rows/s), the database size and
the rows per table.

## Measured duration and disk use

Filled in from the runs on the workstation (`lt-db` pinned to `4-7`, generator not
pinned).

| Run | Duration | Database | Notes |
|---|---|---|---|
| Day 7 of the 100k seed (about 20k subscribers), PROCESSES=1, before / after #292's first fixes | 1,960 s / 1,474 s (tick 1,050 / 665 s, creation 824 / 731 s) | | full table scans gone; `balance_ledger_check` 4.26 / 1.40 ms; the rest is about 1.2M queries a day at about 0.6 ms round trip each |
| N=1000, DAYS=10, USAGE_DAYS=3, PROCESSES=4 | 9 min 6 s (billing 70 s, subscribers 65 s, ticks 162 s, usage 221 s) | 59 MB | 64.7 billed accounts/s, 15.3 subscribers/s, 282 usage records/s; the database used about half of its 4 CPUs: the generator's serial Python path is the limit |

## The 100k dataset (#293, finished 2026-11-10)

`~/.local/share/bss/loadtest/seed100k.dump` (554 MB, `pg_dump -Fc`) is the only copy,
on the workstation's WSL disk; the human decided against a second copy. It holds 31
simulated days, 5 October to 4 November 2026. The human chose 31 of the planned 35 days:
every subscriber is billed at least once and one daily run covers all 100k accounts.

| What | Count |
|---|---|
| Billing accounts (subscribers) | 100,000 (70 % prepaid) |
| Products (lines) | 114,978 |
| Usage records (days 29-31) | 6,781,880 |
| Daily billing runs | 31 |
| ABRs / bills (bill state changes) | 132,668 / 372,433 state changes |
| Database size | 4.2 GB |

Days 11-31 took 16.9 h (6 processes, generator not pinned, database on `4-7`). The phases
were billing 6.3 h, the evening tick 7.3 h, usage 2.4 h (3 days) and creation 0.9 h.
Days 1-10 took about 2.5 h more, partly before #292's fixes.
- **The billing run of day 31**, the first with all 100k accounts as members: 1,441 s,
  about 24 min, 69 accounts/s in one process.
- **Usage:** about 790-810 records/s over 6 processes; each record is one set of
  statements (#305).
- **The evening tick:** a full sweep of every prepaid account once per simulated day
  (account review only helps a worker that ticks every minute), plus the day's purchases
  and renewals.

### Keeping and using it

- **Restore before every measured run:** `make loadtest-restore NAME=seed100k` in the
  task's own load-test stack. It loads the dump, migrates it to the current head and
  analyzes it. A test writes to the database, so each measured run starts from the dump.
  The task's database volume is deleted by `make finish-task`; the dump is what stays.
- **Schema changes** reach the dataset through the migrations a restore applies. A change
  to the data mix itself means seeding again: about a day for 31 days.
- **Dates are frozen.** The last billing run is 4 November 2026, and the dataset ages one
  day per calendar day. The worker does not bill such a gap by itself (an operator's
  catch-up does, at about 50 min per day at 100k). Tests run on these dates; the
  billing-night scenario (#281) starts one explicit catch-up run.
- **More days** can be added later. `make loadtest-seed N=100000 DAYS=35 USAGE_DAYS=7` on a
  restored dump continues at day 32: the generator resumes, and its parameters must stay
  the same.

## The k6 scenarios (#281)

`make loadtest SCENARIO=<name> [MULT=1] [DURATION=...]` runs one scenario
(`loadtest/run.py` on the host, `loadtest/k6/main.js` in `lt-k6`). The target is always
this task's load-test stack. A run writes `loadtest/out/<scenario>-<time>/` (ignored by
git): `report.md` and `report.json` (the verdict), `k6-summary.json`, `context.json`
(`lscpu -e`, the cpusets and limits, the host's other containers with their CPU %),
`stats.jsonl` (`docker stats` every 10 s), `metrics.prom` (`/metrics` every 15 s),
`pg-stats.txt` (the top 20 statements of the run), `worker.log`, `app.log`, `k6.log`
and `data.json` (the ids k6 sampled; `loadtest/k6-data.sql`).
`make finish-task` removes `loadtest/out/` with the worktree, but first moves the controlled
runs (`bench-*` with their run manifest) and the lab's experiments (`lab-*` with a report) to
`~/.local/share/bss/loadtest/reports-<issue>/` (#954). A run of this target has no
manifest and is not kept.

| Scenario | What | Time |
|---|---|---|
| `smoke` | 1 VU, every request type once, all must pass; feed off | 1 min |
| `steady` | the 1x mix for 30 min, the feed at the peak hour's 70 records/s | 30 min |
| `stress` | 1x, 2x, 3x, 5x for 10 min each; the report names the first step and group that break a target (`first_break`) | 42 min |
| `soak` | 1x for 3 h; flags RSS growth > 20 % per container and any pool timeout | 3 h |
| `billing-night` | 20 % of the mix, the feed at the night's 8 records/s, one catch-up run of the first unbilled date through `POST /internal/v1/billingRun/catchUp`; measures the run, the API latency while it runs, and a `pg_dump -Fc` started 105 min after the run start | 2 h |
| `prod-shaped` | steady at today's production limits (app 0.5 CPU / 384m / 1 process / pool 10, worker 0.25 CPU, postgres 512m, `shared_buffers` 128MB); its numbers are the current ceiling, not a verdict | 30 min |

`LOADTEST_MAX_IN_FLIGHT` in the environment of `make loadtest` sets the app's
`BSS_MAX_IN_FLIGHT` (#341; empty = `DB_POOL_SIZE`).

**The mix at 1x** (operations per second; `MULT` scales every rate and the UI VUs; open
model, `constant-arrival-rate`):

| Group | Rate | Requests |
|---|---|---|
| `read` | 25/s | one customer, billing account, product, bucket (balance) or bill, by ids sampled from the dataset |
| `list` | 5/s (inside the read budget of 30/s) | the first page or a random offset up to 5000 of customers, billing accounts, products, bills; productUsage of a product |
| `write` | 5/s | 40 % top-up, 25 % payment, 20 % new subscriber (party, customer, postpaid account, number, order: 5 requests), 10 % plan change, 5 % termination. Changes and terminations are postpaid lines from disjoint pools, dated tomorrow noon |
| `ui` | 20 VUs `lt-op-NN` | the account card (the account, then its panels in parallel) or the accounts list, 5-15 s think time |
| `mcp` | 2/s | `get_*` tool calls through lt-mcp, spread over throwaway read-only static tokens: bss-mcp allows a principal 60 calls a minute, as in production, so the runner makes enough tokens to keep each under 40 (3 at 1x, 15 for stress) |
| `usage-post` | 5/s | `POST /productUsage` |
| `auth` | once per VU | the sign-in (`POST /internal/v1/session`) |

API VUs reuse 20 operator sessions created sequentially in setup; UI VUs sign in once
as `lt-op-NN`, staggered, with their own `X-Forwarded-For`. Cookies persist between
iterations. Signing in every API VU at once previously exhausted the app's memory
during password hashing. The load-test app
trusts that header (`APP_TRUST_FORWARDED=true`, as behind Caddy in production), so the
sign-in throttle of 20 a minute per address sees operators, not the one k6 container.

**Pass criteria** (k6 thresholds; a missed one makes k6 exit 99 and the run fail): per
group p95 < 1 s and p99 < 1.5 s; < 0.1 % failed requests overall and per group. The
runner adds: the feed lag (the age of the oldest unacknowledged stub record, from the
worker's `stub usage load:` lines) < 5 min, billing-night included (since #911 a run pauses
for the feed); billing-night: the run < 90 min; soak: no
container's memory grows more than 20 % from the first to the last tenth of the run, and
no pool timeout in the app log.

**The usage feed.** `LOADTEST_STUB_USAGE_RATE` (set by the runner) becomes the worker's
`BSS_STUB_USAGE_RATE`: the stub network produces records at that daily average with a
daily shape (70/s at 20:00, 8/s at 04:00 at 23/s), each for an MSISDN assigned that day,
and the worker's existing feed step stores them
(`app/integrations/network/usage_load.py`). It is refused unless `APP_ENV=test`. 1x is
the peak load, so the runner pins the generator to one hour of the shape
(`LOADTEST_STUB_USAGE_HOUR`, the worker's `BSS_STUB_USAGE_HOUR`): hour 20 (70/s) in
steady, stress, soak and prod-shaped, hour 4 (8/s) in billing-night, at any time of day.
The feed step takes batches of 500 until the feed is empty or 120 s have passed
([usage.md](decisions/usage.md#feed)).

**Credentials** come only from the environment: the operators' password from
`~/.config/bss/loadtest/operator-password` (`make loadtest-secret`), a fresh `/metrics`
token per run, and read-only MCP tokens created before k6 and revoked after it. None is
written to `loadtest/out/`; the runner checks the run's files for them and deletes any
file that holds one.

**`APP_ENV=test` inventory.** The worker clock override (`app/worker/runtime.py`) is
refused outside test; the runner unsets it, so billing uses the real clock. The new
usage generator checks test in `usage_load.py`, called by the adapter and worker
startup. Existing environment-sensitive request behavior is the non-Secure local HTTP
session cookie (`app/internal/users.py`) and permission for HTTP/private callback URLs
(`app/events/callbacks.py`, `LOCAL_ENVS`). No hub/callback operation is in this mix.
`app/internal/context.py` reports the environment as metadata. Thus test does not alter
the measured billing rules or TMF operations, but it does change cookie transport and
callback validation; a blanket claim of identical request behavior would be incorrect.

### Runbook

The agent runs all of it; long scenarios in the background.

1. `make loadtest-secret` (once) and `make loadtest-up`.
2. **Settle the dataset for today, once a day.** `make loadtest-restore NAME=seed100k`
   (about 30 min: the load, the migrations, `ANALYZE`), `make loadtest-up`, and wait until
   the worker has logged three `wake-up:` lines (`make loadtest-logs`). The dataset is
   days old: the first wake-up produces and attempts the missed prepaid renewals (2 h
   55 min after nine days, #340), the second evaluates the accounts that changed. Then
   stop lt-app, lt-worker and lt-mcp and `make loadtest-dump NAME=seed100k-settled-<date>`.
   The same happens again after every midnight (the unfunded renewals are attempted once
   a day, 81 min), so make the settled dump on the day of the runs and do not let a
   measured run cross 00:00.
3. `make loadtest-restore NAME=seed100k-settled-<date>` before every measured scenario:
   each one writes to the database. This restore takes about 5 min.
4. `make loadtest SCENARIO=smoke` must pass first: it proves every request type against
   the restored data.
5. `make loadtest SCENARIO=<name>` for steady, stress, soak, billing-night and
   prod-shaped, a restore before each. The runner recreates lt-app, lt-worker and lt-mcp
   with the scenario's settings and waits for the worker to settle before k6 starts: one
   finished wake-up, then a feed fetch that finds the feed less than 120 s behind (about
   70 s on a settled dump). For prod-shaped, run smoke first on the restored dump and do
   not restore in between: the settling then happens at the normal limits.
6. Billing-night catches up the dataset's first unbilled date (5 November on `seed100k`):
   one date, so one daily run of all 100k accounts. The worker does not bill that gap by
   itself, so the run starts only when k6 asks for it, 30 s into the scenario.
7. To prove the thresholds: `make loadtest SCENARIO=steady MULT=6 DURATION=3m` must fail
   with k6 exit 99. (At 20x k6 itself is killed at its 2g limit and writes no summary.)
8. Run nothing else on the machine during a measured run: a commit's test run uses every
   CPU. The report lists the other containers and their CPU at the start.

Dropped iterations also fail the k6 thresholds: latency alone does not prove that the
generator delivered the requested arrival rate. An interrupted k6 process without a
summary produces a failed report with missing groups, rather than a successful empty
report. Each ID pool is a separate `SharedArray`, so accessing one ID does not copy the
entire exported dataset into each VU.

What to watch while it runs: `make loadtest-ps` (health), `make loadtest-logs` (the app's
errors and the worker's `stub usage load:` lines), `tail -f loadtest/out/<run>/stats.jsonl`.
After it: `report.md`, then fill in [loadtest-results.md](loadtest-results.md).

## SQL plan sweep (#327)

Measured coverage, limitations and follow-up findings: [results](loadtest-plan-sweep.md).

`make loadtest-plan-sweep` collects application statement shapes from the full test
suite and runs `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` against the restored 100k
dataset. This complements k6: it includes SQL reached by the suite outside its HTTP mix.

1. `make up` builds the local development image.
2. `make loadtest-restore NAME=seed100k` restores, migrates and analyzes the task's own
   load-test database. Other tasks' databases are never used.
3. `make loadtest-plan-sweep` collects the full suite, exports server statistics, stops
   this task's load-test app/worker/MCP and measures on `lt-db` with four account profiles:
   median-id account, most lines, prepaid and postpaid.

Output is under `loadtest/out/plan-sweep-<UTC timestamp>/`: per-process attribution,
`shapes.json` (server query IDs, normalized shapes, calls, source lines and tests),
`report.json` (full plans and every profile's binding provenance/errors), and
`report.md` sorted by worst execution time. Fixture-only, utility and unattributed
server statements are retained separately with an exclusion reason. Query IDs from
cloned test databases are grouped by a literal-independent SQL fingerprint; query IDs
are not assumed stable across databases or PostgreSQL versions.

For iteration, `make loadtest-plan-sweep PHASE=collect` collects only, and
`make loadtest-plan-sweep PHASE=measure SWEEP=plan-sweep-<timestamp>` reuses the shapes.
`PHASE=export` rebuilds the shape export from the completed attribution and still-live
test-server statistics. Repeated measurement attempts archive the previous reports.
`PHASE=prepare` only resets statistics and creates the run directory; it prints the
instrumented `make test` command. The same capture variables can be passed to
`make commit` when its normal hook already selects the full suite (for example, a
Compose change): the hook's tests and selection remain unchanged. Export after that
hook finishes, then measure. This records the exact committed snapshot without an
extra full-suite run solely for attribution.
A collection run increases the test server's statistics capacity to avoid eviction;
ordinary tests use its default 10k slots. A report with evictions or coverage below
90% fails the command. Failed/unsupported shapes remain **unbound**, with the error;
partial failures of the four account profiles remain visible and are not hidden.
The coverage report separately counts all-four-profile and partial-profile successes.
Nullable values stay nullable; the binder does not invent a foreign key for a NULL.
The JSON separately counts shapes using typed UUID proxies from a sampled account when
a feature table is empty or its target cannot be resolved. Those plans cover empty/
missing-row paths, not performance with a populated feature table. Every such parameter
is marked in its binding provenance; this limitation is separate from successful SQL
execution coverage. Relation-size estimates are included for interpreting sparse data.
Run-ID samples prefer the latest daily run, honoring an explicit prepaid-command kind,
so daily bookkeeping is exercised with a daily run rather than a command run's ID.

Flags: a sequential scan of a relation with over 10k estimated rows, execution over
5 ms on per-request/account paths (conservative default), over 100 ms on recognized
once-per-tick/run functions, or a row estimate off by more than 100x. Inspect both
the flag and the plan: an unfiltered bulk operation can legitimately scan a large table.
Estimate comparisons skip unexecuted or partially consumed nodes (for example an
index scan stopped by `LIMIT`); blocking sorts/hash builds still consume and check
their full inputs. The excerpt records whether an estimate comparison is meaningful.
Known findings are marked `known (#310)` or `known (#311)`; the sweep fixes no queries.

Every analyzed statement runs in its own transaction and is rolled back. Sequence
values are restored after the offline sweep, because PostgreSQL sequences do not roll
back with a transaction. Session-lock and external-effect functions are unbound.
Sequence restoration is verified, with a database-identity-bound recovery journal if
the process is interrupted. The account count is checked before and after measurement.
Statement and lock timeouts bound each attempt. No constraint/trigger is disabled,
and a failed INSERT is never counted as a successful analyzed write. These repeated,
mostly warm-cache plans are diagnostic timings, not concurrent-load capacity results.
Deferred constraint triggers that fire only at commit are outside a rolled-back
statement's execution time; these plans do not replace commit-time or end-to-end tests.

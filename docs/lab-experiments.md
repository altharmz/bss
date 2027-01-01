# Lab experiments (#780, #782, #783, #784, #790, #806, #824, #825)

How the experiments are run and judged: [lab.md](lab.md#experiments). Each run's full
report is `loadtest/out/lab-<name>-<time>/` (`report.md`, `report.json`, k6's CSV and log,
the reconciliations, the samples) on the workstation, not committed; copies of the runs
below are in `~/projects/bss-agents/worker1/state/issue780-experiments/` on the
workstation. This page keeps the numbers. Run date: 19 December 2026.

**Where the numbers come from.** The k3d lab (one server and three agents, 20 GB for
Docker) on a laptop CPU (AMD Ryzen 5 PRO 4650U, 6 cores / 12 threads) in WSL2; k6 pinned
to CPUs 8-9 (K-16), the cluster's containers not pinned. The bss image
`sha256:a79d82f94fe7` (built from `76fcaf8b`; nothing under `app/` changed since), the
manifests of this branch (api 2 to 5 pods, `max_connections` 150, the api's CPU limit 2).
The dataset: `seed100k` (100,000 billing accounts, last billed on 4 November), settled
for the day once (the worker's first wake-up, 2 h 55 min) and dumped with `make lab-dump`
as `seed100k-lab-settled-20261219`; each worker experiment starts from a restore of that
dump, pod-kill and drain run on the database the failover left. The steady mix at 1x is
#281's peak (about 48 requests a second here); the targets are #281's: p95 below 1 s,
p99 below 1.5 s, errors below 0.1 % per endpoint group, in every 5-minute normal phase.

## Summary

| Experiment | Verdict | Failure window | Recovery |
|---|---|---|---|
| `pod-kill` (1x) | pass | 2,797 requests in 60 s, none failed | the replacement Ready 15.5 s after the kill |
| `drain` (1x) | pass | 2,946 requests in 60 s, none failed | the drain took 24.3 s; every evicted pod (2 api, 1 worker) running on the other agents after 34.5 s |
| `worker-baseline` (0.2x) | pass | the catch-up of 5 November, 100,000 accounts in 48.5 min (52 min from the request); 30,085 requests, 1 failed (a 502); no account billed twice | the run completed, attempt 1 |
| `worker-failover` (0.2x) | pass | the lock holder killed at 10,087 accounts; 19,358 requests, none failed; no account billed twice | the standby held the lock 13.7 s after the kill, the run completed (attempt 2, 100,000 ok) and its digest equals the baseline's |
| `autoscale` (stress) | pass | none (a ceiling to find): 1x within the targets; 2x 0.24 % errors (p99 875 ms); 3x 5 %; 5x 28 % | 2 to 4 pods in the first step, 5 in the second, never above 5; back at 2 5 min 20 s after the load; at most 116 client connections of the 147 |

Every normal phase met the targets, and `make reconcile` after each run found what it
found before: every check passes but `line_tax`, the 526 legacy refund lines of #797.

### pod-kill

`lab-pod-kill-20261219T230737`. Three api pods were serving when
`api-7f8b7786c6-gqfk9` (on agent 2) was deleted with no grace period; its replacement
was Ready on the same agent 15.5 s later. Through the failure window p95 was 117 ms and
p99 227 ms (worst group: write, p99 292 ms), against 104 and 175 ms in the 5 minutes
before. The autoscaler then added a fourth pod (CPU above 70 % of the request at 1x).

### drain

`lab-drain-20261219T232643`. Agent 2 held two api pods and a worker (no database, no
mcp). `kubectl drain` took 24.3 s: the disruption budgets let one api pod go at a time,
each after its replacement was Ready. No request failed; p99 rose from 189 to 408 ms
in the failure window (worst group: write, 568 ms) and was back at 185 ms after. The
replacements went to agents 0 and 1 (the topology spread leaves the cordoned node out),
and the node was uncordoned at the end.

### worker-baseline and worker-failover

`lab-worker-baseline-20261219T204315` and `lab-worker-failover-20261219T220554`, each
from a restore of the settled dump. The operator's catch-up of 5 November was requested
after the normal phase and started at a later wake-up of the worker, 3 min after the
request. In the failover the lock holder
`worker-5b9fdfc44d-nphnj` was deleted with no grace period when 10,087 of 100,000
accounts were done; `worker-5b9fdfc44d-sd4xc`, the standby, held the billing lock 13.7 s
later, resumed the run as attempt 2 and completed it 33 min after the kill. No account
has two outcomes or two bills of one period, and the digest of the 5 November run
(1,353 charges, 1,061 bills, 100,000 outcomes) is the baseline's, md5 for md5. The 1x
trial of the baseline (below) gave the same digest too.

### autoscale

`lab-autoscale-20261219T234552`. k6's stress scenario (1x, 2x, 3x, 5x of the mix, 4
minutes each) from the minimum, 2 api pods; the autoscaler's samples every 15 to 20 s:

| Step (4 min) | Requests | Failed | p95 ms | p99 ms | api pods (autoscaler CPU) |
|---|---|---|---|---|---|
| 1x | 11,435 | 0 | 115 | 197 | 2, then 4 after about a minute (114 to 125 % of the request) |
| 2x | 21,101 | 50 (0.24 %) | 459 | 875 | 4, then 5 about 1.5 min into the step (up to 150 %) |
| 3x | 30,515 | 1,512 (5.0 %) | 997 | 1,787 | 5 (about 170 %) |
| 5x | 42,979 | 12,099 (28 %) | 1,312 | 2,206 | 5 (about 185 %) |

The steps are cut in 4-minute buckets from the end of k6's setup, so they are
approximate; the failures are the api's 503s from its in-flight bound. 1x meets every
target. 2x misses only the error target (0.24 % against 0.1 %; p99 875 ms), with the
autoscaler at 4 pods for its first 1.5 minutes and the worker's midnight wake-up
(00:00 MSK, 21:00 UTC) running in it; 3x and 5x break the latency targets too. Under
Docker Compose on 4 CPUs (#281) 2x met every target and `read` broke at 3x. The database held at most 116 client connections, within
the budget of 147 (132 for 5 api pods with a rollout's sixth). After the load the
autoscaler waited its 5-minute window and went from 5 to 2 pods at once.

## What the first runs found

Short trial runs (`PHASE_SECONDS=30` and `60`) before the measured ones:

- **A new api pod was throttled into 503s.** In the first drain, 8 of 3,339 requests in
  the failure window failed with 503, all on the pod that replaced an evicted one. With
  a CPU limit of 1 for its two processes, the pod spent its first minute throttled
  (389 of 600 CFS periods), took 20 s from start to serving and answered its first
  requests in 1 to 2.5 s: more than 10 requests per process were in flight, and the
  app's overload bound (`BSS_MAX_IN_FLIGHT`, the pool size, #341) answered the rest with
  503 at once. The api's CPU limit is now 2, one per process (the request stays 500m);
  the replacement then served from its first second (its first requests mostly within
  250 ms).
- **A short stall can still trip the bound.** The second drain (after the limit change)
  had 4 failed requests of 3,362: every api pod slowed to 1 to 1.6 s for about two
  seconds at the moment the second evicted pod stopped and its replacement started, and
  the bound answered 4 requests with 503. The third drain, with the database logging lock
  waits over 200 ms and statements over 400 ms, had no failed request and logged neither
  in its failure window; the cause of the stall was not found in the trials.
- **The first seconds of load.** Every run's first seconds after k6's setup give some
  503s while the pools open their connections; they fall in the warm-up minute, which no
  phase counts.
- **The daily run under the 1x peak.** The first `worker-baseline`
  (`lab-worker-baseline-20261219T191421`, at 1x) billed correctly (100,000 ok, no account
  billed twice, the same digest as the measured runs) but failed its normal phases: the
  run took 59 min, the api answered 154 requests with 503 from its in-flight bound during
  it and 101 in the 5 minutes before it (just after the restore, with cold caches), and
  write p99 was 1.9 s in the 5 minutes after it, while the worker went on with the day's
  prepaid commands. The worker experiments therefore ran at #281's billing-night share,
  0.2x (K-16 in [platform.md](decisions/platform.md)), until #806
  ([below](#the-1x-peak-during-the-daily-run-806)).
- **Billing after a restore.** The worker's first wake-up after `make lab-restore
  NAME=seed100k` renews the prepaid periods missed since 4 November, about 2 h 55 min on
  the lab, and a catch-up waits behind it. The worker experiments therefore start from a
  settled dump of the day (`make lab-dump`) and wait for the worker's first whole
  wake-up.

## The parallel billing run (#782)

Run on 20 December 2026 with the manifests and image of #782 (the bss image
`sha256:f5eb53fe7704`, built from `f0d222ae` with the #782 changes uncommitted; the lab
as above, `max_connections` 160). Copies of the reports are in
`~/projects/bss-agents/worker1/state/issue782-experiments/` on the workstation.

### billing-scale

`lab-billing-scale-20261220T021247` (`make lab-experiment NAME=billing-scale`): for each
worker count, a restore of `seed100k-lab-settled-20261219`, the coordinator plus count - 1
billing workers, the worker's first wake-up, then the operator's catch-up of 5 November
with no k6 load, timed on the database's clock from the run's start to its close.

| Workers | Billing workers | Run | Accounts a second | Speed-up | Attempt | Reconcile | Digest |
|---|---|---|---|---|---|---|---|
| 1 (the coordinator alone, as under Compose) | 0 | 1,750 s (29.2 min) | 57.1 | 1.00 | 1 | pass | the reference |
| 2 | 1 | 990 s (16.5 min) | 101.0 | 1.77 | 1 | pass | equal |
| 4 | 3 | 668 s (11.1 min) | 149.7 | 2.62 | 1 | pass | equal |

Every run billed 100,000 accounts, all ok, attempt 1. `make reconcile` before and after
each run gave what it gives on `seed100k`: every check passes but `line_tax` (526
violations, #797, the same before and after), and the digest of 5 November at 2 and 4
workers equals the 1-worker run's. The 1-worker run is faster than #780's
`worker-baseline` (48.5 min) because no k6 load ran beside it. Preliminary: one run per
count on a laptop where the database, the workers and the cluster share 6 cores, so
the speed-up flattens as the database and the drainers compete for them; where the
ceiling is on real nodes is for the review at 100k (#793).

### worker-coordinator-failover

`lab-worker-coordinator-failover-20261220T041703`, from a restore of the settled dump,
with one billing worker and k6's steady mix at 0.2x, the digest compared with the
1-worker run of `billing-scale` (`EXPECT=`). The coordinator `worker-7dc456d874-zf8wl`
(the lock holder) was deleted with no grace period when 10,331 of 100,000 accounts were
done. Until `worker-7dc456d874-dh82s`, the standby, held the billing lock 13.1 s later,
the billing worker went on draining the queue: 530 accounts billed with no coordinator.
The standby took the run over (attempt 2) and completed it 1,316 s after its start:
100,000 ok, 0 failed, no account with two outcomes or two bills of one period. Every
phase passed: no failed request in the 5 minutes before (3,362 requests), the failure
window (11,566 requests in 17 min) or the 5 minutes after (3,322); `make reconcile`
after it finds only `line_tax` (526, as before), and the digest of 5 November equals
the uninterrupted run's.

**Found on the way.** `make lab-experiment ... EXPECT=<report>` handed `EXPECT` to the
inner `make reconcile` through the environment and `MAKEFLAGS`, so the reconciliation
before the experiment read it too and failed on the host path (two aborted attempts,
stopped before their catch-up). The harness now names `EXPECT=` on the inner command
line every time (`test_only_the_after_run_is_given_the_expected_digest`).

## The parallel full prepaid review (#783)

Run on 20 December 2026 with the manifests and image of #783 (the bss image
`sha256:ba7c0cdc68de`, built from `368ce594` with the #783 changes uncommitted; the lab as
above). Copies of the reports are in
`~/projects/bss-agents/worker1/state/issue783-experiments/` on the workstation.

### review-scale

`lab-review-scale-20261220T073657` (`make lab-experiment NAME=review-scale`): for each
worker count, a restore of `seed100k-lab-settled-20261219` with the worker held at 0,
count - 1 billing workers Ready, then the worker, whose first wake-up is the full review of
20 December (the dump's sweep is older), with no k6 load. The times are the wake-up's own
step durations.

| Workers | Billing workers | Lifecycle | Entitlements | Lifecycle accounts (coordinator / billing workers) | Speed-up | Wake-up | Reconcile | Digest |
|---|---|---|---|---|---|---|---|---|
| 1 (the coordinator alone, as under Compose) | 0 | 113.3 s | 1.0 s | 2,284 / 0 | 1.00 | 229 s | pass | the reference |
| 2 | 1 | 77.5 s | 1.1 s | 1,266 / 1,018 | 1.46 | 193 s | pass | equal |
| 4 | 3 | 58.2 s | 1.1 s | 571 / 1,713 | 1.93 | 183 s | pass | equal |

The lifecycle pass found 2,284 of the ~70,000 prepaid accounts (2,610 lifecycle attempts,
mostly deactivations); the entitlement pass found none on that date. The review digest
(`loadtest/review-digest.sql`) is equal at every count: 80,365 prepaid products, 2,610
attempts, 69,882 zero-balance dates, no hub events. The date's messages are reported,
not compared (1,498, 1,463 and 1,197): they come from the wake-up's later prepaid-command
step, whose 60 s budget (#340) cuts the renewals it tries by the wall clock; every one of
the three runs spent its budget (65-66 s). `make reconcile` before and after each review
finds only `line_tax` (526, #797), unchanged. A first run an hour earlier
(`lab-review-scale-20261220T065426`) gave 136.3 s, 75.4 s and 54.3 s for the lifecycle
pass with the same products, attempts and zero-balance dates; its verdict was FAIL
because it still compared the messages, which led to the rule above. One run per count on
the laptop of the billing measurement, so the speed-up flattens for the same reason.

## KEDA autoscaling of the billing-worker pool (#784)

Run on 20 December 2026 with the manifests of #784 and the image of #783 (the bss image
`sha256:ba7c0cdc68de`; nothing under `app/` changed in #784), KEDA 2.21.2 installed by
`make lab-autoscaling`, the ScaledObject of `deploy/k8s/autoscaling/` (0 to 4 billing
workers, 1,000 billing or 250 review accounts per worker, fallback 2 after 3 failed polls,
cooldown 300 s). Copies of the reports are in
`~/projects/bss-agents/worker1/state/issue784-experiments/` on the workstation.

### billing-autoscale

`lab-billing-autoscale-20261220T112926` (`make lab-experiment NAME=billing-autoscale`):
a restore of `seed100k-lab-settled-20261219`, then the phases of
[lab.md](lab.md#experiments) on the catch-up of 5 November (100,000 accounts), no k6
load. Verdict: **pass**, every criterion of every phase.

| Phase | Measured |
|---|---|
| the worker's first wake-up | its full prepaid review queued 2,282 lifecycle accounts: KEDA scaled the pool from 0 to 4 on `bss_review_accounts_due` and back to 0 5 min 25 s after the queue emptied (cooldown and stabilization, 300 s each) |
| normal operation | 0 billing workers and no account due in every sample of 2 minutes |
| scale-out from 0 | the first billing worker Ready 35.5 s after the catch-up's request, 4 after 65.1 s (the metric's 30 s scrape and cache, KEDA's 15 s poll, the pod's start) |
| the coordinator killed | killed with 1 of 4 billing workers Ready and 1,409 accounts done; the standby held the billing lock 24.0 s later and took the run over (attempt 2) while the pool kept billing |
| scale-in with claimed accounts | the maximum cut to 1 at 20,584 accounts: each of the 4 billing workers had an open transaction; the 3 terminated logged the signal, finished the account in hand, logged their share and were gone 6.8 s later (grace 60 s) |
| the metric missing, then stale | Prometheus stopped with 4 billing workers: the fallback active after 55.7 s; Prometheus restarted without the api's target: its last sample stayed visible to a plain query for 295.6 s (36 probes older than 90 s, every one refused by the triggers' guard), the fallback active again 21.8 s after the sample turned stale and through the 12 probes with no sample; 4 billing workers in every sample of the phase; the fallback ended 29.2 s after the ServiceMonitor came back |
| recovery | the run completed in 976 s (attempt 2, 100,000 ok, 0 failed), no account with two outcomes or two bills of one period, the queue empty; the pool back at 0 347 s after the run's end; the slowest account logged 1.001 s |
| reconciliation | `make reconcile` before and after: only `line_tax` (526, #797), unchanged; the date's digest equals the single-process run of #782 (`lab-billing-scale-20261220T021247`, 1 worker) |

The billing workers' logged shares (4,233, 4,545 and 4,014 for the terminated ones,
17,085, 15,226 and 19,965 for the others, 18,364 for the coordinator that took over) do not
add up to 100,000: the killed coordinator logs nothing, and the last billing worker's
final line went with its pod when the pool went to 0. The run's outcomes are the count.

Two earlier runs the same morning found harness faults, not scaling faults; both billed
every account once and had the uninterrupted digest. `lab-billing-autoscale-20261220T095225`
lost one terminated billing worker's last log lines (it was deleted between two reads;
the harness now reads each pod's log over and over while it stops), and
`lab-billing-autoscale-20261220T103804` judged the stale-metric window from Prometheus's
restart, when the restarted Prometheus still answers with a sample younger than 90 s, a
valid value, so the fallback rightly ended for a while; the criterion now starts when the
sample turns stale and allows the 3 failed polls (60 s). Their slowest accounts were
0.685 s and 1.551 s; the grace period (60 s) is set against the slowest of the three
(`POOL_SLOWEST_ACCOUNT` 1.6 s, plus `lock_timeout` 30 s). The run time (976 s here, 779 s
and 880 s before) is not a throughput figure: the coordinator kill, the scale-in to 1 and
the metric loss each take billing workers away for a while (`billing-scale` measures
throughput).

Grafana's billing pool dashboard shows the pool's replicas, KEDA's desired count and both
queues over the run.

## Worker memory per pod (#683)

### worker-memory

`lab-worker-memory-20261221T001859` (`make lab-experiment NAME=worker-memory
VARIANTS=default,trim`, `seed100k-lab-settled-20261219`, 3 billing workers held, 30 minutes
of steady wake-ups, no load). RSS in MiB from each worker's own report, the series the
memory dashboard draws per pod:

| Variant | Pod | Review peak / end | Run peak / end | Steady peak / end |
|---|---|---|---|---|
| default (`WORKER_MALLOC_TRIM=false`) | coordinator (the lock holder) | 269.6 / 142.9 | 154.4 / 153.4 | 302.3 / 245.6 |
| default | standby | 114.3 / 114.3 | 114.3 / 114.3 | 114.3 / 114.3 |
| default | 3 billing workers | 114.1 to 114.5 | 116.0 to 116.1 | 116.0 to 116.1 |
| trim (`WORKER_MALLOC_TRIM=true`) | coordinator (the lock holder) | 265.1 / 146.3 | 135.7 / 135.7 | 267.6 / 201.5 |
| trim | standby | 112.7 / 112.7 | 112.7 / 112.7 | 112.7 / 112.7 |
| trim | 3 billing workers | 114.2 / 112.8 to 112.9 | 115.0 to 115.4 | 114.2 to 114.4 |

- **The billing workers stay at about 115 MiB** through the full review and the daily run
  (they drain one account per transaction and hold nothing between them), with or without
  the trim: their 512Mi limit has four times that.
- **The coordinator is where the memory goes**: its steady wake-ups after the run (the
  renewals, the lifecycle and the notifications of the restored dump's gap) peaked at
  302 MiB without the trim and 268 MiB with it, and ended at 246 against 202 MiB. The
  review took 253 s and 239 s, the run 713 s and 708 s: no cost.
- The standby (no lock, no work) stays at its start-up size.
- As the Compose soak found ([loadtest-results.md](loadtest-results.md#worker-memory-683)),
  the trim is kept on, and the coordinator's peaks need more than production's 256m.

## The reliability experiments (#790)

Run on 22 December 2026 with `make lab-experiments DATASET=100k DATE=2026-12-20`: each
experiment from `make lab-bench-prepare`'s controlled state (Argo CD pinned to
`d32e94fc`, the same start state `ed73e5f55373ea03` for every copy of
`seed100k-lab-settled-20261219`), the bss image `sha256:b319d9e0f6db` (built from
`e2c46b53`: the 503 `databaseUnavailable` and the pool's `reconnect_timeout`), the api
held at 5 pods, k6's steady mix at 1x, 5-minute normal phases. The suite's summary is
`loadtest/out/lab-experiments-20261222T130257/suite.json`; node-stop ran again in
`lab-experiments-20261222T191345` (pinned to `7997e1d2`) after the first suite found no
agent to stop.

| Experiment | Verdict | Failure window | Recovery |
|---|---|---|---|
| `pod-kill` | pass | 2,882 requests in 60 s, none failed | the replacement Ready 26.1 s after the kill |
| `drain` | pass | 3,042 requests in 60 s, none failed | the drain took 29.2 s; both evicted api pods running on the other agents after 44.4 s |
| `rollout` | **fail** | 5,631 requests in 118 s; 98 (mcp apart) answered 503 by the in-flight bound of the new pods in 10 s at the end, when the last old pods left | synced in 31.2 s; every bss pod on the new digest after 118.5 s |
| `rollback` | pass | 9,640 requests in 198 s, none failed (mcp apart); the broken release's api pod never Ready, never an endpoint | the failure detected 117.8 s after the sync (the pod created after 27.1 s, its first failed probe after 31.1 s); Argo CD's rollback to history entry 29; every bss pod on the release of git 80.1 s later |
| `node-stop` | **fail** | 17,557 requests in 395 s; of the 822 failed (mcp apart) 700 started before the node's pods left the endpoints (504 and 502 from Traefik, no answer), 13 had no answer (a keep-alive connection through the stopped node), and 109 were answered 503 by the bound of the 3 surviving api pods about 135 s after the stop | the node NotReady after 52.1 s, its api and web pods out of the endpoints after 55.4 s; every pod of it replaced on the other agents after 394.8 s (the 300 s toleration), with no step of ours |
| `db-failover` | pass | 3,082 requests in 71 s; 768 failed, every one a 503 (`databaseUnavailable`) | the replica promoted and Ready 22.5 s after the primary's deletion; no api pod went unready (the failover was shorter than the readiness probe's 3 failures) and none restarted; the digest unchanged |
| `db-outage` | pass | 5,806 requests in 153 s; 4,566 failed, every one a 503; no app session in `pg_stat_activity` in 39 samples of the 120 s cut; every api pod unready 28.4 s after the cut began | 109 app sessions terminated; every api pod Ready 15.8 s after the policy came back, the billing lock held again after 23.5 s; no liveness restart; the digest unchanged |

Every normal phase before and after met #281's targets (0 failed requests in each), and
`make reconcile` after each run found what it found before: every check passes but
`line_tax` (526, #797). mcp is judged apart in the failure windows: its pod is replaced
on any rollout (`Recreate`, one ReadWriteOnce volume), so its requests fail until the new
one is up (125 of 196 in rollout, 150 of 323 in rollback).

**What the runs found and changed.**

- **A request without its database answered 500.** The api now answers 503
  `databaseUnavailable` with `Retry-After` for a pool timeout or a lost connection
  ([infra.md](decisions/infra.md#database-unavailable-503-2026-12-22-790)): db-failover
  and db-outage count every failed request as a 503.
- **The api came back 40 s after the database.** psycopg_pool backs off a failed connect
  up to 64 s and starts no other attempt meanwhile; the pool's `reconnect_timeout` is now
  `DB_CONNECT_TIMEOUT`, and db-outage's api was Ready 15.8 s after the cut
  ([infra.md](decisions/infra.md#db-connection-pool)).
- **Argo CD synced the broken release again 30 s after the rollback**, and its selfHeal
  removed db-failover's second instance: a pause made right after the previous
  experiment's resume raced the root's sync. Each experiment now waits until no
  Application syncs automatically or runs an operation.
- **The harness's own sync reset the api from 5 pods to 1** (an operation without the
  Application's `RespectIgnoreDifferences`).
- **The 1x phases met the billing work.** A fresh copy's first wake-up reviews the
  prepaid accounts with the billing pool; the first suite's drain measured under it (5 %
  errors, p95 2.9 s) and the api started at 2 pods (the autoscaler took 80 s to scale
  out). The 1x experiments now wait for that review and hold the api at 5 pods
  ([platform.md](decisions/platform.md#k-16-k6-outside-the-cluster), #790).
- **node-stop found no agent** in the first suite: the database's primary (moved by
  db-failover), mcp and Prometheus held one each. Prometheus's agent may be stopped now.

**Left open here**: rollout and node-stop lost requests to the api's in-flight bound, on
new pods at the rollout's end and on the surviving pods about 135 s after the node stops;
both pass since [#825](#rollout-and-node-stop-825). A rerun of rollout with the api's
`minReadySeconds: 30` lost 108 requests, but its normal phase before failed too (the
workstation was loaded), so it proved nothing and was not kept. The suite's billing
experiments (worker-baseline, worker-failover, billing-autoscale) did not run under
measurement mode: a copy's first wake-up on the day after the dump works through about
100,000 prepaid commands for almost two hours, and worker-baseline's catch-up then did not
start within 600 s. Both are settled in [#824](#the-billing-experiments-under-measurement-mode-824)
below: the start state is a template settled on the date, and the catch-up could not start
under the pinned clock at all.

Grafana: the suite's `suite.json` keeps, for each experiment, links to the API,
PostgreSQL and billing pool dashboards over its window (no captures were taken).

## The billing experiments under measurement mode (#824)

Run on 25 December 2026 with `make lab-experiments DATASET=100k DATE=2026-12-20` (the
suite's billing experiments: worker-baseline, worker-failover, billing-autoscale), each from
`make lab-bench-prepare SETTLED=1`'s controlled state: Argo CD pinned to `14d1ff26`, the bss
image `sha256:b4a899a1b13c` (built from `0b77e03e`), the same start state
`b6f4efe448ccbcfd` (11,726,702 rows in 114 tables) for every copy of the settled template
`bench_100k_20261220`. The suite's summary is
`loadtest/out/lab-experiments-20261225T092246/suite.json`; copies of every #824 run
(the settles, the failed runs and these) are in
`~/projects/bss-agents/worker2/state/issue824/runs/` on the workstation. Decisions:
[platform.md](decisions/platform.md#k-17-controlled-measurements), "Implementation (#824)".

**The settle** (`bench-lab-100k-20261225T062250`, `settle-worker.log`): 6,621 s, three whole
wake-ups of the lock holder on the date. The first 5,280 s (prepaid commands 4,448 s, every
account's renewal in one pass under the pinned clock; notifications 698 s; dunning 43 s);
the second reviewed 68,752 accounts in 1,137 s (lifecycle 331 s, entitlements 359 s,
notifications 411 s); the third, quiet, 39.6 s, of which dunning 33.4 s (it was about 33 s on
every wake-up at 100k, settled or not, until #880). Copying the template then takes 21 s, and
each experiment's first wake-up ends within a minute of its start.

| Experiment | Verdict | Failure window | Recovery |
|---|---|---|---|
| `worker-baseline` (0.2x) | pass | the catch-up of 5 November started 36 s after the request; 100,000 accounts in 855.5 s; 9,565 requests, none failed; no account billed twice | the run completed, attempt 1, 100,000 ok |
| `worker-failover` (0.2x) | pass | the lock holder killed at 10,366 accounts; 10,212 requests, none failed; no account billed twice | the standby held the lock 18.6 s after the kill; the run completed in 1,103.4 s (attempt 2, 100,000 ok); its digest equals worker-baseline's |
| `billing-autoscale` (no k6) | pass | scale-out from 0 (the first billing worker Ready 46.6 s after the request, then 4); the coordinator killed with 3 of 4 Ready at 2,453 accounts, the lock taken 11.5 s later; 3 of 4 billing workers scaled in with open transactions, each gone 5.0 to 6.1 s later (grace 60 s); Prometheus stopped: the fallback active after 50.2 s, the stale metric (37 probes, up to 298 s old) refused by the guard, never fewer than 4 workers | the run completed (attempt 2, 100,000 ok, 0 failed, none left in the queue), 1,049 s from the request to the end; the pool at 0 332 s later; slowest account 0.697 s; its digest equals worker-baseline's |

Reports: `lab-worker-baseline-20261225T111804`, `lab-worker-failover-20261225T115404`,
`lab-billing-autoscale-20261225T123337`. Every normal phase of the two k6 experiments was
within #281's targets with no failed request (the highest p95, writes during the failover's
window, 499 ms; p99 908 ms), and `make reconcile` passed before and after each.

What the runs before found, each fixed in #824 and recorded in the decisions:

- **The liveness probe killed the lock holder** in the date's notification pass (no
  heartbeat while it queued events, sent messages or read accounts), so the first settle
  looped for ever; the pass now beats ([notifications.md](decisions/notifications.md)).
- **The settle never ended** while its quiet wake-up counted dunning's 33 s; it counts the
  review passes now.
- **A stopped prepare or a release left the lab broken** (KEDA paused, the api at 0
  replicas, mcp crash-looping); both restore the workloads now.
- **WSL's DNS server stopped resolving `*.localhost`**; the lab scripts resolve them
  themselves (RFC 6761).
- **The catch-up could never start under the pinned clock**: the worker marked a request
  picked at its own time, days before the api's `requested_at`, which the table's check
  refuses on every wake-up (`lab-worker-baseline-20261225T081851`,
  `timeout-worker-7d48f6696d-l5sb4.log`; #790's 600 s timeout had this cause too). And
  k6's payments, stamped on the system clock, made the worker decide a short renewal twice
  at one instant, which failed the whole wake-up ("funding decision mismatch").

**Left open here, done in #880** (26 December 2026). The report above gives the run's own
duration as 0.0 s: `run_times` read `finished_at - started_at`, which the worker writes on
its pinned clock (the 1,049 s are from the harness's events). The harness times the run
itself now. `billing-autoscale` again from the same settled state (start state
`b6f4efe448ccbcfd`, `lab-billing-autoscale-20261226T072426`): the run took 863.7 s from the
request and 773.6 s from its start (attempt 2, 100,000 ok, none billed twice, the pool at 0
346.8 s after the run). That run's verdict is **FAIL**, for two reasons that are not the
billing's: all four billing workers became Ready within the 4 s before the coordinator was
killed, so it was not killed "while the pool was scaling out"
([#894](https://github.com/altharmz/bss/issues/894), since fixed: the kill now comes when the
pool asks for more workers than are Ready); and its `EXPECT=` named a file outside
the checkout, which the reconciliation's container cannot see, so `make reconcile` wrote no
report. Run again by hand on the same database after the release, with the file inside, it
passed with worker-baseline's digest. Copies: `~/projects/bss-agents/worker1/state/issue880/`.

**It passes with #894's fix** (31 December 2026, `lab-billing-autoscale-20261231T093548`,
revision `01e4032e`, start state `b6f4efe448ccbcfd`, the workstation idle by #862's validity
rule). Every criterion of every phase holds:

- scale-out from 0: the first billing worker Ready after 42.3 s, all 4 after 45.5 s;
- the coordinator killed with 0 of 4 billing workers Ready, the lock taken 17.8 s later;
- 3 of 4 billing workers scaled in with open transactions, each gone within 5.3 s (grace 60 s);
- Prometheus stopped: the fallback active after 125.5 s, the stale metric (38 probes, up to
  296 s old) refused by the guard, never fewer than 4 workers;
- the run completed in 655.2 s from the request (attempt 2, 100,000 ok, none billed twice), the
  pool at 0 341.5 s later, and its digest equals that of the uninterrupted run before it
  (`lab-worker-baseline-20261231T090457`, pass).

Copies: `~/.local/share/bss/loadtest/reports-862/`.

The dunning pass's 33 s on every wake-up at 100k are gone too: 28 to 29 s before and 0.13 to
0.17 s after on the load-test stack
([loadtest-results.md](loadtest-results.md#the-idle-dunning-pass-880)); the lab's bss image
is still the one built before it.

## rollout and node-stop (#825)

The two experiments #790 left failing, run again on 25 and 26 December 2026 with `make
lab-experiments DATASET=100k DATE=2026-12-20`, each from a copy of the settled template
(start state `b6f4efe448ccbcfd`). Decisions:
[platform.md](decisions/platform.md#k-16-k6-outside-the-cluster), "Implementation (#825)",
and [infra.md](decisions/infra.md#warm-start-2026-12-25-825). "Before" is the bss image
`sha256:b4a899a1b13c` and the manifests of `1fcc57f2`; "after" is `sha256:8d530c5ec229`,
built from `29aa02e5`, whose manifests Argo CD was pinned to.

| Experiment | Verdict | Failure window | Recovery |
|---|---|---|---|
| `rollout`, before, the minimum held | pass | 7,435 requests in 134 s, none failed | synced in 37 s; every bss pod on the new digest after 134 s |
| `rollout`, after | pass | 8,764 requests in 157 s, none failed | synced in 44 s; every bss pod on the new digest after 157 s |
| `node-stop`, before | **fail**, no report | 503s from the 3 surviving api pods 66 to 115 s after the stop, again after 210 s and from 310 s | every pod replaced after 412 s |
| `node-stop`, after | pass | 12,086 requests in 240 s; of the 827 failed (mcp apart) 816 started before the node's pods left the endpoints and 11 had no answer (a connection through the stopped node); no 503 | the node NotReady and its api pods out of the endpoints after 62.6 s; every pod replaced after 92.6 s |

mcp is judged apart, as in #790.

**What made the rollout lose requests.** Its own sync put the autoscaler's minimum of git
back, so the api went through it with 4 pods, not the 5 the experiment holds
(`samples.jsonl` of #790's run), and cold pods met the peak when the last old ones left.
The minimum held was enough for a pass (`lab-rollout-20261225T225656`).

**What a cold process builds.** Measured on one process of the image: the first request
took 0.9 s (FastAPI builds the routes of the included routers when a request first tries
to match them; the second took 11 ms), and the first write of each API parsed its TMF
spec, 2 to 500 ms each, 3 s for all 22; ten threads that needed the same eight specs
parsed 14 files, not 8. Both now happen before the process takes a request.

**What that did not change.** The new pods of the rollout still answered some requests in up
to 4.0 s (4.5 s before). The first seconds of k6's load, on api pods that had served
nothing, still met the bound: 16 requests refused, 57 before (one run each, outside the
measured phases). What is left is not the size of the pool: a process with all 10
connections open from the start answered a burst no faster than one that opens them on
demand, so the pool still starts at 1. A new connection costs about 30 ms, and the first
queries on it 30 to 50 ms more; the pods start together, on one 12-thread machine that
also runs the database and k6.

**What made node-stop lose requests.** Sampled every second (`pg_stat_activity`,
`pg_blocking_pids`, every pod's log; `lab-node-stop-20261225T220249`), the standby worker
held the billing lock 26 s after the stop, and no api request waited for a lock of the
stopped worker. The 3 api pods left refused requests whenever the machine was busy: 60
requests in flight are all that 3 pods admit, 100 with 5. The sampling added load of its
own; #790's run had none and lost 109. The run has no report: the stopped node did not
start again within 600 s, because the host was out of inotify instances
([Troubleshooting](lab.md#troubleshooting)).

**The window of node-stop is at least 240 s.** The first run with the 10 s toleration
(`lab-node-stop-20261226T022032`) replaced every pod after 88 s and answered no request with
503, but failed the normal phase after: a client's keep-alive connection through the
stopped node hangs for k6's 60 s, and the last such request ended 187 s after the stop,
where the 395 s window of #790 had covered them. The harness now waits for them and judges
the whole window: an answered error after the pods left the endpoints still fails it (since #930 but for
Traefik's 502 or 504 within 3 s).

The run after passed (`lab-node-stop-20261226T024720`), the rollout's is
`lab-rollout-20261226T013239`. Copies of the reports are in
`~/projects/bss-agents/worker1/state/issue825-experiments/` on the workstation.

**For both node-stop runs with the toleration**, cert-manager, Grafana, kube-state-metrics and the
Prometheus operator were scaled to 0 once Argo CD was paused, to leave the stopped node
inotify instances to start with; Argo CD put them back.

## The final validation (#793)

1 January 2027, the whole suite on a fresh cluster at `fbc8d575`, `make lab-experiments
DATASET=100k DATE=2026-12-20 DUMP=seed100k-settled-20261220`: eight of nine pass. `node-stop` fails
one criterion, by one request (#930), and met two other faults on the way: its preparation (#929)
and the host's inotify limit. The reports are in
[review/data/final-validation-100k](review/data/final-validation-100k/suite.md), the account in
[the review, section 14](review/architecture-performance-100k.md#14-validation).

On 1 January 2027 `node-stop` ran again at 100k for #929 (`3b49f93d`) and passed under the same
criterion: no error was answered after the pods left the endpoints. Traefik's delay was then
measured (at most 2.2 s in 40 changes) and the criterion allows it 3 s (#930,
[platform.md](decisions/platform.md)). Judged again from their saved requests, both runs pass.

## The 1x peak during the daily run (#806)

27 December 2026, k6 at 1x during the catch-up of 5 November (100,000 accounts), KEDA's pool
of up to 4 billing workers beside the coordinator, the api held at 5 pods. Every run starts
from `make lab-bench-prepare DATASET=100k DATE=2026-12-20` (start state `b6f4efe448ccbcfd`,
bss image `sha256:ec50ea69d05e`); between the two limits only the database's CPU limit
(with the LimitRange and quota that follow it) differs.

| Run | Database's CPU limit | Windows' own CPUs, a minute | Verdict | During the daily run |
|---|---|---|---|---|
| `lab-worker-baseline-20261227T132604` | 2 | 0.8 to 7.7 | **fail**, no report | 503s in bursts; the kubelet restarted the database 23 min into the run |
| `lab-worker-baseline-20261227T154004` | 2 | 0.5 to 5.0 | **fail**, no report | the same, 32 min into the run |
| `lab-worker-baseline-20261227T140928` | 4 | 1.3 to 2.7 | pass | 1,069 s from the request; none of 59,591 requests failed; write p99 827 ms |
| `lab-worker-failover-20261227T145932` | 4 | 1.2 to 5.1 | pass by the criteria of the time, **fail** by today's | 135 of 13,251 requests (1.0 %) failed before the kill, p99 3.0 s; after the takeover within the targets |
| `lab-worker-failover-20261227T164108` | 4 | 0.4 to 1.4 | **pass** | 769.5 s from the request; no request failed in any phase; write p99 314 ms before the kill, 323 ms after the takeover; the lock taken 10.5 s after the kill |

Both failovers' digests equal the baseline's, and no account was billed twice.

**What answers 503 is an api whose database has no CPU left.** Sampled every 2 s, a stalled
5-second bucket of the first run had about 19 database sessions with no wait event (on a CPU
or waiting for one), 21 idle in a transaction and 5 waiting for the lock manager's lightweight
lock; a calm one had 4, 3 and none. Each holds a pooled connection, so the api's processes
reached their in-flight bound. It was not the disk: in the stalls less WAL was written than
in calm seconds and few sessions waited for I/O.

**The limit takes the headroom, and a burst on the host does the rest.** At 2 CPUs the
database was throttled in about every CFS period while the pool billed, but the 503s came in
bursts, most of them while Windows was busy. In five quiet minutes of the first run (13:52 to
13:57) none of 16,723 requests failed, with write p99 at 1,246 ms, close to the 1,500 ms
target. At 4 CPUs the database uses about 3 and is throttled in 3 to 11 % of the periods.

**The harness passed a run that missed the targets.** The first failover's 1 % before the
kill was in no phase. `worker-baseline` and the failovers now judge the daily run itself by
the targets, but for the takeover, and the repeated failover passed by that rule.

**The 101 failures before the run in #780's trial had another cause**: the autoscaler was
still going from 3 to 5 api pods, and the last of them fell in the minute it got there. The
api is now held at 5.

**Limits.** One passing run of each experiment. The peak during the daily run holds on this
one 12-thread machine only while the host is otherwise idle: the lab then uses about 10 of
its CPUs, and with Windows at 4 to 5 the targets were missed at a limit of 4 too. There is
no run at 2 CPUs on an idle host. Copies of the reports, the database's wait samples and the
host's load are in `~/projects/bss-agents/worker2/state/issue806/` on the workstation.

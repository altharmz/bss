# Lab experiments (#780, #782)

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
  prepaid commands. The worker experiments therefore run at #281's billing-night share,
  0.2x (K-16 in [platform.md](decisions/platform.md)); the 1x peak during the daily run is
  #806.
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

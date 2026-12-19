# Lab experiments (#780)

How the experiments are run and judged: [lab.md](lab.md#experiments). Each run's full
report is `loadtest/out/lab-<name>-<time>/` (`report.md`, `report.json`, k6's CSV and log,
the reconciliations, the samples) on the workstation, not committed; copies of the runs
below are in `~/projects/bss-agents/worker1/state/issue780-experiments/` on the
workstation. This page keeps the numbers. Run date: 19 December 2026.

**Where the numbers come from.** The k3d lab (one server and three agents) on a laptop
CPU (AMD Ryzen 5 PRO 4650U, 6 cores / 12 threads) in WSL2, the cluster on the CPUs k6
does not use; k6 on CPUs 8-9 (K-16). The bss image `sha256:a79d82f94fe7` (built from
`76fcaf8b`; no change under `app/` since), the dataset `seed100k` (100,000 billing
accounts, last billed on 4 November). The steady mix at 1x is the #281 load-test peak
(about 56 requests a second); the targets are #281's: p95 below 1 s, p99 below 1.5 s,
errors below 0.1 % per endpoint group.

## Summary

RESULTS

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
- **Billing after a restore.** The worker's first wake-up after `make lab-restore
  NAME=seed100k` renews the prepaid periods missed since 4 November, about 2.5 hours on
  the lab, and a catch-up waits behind it. The worker experiments therefore start from a
  settled dump of the day (`make lab-dump`) and wait for the worker's first whole
  wake-up.

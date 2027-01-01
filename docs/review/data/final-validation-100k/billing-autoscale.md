# lab experiment billing-autoscale (2027-01-01T02:43:36+00:00)

Verdict: **PASS**. billing-autoscale: every criterion of every phase passed.

| Environment | |
|---|---|
| revision | fbc8d5751c51c113c1de77b0d928a5003eeafd16 |
| images | bss sha256:3b95119a6c1e, bss-web sha256:3dce07f33638, built from fbc8d5751c51 |
| manifests_sha256 | 0440acdb0ee8119f |
| dataset | latest daily run 2026-11-04, billing accounts 100000 |
| load | none (no k6) |
| k6_cpuset | 8-9 |

## normal operation: pass

| Fact | Value |
|---|---|
| the review scaled the pool out | no (it ended before KEDA saw it) |

| Criterion | Result |
|---|---|
| watched for the whole idle period | pass |
| no accounts due | pass |
| 0 billing workers | pass |

## scale-out from 0: pass

| Fact | Value |
|---|---|
| first billing worker Ready after the catch-up (s) | 28.4 |
| 4 billing workers Ready after the catch-up (s) | 28.4 |

| Criterion | Result |
|---|---|
| scaled out from 0 | pass |
| reached the maximum of 4 | pass |

## scale-in with claimed accounts: pass

| Fact | Value |
|---|---|
| billing workers before | 4 |
| terminated | billing-worker-c6dd5d8c5-2h6mz, billing-worker-c6dd5d8c5-67gxd, billing-worker-c6dd5d8c5-r4h4t |
| open transactions just before (per pod) | {'billing-worker-c6dd5d8c5-msfnx': 1, 'billing-worker-c6dd5d8c5-67gxd': 1, 'billing-worker-c6dd5d8c5-r4h4t': 1, 'billing-worker-c6dd5d8c5-2h6mz': 1} |
| stopped after (s) | {'billing-worker-c6dd5d8c5-2h6mz': 4.2, 'billing-worker-c6dd5d8c5-67gxd': 4.2, 'billing-worker-c6dd5d8c5-r4h4t': 4.2} |
| grace period (s) | 60 |
| logged the signal, then its share of the run | {'billing-worker-c6dd5d8c5-2h6mz': True, 'billing-worker-c6dd5d8c5-67gxd': True, 'billing-worker-c6dd5d8c5-r4h4t': True} |

| Criterion | Result |
|---|---|
| terminated billing workers had open transactions | pass |
| every terminated billing worker finished its account and stopped | pass |
| every one stopped within its grace period | pass |

## metric missing, then stale: pass

| Fact | Value |
|---|---|
| billing workers when Prometheus stopped | 4 |
| fallback active after Prometheus stopped (s) | 106.7 |
| fewest billing workers in the whole phase | 4 |
| fewest billing workers while falling back | 4 |
| stale probes (plain query older than 90 s, guarded query empty) | 38 |
| oldest stale sample seen (s) | 296.2 |
| fallback active after the metric went stale (s) | 25.3 |
| probes with the metric removed | 12 |
| fallback ended after the ServiceMonitor came back (s) | 71.0 |

| Criterion | Result |
|---|---|
| the fallback became active | pass |
| the fallback held at least 2 billing workers | pass |
| the pool was never scaled in during the metric loss | pass |
| the stale metric was seen and refused by the guard | pass |
| the fallback followed the stale metric within 60 s and held | pass |
| the metric removed was seen | pass |
| the fallback held while the metric was removed | pass |

## coordinator killed during scaling: pass

| Fact | Value |
|---|---|
| killed | worker-8bdcbfd78-h5kpn |
| billing workers Ready when killed | 0 of 4 |
| accounts done just after the kill | 518 |
| new lock holder | worker-8bdcbfd78-5t9kf |
| lock taken after (s) | 16.3 |

| Criterion | Result |
|---|---|
| killed while the pool was scaling out | pass |
| another worker holds the lock within one wake-up | pass |
| the run continued after the takeover | pass |

## recovery: pass

| Fact | Value |
|---|---|
| run took (s) | 695.5 |
| run took from its start (s) | 671.4 |
| status | completed |
| attempt | 2 |
| accounts ok | 100000 |
| members | 100000 |
| accounts with two outcomes | 0 |
| accounts with two bills of one period | 0 |
| accounts left in the queue | 0 |
| pool at 0 after the run and the metric were done (s) | 316.9 |
| cleanly observed cooldown (the metric back before the run ended) | True |
| accounts per drainer | ['this billing worker 5051 (attempt 1)', 'this billing worker 4990 (attempt 1)', 'this billing worker 5043 (attempt 1)', 'this billing worker 15455 (attempt 2)', 'this billing worker 21479 (attempt 2)', 'this billing worker 15888 (attempt 2)', 'this billing worker 15919 (attempt 2)', 'the coordinator 15657 (attempt 2)'] |
| slowest account (s) | 1.46 |
| grace period (s) | 60 |

| Criterion | Result |
|---|---|
| the run completed | pass |
| every account billed, none abandoned | pass |
| no account billed twice | pass |
| the pool back at 0 after the cooldown | pass |
| the grace period exceeds the slowest account plus lock_timeout | pass |

## reconciliation: pass

| Fact | Value |
|---|---|
| before | passed |
| after | passed |
| expected digest | loadtest/out/lab-worker-baseline-20270101T044008/reconcile-after.json |

| Criterion | Result |
|---|---|
| usage_charges passes | pass |
| balance_ledger passes | pass |
| bill_totals passes | pass |
| line_tax passes | pass |
| allocations passes | pass |
| bill_states passes | pass |
| billing_outcomes passes | pass |
| funding_holds passes | pass |
| digest equals the uninterrupted run's | pass |

## Events

| Time | Event |
|---|---|
| 2027-01-01T02:43:36+00:00 | no restore: the database as it is (the controlled start state) |
| 2027-01-01T02:43:39+00:00 | the worker has ended its first wake-up |
| 2027-01-01T02:44:13+00:00 | make reconcile (before): passed |
| 2027-01-01T02:44:13+00:00 | normal: the pool at 0, nothing due |
| 2027-01-01T02:46:13+00:00 | normal: watched for 120 s |
| 2027-01-01T02:46:20+00:00 | 1 throwaway operators created |
| 2027-01-01T02:46:46+00:00 | scale-out: catch-up of 2026-11-05 requested (100000 members) |
| 2027-01-01T02:46:56+00:00 | coordinator: worker-8bdcbfd78-h5kpn killed, the pool scaling out |
| 2027-01-01T02:46:57+00:00 | coordinator: 0 of 4 billing workers Ready just after the kill |
| 2027-01-01T02:47:13+00:00 | coordinator: worker-8bdcbfd78-5t9kf holds the billing lock |
| 2027-01-01T02:47:14+00:00 | scale-out: the first billing worker Ready |
| 2027-01-01T02:47:14+00:00 | scale-out: 4 billing workers Ready |
| 2027-01-01T02:49:32+00:00 | scale-in: maximum 1 with 4 billing workers, 20436 accounts done, open transactions {'billing-worker-c6dd5d8c5-msfnx': 1, 'billing-worker-c6dd5d8c5-67gxd': 1, 'billing-worker-c6dd5d8c5-r4h4t': 1, 'billing-worker-c6dd5d8c5-2h6mz': 1} |
| 2027-01-01T02:49:36+00:00 | scale-in: billing-worker-c6dd5d8c5-2h6mz, billing-worker-c6dd5d8c5-67gxd, billing-worker-c6dd5d8c5-r4h4t stopped |
| 2027-01-01T02:49:38+00:00 | scale-in: the maximum back at 4 (from git) |
| 2027-01-01T02:49:38+00:00 | metric: Prometheus stopped |
| 2027-01-01T02:50:14+00:00 | metric: Prometheus running again without the api's ServiceMonitor |
| 2027-01-01T02:55:29+00:00 | metric: 46 probes saw the stale sample, 12 none |
| 2027-01-01T02:55:31+00:00 | metric: the api's ServiceMonitor applied again |
| 2027-01-01T02:56:42+00:00 | metric: back, the fallback ended |
| 2027-01-01T02:57:57+00:00 | run of 2026-11-05 completed at 2027-01-01T02:57:56+00:00: attempt 2, 100000 ok, 0 failed |
| 2027-01-01T03:03:13+00:00 | recovery: the pool is back at 0 |
| 2027-01-01T03:03:52+00:00 | make reconcile (after): passed |

## The pool

Grafana, the billing pool dashboard over the run: <https://grafana.lab.localhost:8443/d/bss-lab-billing?from=1798771416523&to=1798772602378>

| Time | Replicas | Ready | HPA desired | Active | Fallback | Max | Billing due | Review due |
|---|---|---|---|---|---|---|---|---|
| 2027-01-01T02:43:37+00:00 | 0 | 0 | 0 | False | False | 4 | 0 | 0 |
| 2027-01-01T02:44:11+00:00 | 0 | 0 | 0 | False | False | 4 | 0 | 0 |
| 2027-01-01T02:44:43+00:00 | 0 | 0 | 0 | False | False | 4 | 0 | 0 |
| 2027-01-01T02:45:15+00:00 | 0 | 0 | 0 | False | False | 4 | 0 | 0 |
| 2027-01-01T02:45:47+00:00 | 0 | 0 | 0 | False | False | 4 | 0 | 0 |
| 2027-01-01T02:46:18+00:00 | 0 | 0 | 0 | False | False | 4 | 0 | 0 |
| 2027-01-01T02:46:51+00:00 | 0 | 0 | 0 | False | False | 4 | 99657 | 0 |
| 2027-01-01T02:47:26+00:00 | 4 | 4 | 4 | True | False | 4 | 97149 | 0 |
| 2027-01-01T02:48:02+00:00 | 4 | 4 | 4 | True | False | 4 | 91953 | 0 |
| 2027-01-01T02:48:38+00:00 | 4 | 4 | 4 | True | False | 4 | 86802 | 0 |
| 2027-01-01T02:49:15+00:00 | 4 | 4 | 4 | True | False | 4 | 81658 | 0 |
| 2027-01-01T02:49:50+00:00 | 4 | 1 | 4 | True | False | 4 | 78150 | 0 |
| 2027-01-01T02:50:28+00:00 | 4 | 4 | 4 | True | False | 4 | 72651 | 0 |
| 2027-01-01T02:51:06+00:00 | 4 | 4 | 4 | True | False | 4 | 66518 | 0 |
| 2027-01-01T02:51:43+00:00 | 4 | 4 | 4 | True | True | 4 | 60495 | 0 |
| 2027-01-01T02:52:20+00:00 | 4 | 4 | 4 | True | True | 4 | 54299 | 0 |
| 2027-01-01T02:52:57+00:00 | 4 | 4 | 4 | True | True | 4 | 48509 | 0 |
| 2027-01-01T02:53:34+00:00 | 4 | 4 | 4 | True | True | 4 | 42436 | 0 |
| 2027-01-01T02:54:10+00:00 | 4 | 4 | 4 | True | True | 4 | 36646 | 0 |
| 2027-01-01T02:54:48+00:00 | 4 | 4 | 4 | True | True | 4 | 30450 | 0 |
| 2027-01-01T02:55:25+00:00 | 4 | 4 | 4 | True | True | 4 | 24458 | 0 |
| 2027-01-01T02:56:01+00:00 | 4 | 4 | 4 | True | True | 4 | 18684 | 0 |
| 2027-01-01T02:56:37+00:00 | 4 | 4 | 4 | True | False | 4 | 12532 | 0 |
| 2027-01-01T02:57:14+00:00 | 4 | 4 | 4 | True | False | 4 | 6608 | 0 |
| 2027-01-01T02:57:50+00:00 | 4 | 4 | 4 | True | False | 4 | 424 | 0 |
| 2027-01-01T02:58:20+00:00 | 4 | 4 | 4 | True | False | 4 | 0 | 0 |
| 2027-01-01T02:58:55+00:00 | 4 | 4 | 4 | False | False | 4 | 0 | 0 |
| 2027-01-01T02:59:31+00:00 | 4 | 4 | 4 | False | False | 4 | 0 | 0 |
| 2027-01-01T03:00:06+00:00 | 4 | 4 | 4 | False | False | 4 | 0 | 0 |
| 2027-01-01T03:00:41+00:00 | 4 | 4 | 4 | False | False | 4 | 0 | 0 |
| 2027-01-01T03:01:16+00:00 | 4 | 4 | 4 | False | False | 4 | 0 | 0 |
| 2027-01-01T03:01:51+00:00 | 4 | 4 | 4 | False | False | 4 | 0 | 0 |
| 2027-01-01T03:02:26+00:00 | 4 | 4 | 4 | False | False | 4 | 0 | 0 |
| 2027-01-01T03:03:01+00:00 | 4 | 4 | 4 | False | False | 4 | 0 | 0 |

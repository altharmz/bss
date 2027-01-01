# lab experiment worker-baseline (2027-01-01T01:40:08+00:00)

Verdict: **PASS**. worker-baseline: every criterion of every phase passed.

| Environment | |
|---|---|
| revision | fbc8d5751c51c113c1de77b0d928a5003eeafd16 |
| images | bss sha256:3b95119a6c1e, bss-web sha256:3dce07f33638, built from fbc8d5751c51 |
| manifests_sha256 | 17fddff86c529676 |
| dataset | latest daily run 2026-11-04, billing accounts 100000 |
| load | k6 steady 1x (loadtest/k6/main.js) through the ingress, one client address |
| k6_cpuset | 8-9 |

## normal (before): pass

2027-01-01T01:45:31+00:00 to 2027-01-01T01:50:31+00:00 (300 s): 16902 requests, 0 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 7501 | 0 | 0.000% | 46.6 | 62.2 |
| list | 1500 | 0 | 0.000% | 83.9 | 105.7 |
| write | 2717 | 0 | 0.000% | 134.7 | 175.7 |
| ui | 3084 | 0 | 0.000% | 65.4 | 86.2 |
| mcp | 600 | 0 | 0.000% | 55.6 | 76.3 |
| usage-post | 1500 | 0 | 0.000% | 50.1 | 63.1 |

| Criterion | Result |
|---|---|
| requests measured | pass |
| read: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| list: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| write: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| ui: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| mcp: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| usage-post: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |

## daily run: pass

2027-01-01T01:50:55+00:00 to 2027-01-01T02:02:54+00:00 (719 s): 40140 requests, 0 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 17967 | 0 | 0.000% | 86.7 | 131.0 |
| list | 3593 | 0 | 0.000% | 143.2 | 208.0 |
| write | 6495 | 0 | 0.000% | 218.2 | 304.2 |
| ui | 7054 | 0 | 0.000% | 127.1 | 182.5 |
| mcp | 1438 | 0 | 0.000% | 108.6 | 147.2 |
| usage-post | 3593 | 0 | 0.000% | 103.9 | 148.9 |

| Criterion | Result |
|---|---|
| requests measured | pass |
| read: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| list: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| write: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| ui: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| mcp: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| usage-post: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |

## failure window: pass

2027-01-01T01:50:32+00:00 to 2027-01-01T02:02:54+00:00 (742 s): 41447 requests, 0 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 18546 | 0 | 0.000% | 86.1 | 129.9 |
| list | 3709 | 0 | 0.000% | 142.5 | 203.8 |
| write | 6705 | 0 | 0.000% | 216.3 | 300.4 |
| ui | 7294 | 0 | 0.000% | 125.9 | 181.7 |
| mcp | 1484 | 0 | 0.000% | 106.4 | 147.2 |
| usage-post | 3709 | 0 | 0.000% | 103.6 | 148.0 |

| Criterion | Result |
|---|---|
| no account billed twice | pass |

## recovery: pass

| Fact | Value |
|---|---|
| run date | 2026-11-05 |
| members | 100000 |
| run took (s) | 741.9 |
| status | completed |
| attempt | 1 |
| accounts ok | 100000 |
| accounts failed | 0 |
| accounts with two outcomes | 0 |
| accounts with two bills of one period | 0 |

| Criterion | Result |
|---|---|
| the run completed | pass |

## normal (after): pass

2027-01-01T02:02:55+00:00 to 2027-01-01T02:07:55+00:00 (300 s): 16690 requests, 0 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 7501 | 0 | 0.000% | 45.6 | 61.6 |
| list | 1500 | 0 | 0.000% | 79.9 | 95.6 |
| write | 2708 | 0 | 0.000% | 124.7 | 160.4 |
| ui | 2881 | 0 | 0.000% | 63.0 | 81.0 |
| mcp | 600 | 0 | 0.000% | 54.5 | 72.5 |
| usage-post | 1500 | 0 | 0.000% | 50.8 | 61.1 |

| Criterion | Result |
|---|---|
| requests measured | pass |
| read: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| list: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| write: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| ui: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| mcp: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| usage-post: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |

## reconciliation: pass

| Fact | Value |
|---|---|
| before | passed |
| after | passed |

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

## Events

| Time | Event |
|---|---|
| 2027-01-01T01:40:11+00:00 | the billing worker has ended a wake-up (settled after the restore) |
| 2027-01-01T01:40:43+00:00 | make reconcile (before): passed |
| 2027-01-01T01:41:00+00:00 | api held at its autoscaler's maximum, 5 pods (the 1x peak's size) |
| 2027-01-01T01:43:17+00:00 | 21 throwaway operators created |
| 2027-01-01T01:43:24+00:00 | k6 steady started (image ghcr.io/grafana/k6:1.3.0, cpuset 8-9) |
| 2027-01-01T01:44:31+00:00 | k6 setup done (operators signed in) |
| 2027-01-01T01:50:31+00:00 | normal operation measured (before) |
| 2027-01-01T01:50:32+00:00 | catch-up of 2026-11-05 requested |
| 2027-01-01T01:50:55+00:00 | run of 2026-11-05 started: 100000 members |
| 2027-01-01T02:02:54+00:00 | run of 2026-11-05 completed: attempt 1, 100000 ok, 0 failed |
| 2027-01-01T02:07:55+00:00 | normal operation measured (after) |
| 2027-01-01T02:07:56+00:00 | k6 stopped |
| 2027-01-01T02:07:57+00:00 | the api's autoscaler minimum back at 2 |
| 2027-01-01T02:09:45+00:00 | make reconcile (after): passed |

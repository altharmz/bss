# lab experiment worker-failover (2027-01-01T02:11:48+00:00)

Verdict: **PASS**. worker-failover: every criterion of every phase passed.

| Environment | |
|---|---|
| revision | fbc8d5751c51c113c1de77b0d928a5003eeafd16 |
| images | bss sha256:3b95119a6c1e, bss-web sha256:3dce07f33638, built from fbc8d5751c51 |
| manifests_sha256 | 17fddff86c529676 |
| dataset | latest daily run 2026-11-04, billing accounts 100000 |
| load | k6 steady 1x (loadtest/k6/main.js) through the ingress, one client address |
| k6_cpuset | 8-9 |

## normal (before): pass

2027-01-01T02:17:08+00:00 to 2027-01-01T02:22:08+00:00 (300 s): 16733 requests, 0 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 7500 | 0 | 0.000% | 44.7 | 59.7 |
| list | 1500 | 0 | 0.000% | 75.8 | 92.8 |
| write | 2789 | 0 | 0.000% | 129.3 | 173.9 |
| ui | 2844 | 0 | 0.000% | 63.1 | 78.8 |
| mcp | 600 | 0 | 0.000% | 48.0 | 58.8 |
| usage-post | 1500 | 0 | 0.000% | 47.1 | 63.1 |

| Criterion | Result |
|---|---|
| requests measured | pass |
| read: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| list: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| write: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| ui: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| mcp: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| usage-post: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |

## daily run (before the kill): pass

2027-01-01T02:22:32+00:00 to 2027-01-01T02:24:15+00:00 (103 s): 5695 requests, 0 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 2579 | 0 | 0.000% | 103.8 | 168.7 |
| list | 515 | 0 | 0.000% | 193.6 | 299.2 |
| write | 961 | 0 | 0.000% | 230.1 | 327.6 |
| ui | 919 | 0 | 0.000% | 140.7 | 183.9 |
| mcp | 206 | 0 | 0.000% | 141.8 | 184.9 |
| usage-post | 515 | 0 | 0.000% | 112.2 | 134.6 |

| Criterion | Result |
|---|---|
| requests measured | pass |
| read: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| list: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| write: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| ui: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| mcp: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| usage-post: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |

## daily run (after the takeover): pass

2027-01-01T02:24:34+00:00 to 2027-01-01T02:34:36+00:00 (603 s): 33924 requests, 0 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 15072 | 0 | 0.000% | 87.4 | 130.8 |
| list | 3014 | 0 | 0.000% | 144.9 | 186.9 |
| write | 5537 | 0 | 0.000% | 221.9 | 297.6 |
| ui | 6081 | 0 | 0.000% | 121.7 | 173.8 |
| mcp | 1206 | 0 | 0.000% | 107.6 | 153.1 |
| usage-post | 3014 | 0 | 0.000% | 102.3 | 143.2 |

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

2027-01-01T02:24:15+00:00 to 2027-01-01T02:34:36+00:00 (621 s): 34890 requests, 0 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 15535 | 0 | 0.000% | 88.7 | 132.3 |
| list | 3107 | 0 | 0.000% | 146.8 | 196.4 |
| write | 5673 | 0 | 0.000% | 223.4 | 301.1 |
| ui | 6225 | 0 | 0.000% | 122.9 | 175.0 |
| mcp | 1243 | 0 | 0.000% | 108.5 | 160.0 |
| usage-post | 3107 | 0 | 0.000% | 103.3 | 143.2 |

| Criterion | Result |
|---|---|
| no account billed twice | pass |

## recovery: pass

| Fact | Value |
|---|---|
| run date | 2026-11-05 |
| members | 100000 |
| killed | worker-8bdcbfd78-5wqmh |
| accounts done at the kill | 10795 |
| new lock holder | worker-8bdcbfd78-kngtm |
| lock taken after (s) | 18.5 |
| run took (s) | 746.9 |
| status | completed |
| attempt | 2 |
| accounts ok | 100000 |
| accounts failed | 0 |
| accounts with two outcomes | 0 |
| accounts with two bills of one period | 0 |

| Criterion | Result |
|---|---|
| another worker holds the lock within one wake-up | pass |
| the run completed | pass |
| the run was taken over | pass |

## normal (after): pass

2027-01-01T02:34:37+00:00 to 2027-01-01T02:39:37+00:00 (300 s): 16703 requests, 0 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 7500 | 0 | 0.000% | 48.7 | 68.2 |
| list | 1500 | 0 | 0.000% | 83.7 | 103.6 |
| write | 2655 | 0 | 0.000% | 137.4 | 182.5 |
| ui | 2948 | 0 | 0.000% | 65.3 | 85.6 |
| mcp | 600 | 0 | 0.000% | 57.4 | 67.7 |
| usage-post | 1500 | 0 | 0.000% | 53.5 | 71.1 |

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
| 2027-01-01T02:11:51+00:00 | the billing worker has ended a wake-up (settled after the restore) |
| 2027-01-01T02:12:21+00:00 | make reconcile (before): passed |
| 2027-01-01T02:12:38+00:00 | api held at its autoscaler's maximum, 5 pods (the 1x peak's size) |
| 2027-01-01T02:14:54+00:00 | 21 throwaway operators created |
| 2027-01-01T02:15:01+00:00 | k6 steady started (image ghcr.io/grafana/k6:1.3.0, cpuset 8-9) |
| 2027-01-01T02:16:08+00:00 | k6 setup done (operators signed in) |
| 2027-01-01T02:22:08+00:00 | normal operation measured (before) |
| 2027-01-01T02:22:09+00:00 | catch-up of 2026-11-05 requested |
| 2027-01-01T02:22:32+00:00 | run of 2026-11-05 started: 100000 members |
| 2027-01-01T02:24:15+00:00 | worker-failover: worker-8bdcbfd78-5wqmh (the lock holder) killed at 10795 accounts |
| 2027-01-01T02:24:34+00:00 | worker-failover: worker-8bdcbfd78-kngtm holds the billing lock |
| 2027-01-01T02:34:36+00:00 | run of 2026-11-05 completed: attempt 2, 100000 ok, 0 failed |
| 2027-01-01T02:39:37+00:00 | normal operation measured (after) |
| 2027-01-01T02:39:39+00:00 | k6 stopped |
| 2027-01-01T02:39:39+00:00 | the api's autoscaler minimum back at 2 |
| 2027-01-01T02:41:31+00:00 | make reconcile (after): passed |

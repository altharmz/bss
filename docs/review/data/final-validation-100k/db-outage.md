# lab experiment db-outage (2027-01-01T01:18:29+00:00)

Verdict: **PASS**. db-outage: every criterion of every phase passed.

| Environment | |
|---|---|
| revision | fbc8d5751c51c113c1de77b0d928a5003eeafd16 |
| images | bss sha256:3b95119a6c1e, bss-web sha256:3dce07f33638, built from fbc8d5751c51 |
| manifests_sha256 | 17fddff86c529676 |
| dataset | latest daily run 2026-11-04, billing accounts 100000 |
| load | k6 steady 1x (loadtest/k6/main.js) through the ingress, one client address |
| k6_cpuset | 8-9 |

## normal (before): pass

2027-01-01T01:23:46+00:00 to 2027-01-01T01:28:46+00:00 (300 s): 16875 requests, 0 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 7500 | 0 | 0.000% | 44.0 | 59.8 |
| list | 1500 | 0 | 0.000% | 82.8 | 100.3 |
| write | 2756 | 0 | 0.000% | 124.4 | 174.1 |
| ui | 3019 | 0 | 0.000% | 61.2 | 81.1 |
| mcp | 600 | 0 | 0.000% | 51.1 | 67.7 |
| usage-post | 1500 | 0 | 0.000% | 47.1 | 63.4 |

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

2027-01-01T01:28:47+00:00 to 2027-01-01T01:31:14+00:00 (147 s): 6744 requests, 5317 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 3669 | 3170 | 86.400% | 315.1 | 10010.8 |
| list | 732 | 632 | 86.339% | 10008.0 | 10012.2 |
| write | 818 | 635 | 77.628% | 450.3 | 10014.5 |
| ui | 502 | 245 | 48.805% | 244.2 | 10006.9 |
| mcp | 289 | 0 | 0.000% | 10015.7 | 10022.3 |
| usage-post | 734 | 635 | 86.512% | 180.7 | 10013.0 |

| Fact | Value |
|---|---|
| failed requests by status | {'503': 5317} |
| mcp (judged apart): requests, failed | 289, 0 |

| Criterion | Result |
|---|---|
| no app session in pg_stat_activity during the cut | pass |
| every api pod unready during the cut | pass |
| every failed request answered 503 (mcp apart) | pass |

## recovery: pass

| Fact | Value |
|---|---|
| port closed after (s) | 6.3 |
| app sessions terminated | 79 |
| cut (s) | 120 |
| samples during the cut | 44 |
| most app sessions during the cut | 0 |
| every api pod unready after the cut began (s) | 31.8 |
| api Ready after the cut ended (s) | 14.7 |
| the billing lock held again after the cut ended (s) | 18.6 |
| restarts | none |

| Criterion | Result |
|---|---|
| the api Ready within 30 s after the cut | pass |
| the worker holds the billing lock again | pass |
| no liveness restart, the workers retried without crashing | pass |

## normal (after): pass

2027-01-01T01:31:14+00:00 to 2027-01-01T01:36:14+00:00 (300 s): 16768 requests, 0 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 7501 | 0 | 0.000% | 47.5 | 65.6 |
| list | 1500 | 0 | 0.000% | 83.9 | 113.9 |
| write | 2709 | 0 | 0.000% | 128.6 | 167.6 |
| ui | 2958 | 0 | 0.000% | 67.0 | 91.7 |
| mcp | 600 | 0 | 0.000% | 56.2 | 82.6 |
| usage-post | 1500 | 0 | 0.000% | 52.8 | 71.4 |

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
| expected digest | loadtest/out/lab-db-outage-20270101T041829/reconcile-before.json |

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
| digest unchanged | pass |

## Events

| Time | Event |
|---|---|
| 2027-01-01T01:18:33+00:00 | the first wake-up's review done and the billing pool idle |
| 2027-01-01T01:19:05+00:00 | make reconcile (before): passed |
| 2027-01-01T01:19:17+00:00 | api held at its autoscaler's maximum, 5 pods (the 1x peak's size) |
| 2027-01-01T01:21:32+00:00 | 21 throwaway operators created |
| 2027-01-01T01:21:39+00:00 | k6 steady started (image ghcr.io/grafana/k6:1.3.0, cpuset 8-9) |
| 2027-01-01T01:22:46+00:00 | k6 setup done (operators signed in) |
| 2027-01-01T01:28:46+00:00 | normal operation measured (before) |
| 2027-01-01T01:28:47+00:00 | db-outage: the database's NetworkPolicy no longer admits the workloads |
| 2027-01-01T01:28:53+00:00 | db-outage: an api pod can no longer connect |
| 2027-01-01T01:28:54+00:00 | db-outage: 79 app sessions terminated |
| 2027-01-01T01:30:55+00:00 | db-outage: the policy restored after 120 s |
| 2027-01-01T01:31:14+00:00 | db-outage: recovered |
| 2027-01-01T01:36:14+00:00 | normal operation measured (after) |
| 2027-01-01T01:36:15+00:00 | k6 stopped |
| 2027-01-01T01:36:16+00:00 | the api's autoscaler minimum back at 2 |
| 2027-01-01T01:38:00+00:00 | make reconcile (after): passed |

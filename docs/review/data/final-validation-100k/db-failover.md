# lab experiment db-failover (2027-01-01T00:46:55+00:00)

Verdict: **PASS**. db-failover: every criterion of every phase passed.

| Environment | |
|---|---|
| revision | fbc8d5751c51c113c1de77b0d928a5003eeafd16 |
| images | bss sha256:3b95119a6c1e, bss-web sha256:3dce07f33638, built from fbc8d5751c51 |
| manifests_sha256 | 17fddff86c529676 |
| dataset | latest daily run 2026-11-04, billing accounts 100000 |
| load | k6 steady 1x (loadtest/k6/main.js) through the ingress, one client address |
| k6_cpuset | 8-9 |

## normal (before): pass

2027-01-01T01:03:15+00:00 to 2027-01-01T01:08:15+00:00 (300 s): 16762 requests, 0 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 7500 | 0 | 0.000% | 45.2 | 57.7 |
| list | 1500 | 0 | 0.000% | 78.3 | 100.5 |
| write | 2687 | 0 | 0.000% | 132.4 | 180.2 |
| ui | 2975 | 0 | 0.000% | 61.8 | 76.6 |
| mcp | 600 | 0 | 0.000% | 55.1 | 66.3 |
| usage-post | 1500 | 0 | 0.000% | 48.5 | 61.4 |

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

2027-01-01T01:08:16+00:00 to 2027-01-01T01:09:27+00:00 (71 s): 3685 requests, 903 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 1769 | 536 | 30.300% | 4219.1 | 10015.2 |
| list | 354 | 108 | 30.508% | 4929.5 | 10019.1 |
| write | 561 | 111 | 19.786% | 571.6 | 10012.5 |
| ui | 506 | 41 | 8.103% | 221.0 | 10007.7 |
| mcp | 141 | 0 | 0.000% | 406.5 | 10013.0 |
| usage-post | 354 | 107 | 30.226% | 2945.1 | 10020.2 |

| Fact | Value |
|---|---|
| failed requests by status | {'503': 903} |
| mcp (judged apart): requests, failed | 141, 0 |

| Criterion | Result |
|---|---|
| every failed request answered 503 (mcp apart) | pass |

## recovery: pass

| Fact | Value |
|---|---|
| old primary | bss-db-1 |
| new primary | bss-db-2 |
| new primary Ready after (s) | 23.0 |
| an api pod unready | False |
| api Ready after the new primary (s) | 0.0 |
| restarts | none |

| Criterion | Result |
|---|---|
| a replica promoted | pass |
| the api Ready within 30 s of the new primary | pass |
| no liveness restart | pass |

## normal (after): pass

2027-01-01T01:09:28+00:00 to 2027-01-01T01:14:28+00:00 (300 s): 16737 requests, 0 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 7500 | 0 | 0.000% | 46.2 | 61.6 |
| list | 1500 | 0 | 0.000% | 76.9 | 98.5 |
| write | 2696 | 0 | 0.000% | 136.5 | 174.8 |
| ui | 2941 | 0 | 0.000% | 62.8 | 79.7 |
| mcp | 600 | 0 | 0.000% | 61.0 | 82.5 |
| usage-post | 1500 | 0 | 0.000% | 49.7 | 65.6 |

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
| expected digest | loadtest/out/lab-db-failover-20270101T034655/reconcile-before.json |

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
| 2027-01-01T00:46:59+00:00 | the first wake-up's review done and the billing pool idle |
| 2027-01-01T00:47:30+00:00 | make reconcile (before): passed |
| 2027-01-01T00:47:47+00:00 | api held at its autoscaler's maximum, 5 pods (the 1x peak's size) |
| 2027-01-01T00:47:47+00:00 | db-failover: a second database instance requested |
| 2027-01-01T00:58:47+00:00 | db-failover: two instances Ready, the primary bss-db-1 |
| 2027-01-01T01:01:02+00:00 | 21 throwaway operators created |
| 2027-01-01T01:01:08+00:00 | k6 steady started (image ghcr.io/grafana/k6:1.3.0, cpuset 8-9) |
| 2027-01-01T01:02:15+00:00 | k6 setup done (operators signed in) |
| 2027-01-01T01:08:15+00:00 | normal operation measured (before) |
| 2027-01-01T01:08:16+00:00 | db-failover: the primary bss-db-1 deleted (grace period 0) |
| 2027-01-01T01:08:39+00:00 | db-failover: bss-db-2 is the primary and Ready |
| 2027-01-01T01:09:27+00:00 | db-failover: every api pod Ready |
| 2027-01-01T01:14:28+00:00 | normal operation measured (after) |
| 2027-01-01T01:14:29+00:00 | k6 stopped |
| 2027-01-01T01:14:35+00:00 | db-failover: back to 1 instance, the primary bss-db-2 |
| 2027-01-01T01:14:36+00:00 | the api's autoscaler minimum back at 2 |
| 2027-01-01T01:16:22+00:00 | make reconcile (after): passed |

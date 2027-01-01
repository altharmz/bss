# lab experiment rollback (2027-01-01T00:24:34+00:00)

Verdict: **PASS**. rollback: every criterion of every phase passed.

| Environment | |
|---|---|
| revision | fbc8d5751c51c113c1de77b0d928a5003eeafd16 |
| images | bss sha256:3b95119a6c1e, bss-web sha256:3dce07f33638, built from fbc8d5751c51 |
| manifests_sha256 | 17fddff86c529676 |
| dataset | latest daily run 2026-11-04, billing accounts 100000 |
| load | k6 steady 1x (loadtest/k6/main.js) through the ingress, one client address |
| k6_cpuset | 8-9 |

## normal (before): pass

2027-01-01T00:29:59+00:00 to 2027-01-01T00:34:59+00:00 (300 s): 16930 requests, 0 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 7499 | 0 | 0.000% | 45.1 | 62.3 |
| list | 1501 | 0 | 0.000% | 81.9 | 107.3 |
| write | 2826 | 0 | 0.000% | 124.8 | 163.5 |
| ui | 3004 | 0 | 0.000% | 61.7 | 81.5 |
| mcp | 600 | 0 | 0.000% | 52.0 | 73.2 |
| usage-post | 1500 | 0 | 0.000% | 50.5 | 62.5 |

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

2027-01-01T00:35:00+00:00 to 2027-01-01T00:38:02+00:00 (181 s): 10095 requests, 162 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 4532 | 0 | 0.000% | 72.7 | 119.4 |
| list | 907 | 0 | 0.000% | 123.7 | 162.2 |
| write | 1580 | 0 | 0.000% | 189.7 | 268.9 |
| ui | 1806 | 0 | 0.000% | 97.9 | 155.6 |
| mcp | 363 | 162 | 44.628% | 63.6 | 87.4 |
| usage-post | 907 | 0 | 0.000% | 86.0 | 128.5 |

| Fact | Value |
|---|---|
| failed requests by status | none |
| mcp (judged apart): requests, failed | 363, 162 |

| Criterion | Result |
|---|---|
| no pod of the broken release was ever Ready | pass |
| no pod of the broken release was ever a ready endpoint | pass |
| no failed request (mcp apart) | pass |

## recovery: pass

| Fact | Value |
|---|---|
| broken release | sha256:96b0d3fe09d11a78a767c4e8136fa6a880262a3752eb8dadddf11053ce042860 |
| its api pods | api-7c45d74bd4-6w4cs |
| first failed probe after the sync (s) | 31.2 |
| its first api pod created after the sync (s) | 24.2 |
| detected after the sync (s) | 115.5 |
| rollback | history entry 3 (fbc8d5751c51), Succeeded |
| recovered after the rollback (s) | 65.5 |
| samples | 106 |

| Criterion | Result |
|---|---|
| the broken release's api pod was created | pass |
| the rollback succeeded | pass |
| the release of git back within 180 s of the rollback | pass |

## normal (after): pass

2027-01-01T00:38:02+00:00 to 2027-01-01T00:43:02+00:00 (300 s): 16491 requests, 0 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 7500 | 0 | 0.000% | 42.8 | 60.2 |
| list | 1500 | 0 | 0.000% | 78.8 | 102.3 |
| write | 2476 | 0 | 0.000% | 115.3 | 163.5 |
| ui | 2915 | 0 | 0.000% | 59.1 | 79.1 |
| mcp | 600 | 0 | 0.000% | 55.0 | 79.0 |
| usage-post | 1500 | 0 | 0.000% | 49.4 | 65.3 |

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
| 2027-01-01T00:24:38+00:00 | the first wake-up's review done and the billing pool idle |
| 2027-01-01T00:25:08+00:00 | make reconcile (before): passed |
| 2027-01-01T00:25:26+00:00 | api held at its autoscaler's maximum, 5 pods (the 1x peak's size) |
| 2027-01-01T00:25:28+00:00 | rollback: broken release sha256:96b0d3fe09d1 pushed (fails readiness) |
| 2027-01-01T00:27:46+00:00 | 21 throwaway operators created |
| 2027-01-01T00:27:52+00:00 | k6 steady started (image ghcr.io/grafana/k6:1.3.0, cpuset 8-9) |
| 2027-01-01T00:28:59+00:00 | k6 setup done (operators signed in) |
| 2027-01-01T00:34:59+00:00 | normal operation measured (before) |
| 2027-01-01T00:35:01+00:00 | rollback: Argo CD syncs the broken release sha256:96b0d3fe09d1 |
| 2027-01-01T00:35:28+00:00 | rollback: sync Succeeded |
| 2027-01-01T00:36:56+00:00 | rollback: api-7c45d74bd4-6w4cs not Ready 90 s after it was created: the release failed |
| 2027-01-01T00:36:56+00:00 | rollback: Argo CD rolls back to history entry 3 |
| 2027-01-01T00:38:02+00:00 | rollback: every bss pod Ready on the release of git again |
| 2027-01-01T00:43:02+00:00 | normal operation measured (after) |
| 2027-01-01T00:43:03+00:00 | k6 stopped |
| 2027-01-01T00:43:06+00:00 | the api's autoscaler minimum back at 2 |
| 2027-01-01T00:44:47+00:00 | make reconcile (after): passed |

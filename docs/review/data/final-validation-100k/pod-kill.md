# lab experiment pod-kill (2026-12-31T23:17:39+00:00)

Verdict: **PASS**. pod-kill: every criterion of every phase passed.

| Environment | |
|---|---|
| revision | fbc8d5751c51c113c1de77b0d928a5003eeafd16 |
| images | bss sha256:3b95119a6c1e, bss-web sha256:3dce07f33638, built from fbc8d5751c51 |
| manifests_sha256 | 17fddff86c529676 |
| dataset | latest daily run 2026-11-04, billing accounts 100000 |
| load | k6 steady 1x (loadtest/k6/main.js) through the ingress, one client address |
| k6_cpuset | 8-9 |

## normal (before): pass

2026-12-31T23:23:11+00:00 to 2026-12-31T23:28:11+00:00 (300 s): 16736 requests, 0 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 7500 | 0 | 0.000% | 44.4 | 59.4 |
| list | 1500 | 0 | 0.000% | 84.7 | 104.8 |
| write | 2660 | 0 | 0.000% | 132.0 | 175.7 |
| ui | 2976 | 0 | 0.000% | 61.5 | 79.0 |
| mcp | 600 | 0 | 0.000% | 54.5 | 67.8 |
| usage-post | 1500 | 0 | 0.000% | 50.5 | 63.5 |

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

2026-12-31T23:28:11+00:00 to 2026-12-31T23:29:11+00:00 (60 s): 3355 requests, 0 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 1500 | 0 | 0.000% | 57.9 | 81.3 |
| list | 300 | 0 | 0.000% | 107.7 | 158.1 |
| write | 548 | 0 | 0.000% | 160.0 | 222.7 |
| ui | 587 | 0 | 0.000% | 81.8 | 126.1 |
| mcp | 120 | 0 | 0.000% | 64.9 | 82.2 |
| usage-post | 300 | 0 | 0.000% | 75.6 | 99.6 |

| Criterion | Result |
|---|---|
| errors below 0.1 % | pass |

## recovery: pass

| Fact | Value |
|---|---|
| killed | api-85dfccbc9f-gfqjv |
| replacement | api-85dfccbc9f-4dhzt |
| replacement Ready after (s) | 18.3 |

| Criterion | Result |
|---|---|
| replacement Ready within 60 s | pass |

## normal (after): pass

2026-12-31T23:29:11+00:00 to 2026-12-31T23:34:11+00:00 (300 s): 16643 requests, 0 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 7500 | 0 | 0.000% | 43.6 | 56.9 |
| list | 1500 | 0 | 0.000% | 76.3 | 98.7 |
| write | 2708 | 0 | 0.000% | 127.8 | 163.3 |
| ui | 2835 | 0 | 0.000% | 58.0 | 75.8 |
| mcp | 600 | 0 | 0.000% | 54.5 | 68.7 |
| usage-post | 1500 | 0 | 0.000% | 48.9 | 64.2 |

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
| 2026-12-31T23:17:43+00:00 | the first wake-up's review done and the billing pool idle |
| 2026-12-31T23:18:13+00:00 | make reconcile (before): passed |
| 2026-12-31T23:18:41+00:00 | api held at its autoscaler's maximum, 5 pods (the 1x peak's size) |
| 2026-12-31T23:20:57+00:00 | 21 throwaway operators created |
| 2026-12-31T23:21:03+00:00 | k6 steady started (image ghcr.io/grafana/k6:1.3.0, cpuset 8-9) |
| 2026-12-31T23:22:11+00:00 | k6 setup done (operators signed in) |
| 2026-12-31T23:28:11+00:00 | normal operation measured (before) |
| 2026-12-31T23:28:11+00:00 | pod-kill: api-85dfccbc9f-gfqjv on k3d-bss-lab-agent-2 killed (grace period 0) |
| 2026-12-31T23:28:29+00:00 | pod-kill: api-85dfccbc9f-4dhzt Ready on k3d-bss-lab-agent-2 |
| 2026-12-31T23:34:11+00:00 | normal operation measured (after) |
| 2026-12-31T23:34:12+00:00 | k6 stopped |
| 2026-12-31T23:34:13+00:00 | the api's autoscaler minimum back at 2 |
| 2026-12-31T23:35:56+00:00 | make reconcile (after): passed |

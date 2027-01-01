# lab experiment drain (2026-12-31T23:37:59+00:00)

Verdict: **PASS**. drain: every criterion of every phase passed.

| Environment | |
|---|---|
| revision | fbc8d5751c51c113c1de77b0d928a5003eeafd16 |
| images | bss sha256:3b95119a6c1e, bss-web sha256:3dce07f33638, built from fbc8d5751c51 |
| manifests_sha256 | 17fddff86c529676 |
| dataset | latest daily run 2026-11-04, billing accounts 100000 |
| load | k6 steady 1x (loadtest/k6/main.js) through the ingress, one client address |
| k6_cpuset | 8-9 |

## normal (before): pass

2026-12-31T23:43:20+00:00 to 2026-12-31T23:48:20+00:00 (300 s): 16756 requests, 0 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 7500 | 0 | 0.000% | 44.5 | 58.7 |
| list | 1500 | 0 | 0.000% | 77.3 | 98.1 |
| write | 2648 | 0 | 0.000% | 134.5 | 183.3 |
| ui | 3008 | 0 | 0.000% | 60.8 | 77.5 |
| mcp | 600 | 0 | 0.000% | 55.2 | 72.8 |
| usage-post | 1500 | 0 | 0.000% | 47.8 | 58.7 |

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

2026-12-31T23:48:22+00:00 to 2026-12-31T23:49:22+00:00 (60 s): 3420 requests, 0 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 1501 | 0 | 0.000% | 100.6 | 288.6 |
| list | 300 | 0 | 0.000% | 171.0 | 271.0 |
| write | 586 | 0 | 0.000% | 247.8 | 399.3 |
| ui | 613 | 0 | 0.000% | 129.2 | 403.3 |
| mcp | 120 | 0 | 0.000% | 111.8 | 175.9 |
| usage-post | 300 | 0 | 0.000% | 106.1 | 399.7 |

| Criterion | Result |
|---|---|
| no failed request | pass |

## recovery: pass

| Fact | Value |
|---|---|
| node | k3d-bss-lab-agent-0 |
| evicted | api-85dfccbc9f-4jqxh, api-85dfccbc9f-nwnjn, web-6c95b89c5d-rn8t2, worker-8bdcbfd78-74gk4 |
| drain took (s) | 34.3 |
| all running elsewhere after (s) | 44.5 |
| placement after | api-85dfccbc9f-8nc97 k3d-bss-lab-agent-2, api-85dfccbc9f-h5mql k3d-bss-lab-agent-1, api-85dfccbc9f-jzbnl k3d-bss-lab-agent-2, api-85dfccbc9f-lplbn k3d-bss-lab-agent-1, api-85dfccbc9f-wpfnn k3d-bss-lab-agent-2, web-6c95b89c5d-4c9ct k3d-bss-lab-agent-1, web-6c95b89c5d-vmw7h k3d-bss-lab-agent-2, worker-8bdcbfd78-p67q2 k3d-bss-lab-agent-1, worker-8bdcbfd78-pj55s k3d-bss-lab-agent-2 |

| Criterion | Result |
|---|---|
| every evicted pod running on another node | pass |

## normal (after): pass

2026-12-31T23:49:22+00:00 to 2026-12-31T23:54:22+00:00 (300 s): 16778 requests, 0 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 7501 | 0 | 0.000% | 42.7 | 58.1 |
| list | 1500 | 0 | 0.000% | 75.1 | 93.4 |
| write | 2697 | 0 | 0.000% | 128.6 | 165.4 |
| ui | 2980 | 0 | 0.000% | 61.2 | 83.9 |
| mcp | 600 | 0 | 0.000% | 46.7 | 63.7 |
| usage-post | 1500 | 0 | 0.000% | 46.6 | 61.2 |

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
| 2026-12-31T23:38:03+00:00 | the first wake-up's review done and the billing pool idle |
| 2026-12-31T23:38:33+00:00 | make reconcile (before): passed |
| 2026-12-31T23:38:50+00:00 | api held at its autoscaler's maximum, 5 pods (the 1x peak's size) |
| 2026-12-31T23:41:04+00:00 | 21 throwaway operators created |
| 2026-12-31T23:41:11+00:00 | k6 steady started (image ghcr.io/grafana/k6:1.3.0, cpuset 8-9) |
| 2026-12-31T23:42:20+00:00 | k6 setup done (operators signed in) |
| 2026-12-31T23:48:20+00:00 | normal operation measured (before) |
| 2026-12-31T23:48:22+00:00 | drain: k3d-bss-lab-agent-0 (4 bss pods: api-85dfccbc9f-4jqxh, api-85dfccbc9f-nwnjn, web-6c95b89c5d-rn8t2, worker-8bdcbfd78-74gk4) |
| 2026-12-31T23:48:56+00:00 | drain: k3d-bss-lab-agent-0 drained |
| 2026-12-31T23:49:06+00:00 | drain: every evicted pod replaced on another node |
| 2026-12-31T23:49:06+00:00 | drain: k3d-bss-lab-agent-0 uncordoned |
| 2026-12-31T23:54:22+00:00 | normal operation measured (after) |
| 2026-12-31T23:54:23+00:00 | k6 stopped |
| 2026-12-31T23:54:24+00:00 | the api's autoscaler minimum back at 2 |
| 2026-12-31T23:56:07+00:00 | make reconcile (after): passed |

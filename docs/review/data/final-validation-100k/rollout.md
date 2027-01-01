# lab experiment rollout (2027-01-01T00:01:33+00:00)

Verdict: **PASS**. rollout: every criterion of every phase passed.

| Environment | |
|---|---|
| revision | fbc8d5751c51c113c1de77b0d928a5003eeafd16 |
| images | bss sha256:3b95119a6c1e, bss-web sha256:3dce07f33638, built from fbc8d5751c51 |
| manifests_sha256 | 17fddff86c529676 |
| dataset | latest daily run 2026-11-04, billing accounts 100000 |
| load | k6 steady 1x (loadtest/k6/main.js) through the ingress, one client address |
| k6_cpuset | 8-9 |

## normal (before): pass

2027-01-01T00:07:02+00:00 to 2027-01-01T00:12:02+00:00 (300 s): 16881 requests, 0 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 7501 | 0 | 0.000% | 44.4 | 61.9 |
| list | 1500 | 0 | 0.000% | 77.5 | 100.5 |
| write | 2784 | 0 | 0.000% | 122.3 | 167.5 |
| ui | 2996 | 0 | 0.000% | 64.3 | 90.2 |
| mcp | 600 | 0 | 0.000% | 52.8 | 73.5 |
| usage-post | 1500 | 0 | 0.000% | 46.5 | 61.7 |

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

2027-01-01T00:12:02+00:00 to 2027-01-01T00:14:07+00:00 (125 s): 6986 requests, 87 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 3117 | 0 | 0.000% | 78.8 | 122.9 |
| list | 623 | 0 | 0.000% | 139.6 | 197.7 |
| write | 1126 | 0 | 0.000% | 210.2 | 314.5 |
| ui | 1248 | 0 | 0.000% | 108.9 | 191.1 |
| mcp | 249 | 87 | 34.940% | 75.6 | 102.3 |
| usage-post | 623 | 0 | 0.000% | 82.2 | 129.6 |

| Fact | Value |
|---|---|
| failed requests by status | none |
| mcp (judged apart): requests, failed | 249, 87 |

| Criterion | Result |
|---|---|
| no failed request (mcp apart) | pass |

## recovery: pass

| Fact | Value |
|---|---|
| release | sha256:a921978ce45a4da54597823a5b89270a30dc092afb0970b632cd2b20508f1936 |
| sync | Succeeded |
| sync took (s) | 27.0 |
| every pod on the new digest after (s) | 124.7 |
| pods | api-8674d6d5cf-gptth, api-8674d6d5cf-q95g5, api-8674d6d5cf-s5zqk, api-8674d6d5cf-wfb5s, api-8674d6d5cf-xvpj9, mcp-6666b695d7-pshxk, worker-b86779c8b-rx6fv, worker-b86779c8b-tcbqc |

| Criterion | Result |
|---|---|
| the sync succeeded | pass |
| every bss pod on the new digest | pass |

## normal (after): pass

2027-01-01T00:14:07+00:00 to 2027-01-01T00:19:07+00:00 (300 s): 16833 requests, 0 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 7500 | 0 | 0.000% | 43.6 | 59.9 |
| list | 1500 | 0 | 0.000% | 74.9 | 96.7 |
| write | 2749 | 0 | 0.000% | 115.6 | 154.7 |
| ui | 2984 | 0 | 0.000% | 60.6 | 77.7 |
| mcp | 600 | 0 | 0.000% | 48.4 | 65.9 |
| usage-post | 1500 | 0 | 0.000% | 47.9 | 66.1 |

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
| 2027-01-01T00:01:38+00:00 | the first wake-up's review done and the billing pool idle |
| 2027-01-01T00:02:07+00:00 | make reconcile (before): passed |
| 2027-01-01T00:02:30+00:00 | api held at its autoscaler's maximum, 5 pods (the 1x peak's size) |
| 2027-01-01T00:02:32+00:00 | rollout: new release sha256:a921978ce45a pushed |
| 2027-01-01T00:04:48+00:00 | 21 throwaway operators created |
| 2027-01-01T00:04:54+00:00 | k6 steady started (image ghcr.io/grafana/k6:1.3.0, cpuset 8-9) |
| 2027-01-01T00:06:02+00:00 | k6 setup done (operators signed in) |
| 2027-01-01T00:12:02+00:00 | normal operation measured (before) |
| 2027-01-01T00:12:03+00:00 | rollout: Argo CD syncs the release sha256:a921978ce45a |
| 2027-01-01T00:12:29+00:00 | rollout: sync Succeeded |
| 2027-01-01T00:14:07+00:00 | rollout: every bss pod Ready on the new digest |
| 2027-01-01T00:19:07+00:00 | normal operation measured (after) |
| 2027-01-01T00:19:08+00:00 | k6 stopped |
| 2027-01-01T00:20:49+00:00 | the release of git (sha256:3b95119a6c1e) is back |
| 2027-01-01T00:20:50+00:00 | the api's autoscaler minimum back at 2 |
| 2027-01-01T00:22:31+00:00 | make reconcile (after): passed |

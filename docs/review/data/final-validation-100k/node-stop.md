# lab experiment node-stop (2027-01-01T04:02:06+00:00)

Verdict: **FAIL**. node-stop: failed failure window: errors only from requests in flight on the node or sent to it before its pods left the endpoints.

| Environment | |
|---|---|
| revision | fbc8d5751c51c113c1de77b0d928a5003eeafd16 |
| images | bss sha256:3b95119a6c1e, bss-web sha256:3dce07f33638, built from fbc8d5751c51 |
| manifests_sha256 | 17fddff86c529676 |
| dataset | latest daily run 2026-11-04, billing accounts 100000 |
| load | k6 steady 1x (loadtest/k6/main.js) through the ingress, one client address |
| k6_cpuset | 8-9 |

## normal (before): pass

2027-01-01T04:07:29+00:00 to 2027-01-01T04:12:29+00:00 (300 s): 16866 requests, 0 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 7500 | 0 | 0.000% | 45.0 | 61.0 |
| list | 1500 | 0 | 0.000% | 81.7 | 104.6 |
| write | 2713 | 0 | 0.000% | 128.0 | 173.4 |
| ui | 3053 | 0 | 0.000% | 64.1 | 87.8 |
| mcp | 600 | 0 | 0.000% | 52.9 | 71.2 |
| usage-post | 1500 | 0 | 0.000% | 48.4 | 63.0 |

| Criterion | Result |
|---|---|
| requests measured | pass |
| read: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| list: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| write: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| ui: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| mcp: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |
| usage-post: p95 < 1 s, p99 < 1.5 s, errors < 0.1 % | pass |

## failure window: FAIL

2027-01-01T04:12:29+00:00 to 2027-01-01T04:16:29+00:00 (240 s): 12052 requests, 725 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 5783 | 414 | 7.159% | 30003.5 | 30007.2 |
| list | 1162 | 71 | 6.110% | 30003.2 | 30009.4 |
| write | 2010 | 92 | 4.577% | 332.5 | 30007.1 |
| ui | 1465 | 57 | 3.891% | 112.6 | 60001.1 |
| mcp | 480 | 1 | 0.208% | 74.9 | 148.2 |
| usage-post | 1152 | 90 | 7.812% | 30004.0 | 30009.3 |

| Fact | Value |
|---|---|
| failed requests by status | {'0': 55, '502': 5, '504': 664} |
| failed requests started after the pods left the endpoints | 14 |
| of them, no answer (a connection through the stopped node) | 13 |
| of them, answered | {'504': 1} |
| mcp (judged apart): requests, failed | 480, 1 |

| Criterion | Result |
|---|---|
| errors only from requests in flight on the node or sent to it before its pods left the endpoints | FAIL |

## recovery: pass

| Fact | Value |
|---|---|
| node | k3d-bss-lab-agent-1 |
| its bss pods | api-85dfccbc9f-25w7r, api-85dfccbc9f-9snwj, worker-8bdcbfd78-qsg78 |
| stopped with it, back with it (a volume on the node) | none |
| node NotReady after (s) | 48.6 |
| its api and web pods out of the endpoints after (s) | 48.6 |
| every pod replaced after (s) | 82.4 |
| placement after | api-85dfccbc9f-4tdtz k3d-bss-lab-agent-2, api-85dfccbc9f-gg89z k3d-bss-lab-agent-2, api-85dfccbc9f-hdccd k3d-bss-lab-agent-2, api-85dfccbc9f-lgktb k3d-bss-lab-agent-0, api-85dfccbc9f-p8c7l k3d-bss-lab-agent-0, web-6c95b89c5d-g7mt9 k3d-bss-lab-agent-0, web-6c95b89c5d-vmw7h k3d-bss-lab-agent-2, worker-8bdcbfd78-l6znl k3d-bss-lab-agent-0, worker-8bdcbfd78-r4cck k3d-bss-lab-agent-2 |

| Criterion | Result |
|---|---|
| every pod of the node replaced on another node, with no step of ours | pass |

## normal (after): pass

2027-01-01T04:16:29+00:00 to 2027-01-01T04:21:29+00:00 (300 s): 16795 requests, 0 failed.

| Group | Requests | Failed | Errors | p95 ms | p99 ms |
|---|---|---|---|---|---|
| read | 7500 | 0 | 0.000% | 43.0 | 59.8 |
| list | 1500 | 0 | 0.000% | 75.2 | 101.9 |
| write | 2744 | 0 | 0.000% | 115.2 | 159.4 |
| ui | 2951 | 0 | 0.000% | 56.8 | 75.2 |
| mcp | 600 | 0 | 0.000% | 52.2 | 72.1 |
| usage-post | 1500 | 0 | 0.000% | 46.7 | 62.6 |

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
| 2027-01-01T04:02:10+00:00 | the first wake-up's review done and the billing pool idle |
| 2027-01-01T04:02:38+00:00 | make reconcile (before): passed |
| 2027-01-01T04:03:01+00:00 | api held at its autoscaler's maximum, 5 pods (the 1x peak's size) |
| 2027-01-01T04:05:15+00:00 | 21 throwaway operators created |
| 2027-01-01T04:05:21+00:00 | k6 steady started (image ghcr.io/grafana/k6:1.3.0, cpuset 8-9) |
| 2027-01-01T04:06:29+00:00 | k6 setup done (operators signed in) |
| 2027-01-01T04:12:29+00:00 | normal operation measured (before) |
| 2027-01-01T04:12:29+00:00 | node-stop: k3d-bss-lab-agent-1 stopped (api-85dfccbc9f-25w7r, api-85dfccbc9f-9snwj, worker-8bdcbfd78-qsg78) |
| 2027-01-01T04:13:51+00:00 | node-stop: every pod of k3d-bss-lab-agent-1 replaced on another node |
| 2027-01-01T04:21:29+00:00 | normal operation measured (after) |
| 2027-01-01T04:21:31+00:00 | k6 stopped |
| 2027-01-01T04:21:37+00:00 | node-stop: k3d-bss-lab-agent-1 started and Ready again |
| 2027-01-01T04:21:38+00:00 | the api's autoscaler minimum back at 2 |
| 2027-01-01T04:23:16+00:00 | make reconcile (after): passed |

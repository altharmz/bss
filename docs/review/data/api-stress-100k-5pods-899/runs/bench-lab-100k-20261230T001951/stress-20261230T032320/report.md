# lab stress (2026-12-30T00:28:30+00:00)

Verdict: **a ceiling, no verdict**. Run manifest bench-lab-100k-20261230T001951; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 171748 | 65.99 | 48.6 | 1243.3 | 2316.7 | 39.687% | no |
| list | 34349 | 13.2 | 63.4 | 1630.4 | 2816.9 | 41.195% | no |
| write | 47266 | 18.16 | 125.6 | 3467.1 | 5442.5 | 31.780% | no |
| auth | 20 | 0.01 | 73.5 | 91.3 | 94.1 | 0.000% | yes |
| ui | 43631 | 16.76 | 85.6 | 1196.3 | 2249.9 | 30.728% | no |
| mcp | 13728 | 5.27 | 26.6 | 902.0 | 10015.8 | 34.914% | no |
| usage-post | 34349 | 13.2 | 65.4 | 1434.2 | 2490.9 | 39.035% | no |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 144.3 | 202.6 | 1525.0 | 1566.0 |
| billing-worker | 2.3 | 55.9 | 211.0 | 215.0 |
| db | 80.8 | 122.4 | 2658.9 | 3032.0 |
| ingress | 17.1 | 33.9 | 179.2 | 221.0 |
| mcp | 4.4 | 47.8 | 166.8 | 170.0 |
| platform: argocd | 4.0 | 42.5 | 608.1 | 930.0 |
| platform: cert-manager | 0.6 | 4.0 | 145.3 | 174.0 |
| platform: cnpg-system | 0.8 | 6.7 | 36.2 | 53.0 |
| platform: keda | 0.9 | 3.0 | 104.9 | 113.0 |
| platform: kube-system | 1.3 | 2.4 | 124.9 | 128.0 |
| platform: monitoring | 7.9 | 14.2 | 1094.2 | 1162.0 |
| web | 0.2 | 0.2 | 5.0 | 5.0 |
| worker | 1.6 | 11.1 | 182.9 | 196.0 |
| (all nodes) | 331.6 | 435.3 | 9773.7 | 10481.2 |

Idle before the load (all nodes): CPU 81.7 %, memory 8574.4 MiB.

**Container restarts during the load:**

- bss/bss-db-1 (postgres): 1, the last OOMKilled (exit code 137) at 2026-12-30T00:56:27Z
- bss/mcp-68576c4bbd-kn76k (mcp): 2, the last Error (exit code 3) at 2026-12-30T01:05:53Z
- bss/worker-847495c95b-k7799 (worker): 2, the last Completed (exit code 0) at 2026-12-30T01:10:34Z
- cert-manager/cert-manager-6bfdfd5856-2cxs9 (cert-manager-controller): 3, the last Error (exit code 1) at 2026-12-30T01:11:24Z
- cert-manager/cert-manager-cainjector-dd75b6f9-zf996 (cert-manager-cainjector): 3, the last Error (exit code 1) at 2026-12-30T01:09:43Z
- cnpg-system/cnpg-controller-manager-7489d6b89f-cfn6k (manager): 8, the last Error (exit code 1) at 2026-12-30T01:10:11Z
- keda/keda-operator-5b8987d77b-6l5zj (keda-operator): 7, the last Error (exit code 1) at 2026-12-30T01:05:57Z
- monitoring/kps-kube-state-metrics-658bb6677f-mcdc8 (kube-state-metrics): 8, the last Completed (exit code 0) at 2026-12-30T01:10:40Z
- monitoring/kps-prometheus-node-exporter-xxmhs (node-exporter): 1, the last Error (exit code 143) at 2026-12-30T01:02:33Z

```
{
 "k6 summary collected": true,
 "requests": 345094,
 "error_rate": 0.37364,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": false,
 "reconciles": true
}
```

# lab stress (2026-12-31T07:12:10+00:00)

Verdict: **a ceiling, no verdict**. Run manifest bench-lab-100k-20261231T070325; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 171748 | 65.96 | 41.5 | 1196.8 | 2164.3 | 33.749% | no |
| list | 34350 | 13.19 | 67.8 | 1593.0 | 2589.0 | 32.946% | no |
| write | 48636 | 18.68 | 88.5 | 3213.8 | 4946.2 | 27.432% | no |
| auth | 20 | 0.01 | 69.6 | 91.6 | 92.1 | 0.000% | yes |
| ui | 46582 | 17.89 | 64.1 | 1120.8 | 2110.7 | 27.496% | no |
| mcp | 13732 | 5.27 | 50.0 | 1051.2 | 1921.0 | 0.000% | no |
| usage-post | 34350 | 13.19 | 49.2 | 1331.3 | 2356.2 | 34.588% | no |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 144.6 | 207.7 | 1523.0 | 1571.0 |
| billing-worker | 1.1 | 24.6 | 166.2 | 191.0 |
| db | 79.6 | 133.1 | 3318.0 | 3937.0 |
| ingress | 16.4 | 31.8 | 166.0 | 208.0 |
| mcp | 4.6 | 44.8 | 192.4 | 218.0 |
| platform: argocd | 3.4 | 34.4 | 555.9 | 744.0 |
| platform: cert-manager | 0.5 | 6.2 | 106.2 | 122.0 |
| platform: cnpg-system | 0.7 | 4.0 | 33.9 | 76.0 |
| platform: keda | 0.8 | 8.1 | 91.0 | 108.0 |
| platform: kube-system | 1.2 | 1.6 | 94.1 | 112.0 |
| platform: monitoring | 8.0 | 16.5 | 983.8 | 1089.0 |
| web | 0.2 | 0.2 | 6.0 | 6.0 |
| worker | 1.7 | 11.2 | 187.5 | 191.0 |
| (all nodes) | 325.0 | 417.4 | 10538.9 | 11652.2 |

Idle before the load (all nodes): CPU 63.2 %, memory 8425.8 MiB.

**Container restarts during the load:**

- bss/billing-worker-68876b658f-bdsds (billing-worker): 1, the last Completed (exit code 0) at 2026-12-31T07:45:01Z
- cert-manager/cert-manager-6bfdfd5856-2cxs9 (cert-manager-controller): 3, the last Error (exit code 1) at 2026-12-31T07:45:35Z
- cert-manager/cert-manager-cainjector-dd75b6f9-zf996 (cert-manager-cainjector): 1, the last Error (exit code 1) at 2026-12-31T07:40:50Z
- cnpg-system/cnpg-controller-manager-7489d6b89f-cfn6k (manager): 7, the last Error (exit code 1) at 2026-12-31T07:51:22Z
- keda/keda-operator-5b8987d77b-6l5zj (keda-operator): 6, the last Error (exit code 1) at 2026-12-31T07:53:48Z
- monitoring/kps-kube-state-metrics-658bb6677f-mcdc8 (kube-state-metrics): 7, the last Completed (exit code 0) at 2026-12-31T07:49:20Z

```
{
 "k6 summary collected": true,
 "requests": 349421,
 "error_rate": 0.30711,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": false,
 "reconciles": true
}
```

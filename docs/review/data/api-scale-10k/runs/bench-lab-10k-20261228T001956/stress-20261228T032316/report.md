# lab stress (2026-12-28T00:35:41+00:00)

Verdict: **a ceiling, no verdict**. Run manifest bench-lab-10k-20261228T001956; the nodes on cpuset 4-7, k6 on 8-9; api held at 3 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 171749 | 65.99 | 87.3 | 778.9 | 1198.4 | 36.179% | no |
| list | 34350 | 13.2 | 125.6 | 1114.0 | 1662.8 | 34.786% | no |
| write | 48079 | 18.47 | 159.0 | 1814.5 | 2733.1 | 29.241% | no |
| auth | 20 | 0.01 | 74.4 | 90.6 | 93.5 | 0.000% | yes |
| ui | 45879 | 17.63 | 96.3 | 810.2 | 1367.2 | 31.099% | no |
| mcp | 13740 | 5.28 | 85.0 | 685.6 | 1097.0 | 0.000% | yes |
| usage-post | 34349 | 13.2 | 98.8 | 909.5 | 1310.9 | 37.390% | no |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 162.2 | 211.1 | 897.2 | 912.0 |
| db | 82.6 | 112.9 | 1707.9 | 2057.0 |
| ingress | 17.8 | 31.2 | 180.8 | 229.0 |
| mcp | 4.6 | 45.5 | 160.4 | 181.0 |
| platform: argocd | 3.1 | 16.3 | 602.9 | 803.0 |
| platform: cert-manager | 0.5 | 0.9 | 102.0 | 103.0 |
| platform: cnpg-system | 0.6 | 6.6 | 29.4 | 33.0 |
| platform: keda | 0.9 | 3.2 | 79.9 | 89.0 |
| platform: kube-system | 1.2 | 1.7 | 86.6 | 89.0 |
| platform: monitoring | 8.3 | 32.9 | 1116.7 | 1214.0 |
| web | 0.2 | 0.2 | 7.0 | 7.0 |
| worker | 3.3 | 15.3 | 181.0 | 181.0 |
| (all nodes) | 337.4 | 414.5 | 9297.6 | 9800.0 |

Idle before the load (all nodes): CPU 64.8 %, memory 7756.0 MiB.

```
{
 "k6 summary collected": true,
 "requests": 348169,
 "error_rate": 0.33103,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": true,
 "reconciles": true
}
```

# lab stress (2026-12-26T21:44:31+00:00)

Verdict: **a ceiling, no verdict**. Run manifest bench-lab-100k-20261226T213519; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 171561 | 65.9 | 35.7 | 1595.1 | 4169.3 | 48.811% | no |
| list | 34287 | 13.17 | 62.1 | 2114.0 | 5483.1 | 47.134% | no |
| write | 44620 | 17.14 | 105.8 | 4687.9 | 8697.1 | 41.177% | no |
| auth | 20 | 0.01 | 75.2 | 99.9 | 131.4 | 0.000% | yes |
| ui | 37966 | 14.58 | 82.5 | 1576.3 | 3521.2 | 36.633% | no |
| mcp | 13720 | 5.27 | 55.0 | 1496.0 | 9525.2 | 2.004% | no |
| usage-post | 34287 | 13.17 | 45.6 | 1902.1 | 5057.7 | 48.625% | no |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 140.4 | 216.2 | 1470.8 | 1512.0 |
| billing-worker | 0.8 | 23.8 | 195.3 | 206.0 |
| db | 76.9 | 122.3 | 2221.4 | 2891.0 |
| ingress | 18.1 | 39.9 | 151.5 | 237.0 |
| mcp | 4.9 | 45.2 | 147.9 | 150.0 |
| platform: argocd | 5.6 | 72.3 | 535.3 | 774.0 |
| platform: cert-manager | 0.8 | 16.7 | 110.4 | 129.0 |
| platform: cnpg-system | 1.0 | 8.8 | 55.3 | 86.0 |
| platform: keda | 1.0 | 4.1 | 120.5 | 163.0 |
| platform: kube-system | 1.5 | 3.8 | 122.2 | 140.0 |
| platform: monitoring | 8.7 | 18.3 | 1097.0 | 1197.0 |
| web | 0.2 | 0.2 | 8.0 | 9.0 |
| worker | 1.3 | 13.3 | 182.0 | 185.0 |
| (all nodes) | 320.1 | 391.8 | 9336.3 | 10291.3 |

Idle before the load (all nodes): CPU 50.8 %, memory 8499.1 MiB.

```
{
 "k6 summary collected": true,
 "requests": 336464,
 "error_rate": 0.44323,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": false,
 "reconciles": true
}
```

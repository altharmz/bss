# lab stress (2026-12-29T23:25:18+00:00)

Verdict: **a ceiling, no verdict**. Run manifest bench-lab-10k-20261229T231131; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 171749 | 66.0 | 40.3 | 1351.7 | 2680.1 | 42.915% | no |
| list | 34350 | 13.2 | 67.1 | 1878.1 | 3353.8 | 41.662% | no |
| write | 46459 | 17.85 | 107.8 | 3555.6 | 5845.9 | 34.996% | no |
| auth | 20 | 0.01 | 72.3 | 86.9 | 98.0 | 0.000% | yes |
| ui | 41142 | 15.81 | 85.7 | 1365.2 | 2692.1 | 31.722% | no |
| mcp | 13729 | 5.28 | 54.0 | 1335.7 | 10001.5 | 1.697% | no |
| usage-post | 34349 | 13.2 | 54.5 | 1652.4 | 2992.6 | 42.455% | no |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 149.9 | 210.9 | 1537.0 | 1580.0 |
| db | 80.4 | 115.0 | 2324.2 | 3043.0 |
| ingress | 17.4 | 36.1 | 175.2 | 222.0 |
| mcp | 5.0 | 45.8 | 164.0 | 164.0 |
| platform: argocd | 5.2 | 74.0 | 553.1 | 754.0 |
| platform: cert-manager | 0.5 | 8.7 | 156.9 | 183.0 |
| platform: cnpg-system | 0.7 | 14.8 | 48.9 | 59.0 |
| platform: keda | 1.0 | 3.8 | 132.5 | 151.0 |
| platform: kube-system | 1.3 | 3.5 | 114.7 | 121.0 |
| platform: monitoring | 8.0 | 17.8 | 1102.5 | 1157.0 |
| web | 0.2 | 0.2 | 5.0 | 5.0 |
| worker | 3.0 | 28.1 | 195.8 | 198.0 |
| (all nodes) | 329.7 | 406.4 | 9049.0 | 9995.8 |

Idle before the load (all nodes): CPU 67.7 %, memory 7871.8 MiB.

```
{
 "k6 summary collected": true,
 "requests": 341801,
 "error_rate": 0.38661,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": false,
 "reconciles": true
}
```

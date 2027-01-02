# lab steady (2027-01-01T20:29:36+00:00)

Verdict: **FAIL**. Run manifest bench-lab-100k-20270101T202025; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 15001 | 22.01 | 22.6 | 59.8 | 114.4 | 0.033% | yes |
| list | 3001 | 4.4 | 41.1 | 103.4 | 169.3 | 0.067% | yes |
| write | 5369 | 7.88 | 46.2 | 140.4 | 246.3 | 0.037% | yes |
| auth | 20 | 0.03 | 75.1 | 84.1 | 87.0 | 0.000% | yes |
| ui | 5956 | 8.74 | 41.2 | 109.6 | 809.0 | 0.285% | no |
| mcp | 1200 | 1.76 | 36.1 | 88.5 | 159.5 | 0.000% | yes |
| usage-post | 3001 | 4.4 | 33.2 | 75.3 | 132.7 | 0.100% | no |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 75.6 | 95.5 | 1473.5 | 1484.0 |
| db | 58.4 | 103.0 | 3658.1 | 4175.0 |
| ingress | 7.8 | 9.6 | 138.2 | 143.0 |
| mcp | 1.9 | 13.5 | 139.5 | 160.0 |
| platform: argocd | 2.6 | 10.1 | 597.7 | 687.0 |
| platform: cert-manager | 0.5 | 0.9 | 108.4 | 109.0 |
| platform: cnpg-system | 0.5 | 0.6 | 49.0 | 49.0 |
| platform: keda | 0.9 | 1.2 | 139.4 | 141.0 |
| platform: kube-system | 1.3 | 1.6 | 98.2 | 100.0 |
| platform: monitoring | 8.2 | 9.9 | 1294.9 | 1309.0 |
| web | 0.2 | 0.2 | 6.0 | 6.0 |
| worker | 2.2 | 11.6 | 181.0 | 182.0 |
| (all nodes) | 203.5 | 383.1 | 12694.4 | 13220.0 |

Idle before the load (all nodes): CPU 52.3 %, memory 11287.5 MiB.

Container restarts during the load: none.

```
{
 "k6 summary collected": true,
 "requests": 33551,
 "error_rate": 0.00086,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": false,
 "reconciles": true
}
```

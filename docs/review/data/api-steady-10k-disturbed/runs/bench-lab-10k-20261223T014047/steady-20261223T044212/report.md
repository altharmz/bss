# lab steady (2026-12-23T01:54:05+00:00)

Verdict: **FAIL**. Run manifest bench-lab-10k-20261223T014047; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 44977 | 23.95 | 24.3 | 80.3 | 724.9 | 0.029% | yes |
| list | 8995 | 4.79 | 45.6 | 129.4 | 886.8 | 0.011% | yes |
| write | 16242 | 8.65 | 49.3 | 140.7 | 635.4 | 0.018% | yes |
| auth | 20 | 0.01 | 75.8 | 101.6 | 104.0 | 0.000% | yes |
| ui | 17593 | 9.37 | 47.4 | 142.5 | 970.7 | 0.142% | no |
| mcp | 3600 | 1.92 | 32.5 | 93.8 | 705.1 | 0.000% | yes |
| usage-post | 8996 | 4.79 | 39.5 | 108.2 | 848.0 | 0.033% | yes |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 89.6 | 148.5 | 1460.7 | 1479.0 |
| db | 55.1 | 96.8 | 2715.2 | 2803.0 |
| ingress | 9.2 | 12.7 | 147.9 | 162.0 |
| mcp | 1.9 | 17.2 | 147.0 | 147.0 |
| platform: argocd | 2.8 | 21.9 | 686.9 | 777.0 |
| platform: cert-manager | 0.5 | 0.8 | 142.0 | 143.0 |
| platform: cnpg-system | 0.4 | 0.6 | 68.3 | 69.0 |
| platform: keda | 1.0 | 1.4 | 187.0 | 188.0 |
| platform: kube-system | 1.3 | 1.9 | 103.6 | 106.0 |
| platform: monitoring | 7.9 | 13.7 | 1232.8 | 1270.0 |
| web | 0.2 | 0.2 | 10.0 | 10.0 |
| worker | 2.8 | 20.0 | 181.0 | 182.0 |
| (all nodes) | 219.3 | 384.1 | 10079.6 | 10256.6 |

Idle before the load (all nodes): CPU 49.8 %, memory 8911.3 MiB.

```
{
 "k6 summary collected": true,
 "requests": 100426,
 "error_rate": 0.00045,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": false,
 "reconciles": true
}
```

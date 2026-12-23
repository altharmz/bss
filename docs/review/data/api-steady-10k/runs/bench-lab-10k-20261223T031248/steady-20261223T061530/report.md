# lab steady (2026-12-23T03:28:21+00:00)

Verdict: **FAIL**. Run manifest bench-lab-10k-20261223T031248; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 45001 | 23.92 | 23.0 | 65.3 | 140.0 | 0.000% | yes |
| list | 9000 | 4.78 | 41.7 | 106.9 | 189.0 | 0.000% | yes |
| write | 16324 | 8.68 | 44.7 | 117.3 | 205.4 | 0.000% | yes |
| auth | 20 | 0.01 | 75.7 | 94.9 | 95.2 | 0.000% | yes |
| ui | 17786 | 9.45 | 44.9 | 123.5 | 268.3 | 0.000% | yes |
| mcp | 3601 | 1.91 | 32.1 | 93.5 | 163.3 | 0.000% | yes |
| usage-post | 9001 | 4.78 | 36.2 | 86.9 | 172.7 | 0.000% | yes |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 85.3 | 130.2 | 1400.7 | 1414.0 |
| db | 55.3 | 88.4 | 2509.9 | 2769.0 |
| ingress | 8.9 | 11.5 | 144.9 | 148.0 |
| mcp | 1.8 | 20.3 | 147.1 | 148.0 |
| platform: argocd | 2.9 | 12.3 | 695.3 | 811.0 |
| platform: cert-manager | 0.5 | 0.8 | 142.0 | 143.0 |
| platform: cnpg-system | 0.4 | 0.6 | 69.0 | 69.0 |
| platform: keda | 0.9 | 1.2 | 187.0 | 187.0 |
| platform: kube-system | 1.3 | 1.6 | 103.1 | 105.0 |
| platform: monitoring | 7.8 | 11.0 | 1183.8 | 1213.0 |
| web | 0.2 | 0.2 | 10.0 | 10.0 |
| worker | 5.5 | 44.5 | 181.0 | 182.0 |
| (all nodes) | 215.2 | 382.5 | 9795.0 | 10075.2 |

Idle before the load (all nodes): CPU 54.8 %, memory 8823.8 MiB.

```
{
 "k6 summary collected": true,
 "requests": 100736,
 "error_rate": 0,
 "all endpoint groups measured": true,
 "every group meets the targets": true,
 "no dropped iterations": false,
 "reconciles": true
}
```

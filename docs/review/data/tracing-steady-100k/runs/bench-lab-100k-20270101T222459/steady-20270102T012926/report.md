# lab steady (2027-01-01T22:34:10+00:00)

Verdict: **FAIL**. Run manifest bench-lab-100k-20270101T222459; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 15000 | 22.02 | 21.8 | 57.5 | 119.3 | 0.027% | yes |
| list | 3001 | 4.41 | 40.9 | 97.4 | 161.7 | 0.033% | yes |
| write | 5404 | 7.93 | 43.2 | 141.1 | 249.3 | 0.000% | yes |
| auth | 20 | 0.03 | 73.3 | 97.6 | 99.5 | 0.000% | yes |
| ui | 5963 | 8.75 | 39.7 | 105.6 | 575.3 | 0.000% | yes |
| mcp | 1201 | 1.76 | 29.2 | 68.3 | 137.8 | 0.000% | yes |
| usage-post | 3001 | 4.41 | 31.9 | 75.7 | 144.5 | 0.033% | yes |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 74.0 | 94.9 | 1442.2 | 1452.0 |
| db | 57.3 | 110.0 | 3431.2 | 3894.0 |
| ingress | 7.5 | 9.3 | 129.2 | 133.0 |
| mcp | 1.8 | 16.9 | 138.0 | 139.0 |
| platform: argocd | 2.5 | 9.6 | 586.9 | 680.0 |
| platform: cert-manager | 0.5 | 0.6 | 110.0 | 110.0 |
| platform: cnpg-system | 0.5 | 0.6 | 49.0 | 49.0 |
| platform: keda | 0.9 | 1.3 | 139.0 | 140.0 |
| platform: kube-system | 1.2 | 1.5 | 94.4 | 95.0 |
| platform: monitoring | 8.1 | 11.2 | 1259.4 | 1276.0 |
| web | 0.2 | 0.2 | 5.0 | 5.0 |
| worker | 2.1 | 15.0 | 182.2 | 185.0 |
| (all nodes) | 212.8 | 363.9 | 12434.3 | 12923.3 |

Idle before the load (all nodes): CPU 60.0 %, memory 11295.0 MiB.

Container restarts during the load: none.

```
{
 "k6 summary collected": true,
 "requests": 33593,
 "error_rate": 0.00018,
 "all endpoint groups measured": true,
 "every group meets the targets": true,
 "no dropped iterations": false,
 "reconciles": true
}
```

# lab steady (2027-01-02T09:03:11+00:00)

Verdict: **FAIL**. Run manifest bench-lab-100k-20270102T085450; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 15001 | 21.98 | 18.6 | 46.0 | 83.1 | 0.033% | yes |
| list | 3001 | 4.4 | 34.5 | 80.3 | 130.2 | 0.100% | no |
| write | 5401 | 7.91 | 40.3 | 122.7 | 188.3 | 0.019% | yes |
| auth | 20 | 0.03 | 73.5 | 91.3 | 144.1 | 0.000% | yes |
| ui | 5977 | 8.76 | 32.9 | 87.0 | 437.1 | 0.050% | yes |
| mcp | 1201 | 1.76 | 27.6 | 59.5 | 98.9 | 0.000% | yes |
| usage-post | 3001 | 4.4 | 25.7 | 56.2 | 102.0 | 0.000% | yes |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 67.1 | 82.1 | 1508.7 | 1521.0 |
| db | 50.5 | 89.8 | 3211.7 | 3667.0 |
| ingress | 7.7 | 9.9 | 122.5 | 128.0 |
| mcp | 1.8 | 14.2 | 141.1 | 142.0 |
| platform: argocd | 2.5 | 9.6 | 714.3 | 826.0 |
| platform: cert-manager | 0.5 | 0.6 | 135.1 | 136.0 |
| platform: cnpg-system | 0.4 | 0.5 | 60.8 | 61.0 |
| platform: keda | 0.9 | 1.0 | 168.3 | 170.0 |
| platform: kube-system | 1.2 | 1.6 | 113.0 | 115.0 |
| platform: monitoring | 8.3 | 14.7 | 1168.6 | 1210.0 |
| web | 0.2 | 0.2 | 4.0 | 4.0 |
| worker | 1.9 | 10.1 | 198.0 | 199.0 |
| (all nodes) | 183.8 | 386.3 | 11601.6 | 12106.1 |

Idle before the load (all nodes): CPU 66.5 %, memory 10585.2 MiB.

Container restarts during the load: none.

```
{
 "k6 summary collected": true,
 "requests": 33605,
 "error_rate": 0.00036,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": true,
 "reconciles": true
}
```

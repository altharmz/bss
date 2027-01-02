# lab steady (2027-01-01T14:21:11+00:00)

Verdict: **FAIL**. Run manifest bench-lab-100k-20270101T141311; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 15001 | 22.05 | 21.6 | 55.1 | 102.8 | 0.033% | yes |
| list | 3001 | 4.41 | 40.2 | 100.7 | 166.3 | 0.033% | yes |
| write | 5452 | 8.01 | 43.1 | 131.9 | 214.8 | 0.018% | yes |
| auth | 20 | 0.03 | 70.5 | 82.3 | 84.9 | 0.000% | yes |
| ui | 5823 | 8.56 | 38.2 | 102.3 | 878.5 | 0.155% | no |
| mcp | 1201 | 1.77 | 27.8 | 64.7 | 110.3 | 0.000% | yes |
| usage-post | 3001 | 4.41 | 32.7 | 70.9 | 118.6 | 0.100% | no |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 73.4 | 92.9 | 1470.8 | 1479.0 |
| db | 55.9 | 98.1 | 4135.6 | 4498.0 |
| ingress | 7.7 | 9.8 | 142.0 | 147.0 |
| mcp | 1.7 | 12.7 | 141.3 | 156.0 |
| platform: argocd | 2.3 | 14.7 | 601.9 | 725.0 |
| platform: cert-manager | 0.4 | 0.6 | 122.4 | 127.0 |
| platform: cnpg-system | 0.5 | 0.6 | 59.8 | 63.0 |
| platform: keda | 0.9 | 1.2 | 157.8 | 163.0 |
| platform: kube-system | 1.2 | 1.5 | 101.8 | 106.0 |
| platform: monitoring | 7.7 | 11.5 | 1224.0 | 1239.0 |
| web | 0.2 | 0.2 | 8.0 | 8.0 |
| worker | 2.0 | 9.7 | 183.7 | 184.0 |
| (all nodes) | 186.2 | 339.4 | 12176.6 | 12573.3 |

Idle before the load (all nodes): CPU 45.5 %, memory 11396.4 MiB.

Container restarts during the load: none.

```
{
 "k6 summary collected": true,
 "requests": 33502,
 "error_rate": 0.00057,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": false,
 "reconciles": true
}
```

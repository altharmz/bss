# lab steady (2027-01-02T08:35:21+00:00)

Verdict: **FAIL**. Run manifest bench-lab-100k-20270102T082618; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 15001 | 22.11 | 18.7 | 46.1 | 83.0 | 0.053% | yes |
| list | 3001 | 4.42 | 35.1 | 80.1 | 127.4 | 0.067% | yes |
| write | 5461 | 8.05 | 40.2 | 122.0 | 177.2 | 0.037% | yes |
| auth | 20 | 0.03 | 73.5 | 99.6 | 102.6 | 0.000% | yes |
| ui | 6153 | 9.07 | 33.1 | 89.7 | 662.4 | 0.276% | no |
| mcp | 1201 | 1.77 | 27.4 | 58.9 | 94.7 | 0.000% | yes |
| usage-post | 3001 | 4.42 | 25.6 | 55.2 | 95.1 | 0.067% | yes |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 68.2 | 84.3 | 1492.9 | 1504.0 |
| db | 51.1 | 92.7 | 3309.6 | 3694.0 |
| ingress | 7.6 | 9.8 | 119.9 | 130.0 |
| mcp | 1.9 | 10.5 | 141.0 | 141.0 |
| platform: argocd | 2.7 | 10.6 | 706.0 | 799.0 |
| platform: cert-manager | 0.5 | 0.6 | 135.0 | 135.0 |
| platform: cnpg-system | 0.4 | 0.6 | 59.9 | 60.0 |
| platform: keda | 0.9 | 1.0 | 166.5 | 167.0 |
| platform: kube-system | 1.2 | 1.5 | 114.1 | 116.0 |
| platform: monitoring | 8.3 | 12.2 | 1157.6 | 1200.0 |
| web | 0.2 | 0.2 | 4.0 | 5.0 |
| worker | 1.9 | 10.9 | 185.0 | 185.0 |
| (all nodes) | 198.1 | 385.8 | 11611.1 | 12020.1 |

Idle before the load (all nodes): CPU 66.4 %, memory 10748.0 MiB.

Container restarts during the load: none.

```
{
 "k6 summary collected": true,
 "requests": 33841,
 "error_rate": 0.00092,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": true,
 "reconciles": true
}
```

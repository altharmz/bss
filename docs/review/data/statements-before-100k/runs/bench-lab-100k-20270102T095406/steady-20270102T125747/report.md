# lab steady (2027-01-02T10:02:33+00:00)

Verdict: **PASS**. Run manifest bench-lab-100k-20270102T095406; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 15000 | 21.96 | 21.6 | 52.7 | 94.3 | 0.027% | yes |
| list | 3001 | 4.39 | 38.7 | 86.2 | 145.5 | 0.000% | yes |
| write | 5357 | 7.84 | 43.4 | 129.0 | 185.6 | 0.000% | yes |
| auth | 20 | 0.03 | 68.6 | 89.0 | 107.6 | 0.000% | yes |
| ui | 5982 | 8.76 | 39.3 | 94.0 | 467.3 | 0.017% | yes |
| mcp | 1201 | 1.76 | 28.4 | 67.4 | 126.7 | 0.000% | yes |
| usage-post | 3000 | 4.39 | 32.3 | 67.6 | 98.5 | 0.000% | yes |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 74.1 | 90.1 | 1480.4 | 1491.0 |
| db | 55.4 | 112.6 | 3454.0 | 3952.0 |
| ingress | 7.7 | 9.3 | 125.8 | 134.0 |
| mcp | 1.8 | 10.0 | 142.0 | 142.0 |
| platform: argocd | 2.4 | 15.4 | 748.2 | 875.0 |
| platform: cert-manager | 0.5 | 0.6 | 138.0 | 139.0 |
| platform: cnpg-system | 0.4 | 0.6 | 63.0 | 63.0 |
| platform: keda | 0.9 | 1.0 | 169.0 | 169.0 |
| platform: kube-system | 1.2 | 1.6 | 112.7 | 114.0 |
| platform: monitoring | 8.1 | 12.3 | 1230.6 | 1251.0 |
| web | 0.2 | 0.2 | 6.0 | 6.0 |
| worker | 1.9 | 12.1 | 185.1 | 188.0 |
| (all nodes) | 226.1 | 361.4 | 12049.5 | 12647.2 |

Idle before the load (all nodes): CPU 88.5 %, memory 10669.2 MiB.

Container restarts during the load: none.

```
{
 "k6 summary collected": true,
 "requests": 33564,
 "error_rate": 0.00015,
 "all endpoint groups measured": true,
 "every group meets the targets": true,
 "no dropped iterations": true,
 "reconciles": true
}
```

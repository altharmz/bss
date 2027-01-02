# lab steady (2027-01-01T23:57:51+00:00)

Verdict: **FAIL**. Run manifest bench-lab-100k-20270101T234931; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 15001 | 22.12 | 21.6 | 54.9 | 101.9 | 0.047% | yes |
| list | 3001 | 4.43 | 38.7 | 92.6 | 153.7 | 0.033% | yes |
| write | 5448 | 8.03 | 41.9 | 135.6 | 220.5 | 0.000% | yes |
| auth | 20 | 0.03 | 69.1 | 102.4 | 103.2 | 0.000% | yes |
| ui | 6105 | 9.0 | 38.6 | 98.1 | 645.9 | 0.131% | no |
| mcp | 1201 | 1.77 | 29.8 | 68.5 | 107.4 | 0.000% | yes |
| usage-post | 3001 | 4.43 | 30.3 | 68.4 | 122.4 | 0.067% | yes |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 75.6 | 99.6 | 1518.2 | 1541.0 |
| db | 54.6 | 106.3 | 3793.9 | 4196.0 |
| ingress | 7.5 | 9.2 | 132.3 | 137.0 |
| mcp | 1.7 | 14.0 | 148.0 | 148.0 |
| platform: argocd | 2.5 | 17.7 | 583.2 | 670.0 |
| platform: cert-manager | 0.4 | 0.6 | 112.8 | 113.0 |
| platform: cnpg-system | 0.4 | 0.6 | 52.0 | 52.0 |
| platform: keda | 0.9 | 1.1 | 140.4 | 141.0 |
| platform: kube-system | 1.3 | 1.5 | 95.2 | 98.0 |
| platform: monitoring | 7.9 | 12.1 | 1106.4 | 1121.0 |
| platform: traces | 1.5 | 9.8 | 188.6 | 247.0 |
| web | 0.2 | 0.2 | 5.0 | 6.0 |
| worker | 2.2 | 11.3 | 191.6 | 193.0 |
| (all nodes) | 199.2 | 339.8 | 13034.7 | 13453.7 |

Idle before the load (all nodes): CPU 56.8 %, memory 12052.4 MiB.

| Traced requests | Count | p50 ms | p95 ms | Connection wait | SQL | The rest | Statements | ms each |
|---|---|---|---|---|---|---|---|---|
| run | 300 | 25.7 | 92.2 | 2.7 ms, 8% | 18.7 ms, 53% | 14.1 ms, 40% | 11.6 | 1.61 |

Container restarts during the load: none.

```
{
 "k6 summary collected": true,
 "requests": 33780,
 "error_rate": 0.00053,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": true,
 "reconciles": true
}
```

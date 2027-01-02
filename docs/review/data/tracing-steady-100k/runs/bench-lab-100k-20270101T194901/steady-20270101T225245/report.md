# lab steady (2027-01-01T19:57:27+00:00)

Verdict: **FAIL**. Run manifest bench-lab-100k-20270101T194901; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 15001 | 22.03 | 26.0 | 76.1 | 157.5 | 0.033% | yes |
| list | 3001 | 4.41 | 45.2 | 126.0 | 212.6 | 0.000% | yes |
| write | 5393 | 7.92 | 52.5 | 173.1 | 300.7 | 0.000% | yes |
| auth | 20 | 0.03 | 73.6 | 101.6 | 110.5 | 0.000% | yes |
| ui | 5990 | 8.8 | 46.6 | 132.1 | 733.0 | 0.167% | no |
| mcp | 1201 | 1.76 | 33.9 | 85.8 | 153.7 | 0.000% | yes |
| usage-post | 3001 | 4.41 | 37.8 | 97.2 | 184.4 | 0.000% | yes |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 91.7 | 111.6 | 1508.3 | 1521.0 |
| db | 57.9 | 98.1 | 3757.4 | 4158.0 |
| ingress | 7.4 | 9.4 | 134.9 | 142.0 |
| mcp | 1.9 | 14.1 | 142.7 | 143.0 |
| platform: argocd | 2.5 | 12.1 | 576.2 | 669.0 |
| platform: cert-manager | 0.5 | 0.7 | 101.4 | 102.0 |
| platform: cnpg-system | 0.4 | 0.5 | 48.5 | 49.0 |
| platform: keda | 0.8 | 1.1 | 139.1 | 140.0 |
| platform: kube-system | 1.2 | 1.4 | 95.4 | 97.0 |
| platform: monitoring | 7.9 | 11.4 | 1236.8 | 1256.0 |
| platform: traces | 4.4 | 26.6 | 226.9 | 303.0 |
| web | 0.2 | 0.2 | 6.0 | 6.0 |
| worker | 2.3 | 10.8 | 192.9 | 194.0 |
| (all nodes) | 231.1 | 401.2 | 12711.5 | 13178.9 |

Idle before the load (all nodes): CPU 130.9 %, memory 11607.2 MiB.

| Traced requests | Count | p50 ms | p95 ms | Connection wait | SQL | The rest | Statements | ms each |
|---|---|---|---|---|---|---|---|---|
| run | 300 | 29.4 | 97.5 | 2.7 ms, 7% | 19.1 ms, 51% | 15.7 ms, 42% | 10.7 | 1.78 |

Container restarts during the load: none.

```
{
 "k6 summary collected": true,
 "requests": 33610,
 "error_rate": 0.00045,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": true,
 "reconciles": true
}
```

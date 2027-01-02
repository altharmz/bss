# lab steady (2027-01-01T14:52:27+00:00)

Verdict: **FAIL**. Run manifest bench-lab-100k-20270101T144350; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 15001 | 22.0 | 22.6 | 59.6 | 116.4 | 0.060% | yes |
| list | 3000 | 4.4 | 40.0 | 96.5 | 160.7 | 0.067% | yes |
| write | 5353 | 7.85 | 45.0 | 140.0 | 228.6 | 0.019% | yes |
| auth | 20 | 0.03 | 71.5 | 87.2 | 89.6 | 0.000% | yes |
| ui | 6087 | 8.93 | 42.1 | 114.0 | 786.1 | 0.230% | no |
| mcp | 1200 | 1.76 | 31.6 | 75.5 | 130.1 | 0.000% | yes |
| usage-post | 3000 | 4.4 | 33.0 | 76.4 | 134.9 | 0.067% | yes |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 77.9 | 91.7 | 1509.0 | 1531.0 |
| db | 57.3 | 98.6 | 3837.5 | 4248.0 |
| ingress | 7.8 | 9.3 | 132.3 | 147.0 |
| mcp | 2.1 | 14.9 | 147.2 | 148.0 |
| platform: argocd | 2.7 | 9.8 | 549.2 | 653.0 |
| platform: cert-manager | 0.4 | 0.6 | 113.7 | 118.0 |
| platform: cnpg-system | 0.5 | 0.7 | 56.0 | 58.0 |
| platform: keda | 0.9 | 1.0 | 139.1 | 149.0 |
| platform: kube-system | 1.3 | 1.7 | 93.3 | 99.0 |
| platform: monitoring | 8.2 | 25.9 | 1238.7 | 1302.0 |
| platform: traces | 1.3 | 5.5 | 143.1 | 189.0 |
| web | 0.2 | 0.2 | 7.0 | 8.0 |
| worker | 1.9 | 9.3 | 192.6 | 194.0 |
| (all nodes) | 212.4 | 389.3 | 12005.2 | 12451.7 |

Idle before the load (all nodes): CPU 72.9 %, memory 11214.4 MiB.

| Traced requests | Count | p50 ms | p95 ms | Connection wait | SQL | The rest | Statements | ms each |
|---|---|---|---|---|---|---|---|---|
| run | 300 | 25.8 | 104.1 | 2.8 ms, 8% | 17.7 ms, 50% | 15.2 ms, 43% | 10.7 | 1.66 |

Container restarts during the load: none.

```
{
 "k6 summary collected": true,
 "requests": 33664,
 "error_rate": 0.00083,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": true,
 "reconciles": true
}
```

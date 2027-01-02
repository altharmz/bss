# lab steady (2027-01-01T15:24:22+00:00)

Verdict: **FAIL**. Run manifest bench-lab-100k-20270101T151511; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 15000 | 22.02 | 26.6 | 83.9 | 183.9 | 0.007% | yes |
| list | 3001 | 4.41 | 47.7 | 130.9 | 229.1 | 0.000% | yes |
| write | 5348 | 7.85 | 53.3 | 181.0 | 343.6 | 0.000% | yes |
| auth | 20 | 0.03 | 72.2 | 102.3 | 105.9 | 0.000% | yes |
| ui | 5970 | 8.77 | 48.7 | 145.4 | 457.4 | 0.034% | yes |
| mcp | 1201 | 1.76 | 36.3 | 108.7 | 197.9 | 0.000% | yes |
| usage-post | 3001 | 4.41 | 38.0 | 100.1 | 191.0 | 0.000% | yes |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 92.6 | 123.5 | 1540.0 | 1551.0 |
| db | 57.7 | 96.6 | 3487.7 | 3921.0 |
| ingress | 7.5 | 10.4 | 128.4 | 134.0 |
| mcp | 1.9 | 14.1 | 152.3 | 153.0 |
| platform: argocd | 3.0 | 12.6 | 592.3 | 709.0 |
| platform: cert-manager | 0.4 | 0.7 | 113.6 | 115.0 |
| platform: cnpg-system | 0.5 | 0.6 | 55.0 | 56.0 |
| platform: keda | 0.9 | 1.2 | 168.0 | 176.0 |
| platform: kube-system | 1.2 | 1.6 | 101.0 | 104.0 |
| platform: monitoring | 8.5 | 33.7 | 1227.6 | 1478.0 |
| platform: traces | 4.7 | 35.8 | 178.7 | 236.0 |
| web | 0.2 | 0.2 | 7.0 | 7.0 |
| worker | 2.6 | 11.8 | 195.3 | 196.0 |
| (all nodes) | 242.6 | 377.0 | 12058.1 | 12597.7 |

Idle before the load (all nodes): CPU 83.0 %, memory 10837.1 MiB.

| Traced requests | Count | p50 ms | p95 ms | Connection wait | SQL | The rest | Statements | ms each |
|---|---|---|---|---|---|---|---|---|
| run | 300 | 26.7 | 91.9 | 2.6 ms, 7% | 19.1 ms, 52% | 15.1 ms, 41% | 10.4 | 1.83 |

Container restarts during the load: none.

```
{
 "k6 summary collected": true,
 "requests": 33544,
 "error_rate": 9e-05,
 "all endpoint groups measured": true,
 "every group meets the targets": true,
 "no dropped iterations": false,
 "reconciles": true
}
```

# lab steady (2027-01-01T23:29:31+00:00)

Verdict: **PASS**. Run manifest bench-lab-100k-20270101T232102; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 15001 | 22.12 | 21.8 | 58.6 | 113.5 | 0.007% | yes |
| list | 3001 | 4.43 | 39.8 | 98.5 | 158.2 | 0.000% | yes |
| write | 5417 | 7.99 | 44.1 | 143.6 | 206.8 | 0.000% | yes |
| auth | 20 | 0.03 | 71.3 | 80.5 | 80.7 | 0.000% | yes |
| ui | 6055 | 8.93 | 39.9 | 107.3 | 409.2 | 0.017% | yes |
| mcp | 1200 | 1.77 | 30.4 | 87.7 | 140.6 | 0.000% | yes |
| usage-post | 3000 | 4.42 | 32.2 | 78.9 | 132.6 | 0.000% | yes |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 76.5 | 91.9 | 1538.5 | 1558.0 |
| db | 57.6 | 107.0 | 3921.6 | 4354.0 |
| ingress | 7.7 | 9.9 | 133.4 | 138.0 |
| mcp | 1.8 | 15.1 | 148.0 | 148.0 |
| platform: argocd | 2.2 | 10.0 | 546.1 | 659.0 |
| platform: cert-manager | 0.5 | 0.7 | 111.8 | 113.0 |
| platform: cnpg-system | 0.5 | 0.5 | 52.0 | 52.0 |
| platform: keda | 0.8 | 1.0 | 139.5 | 140.0 |
| platform: kube-system | 1.2 | 1.4 | 96.2 | 98.0 |
| platform: monitoring | 7.9 | 12.7 | 1067.9 | 1097.0 |
| platform: traces | 1.5 | 12.8 | 187.8 | 227.0 |
| web | 0.2 | 0.2 | 5.0 | 6.0 |
| worker | 2.2 | 8.4 | 186.3 | 188.0 |
| (all nodes) | 209.2 | 362.8 | 13154.7 | 13681.1 |

Idle before the load (all nodes): CPU 62.4 %, memory 11969.4 MiB.

| Traced requests | Count | p50 ms | p95 ms | Connection wait | SQL | The rest | Statements | ms each |
|---|---|---|---|---|---|---|---|---|
| run | 300 | 25.5 | 80.7 | 2.5 ms, 7% | 18.5 ms, 52% | 14.8 ms, 41% | 12 | 1.54 |

Container restarts during the load: none.

```
{
 "k6 summary collected": true,
 "requests": 33697,
 "error_rate": 6e-05,
 "all endpoint groups measured": true,
 "every group meets the targets": true,
 "no dropped iterations": true,
 "reconciles": true
}
```

# lab steady (2027-01-01T19:26:51+00:00)

Verdict: **PASS**. Run manifest bench-lab-100k-20270101T191831; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 15001 | 22.04 | 22.6 | 61.4 | 121.5 | 0.027% | yes |
| list | 3000 | 4.41 | 42.0 | 105.7 | 174.8 | 0.067% | yes |
| write | 5297 | 7.78 | 46.6 | 141.5 | 226.9 | 0.019% | yes |
| auth | 20 | 0.03 | 71.9 | 97.2 | 112.9 | 0.000% | yes |
| ui | 5985 | 8.79 | 40.8 | 116.8 | 588.0 | 0.084% | yes |
| mcp | 1201 | 1.76 | 33.7 | 89.2 | 136.0 | 0.000% | yes |
| usage-post | 3001 | 4.41 | 33.5 | 77.3 | 137.0 | 0.067% | yes |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 77.6 | 95.4 | 1483.3 | 1502.0 |
| db | 57.8 | 118.9 | 3561.1 | 4067.0 |
| ingress | 7.7 | 9.5 | 132.4 | 137.0 |
| mcp | 1.8 | 14.9 | 161.1 | 162.0 |
| platform: argocd | 2.6 | 10.8 | 571.0 | 674.0 |
| platform: cert-manager | 0.5 | 0.7 | 96.8 | 98.0 |
| platform: cnpg-system | 0.5 | 0.6 | 48.1 | 49.0 |
| platform: keda | 0.9 | 1.1 | 135.6 | 137.0 |
| platform: kube-system | 1.3 | 1.5 | 92.3 | 93.0 |
| platform: monitoring | 8.2 | 11.5 | 1149.3 | 1172.0 |
| platform: traces | 1.4 | 3.7 | 247.3 | 290.0 |
| web | 0.2 | 0.2 | 6.0 | 6.0 |
| worker | 2.0 | 11.2 | 194.0 | 194.0 |
| (all nodes) | 209.4 | 407.4 | 12390.4 | 12949.9 |

Idle before the load (all nodes): CPU 56.7 %, memory 11095.9 MiB.

| Traced requests | Count | p50 ms | p95 ms | Connection wait | SQL | The rest | Statements | ms each |
|---|---|---|---|---|---|---|---|---|
| run | 300 | 28.0 | 94.8 | 3.0 ms, 8% | 18.0 ms, 49% | 15.8 ms, 43% | 10.6 | 1.7 |

Container restarts during the load: none.

```
{
 "k6 summary collected": true,
 "requests": 33508,
 "error_rate": 0.00042,
 "all endpoint groups measured": true,
 "every group meets the targets": true,
 "no dropped iterations": true,
 "reconciles": true
}
```

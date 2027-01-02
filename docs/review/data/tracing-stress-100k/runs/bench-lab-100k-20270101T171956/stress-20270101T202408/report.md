# lab stress (2027-01-01T17:29:08+00:00)

Verdict: **a ceiling, no verdict**. Run manifest bench-lab-100k-20270101T171956; the nodes on cpuset 4-7, k6 on 8-9; api held at 1 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 72749 | 62.4 | 64.6 | 317.4 | 431.6 | 40.585% | no |
| list | 14549 | 12.48 | 86.7 | 368.1 | 499.5 | 40.133% | no |
| write | 19567 | 16.78 | 101.5 | 585.4 | 818.9 | 35.744% | no |
| auth | 20 | 0.02 | 74.1 | 91.6 | 96.2 | 0.000% | yes |
| ui | 18303 | 15.7 | 61.5 | 273.6 | 386.6 | 43.102% | no |
| mcp | 5820 | 4.99 | 58.0 | 266.1 | 391.3 | 0.000% | yes |
| usage-post | 14549 | 12.48 | 50.8 | 296.0 | 400.4 | 47.158% | no |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 136.7 | 179.3 | 345.2 | 350.0 |
| db | 68.4 | 101.9 | 3255.0 | 3595.0 |
| ingress | 18.0 | 34.6 | 161.5 | 200.0 |
| mcp | 5.2 | 45.2 | 154.7 | 178.0 |
| platform: argocd | 3.0 | 16.0 | 618.8 | 743.0 |
| platform: cert-manager | 0.4 | 0.8 | 120.5 | 121.0 |
| platform: cnpg-system | 0.5 | 0.7 | 58.1 | 59.0 |
| platform: keda | 0.9 | 1.2 | 174.0 | 174.0 |
| platform: kube-system | 1.3 | 1.6 | 103.7 | 108.0 |
| platform: monitoring | 8.9 | 15.2 | 1225.5 | 1257.0 |
| platform: traces | 1.4 | 4.4 | 180.1 | 236.0 |
| web | 0.2 | 0.2 | 7.0 | 7.0 |
| worker | 2.4 | 11.9 | 190.7 | 193.0 |
| (all nodes) | 295.9 | 389.7 | 11143.9 | 11660.2 |

Idle before the load (all nodes): CPU 95.8 %, memory 10409.8 MiB.

| Traced requests | Count | p50 ms | p95 ms | Connection wait | SQL | The rest | Statements | ms each |
|---|---|---|---|---|---|---|---|---|
| 1 | 300 | 36.2 | 120.7 | 3.9 ms, 8% | 23.6 ms, 50% | 20.0 ms, 42% | 10.7 | 2.21 |
| 2 | 299 | 105.6 | 285.4 | 9.8 ms, 8% | 57.1 ms, 48% | 52.8 ms, 44% | 8.3 | 6.92 |
| 3 | 299 | 130.5 | 320.7 | 9.5 ms, 8% | 60.4 ms, 48% | 55.7 ms, 44% | 6.6 | 9.17 |
| 5 | 300 | 1.2 | 369.7 | 7.6 ms, 8% | 39.7 ms, 43% | 45.1 ms, 49% | 3.8 | 10.39 |

Container restarts during the load: none.

```
{
 "k6 summary collected": true,
 "requests": 145560,
 "error_rate": 0.39233,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": true,
 "reconciles": true
}
```

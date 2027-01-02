# lab steady (2027-01-01T23:05:05+00:00)

Verdict: **FAIL**. Run manifest bench-lab-100k-20270101T225600; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 15001 | 22.04 | 21.9 | 57.8 | 111.6 | 0.020% | yes |
| list | 3001 | 4.41 | 39.5 | 96.6 | 161.2 | 0.067% | yes |
| write | 5426 | 7.97 | 42.7 | 141.5 | 231.2 | 0.037% | yes |
| auth | 20 | 0.03 | 72.3 | 86.7 | 96.2 | 0.000% | yes |
| ui | 6110 | 8.98 | 40.5 | 108.7 | 654.3 | 0.262% | no |
| mcp | 1200 | 1.76 | 31.1 | 76.6 | 146.0 | 0.000% | yes |
| usage-post | 3001 | 4.41 | 31.7 | 72.9 | 135.8 | 0.033% | yes |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 77.0 | 100.0 | 1524.1 | 1548.0 |
| db | 56.9 | 108.5 | 3674.8 | 4089.0 |
| ingress | 7.6 | 9.5 | 127.6 | 138.0 |
| mcp | 1.9 | 14.4 | 147.6 | 168.0 |
| platform: argocd | 2.9 | 15.2 | 593.7 | 663.0 |
| platform: cert-manager | 0.4 | 0.7 | 110.0 | 111.0 |
| platform: cnpg-system | 0.4 | 0.6 | 50.0 | 51.0 |
| platform: keda | 0.9 | 1.1 | 135.8 | 139.0 |
| platform: kube-system | 1.3 | 1.7 | 92.8 | 97.0 |
| platform: monitoring | 8.1 | 12.6 | 1039.3 | 1066.0 |
| platform: traces | 1.2 | 3.3 | 144.3 | 194.0 |
| web | 0.2 | 0.2 | 5.0 | 6.0 |
| worker | 2.0 | 8.7 | 193.8 | 195.0 |
| (all nodes) | 239.2 | 373.7 | 12825.0 | 13161.6 |

Idle before the load (all nodes): CPU 79.7 %, memory 11930.4 MiB.

| Traced requests | Count | p50 ms | p95 ms | Connection wait | SQL | The rest | Statements | ms each |
|---|---|---|---|---|---|---|---|---|
| run | 300 | 24.2 | 76.0 | 2.6 ms, 8% | 16.8 ms, 50% | 13.8 ms, 42% | 10.4 | 1.61 |

Container restarts during the load: none.

```
{
 "k6 summary collected": true,
 "requests": 33762,
 "error_rate": 0.00071,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": true,
 "reconciles": true
}
```

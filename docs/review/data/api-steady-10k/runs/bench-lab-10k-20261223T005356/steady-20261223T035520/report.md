# lab steady (2026-12-23T01:07:55+00:00)

Verdict: **PASS**. Run manifest bench-lab-10k-20261223T005356; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 45000 | 23.92 | 22.4 | 59.4 | 115.9 | 0.000% | yes |
| list | 9001 | 4.79 | 40.4 | 101.1 | 164.3 | 0.000% | yes |
| write | 16285 | 8.66 | 43.4 | 107.7 | 172.4 | 0.000% | yes |
| auth | 20 | 0.01 | 78.5 | 98.2 | 102.8 | 0.000% | yes |
| ui | 17991 | 9.56 | 43.9 | 111.9 | 204.8 | 0.000% | yes |
| mcp | 3601 | 1.91 | 30.3 | 78.6 | 138.5 | 0.000% | yes |
| usage-post | 9001 | 4.79 | 35.7 | 81.5 | 144.5 | 0.000% | yes |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 83.1 | 102.6 | 1368.3 | 1378.0 |
| db | 52.5 | 84.5 | 2350.8 | 2464.0 |
| ingress | 8.7 | 10.6 | 145.4 | 158.0 |
| mcp | 1.8 | 17.4 | 147.0 | 147.0 |
| platform: argocd | 2.8 | 10.9 | 670.9 | 777.0 |
| platform: cert-manager | 0.5 | 0.8 | 142.0 | 142.0 |
| platform: cnpg-system | 0.4 | 0.7 | 69.0 | 70.0 |
| platform: keda | 0.9 | 1.2 | 187.0 | 187.0 |
| platform: kube-system | 1.2 | 1.5 | 103.3 | 106.0 |
| platform: monitoring | 7.5 | 9.9 | 1208.6 | 1248.0 |
| web | 0.2 | 0.2 | 10.0 | 10.0 |
| worker | 5.3 | 40.3 | 181.1 | 183.0 |
| (all nodes) | 210.4 | 394.9 | 9599.9 | 9890.1 |

Idle before the load (all nodes): CPU 53.4 %, memory 8754.7 MiB.

```
{
 "k6 summary collected": true,
 "requests": 100902,
 "error_rate": 0,
 "all endpoint groups measured": true,
 "every group meets the targets": true,
 "no dropped iterations": true,
 "reconciles": true
}
```

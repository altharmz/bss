# lab steady (2026-12-23T00:21:07+00:00)

Verdict: **FAIL**. Run manifest bench-lab-10k-20261223T000551; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 45001 | 23.95 | 22.4 | 58.4 | 120.0 | 0.000% | yes |
| list | 9001 | 4.79 | 38.4 | 98.9 | 169.9 | 0.000% | yes |
| write | 16220 | 8.63 | 43.4 | 105.0 | 177.1 | 0.000% | yes |
| auth | 20 | 0.01 | 74.4 | 87.0 | 87.4 | 0.000% | yes |
| ui | 18136 | 9.65 | 43.1 | 110.6 | 206.4 | 0.000% | yes |
| mcp | 3601 | 1.92 | 30.6 | 75.6 | 133.5 | 0.000% | yes |
| usage-post | 9001 | 4.79 | 34.7 | 77.6 | 145.6 | 0.000% | yes |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 83.3 | 99.7 | 1421.8 | 1433.0 |
| db | 52.0 | 82.3 | 2530.7 | 2849.0 |
| ingress | 8.7 | 10.1 | 145.3 | 151.0 |
| mcp | 1.7 | 14.8 | 147.0 | 147.0 |
| platform: argocd | 2.9 | 12.8 | 674.3 | 811.0 |
| platform: cert-manager | 0.5 | 0.8 | 142.0 | 142.0 |
| platform: cnpg-system | 0.4 | 1.5 | 68.0 | 69.0 |
| platform: keda | 0.9 | 1.1 | 186.2 | 187.0 |
| platform: kube-system | 1.2 | 1.5 | 102.9 | 106.0 |
| platform: monitoring | 7.5 | 11.4 | 1221.6 | 1240.0 |
| web | 0.2 | 0.2 | 10.0 | 10.0 |
| worker | 4.9 | 40.5 | 181.0 | 181.0 |
| (all nodes) | 227.5 | 386.0 | 9839.3 | 10210.9 |

Idle before the load (all nodes): CPU 51.5 %, memory 8946.4 MiB.

```
{
 "k6 summary collected": true,
 "requests": 100983,
 "error_rate": 0,
 "all endpoint groups measured": true,
 "every group meets the targets": true,
 "no dropped iterations": false,
 "reconciles": true
}
```

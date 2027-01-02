# lab steady (2027-01-02T00:29:13+00:00)

Verdict: **FAIL**. Run manifest bench-lab-100k-20270102T002016; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 15001 | 21.96 | 20.8 | 53.0 | 100.0 | 0.013% | yes |
| list | 3001 | 4.39 | 37.9 | 91.1 | 152.3 | 0.000% | yes |
| write | 5280 | 7.73 | 42.1 | 126.6 | 186.3 | 0.019% | yes |
| auth | 20 | 0.03 | 71.2 | 106.7 | 121.7 | 0.000% | yes |
| ui | 5895 | 8.63 | 38.4 | 104.2 | 547.7 | 0.237% | no |
| mcp | 1201 | 1.76 | 27.5 | 66.1 | 101.1 | 0.000% | yes |
| usage-post | 3001 | 4.39 | 30.3 | 66.8 | 114.6 | 0.000% | yes |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 71.3 | 90.5 | 1482.1 | 1494.0 |
| db | 54.9 | 111.7 | 3593.5 | 4006.0 |
| ingress | 7.2 | 9.3 | 132.2 | 145.0 |
| mcp | 2.0 | 24.6 | 138.4 | 155.0 |
| platform: argocd | 2.4 | 8.6 | 565.2 | 658.0 |
| platform: cert-manager | 0.5 | 0.7 | 112.9 | 113.0 |
| platform: cnpg-system | 0.4 | 0.6 | 51.8 | 52.0 |
| platform: keda | 0.9 | 1.2 | 140.9 | 142.0 |
| platform: kube-system | 1.3 | 1.9 | 97.3 | 99.0 |
| platform: monitoring | 8.1 | 14.4 | 1273.0 | 1292.0 |
| web | 0.2 | 0.2 | 5.0 | 5.0 |
| worker | 1.8 | 7.7 | 181.3 | 184.0 |
| (all nodes) | 185.9 | 327.6 | 12840.9 | 13347.7 |

Idle before the load (all nodes): CPU 52.1 %, memory 11824.3 MiB.

Container restarts during the load: none.

```
{
 "k6 summary collected": true,
 "requests": 33402,
 "error_rate": 0.00051,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": true,
 "reconciles": true
}
```

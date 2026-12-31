# lab steady (2026-12-26T20:50:34+00:00)

Verdict: **PASS**. Run manifest bench-lab-100k-20261226T204247; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 45001 | 23.94 | 24.0 | 67.5 | 128.6 | 0.013% | yes |
| list | 9001 | 4.79 | 44.1 | 108.1 | 187.3 | 0.000% | yes |
| write | 16174 | 8.6 | 47.1 | 149.7 | 239.9 | 0.025% | yes |
| auth | 20 | 0.01 | 74.6 | 110.0 | 119.6 | 0.000% | yes |
| ui | 17822 | 9.48 | 43.1 | 111.0 | 193.9 | 0.056% | yes |
| mcp | 3601 | 1.92 | 35.3 | 86.8 | 143.1 | 0.000% | yes |
| usage-post | 9001 | 4.79 | 36.0 | 85.7 | 153.6 | 0.022% | yes |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 86.9 | 106.1 | 1534.0 | 1544.0 |
| db | 62.1 | 113.6 | 2655.4 | 2862.0 |
| ingress | 8.8 | 10.7 | 93.0 | 99.0 |
| mcp | 1.9 | 18.0 | 146.0 | 146.0 |
| platform: argocd | 2.6 | 18.9 | 525.2 | 649.0 |
| platform: cert-manager | 0.5 | 0.8 | 125.7 | 128.0 |
| platform: cnpg-system | 0.5 | 0.8 | 58.8 | 60.0 |
| platform: keda | 1.0 | 1.3 | 156.9 | 159.0 |
| platform: kube-system | 1.4 | 1.8 | 114.8 | 118.0 |
| platform: monitoring | 8.1 | 20.7 | 1124.2 | 1159.0 |
| web | 0.2 | 0.2 | 9.0 | 9.0 |
| worker | 2.4 | 11.9 | 193.0 | 194.0 |
| (all nodes) | 220.0 | 443.4 | 9312.2 | 9482.1 |

Idle before the load (all nodes): CPU 85.2 %, memory 8828.5 MiB.

```
{
 "k6 summary collected": true,
 "requests": 100623,
 "error_rate": 0.00022,
 "all endpoint groups measured": true,
 "every group meets the targets": true,
 "no dropped iterations": true,
 "reconciles": true
}
```

# lab stress (2026-12-27T20:41:59+00:00)

Verdict: **a ceiling, no verdict**. Run manifest bench-lab-100k-20261227T203340; the nodes on cpuset 4-7, k6 on 8-9; api left to its autoscaler (2 to 5 pods, ran 3 to 5).

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 171749 | 65.98 | 46.2 | 1343.4 | 2522.5 | 40.410% | no |
| list | 34350 | 13.2 | 76.7 | 1788.0 | 3128.1 | 39.112% | no |
| write | 47156 | 18.12 | 112.1 | 4023.9 | 6351.8 | 32.766% | no |
| auth | 20 | 0.01 | 72.5 | 89.1 | 94.8 | 0.000% | yes |
| ui | 42941 | 16.5 | 80.3 | 1244.4 | 2345.0 | 30.938% | no |
| mcp | 13739 | 5.28 | 44.3 | 1031.8 | 2012.2 | 0.000% | no |
| usage-post | 34349 | 13.2 | 58.4 | 1582.6 | 2834.5 | 40.385% | no |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 149.9 | 245.1 | 1301.9 | 1496.0 |
| billing-worker | 2.4 | 84.3 | 177.6 | 182.0 |
| db | 85.4 | 132.6 | 2478.7 | 3012.0 |
| ingress | 18.1 | 34.0 | 182.3 | 235.0 |
| mcp | 4.6 | 45.7 | 159.3 | 184.0 |
| platform: argocd | 5.2 | 91.3 | 600.4 | 730.0 |
| platform: cert-manager | 0.6 | 8.9 | 113.4 | 125.0 |
| platform: cnpg-system | 0.6 | 7.8 | 28.3 | 32.0 |
| platform: keda | 0.8 | 5.2 | 71.4 | 84.0 |
| platform: kube-system | 1.3 | 3.3 | 84.8 | 88.0 |
| platform: monitoring | 8.5 | 15.3 | 1145.7 | 1208.0 |
| web | 0.2 | 0.2 | 7.0 | 7.0 |
| worker | 1.5 | 12.5 | 192.1 | 193.0 |
| (all nodes) | 328.2 | 431.2 | 10031.2 | 11024.6 |

Idle before the load (all nodes): CPU 73.3 %, memory 8121.7 MiB.

```
{
 "k6 summary collected": true,
 "requests": 344307,
 "error_rate": 0.36434,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": false,
 "reconciles": true
}
```

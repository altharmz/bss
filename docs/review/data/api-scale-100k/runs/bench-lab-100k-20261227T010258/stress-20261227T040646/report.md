# lab stress (2026-12-27T01:11:44+00:00)

Verdict: **a ceiling, no verdict**. Run manifest bench-lab-100k-20261227T010258; the nodes on cpuset 4-7, k6 on 8-9; api held at 1 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 171749 | 65.97 | 63.3 | 350.0 | 478.9 | 44.637% | no |
| list | 34349 | 13.19 | 71.1 | 406.8 | 565.2 | 46.196% | no |
| write | 44937 | 17.26 | 97.6 | 628.2 | 896.4 | 39.580% | no |
| auth | 20 | 0.01 | 74.0 | 96.1 | 131.1 | 0.000% | yes |
| ui | 40588 | 15.59 | 61.9 | 295.3 | 422.9 | 45.772% | no |
| mcp | 13739 | 5.28 | 65.7 | 293.0 | 426.9 | 0.007% | yes |
| usage-post | 34350 | 13.19 | 48.9 | 330.5 | 453.6 | 52.000% | no |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 138.6 | 179.5 | 320.8 | 324.0 |
| db | 69.2 | 116.6 | 2380.2 | 2680.0 |
| ingress | 16.8 | 30.6 | 141.1 | 167.0 |
| mcp | 5.1 | 45.8 | 151.4 | 177.0 |
| platform: argocd | 2.7 | 18.0 | 564.2 | 711.0 |
| platform: cert-manager | 0.5 | 0.8 | 145.0 | 145.0 |
| platform: cnpg-system | 0.5 | 0.7 | 97.2 | 98.0 |
| platform: keda | 1.1 | 1.4 | 172.1 | 173.0 |
| platform: kube-system | 1.5 | 1.8 | 134.5 | 137.0 |
| platform: monitoring | 8.7 | 14.3 | 1244.6 | 1275.0 |
| web | 0.2 | 0.2 | 7.0 | 8.0 |
| worker | 2.6 | 15.9 | 178.0 | 181.0 |
| (all nodes) | 306.2 | 391.1 | 8394.6 | 8789.2 |

Idle before the load (all nodes): CPU 72.2 %, memory 7655.8 MiB.

```
{
 "k6 summary collected": true,
 "requests": 339735,
 "error_rate": 0.43198,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": true,
 "reconciles": true
}
```

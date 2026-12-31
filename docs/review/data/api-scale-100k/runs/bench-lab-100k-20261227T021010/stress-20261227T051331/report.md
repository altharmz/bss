# lab stress (2026-12-27T02:18:47+00:00)

Verdict: **a ceiling, no verdict**. Run manifest bench-lab-100k-20261227T021010; the nodes on cpuset 4-7, k6 on 8-9; api held at 4 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 171748 | 65.99 | 63.7 | 1243.1 | 2120.4 | 45.249% | no |
| list | 34349 | 13.2 | 69.9 | 1623.9 | 2590.9 | 46.485% | no |
| write | 45454 | 17.46 | 160.7 | 3364.9 | 5138.7 | 37.339% | no |
| auth | 20 | 0.01 | 76.0 | 101.9 | 114.3 | 0.000% | yes |
| ui | 40592 | 15.6 | 99.0 | 1216.6 | 2075.0 | 36.133% | no |
| mcp | 13739 | 5.28 | 69.7 | 1050.4 | 1922.5 | 0.015% | no |
| usage-post | 34349 | 13.2 | 79.8 | 1412.1 | 2262.8 | 44.607% | no |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 145.8 | 204.4 | 1198.5 | 1242.0 |
| billing-worker | 1.5 | 79.8 | 191.3 | 193.0 |
| db | 79.6 | 119.5 | 2394.3 | 2870.0 |
| ingress | 19.8 | 34.3 | 155.4 | 208.0 |
| mcp | 5.3 | 45.3 | 151.9 | 172.0 |
| platform: argocd | 6.3 | 65.6 | 568.3 | 808.0 |
| platform: cert-manager | 0.5 | 5.2 | 122.2 | 145.0 |
| platform: cnpg-system | 0.7 | 6.7 | 73.1 | 98.0 |
| platform: keda | 1.0 | 3.6 | 126.4 | 173.0 |
| platform: kube-system | 1.5 | 4.1 | 135.7 | 140.0 |
| platform: monitoring | 8.6 | 17.6 | 1186.3 | 1263.0 |
| web | 0.2 | 0.2 | 7.0 | 7.0 |
| worker | 1.3 | 11.2 | 179.9 | 187.0 |
| (all nodes) | 335.3 | 418.4 | 9683.9 | 10306.5 |

Idle before the load (all nodes): CPU 81.3 %, memory 8677.4 MiB.

```
{
 "k6 summary collected": true,
 "requests": 340254,
 "error_rate": 0.41335,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": true,
 "reconciles": true
}
```

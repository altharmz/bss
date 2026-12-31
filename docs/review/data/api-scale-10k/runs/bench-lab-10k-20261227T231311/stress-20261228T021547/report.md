# lab stress (2026-12-27T23:27:56+00:00)

Verdict: **a ceiling, no verdict**. Run manifest bench-lab-10k-20261227T231311; the nodes on cpuset 4-7, k6 on 8-9; api held at 2 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 171748 | 66.01 | 103.1 | 544.6 | 808.0 | 34.386% | no |
| list | 34350 | 13.2 | 125.7 | 743.7 | 1111.3 | 34.387% | no |
| write | 48405 | 18.6 | 150.2 | 1137.3 | 1692.0 | 28.388% | no |
| auth | 20 | 0.01 | 73.4 | 86.2 | 87.2 | 0.000% | yes |
| ui | 47023 | 18.07 | 96.4 | 542.2 | 844.7 | 32.452% | no |
| mcp | 13739 | 5.28 | 82.7 | 454.2 | 700.2 | 0.007% | yes |
| usage-post | 34349 | 13.2 | 102.5 | 603.2 | 865.9 | 37.821% | no |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 159.6 | 207.7 | 595.0 | 603.0 |
| db | 81.2 | 106.8 | 1418.3 | 1678.0 |
| ingress | 16.3 | 31.5 | 176.6 | 234.0 |
| mcp | 4.5 | 45.5 | 160.4 | 185.0 |
| platform: argocd | 2.7 | 18.0 | 603.1 | 757.0 |
| platform: cert-manager | 0.5 | 0.9 | 102.1 | 103.0 |
| platform: cnpg-system | 0.4 | 0.7 | 32.2 | 33.0 |
| platform: keda | 0.9 | 1.2 | 88.0 | 88.0 |
| platform: kube-system | 1.2 | 1.5 | 86.6 | 89.0 |
| platform: monitoring | 8.5 | 14.7 | 1114.1 | 1173.0 |
| web | 0.2 | 0.2 | 7.0 | 7.0 |
| worker | 4.3 | 19.8 | 181.0 | 181.0 |
| (all nodes) | 328.8 | 418.0 | 8589.7 | 9053.6 |

Idle before the load (all nodes): CPU 69.7 %, memory 7403.8 MiB.

```
{
 "k6 summary collected": true,
 "requests": 349637,
 "error_rate": 0.3228,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": true,
 "reconciles": true
}
```

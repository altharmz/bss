# lab stress (2026-12-27T22:21:10+00:00)

Verdict: **a ceiling, no verdict**. Run manifest bench-lab-10k-20261227T220635; the nodes on cpuset 4-7, k6 on 8-9; api held at 1 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 171749 | 66.0 | 66.5 | 320.8 | 427.1 | 42.290% | no |
| list | 34349 | 13.2 | 76.7 | 373.7 | 507.5 | 43.174% | no |
| write | 45928 | 17.65 | 106.6 | 594.4 | 852.1 | 37.226% | no |
| auth | 20 | 0.01 | 70.8 | 83.9 | 86.7 | 0.000% | yes |
| ui | 42585 | 16.36 | 56.9 | 284.4 | 390.5 | 45.685% | no |
| mcp | 13740 | 5.28 | 56.3 | 264.3 | 374.5 | 0.000% | yes |
| usage-post | 34349 | 13.2 | 48.8 | 320.1 | 426.7 | 49.396% | no |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 145.0 | 182.4 | 290.5 | 293.0 |
| db | 66.5 | 93.8 | 1090.3 | 1253.0 |
| ingress | 15.6 | 27.7 | 169.4 | 201.0 |
| mcp | 4.6 | 45.5 | 160.5 | 176.0 |
| platform: argocd | 3.0 | 21.8 | 635.8 | 752.0 |
| platform: cert-manager | 0.5 | 0.9 | 102.0 | 103.0 |
| platform: cnpg-system | 0.4 | 0.6 | 33.0 | 33.0 |
| platform: keda | 0.9 | 1.2 | 87.1 | 88.0 |
| platform: kube-system | 1.3 | 1.5 | 86.3 | 89.0 |
| platform: monitoring | 8.7 | 29.0 | 1198.0 | 1265.0 |
| web | 0.2 | 0.2 | 7.0 | 7.0 |
| worker | 4.8 | 28.2 | 181.0 | 181.0 |
| (all nodes) | 305.7 | 389.4 | 8012.5 | 8256.4 |

Idle before the load (all nodes): CPU 57.6 %, memory 7297.2 MiB.

```
{
 "k6 summary collected": true,
 "requests": 342723,
 "error_rate": 0.41136,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": true,
 "reconciles": true
}
```

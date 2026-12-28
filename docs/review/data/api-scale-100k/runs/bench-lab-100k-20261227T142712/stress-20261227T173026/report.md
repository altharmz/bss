# lab stress (2026-12-27T14:35:19+00:00)

Verdict: **a ceiling, no verdict**. Run manifest bench-lab-100k-20261227T142712; the nodes on cpuset 4-7, k6 on 8-9; api held at 2 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 171749 | 66.02 | 76.9 | 512.5 | 781.0 | 32.975% | no |
| list | 34349 | 13.2 | 88.3 | 666.1 | 1000.4 | 35.227% | no |
| write | 49025 | 18.85 | 124.3 | 1195.0 | 1737.7 | 26.727% | no |
| auth | 20 | 0.01 | 73.4 | 93.4 | 93.8 | 0.000% | yes |
| ui | 47570 | 18.29 | 78.5 | 468.1 | 737.0 | 31.055% | no |
| mcp | 13740 | 5.28 | 63.3 | 434.3 | 719.4 | 0.000% | yes |
| usage-post | 34349 | 13.2 | 82.5 | 533.1 | 785.0 | 34.085% | no |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 152.7 | 208.5 | 593.7 | 604.0 |
| billing-worker | 4.0 | 37.0 | 168.1 | 181.0 |
| db | 85.4 | 118.2 | 2541.4 | 2780.0 |
| ingress | 16.8 | 30.7 | 139.0 | 189.0 |
| mcp | 4.7 | 44.8 | 156.3 | 174.0 |
| platform: argocd | 2.8 | 19.7 | 528.7 | 646.0 |
| platform: cert-manager | 0.5 | 0.8 | 102.0 | 103.0 |
| platform: cnpg-system | 0.7 | 13.7 | 29.3 | 32.0 |
| platform: keda | 0.9 | 2.4 | 71.1 | 75.0 |
| platform: kube-system | 1.2 | 1.6 | 70.5 | 73.0 |
| platform: monitoring | 8.2 | 33.6 | 1113.0 | 1165.0 |
| web | 0.2 | 0.2 | 6.0 | 6.0 |
| worker | 1.9 | 9.2 | 178.1 | 179.0 |
| (all nodes) | 320.3 | 403.1 | 8717.6 | 9095.0 |

Idle before the load (all nodes): CPU 66.7 %, memory 7884.7 MiB.

```
{
 "k6 summary collected": true,
 "requests": 350805,
 "error_rate": 0.30877,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": true,
 "reconciles": true
}
```

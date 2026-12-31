# lab stress (2026-12-27T19:40:40+00:00)

Verdict: **a ceiling, no verdict**. Run manifest bench-lab-100k-20261227T193127; the nodes on cpuset 4-7, k6 on 8-9; api held at 3 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 171749 | 65.99 | 58.4 | 803.3 | 1325.4 | 37.238% | no |
| list | 34350 | 13.2 | 88.8 | 1093.5 | 1672.9 | 35.884% | no |
| write | 47981 | 18.44 | 117.6 | 2033.3 | 3036.2 | 29.422% | no |
| auth | 20 | 0.01 | 71.5 | 90.2 | 123.4 | 0.000% | yes |
| ui | 45621 | 17.53 | 75.8 | 739.9 | 1267.5 | 30.797% | no |
| mcp | 13736 | 5.28 | 63.1 | 670.6 | 1273.2 | 0.000% | yes |
| usage-post | 34350 | 13.2 | 58.2 | 869.5 | 1388.1 | 39.619% | no |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 150.8 | 205.7 | 940.7 | 959.0 |
| billing-worker | 1.5 | 34.4 | 175.6 | 182.0 |
| db | 83.0 | 120.3 | 2404.6 | 2735.0 |
| ingress | 17.7 | 36.2 | 174.4 | 238.0 |
| mcp | 4.8 | 45.5 | 159.2 | 185.0 |
| platform: argocd | 3.6 | 34.2 | 594.7 | 773.0 |
| platform: cert-manager | 0.5 | 0.7 | 120.0 | 121.0 |
| platform: cnpg-system | 0.7 | 15.0 | 29.9 | 35.0 |
| platform: keda | 1.0 | 3.1 | 73.5 | 83.0 |
| platform: kube-system | 1.2 | 2.2 | 80.2 | 83.0 |
| platform: monitoring | 8.6 | 16.8 | 1119.7 | 1189.0 |
| web | 0.2 | 0.2 | 7.0 | 7.0 |
| worker | 1.9 | 9.5 | 183.5 | 187.0 |
| (all nodes) | 333.9 | 411.7 | 9283.0 | 9837.3 |

Idle before the load (all nodes): CPU 76.9 %, memory 8294.1 MiB.

```
{
 "k6 summary collected": true,
 "requests": 347810,
 "error_rate": 0.33943,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": false,
 "reconciles": true
}
```

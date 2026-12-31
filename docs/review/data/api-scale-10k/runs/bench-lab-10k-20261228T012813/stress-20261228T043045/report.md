# lab stress (2026-12-28T01:43:41+00:00)

Verdict: **a ceiling, no verdict**. Run manifest bench-lab-10k-20261228T012813; the nodes on cpuset 4-7, k6 on 8-9; api held at 4 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 171749 | 65.99 | 68.8 | 1072.0 | 1775.1 | 38.028% | no |
| list | 34349 | 13.2 | 106.9 | 1526.7 | 2448.6 | 36.117% | no |
| write | 47628 | 18.3 | 138.8 | 2548.6 | 3915.0 | 30.224% | no |
| auth | 20 | 0.01 | 77.1 | 96.9 | 98.4 | 0.000% | yes |
| ui | 44812 | 17.22 | 95.2 | 1124.2 | 1962.0 | 30.338% | no |
| mcp | 13740 | 5.28 | 64.3 | 894.7 | 1535.0 | 0.007% | no |
| usage-post | 34349 | 13.2 | 82.6 | 1283.8 | 1999.4 | 38.444% | no |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 159.2 | 208.5 | 1182.2 | 1211.0 |
| db | 82.9 | 112.2 | 1999.7 | 2362.0 |
| ingress | 18.2 | 32.9 | 184.3 | 265.0 |
| mcp | 4.6 | 45.5 | 160.8 | 185.0 |
| platform: argocd | 3.1 | 12.7 | 608.2 | 732.0 |
| platform: cert-manager | 0.5 | 1.0 | 102.7 | 104.0 |
| platform: cnpg-system | 0.6 | 6.5 | 30.5 | 37.0 |
| platform: keda | 0.8 | 2.5 | 83.0 | 93.0 |
| platform: kube-system | 1.2 | 1.7 | 87.3 | 90.0 |
| platform: monitoring | 8.5 | 17.9 | 1132.2 | 1216.0 |
| web | 0.2 | 0.2 | 7.0 | 8.0 |
| worker | 2.9 | 21.6 | 183.0 | 189.0 |
| (all nodes) | 335.3 | 408.5 | 9854.6 | 10462.0 |

Idle before the load (all nodes): CPU 60.2 %, memory 8155.0 MiB.

```
{
 "k6 summary collected": true,
 "requests": 346650,
 "error_rate": 0.34304,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": false,
 "reconciles": true
}
```

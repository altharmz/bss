# lab steady (2027-01-02T09:34:16+00:00)

Verdict: **FAIL**. Run manifest bench-lab-100k-20270102T092603; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 15001 | 22.13 | 21.6 | 54.1 | 101.1 | 0.073% | yes |
| list | 3001 | 4.43 | 40.0 | 91.6 | 161.0 | 0.033% | yes |
| write | 5272 | 7.78 | 44.0 | 127.6 | 187.9 | 0.038% | yes |
| auth | 20 | 0.03 | 74.7 | 92.9 | 144.0 | 0.000% | yes |
| ui | 5849 | 8.63 | 38.0 | 101.3 | 742.0 | 0.137% | no |
| mcp | 1200 | 1.77 | 31.7 | 77.0 | 120.6 | 0.000% | yes |
| usage-post | 3000 | 4.43 | 32.1 | 71.8 | 116.4 | 0.033% | yes |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 73.6 | 88.2 | 1474.6 | 1483.0 |
| db | 57.6 | 104.4 | 3314.5 | 3629.0 |
| ingress | 7.6 | 9.6 | 123.7 | 128.0 |
| mcp | 1.9 | 23.5 | 141.0 | 141.0 |
| platform: argocd | 2.9 | 18.5 | 722.2 | 861.0 |
| platform: cert-manager | 0.4 | 0.7 | 136.0 | 136.0 |
| platform: cnpg-system | 0.5 | 0.6 | 61.0 | 62.0 |
| platform: keda | 0.9 | 1.1 | 168.8 | 169.0 |
| platform: kube-system | 1.3 | 1.6 | 113.7 | 115.0 |
| platform: monitoring | 8.8 | 14.1 | 1199.0 | 1231.0 |
| web | 0.2 | 0.2 | 5.0 | 5.0 |
| worker | 2.1 | 9.8 | 182.1 | 183.0 |
| (all nodes) | 189.6 | 363.9 | 11811.2 | 12186.4 |

Idle before the load (all nodes): CPU 52.6 %, memory 10765.4 MiB.

Container restarts during the load: none.

```
{
 "k6 summary collected": true,
 "requests": 33346,
 "error_rate": 0.00069,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": true,
 "reconciles": true
}
```

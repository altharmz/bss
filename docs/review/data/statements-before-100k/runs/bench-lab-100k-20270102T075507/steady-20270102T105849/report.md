# lab steady (2027-01-02T08:03:32+00:00)

Verdict: **FAIL**. Run manifest bench-lab-100k-20270102T075507; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 15001 | 22.09 | 21.0 | 54.8 | 108.1 | 0.040% | yes |
| list | 3001 | 4.42 | 38.0 | 89.5 | 170.6 | 0.067% | yes |
| write | 5372 | 7.91 | 42.8 | 128.8 | 236.3 | 0.019% | yes |
| auth | 20 | 0.03 | 71.7 | 93.1 | 109.7 | 0.000% | yes |
| ui | 5909 | 8.7 | 38.9 | 106.6 | 647.9 | 0.237% | no |
| mcp | 1201 | 1.77 | 27.8 | 62.6 | 111.8 | 0.000% | yes |
| usage-post | 3001 | 4.42 | 30.8 | 68.4 | 120.4 | 0.033% | yes |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 72.8 | 88.5 | 1475.0 | 1486.0 |
| db | 55.9 | 107.0 | 2948.9 | 3329.0 |
| ingress | 7.6 | 9.5 | 118.8 | 123.0 |
| mcp | 1.9 | 23.6 | 146.0 | 146.0 |
| platform: argocd | 2.4 | 9.5 | 708.9 | 798.0 |
| platform: cert-manager | 0.5 | 0.6 | 135.7 | 140.0 |
| platform: cnpg-system | 0.5 | 0.7 | 59.0 | 60.0 |
| platform: keda | 0.8 | 1.0 | 161.1 | 167.0 |
| platform: kube-system | 1.2 | 1.4 | 111.2 | 114.0 |
| platform: monitoring | 7.9 | 11.6 | 1153.4 | 1167.0 |
| web | 0.2 | 0.2 | 19.0 | 19.0 |
| worker | 2.1 | 11.0 | 185.6 | 186.0 |
| (all nodes) | 184.5 | 348.6 | 11214.3 | 11633.2 |

Idle before the load (all nodes): CPU 52.2 %, memory 10196.0 MiB.

Container restarts during the load: none.

```
{
 "k6 summary collected": true,
 "requests": 33508,
 "error_rate": 0.00072,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": false,
 "reconciles": true
}
```

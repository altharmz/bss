# lab steady (2027-01-01T20:57:20+00:00)

Verdict: **FAIL**. Run manifest bench-lab-100k-20270101T204906; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 15000 | 22.06 | 20.7 | 52.0 | 93.2 | 0.060% | yes |
| list | 3001 | 4.41 | 38.8 | 89.6 | 157.0 | 0.067% | yes |
| write | 5461 | 8.03 | 41.1 | 129.9 | 193.9 | 0.000% | yes |
| auth | 20 | 0.03 | 71.0 | 83.7 | 98.3 | 0.000% | yes |
| ui | 5881 | 8.65 | 36.4 | 95.1 | 816.5 | 0.289% | no |
| mcp | 1201 | 1.77 | 29.7 | 68.2 | 109.6 | 0.000% | yes |
| usage-post | 3001 | 4.41 | 31.2 | 70.1 | 114.2 | 0.033% | yes |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 70.5 | 86.9 | 1462.5 | 1474.0 |
| db | 55.9 | 106.2 | 3672.2 | 4109.0 |
| ingress | 7.4 | 8.9 | 138.2 | 142.0 |
| mcp | 1.8 | 15.0 | 139.4 | 154.0 |
| platform: argocd | 2.4 | 11.3 | 606.3 | 684.0 |
| platform: cert-manager | 0.5 | 0.6 | 109.0 | 109.0 |
| platform: cnpg-system | 0.4 | 0.6 | 49.0 | 50.0 |
| platform: keda | 0.9 | 1.1 | 141.2 | 142.0 |
| platform: kube-system | 1.2 | 1.4 | 98.6 | 100.0 |
| platform: monitoring | 8.2 | 18.2 | 1256.4 | 1344.0 |
| web | 0.2 | 0.2 | 6.0 | 7.0 |
| worker | 1.7 | 10.4 | 186.1 | 189.0 |
| (all nodes) | 220.2 | 381.4 | 12655.5 | 13073.5 |

Idle before the load (all nodes): CPU 93.6 %, memory 11588.6 MiB.

Container restarts during the load: none.

```
{
 "k6 summary collected": true,
 "requests": 33568,
 "error_rate": 0.00086,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": true,
 "reconciles": true
}
```

# lab steady (2027-01-02T10:33:54+00:00)

Verdict: **FAIL**. Run manifest bench-lab-100k-20270102T102519; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 15000 | 22.0 | 18.0 | 44.0 | 81.3 | 0.013% | yes |
| list | 3000 | 4.4 | 33.5 | 76.2 | 122.8 | 0.033% | yes |
| write | 5597 | 8.21 | 38.3 | 120.1 | 171.1 | 0.018% | yes |
| auth | 20 | 0.03 | 73.3 | 91.2 | 91.4 | 0.000% | yes |
| ui | 5987 | 8.78 | 32.3 | 86.4 | 662.8 | 0.134% | no |
| mcp | 1200 | 1.76 | 27.2 | 58.9 | 92.0 | 0.000% | yes |
| usage-post | 3001 | 4.4 | 25.3 | 52.5 | 91.8 | 0.000% | yes |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 67.0 | 80.7 | 1478.9 | 1489.0 |
| db | 49.9 | 97.0 | 3210.7 | 3693.0 |
| ingress | 7.7 | 9.2 | 127.6 | 131.0 |
| mcp | 1.8 | 20.2 | 141.0 | 141.0 |
| platform: argocd | 2.2 | 11.4 | 714.5 | 876.0 |
| platform: cert-manager | 0.5 | 0.7 | 139.0 | 139.0 |
| platform: cnpg-system | 0.4 | 0.5 | 63.0 | 63.0 |
| platform: keda | 0.9 | 1.0 | 169.2 | 170.0 |
| platform: kube-system | 1.3 | 1.5 | 113.7 | 115.0 |
| platform: monitoring | 8.0 | 12.3 | 1268.4 | 1289.0 |
| web | 0.2 | 0.2 | 4.0 | 5.0 |
| worker | 2.1 | 10.7 | 183.0 | 183.0 |
| (all nodes) | 181.8 | 346.4 | 11805.7 | 12311.3 |

Idle before the load (all nodes): CPU 51.4 %, memory 10600.9 MiB.

Container restarts during the load: none.

```
{
 "k6 summary collected": true,
 "requests": 33808,
 "error_rate": 0.00035,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": true,
 "reconciles": true
}
```

# lab stress (2026-12-28T02:52:36+00:00)

Verdict: **a ceiling, no verdict**. Run manifest bench-lab-10k-20261228T023628; the nodes on cpuset 4-7, k6 on 8-9; api left to its autoscaler (2 to 5 pods, ran 2 to 5).

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 171749 | 66.01 | 56.3 | 1389.4 | 2622.0 | 39.855% | no |
| list | 34349 | 13.2 | 70.6 | 1828.9 | 3253.8 | 40.714% | no |
| write | 47114 | 18.11 | 148.4 | 3443.9 | 5251.2 | 32.018% | no |
| auth | 20 | 0.01 | 75.6 | 86.9 | 97.4 | 0.000% | yes |
| ui | 43177 | 16.6 | 94.4 | 1425.4 | 2614.9 | 31.132% | no |
| mcp | 13739 | 5.28 | 60.8 | 1191.1 | 2312.0 | 0.000% | no |
| usage-post | 34349 | 13.2 | 82.1 | 1704.3 | 3016.2 | 39.000% | no |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 151.3 | 250.1 | 1260.5 | 1477.0 |
| db | 80.0 | 119.2 | 1795.4 | 2501.0 |
| ingress | 17.9 | 34.3 | 185.2 | 227.0 |
| mcp | 4.8 | 45.0 | 160.9 | 181.0 |
| platform: argocd | 4.4 | 62.7 | 622.6 | 831.0 |
| platform: cert-manager | 0.6 | 5.8 | 102.5 | 106.0 |
| platform: cnpg-system | 0.6 | 5.7 | 33.4 | 42.0 |
| platform: keda | 0.8 | 3.7 | 89.5 | 107.0 |
| platform: kube-system | 1.2 | 2.9 | 93.0 | 99.0 |
| platform: monitoring | 8.5 | 18.2 | 1117.1 | 1208.0 |
| web | 0.2 | 0.2 | 7.0 | 7.0 |
| worker | 2.7 | 16.3 | 184.7 | 192.0 |
| (all nodes) | 336.3 | 417.4 | 9901.6 | 10788.2 |

Idle before the load (all nodes): CPU 80.3 %, memory 7571.7 MiB.

```
{
 "k6 summary collected": true,
 "requests": 344500,
 "error_rate": 0.36098,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": true,
 "reconciles": true
}
```

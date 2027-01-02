# lab steady (2027-01-01T22:01:04+00:00)

Verdict: **PASS**. Run manifest bench-lab-100k-20270101T215155; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 15001 | 22.08 | 24.2 | 80.2 | 192.6 | 0.033% | yes |
| list | 3001 | 4.42 | 44.0 | 126.1 | 288.0 | 0.067% | yes |
| write | 5570 | 8.2 | 47.5 | 166.6 | 348.0 | 0.054% | yes |
| auth | 20 | 0.03 | 70.6 | 96.0 | 111.2 | 0.000% | yes |
| ui | 5908 | 8.7 | 42.9 | 138.9 | 813.5 | 0.085% | yes |
| mcp | 1201 | 1.77 | 32.8 | 98.8 | 246.0 | 0.000% | yes |
| usage-post | 3001 | 4.42 | 35.0 | 103.0 | 257.0 | 0.033% | yes |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 77.8 | 109.0 | 1567.6 | 1585.0 |
| db | 59.5 | 101.5 | 3505.2 | 3919.0 |
| ingress | 7.4 | 9.8 | 132.2 | 143.0 |
| mcp | 2.0 | 16.2 | 143.5 | 169.0 |
| platform: argocd | 2.5 | 14.7 | 603.7 | 707.0 |
| platform: cert-manager | 0.4 | 0.7 | 110.1 | 111.0 |
| platform: cnpg-system | 0.5 | 0.6 | 49.0 | 50.0 |
| platform: keda | 0.9 | 1.3 | 141.0 | 142.0 |
| platform: kube-system | 1.3 | 1.5 | 95.9 | 99.0 |
| platform: monitoring | 8.0 | 13.0 | 1148.0 | 1174.0 |
| platform: traces | 21.0 | 158.0 | 236.0 | 378.0 |
| web | 0.2 | 0.2 | 5.1 | 6.0 |
| worker | 1.9 | 9.9 | 192.0 | 194.0 |
| (all nodes) | 243.7 | 404.2 | 12732.7 | 13286.9 |

Idle before the load (all nodes): CPU 55.2 %, memory 11516.6 MiB.

Traces: not read (Grafana's Tempo /api/search?q=%7B+resource.service.name+%3D+%22bss-api%22+%26%26+kind+%3D+server+%7D&start=1798840924&end=1798841027&limit=50: HTTP 502 ).

Container restarts during the load: none.

```
{
 "k6 summary collected": true,
 "requests": 33705,
 "error_rate": 0.00047,
 "all endpoint groups measured": true,
 "every group meets the targets": true,
 "no dropped iterations": true,
 "reconciles": true
}
```

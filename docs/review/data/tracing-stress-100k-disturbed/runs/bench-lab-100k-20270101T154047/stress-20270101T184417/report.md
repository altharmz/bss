# lab stress (2027-01-01T15:49:10+00:00)

Verdict: **a ceiling, no verdict**. Run manifest bench-lab-100k-20270101T154047; the nodes on cpuset 4-7, k6 on 8-9; api held at 1 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 72748 | 62.53 | 65.1 | 415.3 | 618.6 | 49.047% | no |
| list | 14549 | 12.51 | 47.2 | 415.1 | 619.6 | 59.626% | no |
| write | 18697 | 16.07 | 112.5 | 719.6 | 1003.1 | 42.349% | no |
| auth | 20 | 0.02 | 86.4 | 107.5 | 125.2 | 0.000% | yes |
| ui | 15764 | 13.55 | 59.0 | 338.5 | 509.8 | 51.364% | no |
| mcp | 5819 | 5.0 | 60.7 | 314.6 | 500.1 | 0.000% | yes |
| usage-post | 14549 | 12.51 | 56.7 | 393.1 | 582.0 | 54.341% | no |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 135.2 | 187.7 | 338.5 | 348.0 |
| db | 56.5 | 97.0 | 3229.3 | 3543.0 |
| ingress | 17.4 | 42.9 | 163.3 | 200.0 |
| mcp | 5.7 | 45.1 | 157.5 | 177.0 |
| platform: argocd | 3.0 | 12.0 | 614.3 | 763.0 |
| platform: cert-manager | 0.4 | 0.7 | 116.7 | 117.0 |
| platform: cnpg-system | 0.5 | 0.8 | 57.1 | 58.0 |
| platform: keda | 0.9 | 1.2 | 184.1 | 185.0 |
| platform: kube-system | 1.9 | 2.8 | 105.3 | 107.0 |
| platform: monitoring | 8.1 | 11.8 | 1229.2 | 1267.0 |
| platform: traces | 97.7 | 289.1 | 254.5 | 352.0 |
| web | 0.2 | 0.2 | 7.0 | 7.0 |
| worker | 2.8 | 16.9 | 191.3 | 196.0 |
| (all nodes) | 319.7 | 467.0 | 10693.8 | 11261.7 |

Idle before the load (all nodes): CPU 49.2 %, memory 10183.1 MiB.

Traces: not read (Grafana's Tempo /api/search?q=%7B+resource.service.name+%3D+%22bss-api%22+%26%26+kind+%3D+server+%7D&start=1798818708&end=1798818733&limit=50: HTTP 502 ).

**Container restarts during the load:**

- traces/tempo-0 (tempo): 6, the last OOMKilled (exit code 137) at 2027-01-01T16:07:26Z

```
{
 "k6 summary collected": true,
 "requests": 142149,
 "error_rate": 0.48032,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": true,
 "reconciles": true
}
```

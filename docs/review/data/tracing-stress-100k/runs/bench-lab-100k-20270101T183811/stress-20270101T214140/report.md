# lab stress (2027-01-01T18:46:40+00:00)

Verdict: **a ceiling, no verdict**. Run manifest bench-lab-100k-20270101T183811; the nodes on cpuset 4-7, k6 on 8-9; api held at 4 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 72749 | 62.49 | 108.2 | 967.5 | 1579.5 | 33.512% | no |
| list | 14550 | 12.5 | 133.6 | 1286.3 | 1966.0 | 34.124% | no |
| write | 20619 | 17.71 | 205.4 | 2515.4 | 3836.5 | 27.121% | no |
| auth | 20 | 0.02 | 71.2 | 83.8 | 85.5 | 0.000% | yes |
| ui | 20146 | 17.31 | 122.6 | 965.2 | 1665.6 | 27.405% | no |
| mcp | 5819 | 5.0 | 91.4 | 831.4 | 1327.9 | 0.000% | yes |
| usage-post | 14549 | 12.5 | 163.1 | 1076.6 | 1619.6 | 32.215% | no |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 110.6 | 195.2 | 1198.1 | 1237.0 |
| db | 67.9 | 119.4 | 3363.3 | 4091.0 |
| ingress | 10.2 | 17.7 | 155.1 | 179.0 |
| mcp | 4.3 | 45.8 | 158.8 | 183.0 |
| platform: argocd | 3.7 | 19.9 | 564.6 | 700.0 |
| platform: cert-manager | 0.4 | 0.7 | 116.6 | 118.0 |
| platform: cnpg-system | 0.9 | 9.6 | 40.1 | 91.0 |
| platform: keda | 0.9 | 2.5 | 115.0 | 120.0 |
| platform: kube-system | 1.2 | 1.5 | 91.9 | 106.0 |
| platform: monitoring | 8.0 | 13.2 | 1208.0 | 1250.0 |
| platform: traces | 1.5 | 9.5 | 224.9 | 297.0 |
| web | 0.2 | 0.2 | 7.0 | 7.0 |
| worker | 1.8 | 9.6 | 194.5 | 197.0 |
| (all nodes) | 314.4 | 402.5 | 12379.8 | 12909.7 |

Idle before the load (all nodes): CPU 94.0 %, memory 11052.9 MiB.

| Traced requests | Count | p50 ms | p95 ms | Connection wait | SQL | The rest | Statements | ms each |
|---|---|---|---|---|---|---|---|---|
| 1 | 300 | 26.1 | 92.7 | 2.2 ms, 6% | 17.0 ms, 51% | 14.3 ms, 43% | 12.0 | 1.42 |
| 2 | 299 | 146.7 | 687.3 | 28.2 ms, 12% | 141.7 ms, 62% | 57.8 ms, 25% | 10.8 | 13.18 |
| 3 | 300 | 314.2 | 1423.3 | 47.1 ms, 11% | 288.4 ms, 67% | 96.5 ms, 22% | 7.7 | 37.27 |
| 5 | 300 | 1.0 | 1485.8 | 26.8 ms, 8% | 210.0 ms, 66% | 79.8 ms, 25% | 4.0 | 52.85 |

**Container restarts during the load:**

- cert-manager/cert-manager-6bfdfd5856-frtdk (cert-manager-controller): 2, the last Error (exit code 1) at 2027-01-01T19:05:55Z
- cert-manager/cert-manager-cainjector-dd75b6f9-56bnr (cert-manager-cainjector): 1, the last Error (exit code 1) at 2027-01-01T18:59:39Z
- cert-manager/cert-manager-webhook-6c55d9744-mwqkq (cert-manager-webhook): 2, the last Completed (exit code 0) at 2027-01-01T19:02:28Z
- cnpg-system/cnpg-controller-manager-7489d6b89f-qh768 (manager): 4, the last Completed (exit code 0) at 2027-01-01T19:02:27Z
- keda/keda-operator-5b8987d77b-vssfb (keda-operator): 5, the last Error (exit code 1) at 2027-01-01T19:04:16Z
- kube-system/metrics-server-7ff696777f-vk24n (metrics-server): 4, the last Completed (exit code 0) at 2027-01-01T19:05:52Z
- monitoring/kps-kube-state-metrics-658bb6677f-tbrzq (kube-state-metrics): 3, the last Error (exit code 1) at 2027-01-01T19:01:49Z
- monitoring/kps-operator-545d449996-f57rx (kube-prometheus-stack): 2, the last Error (exit code 143) at 2027-01-01T19:02:26Z

```
{
 "k6 summary collected": true,
 "requests": 148455,
 "error_rate": 0.3041,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": true,
 "reconciles": true
}
```

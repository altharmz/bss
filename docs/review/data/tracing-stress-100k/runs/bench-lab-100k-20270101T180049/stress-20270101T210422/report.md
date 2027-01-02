# lab stress (2027-01-01T18:09:05+00:00)

Verdict: **a ceiling, no verdict**. Run manifest bench-lab-100k-20270101T180049; the nodes on cpuset 4-7, k6 on 8-9; api held at 2 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 72749 | 62.48 | 63.6 | 548.0 | 828.7 | 36.128% | no |
| list | 14550 | 12.5 | 80.2 | 705.6 | 1068.4 | 36.880% | no |
| write | 20433 | 17.55 | 121.9 | 1291.5 | 2044.0 | 28.131% | no |
| auth | 20 | 0.02 | 70.2 | 91.3 | 125.6 | 0.000% | yes |
| ui | 19816 | 17.02 | 72.0 | 496.9 | 807.3 | 32.201% | no |
| mcp | 5820 | 5.0 | 64.6 | 468.1 | 769.0 | 0.017% | yes |
| usage-post | 14550 | 12.5 | 54.8 | 568.3 | 837.1 | 40.742% | no |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 147.9 | 208.1 | 633.3 | 651.0 |
| db | 76.9 | 119.0 | 3369.2 | 3734.0 |
| ingress | 18.2 | 32.9 | 172.3 | 224.0 |
| mcp | 5.1 | 45.3 | 154.8 | 165.0 |
| platform: argocd | 3.9 | 15.5 | 620.0 | 755.0 |
| platform: cert-manager | 0.4 | 0.8 | 119.6 | 120.0 |
| platform: cnpg-system | 0.6 | 6.6 | 49.3 | 59.0 |
| platform: keda | 1.0 | 6.3 | 155.6 | 173.0 |
| platform: kube-system | 1.2 | 1.5 | 106.5 | 109.0 |
| platform: monitoring | 8.3 | 12.4 | 1219.8 | 1246.0 |
| platform: traces | 2.0 | 14.8 | 212.3 | 299.0 |
| web | 0.2 | 0.2 | 7.0 | 7.0 |
| worker | 1.9 | 11.4 | 192.7 | 196.0 |
| (all nodes) | 309.0 | 396.5 | 11596.2 | 12130.1 |

Idle before the load (all nodes): CPU 59.5 %, memory 10591.8 MiB.

| Traced requests | Count | p50 ms | p95 ms | Connection wait | SQL | The rest | Statements | ms each |
|---|---|---|---|---|---|---|---|---|
| 1 | 300 | 28.2 | 78.7 | 2.6 ms, 8% | 16.5 ms, 48% | 15.1 ms, 44% | 10 | 1.65 |
| 2 | 298 | 69.7 | 331.5 | 11.0 ms, 10% | 59.5 ms, 57% | 34.3 ms, 33% | 11.2 | 5.31 |
| 3 | 300 | 181.6 | 845.5 | 23.8 ms, 9% | 167.9 ms, 65% | 65.8 ms, 26% | 6.5 | 25.96 |
| 5 | 299 | 1.2 | 664.3 | 18.8 ms, 12% | 98.6 ms, 61% | 44.7 ms, 28% | 3.6 | 27.02 |

**Container restarts during the load:**

- cnpg-system/cnpg-controller-manager-7489d6b89f-qh768 (manager): 1, the last Error (exit code 1) at 2027-01-01T18:22:37Z
- keda/keda-operator-5b8987d77b-vssfb (keda-operator): 2, the last Error (exit code 1) at 2027-01-01T18:23:42Z
- monitoring/kps-kube-state-metrics-658bb6677f-tbrzq (kube-state-metrics): 1, the last Completed (exit code 0) at 2027-01-01T18:22:48Z

```
{
 "k6 summary collected": true,
 "requests": 147941,
 "error_rate": 0.33599,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": true,
 "reconciles": true
}
```

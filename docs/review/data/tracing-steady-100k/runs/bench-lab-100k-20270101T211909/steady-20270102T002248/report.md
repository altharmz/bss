# lab steady (2027-01-01T21:27:33+00:00)

Verdict: **FAIL**. Run manifest bench-lab-100k-20270101T211909; the nodes on cpuset 4-7, k6 on 8-9; api held at 5 pods.

| Group | Requests | RPS | p50 ms | p95 ms | p99 ms | Errors | Pass |
|---|---|---|---|---|---|---|---|
| read | 15001 | 22.04 | 31.8 | 258.6 | 955.9 | 0.093% | yes |
| list | 3001 | 4.41 | 56.4 | 322.2 | 1065.8 | 0.133% | no |
| write | 5391 | 7.92 | 62.6 | 445.6 | 2042.6 | 0.074% | no |
| auth | 20 | 0.03 | 72.6 | 107.1 | 107.3 | 0.000% | yes |
| ui | 5924 | 8.7 | 55.3 | 322.8 | 1072.0 | 0.287% | no |
| mcp | 1201 | 1.76 | 47.6 | 294.1 | 964.3 | 0.000% | yes |
| usage-post | 3001 | 4.41 | 44.6 | 289.1 | 1055.0 | 0.167% | no |

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 99.4 | 147.5 | 1552.3 | 1620.0 |
| db | 60.9 | 100.5 | 3707.1 | 4121.0 |
| ingress | 7.9 | 10.9 | 137.5 | 150.0 |
| mcp | 2.2 | 21.6 | 142.9 | 144.0 |
| platform: argocd | 3.0 | 27.5 | 635.9 | 702.0 |
| platform: cert-manager | 0.5 | 0.8 | 110.6 | 111.0 |
| platform: cnpg-system | 0.5 | 0.7 | 49.0 | 50.0 |
| platform: keda | 0.9 | 1.1 | 143.7 | 146.0 |
| platform: kube-system | 1.5 | 4.3 | 99.2 | 102.0 |
| platform: monitoring | 8.3 | 11.8 | 1109.1 | 1163.0 |
| platform: traces | 30.5 | 151.3 | 259.7 | 383.0 |
| web | 0.2 | 0.2 | 5.8 | 6.0 |
| worker | 2.2 | 13.0 | 198.0 | 199.0 |
| (all nodes) | 262.5 | 389.5 | 12996.2 | 13492.5 |

Idle before the load (all nodes): CPU 66.8 %, memory 12013.0 MiB.

| Traced requests | Count | p50 ms | p95 ms | Connection wait | SQL | The rest | Statements | ms each |
|---|---|---|---|---|---|---|---|---|
| run | 300 | 32.5 | 139.7 | 4.2 ms, 8% | 25.4 ms, 52% | 19.2 ms, 39% | 11.1 | 2.29 |

**Container restarts during the load:**

- traces/tempo-0 (tempo): 1, the last Error (exit code 137) at 2027-01-01T21:35:14Z

```
{
 "k6 summary collected": true,
 "requests": 33542,
 "error_rate": 0.00131,
 "all endpoint groups measured": true,
 "every group meets the targets": false,
 "no dropped iterations": false,
 "reconciles": true
}
```

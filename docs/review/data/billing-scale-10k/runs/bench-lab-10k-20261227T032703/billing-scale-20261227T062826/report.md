# lab billing-scale (2026-12-27T03:28:52+00:00)

Verdict: **PASS**. Run manifest bench-lab-10k-20261227T032703; workers: 2; the nodes on cpuset 4-7; no k6.

Daily run: 10000 accounts in 109.0 s, 91.74 accounts/s.

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 1.5 | 1.8 | 513.6 | 514.0 |
| billing-worker | 42.8 | 50.8 | 90.8 | 91.0 |
| db | 69.3 | 88.9 | 1778.0 | 1789.0 |
| ingress | 0.4 | 2.4 | 97.0 | 97.0 |
| mcp | 0.3 | 0.3 | 154.0 | 154.0 |
| platform: argocd | 4.4 | 13.5 | 521.4 | 681.0 |
| platform: cert-manager | 0.6 | 0.7 | 116.0 | 116.0 |
| platform: cnpg-system | 0.5 | 0.7 | 43.9 | 44.0 |
| platform: keda | 1.1 | 1.7 | 131.0 | 131.0 |
| platform: kube-system | 1.5 | 1.8 | 132.0 | 132.0 |
| platform: monitoring | 8.7 | 10.8 | 1167.5 | 1180.0 |
| web | 0.2 | 0.2 | 7.0 | 7.0 |
| worker | 56.5 | 93.9 | 180.0 | 180.0 |
| (all nodes) | 244.2 | 266.2 | 8098.8 | 8244.6 |

```
{
 "checks": {
  "completed": true,
  "reconciles": true,
  "digest equals the first count's": true
 },
 "facts": {
  "run date": "2026-12-22",
  "started by": "the schedule",
  "status": "completed",
  "attempt": 1,
  "accounts ok": 10000,
  "accounts failed": 0,
  "seconds from the request": 121.1
 }
}
```

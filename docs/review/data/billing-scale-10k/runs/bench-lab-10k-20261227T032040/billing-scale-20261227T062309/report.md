# lab billing-scale (2026-12-27T03:23:23+00:00)

Verdict: **PASS**. Run manifest bench-lab-10k-20261227T032040; workers: 1; the nodes on cpuset 4-7; no k6.

Daily run: 10000 accounts in 201.2 s, 49.7 accounts/s.

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 23.8 | 250.5 | 514.1 | 515.0 |
| db | 42.1 | 50.0 | 1279.2 | 1292.0 |
| ingress | 0.3 | 1.5 | 94.8 | 97.0 |
| mcp | 0.3 | 0.4 | 154.0 | 154.0 |
| platform: argocd | 3.6 | 7.6 | 498.3 | 596.0 |
| platform: cert-manager | 0.6 | 0.8 | 116.0 | 116.0 |
| platform: cnpg-system | 0.6 | 1.2 | 44.3 | 45.0 |
| platform: keda | 1.2 | 2.4 | 130.5 | 131.0 |
| platform: kube-system | 1.5 | 2.3 | 132.5 | 134.0 |
| platform: monitoring | 8.9 | 15.6 | 1184.1 | 1219.0 |
| web | 0.2 | 0.2 | 7.0 | 7.0 |
| worker | 55.3 | 95.7 | 180.2 | 181.0 |
| (all nodes) | 157.7 | 189.2 | 7508.0 | 7667.5 |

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
  "seconds from the request": 212.9
 }
}
```

# lab billing-scale (2026-12-27T03:36:57+00:00)

Verdict: **PASS**. Run manifest bench-lab-10k-20261227T033514; workers: KEDA, up to 4 billing workers; the nodes on cpuset 4-7; no k6.

Daily run: 10000 accounts in 83.6 s, 119.62 accounts/s.

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 1.6 | 1.7 | 512.6 | 513.0 |
| billing-worker | 96.4 | 171.8 | 254.4 | 364.0 |
| db | 81.3 | 127.7 | 1822.6 | 1851.0 |
| ingress | 0.3 | 1.2 | 94.0 | 94.0 |
| mcp | 0.3 | 0.3 | 154.0 | 154.0 |
| platform: argocd | 6.4 | 11.3 | 490.0 | 520.0 |
| platform: cert-manager | 0.6 | 0.8 | 116.0 | 116.0 |
| platform: cnpg-system | 0.6 | 0.8 | 45.6 | 46.0 |
| platform: keda | 1.2 | 1.5 | 132.4 | 133.0 |
| platform: kube-system | 1.5 | 1.8 | 135.0 | 135.0 |
| platform: monitoring | 9.3 | 13.4 | 1164.6 | 1171.0 |
| web | 0.2 | 0.2 | 7.0 | 7.0 |
| worker | 64.4 | 108.5 | 180.0 | 180.0 |
| (all nodes) | 345.2 | 381.9 | 8441.6 | 8593.9 |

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
  "seconds from the request": 98.3
 }
}
```

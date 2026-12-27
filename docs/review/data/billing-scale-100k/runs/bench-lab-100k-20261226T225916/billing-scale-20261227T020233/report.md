# lab billing-scale (2026-12-26T23:03:55+00:00)

Verdict: **PASS**. Run manifest bench-lab-100k-20261226T225916; workers: 1; the nodes on cpuset 4-7; no k6.

Daily run: 100000 accounts in 1814.9 s, 55.1 accounts/s.

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 1.5 | 1.7 | 548.2 | 549.0 |
| db | 50.7 | 58.0 | 2508.7 | 2535.0 |
| ingress | 0.1 | 0.3 | 88.8 | 95.0 |
| mcp | 0.3 | 0.3 | 151.0 | 151.0 |
| platform: argocd | 2.9 | 21.3 | 565.4 | 646.0 |
| platform: cert-manager | 0.5 | 0.8 | 143.1 | 145.0 |
| platform: cnpg-system | 0.5 | 0.6 | 97.4 | 102.0 |
| platform: keda | 1.0 | 1.3 | 171.4 | 174.0 |
| platform: kube-system | 1.4 | 1.7 | 135.4 | 138.0 |
| platform: monitoring | 8.0 | 13.7 | 1210.2 | 1251.0 |
| web | 0.2 | 0.2 | 7.0 | 8.0 |
| worker | 49.7 | 51.5 | 181.9 | 183.0 |
| (all nodes) | 181.2 | 347.9 | 8634.3 | 8854.5 |

```
{
 "checks": {
  "completed": true,
  "reconciles": true,
  "digest equals the first count's": true
 },
 "facts": {
  "run date": "2026-11-05",
  "started by": "the operator's catch-up",
  "status": "completed",
  "attempt": 1,
  "accounts ok": 100000,
  "accounts failed": 0,
  "seconds from the request": 1869.3
 }
}
```

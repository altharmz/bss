# lab billing-scale (2026-12-26T23:38:23+00:00)

Verdict: **PASS**. Run manifest bench-lab-100k-20261226T233454; workers: 2; the nodes on cpuset 4-7; no k6.

Daily run: 100000 accounts in 983.5 s, 101.68 accounts/s.

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 1.5 | 1.8 | 545.3 | 546.0 |
| billing-worker | 47.4 | 49.9 | 91.9 | 94.0 |
| db | 88.7 | 95.2 | 2080.4 | 2101.0 |
| ingress | 0.1 | 0.4 | 89.1 | 95.0 |
| mcp | 0.3 | 0.3 | 151.0 | 151.0 |
| platform: argocd | 2.8 | 15.6 | 563.9 | 650.0 |
| platform: cert-manager | 0.5 | 0.7 | 144.0 | 145.0 |
| platform: cnpg-system | 0.5 | 0.7 | 97.2 | 98.0 |
| platform: keda | 1.0 | 1.3 | 171.7 | 174.0 |
| platform: kube-system | 1.4 | 1.6 | 136.0 | 138.0 |
| platform: monitoring | 8.0 | 11.6 | 1227.9 | 1245.0 |
| web | 0.2 | 0.2 | 7.0 | 8.0 |
| worker | 47.4 | 50.2 | 180.1 | 181.0 |
| (all nodes) | 254.6 | 292.1 | 8303.6 | 8449.9 |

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
  "seconds from the request": 1037.8
 }
}
```

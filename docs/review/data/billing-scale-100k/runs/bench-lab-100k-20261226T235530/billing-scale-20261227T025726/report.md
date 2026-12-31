# lab billing-scale (2026-12-26T23:59:06+00:00)

Verdict: **PASS**. Run manifest bench-lab-100k-20261226T235530; workers: 4; the nodes on cpuset 4-7; no k6.

Daily run: 100000 accounts in 610.3 s, 163.85 accounts/s.

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 1.4 | 1.8 | 546.0 | 546.0 |
| billing-worker | 115.4 | 126.1 | 274.2 | 278.0 |
| db | 130.6 | 144.1 | 1916.1 | 1944.0 |
| ingress | 0.1 | 0.3 | 89.1 | 94.0 |
| mcp | 0.3 | 0.3 | 151.0 | 151.0 |
| platform: argocd | 2.7 | 18.1 | 572.9 | 714.0 |
| platform: cert-manager | 0.5 | 0.7 | 144.0 | 145.0 |
| platform: cnpg-system | 0.4 | 0.7 | 97.4 | 99.0 |
| platform: keda | 1.0 | 1.2 | 172.2 | 174.0 |
| platform: kube-system | 1.4 | 1.6 | 135.6 | 139.0 |
| platform: monitoring | 8.4 | 13.1 | 1243.5 | 1265.0 |
| web | 0.2 | 0.2 | 7.1 | 8.0 |
| worker | 38.2 | 42.9 | 179.6 | 181.0 |
| (all nodes) | 354.8 | 379.4 | 8377.2 | 8502.7 |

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
  "seconds from the request": 651.5
 }
}
```

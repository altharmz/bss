# lab billing-scale (2026-12-27T00:13:17+00:00)

Verdict: **PASS**. Run manifest bench-lab-100k-20261227T001000; workers: KEDA, up to 4 billing workers; the nodes on cpuset 4-7; no k6.

Daily run: 100000 accounts in 627.9 s, 159.26 accounts/s.

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 1.4 | 1.7 | 547.2 | 548.0 |
| billing-worker | 137.5 | 192.8 | 365.1 | 368.0 |
| db | 126.6 | 147.0 | 2073.1 | 2121.0 |
| ingress | 0.1 | 0.4 | 88.6 | 91.0 |
| mcp | 0.3 | 0.3 | 151.0 | 151.0 |
| platform: argocd | 2.8 | 13.5 | 564.1 | 679.0 |
| platform: cert-manager | 0.4 | 0.7 | 144.0 | 144.0 |
| platform: cnpg-system | 0.5 | 0.7 | 97.8 | 99.0 |
| platform: keda | 1.1 | 1.3 | 173.4 | 174.0 |
| platform: kube-system | 1.4 | 2.0 | 134.2 | 136.0 |
| platform: monitoring | 8.5 | 13.0 | 1230.4 | 1275.0 |
| web | 0.2 | 0.2 | 7.1 | 8.0 |
| worker | 33.0 | 49.3 | 179.5 | 181.0 |
| (all nodes) | 360.2 | 399.7 | 8614.5 | 8748.9 |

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
  "seconds from the request": 681.7
 }
}
```

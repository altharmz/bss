# lab billing-scale (2026-12-27T03:33:43+00:00)

Verdict: **PASS**. Run manifest bench-lab-10k-20261227T033058; workers: 4; the nodes on cpuset 4-7; no k6.

Daily run: 10000 accounts in 70.7 s, 141.44 accounts/s.

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 1.5 | 1.7 | 513.0 | 513.0 |
| billing-worker | 92.5 | 127.0 | 272.2 | 273.0 |
| db | 96.7 | 128.6 | 1817.5 | 1833.0 |
| ingress | 0.1 | 0.1 | 95.0 | 95.0 |
| mcp | 0.3 | 0.3 | 154.0 | 154.0 |
| platform: argocd | 7.5 | 11.4 | 511.8 | 535.0 |
| platform: cert-manager | 0.5 | 0.5 | 116.0 | 116.0 |
| platform: cnpg-system | 0.5 | 0.7 | 44.0 | 44.0 |
| platform: keda | 1.1 | 1.2 | 132.0 | 132.0 |
| platform: kube-system | 1.5 | 1.7 | 133.2 | 134.0 |
| platform: monitoring | 8.4 | 10.3 | 1182.2 | 1186.0 |
| web | 0.2 | 0.2 | 7.0 | 7.0 |
| worker | 52.2 | 63.7 | 158.0 | 181.0 |
| (all nodes) | 370.9 | 380.0 | 8437.4 | 8469.8 |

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
  "seconds from the request": 85.5
 }
}
```

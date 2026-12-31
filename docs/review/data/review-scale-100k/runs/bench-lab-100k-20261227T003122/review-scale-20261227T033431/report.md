# lab review-scale (2026-12-27T00:34:34+00:00)

Verdict: **PASS**. Run manifest bench-lab-100k-20261227T003122; workers: 1; the nodes on cpuset 4-7; no k6.

Full review (lifecycle and entitlements): 2313 accounts in 135.0 s, 17.13 accounts/s.

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 1.7 | 5.9 | 512.1 | 513.0 |
| db | 46.8 | 64.4 | 1846.9 | 1985.0 |
| ingress | 0.2 | 1.8 | 91.3 | 96.0 |
| mcp | 0.3 | 0.3 | 151.0 | 151.0 |
| platform: argocd | 2.5 | 9.9 | 486.3 | 503.0 |
| platform: cert-manager | 0.5 | 0.6 | 144.0 | 144.0 |
| platform: cnpg-system | 0.5 | 0.9 | 99.8 | 101.0 |
| platform: keda | 1.1 | 1.7 | 173.1 | 174.0 |
| platform: kube-system | 1.5 | 1.8 | 134.9 | 139.0 |
| platform: monitoring | 7.9 | 10.0 | 1274.2 | 1309.0 |
| web | 0.2 | 0.2 | 7.0 | 7.0 |
| worker | 50.2 | 70.7 | 199.3 | 228.0 |
| (all nodes) | 149.7 | 191.9 | 8019.0 | 8117.4 |

```
{
 "checks": {
  "completed": true,
  "reconciles": true,
  "digest equals the first count's": true
 },
 "facts": {
  "business date": "2026-12-21",
  "lifecycle (s)": 133.985,
  "entitlements (s)": 1.004,
  "whole wake-up (s)": 264.4,
  "durations": {
   "billing": 0.0,
   "requests": 0.01,
   "prepaid_renewals": 0.688,
   "lifecycle": 133.985,
   "prepaid_commands": 68.552,
   "entitlements": 1.004,
   "dunning": 41.555,
   "notifications": 18.556,
   "deliveries": 0.003,
   "housekeeping": 0.0
  },
  "accounts (coordinator, pool)": {
   "lifecycle": {
    "coordinator": 2313,
    "pool": 0
   },
   "entitlements": {
    "coordinator": 0,
    "pool": 0
   }
  },
  "review digest": {
   "products": [
    80365,
    "3ebd071a85105b47283f2db2d9a0216a"
   ],
   "attempts": [
    2665,
    "56ed0c55a2ec5666f6794dd30637dd5f"
   ],
   "zero": [
    69882,
    "2b44fa911308d9c31f394a5590fe303f"
   ],
   "events": [
    0,
    "d41d8cd98f00b204e9800998ecf8427e"
   ],
   "messages": [
    1879,
    "ed857b1f1296e21fce3eb0f8b114a31e"
   ]
  }
 }
}
```

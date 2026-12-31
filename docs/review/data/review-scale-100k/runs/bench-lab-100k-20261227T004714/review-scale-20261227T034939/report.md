# lab review-scale (2026-12-27T00:49:55+00:00)

Verdict: **PASS**. Run manifest bench-lab-100k-20261227T004714; workers: 4; the nodes on cpuset 4-7; no k6.

Full review (lifecycle and entitlements): 2313 accounts in 49.0 s, 47.2 accounts/s.

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 2.4 | 13.5 | 514.0 | 514.0 |
| billing-worker | 39.3 | 137.7 | 268.2 | 271.0 |
| db | 61.6 | 142.0 | 1854.2 | 1998.0 |
| ingress | 0.2 | 0.8 | 92.1 | 93.0 |
| mcp | 0.3 | 0.3 | 151.0 | 151.0 |
| platform: argocd | 3.5 | 10.5 | 558.2 | 649.0 |
| platform: cert-manager | 0.5 | 0.7 | 144.0 | 144.0 |
| platform: cnpg-system | 0.5 | 0.9 | 100.2 | 101.0 |
| platform: keda | 1.1 | 1.4 | 174.1 | 175.0 |
| platform: kube-system | 1.4 | 1.8 | 138.0 | 138.0 |
| platform: monitoring | 8.6 | 12.2 | 1257.6 | 1267.0 |
| web | 0.2 | 0.2 | 7.2 | 8.0 |
| worker | 49.4 | 78.8 | 199.1 | 220.0 |
| (all nodes) | 204.9 | 388.4 | 8384.6 | 8507.0 |

```
{
 "checks": {
  "completed": true,
  "reconciles": true,
  "digest equals the first count's": true
 },
 "facts": {
  "business date": "2026-12-21",
  "lifecycle (s)": 47.91,
  "entitlements (s)": 1.046,
  "whole wake-up (s)": 177.4,
  "durations": {
   "billing": 0.0,
   "requests": 0.01,
   "prepaid_renewals": 0.536,
   "lifecycle": 47.91,
   "prepaid_commands": 69.289,
   "entitlements": 1.046,
   "dunning": 41.46,
   "notifications": 17.129,
   "deliveries": 0.003,
   "housekeeping": 0.0
  },
  "accounts (coordinator, pool)": {
   "lifecycle": {
    "coordinator": 608,
    "pool": 1705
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
    1828,
    "0d77946e0dbf24981252c7efd5dbb0a8"
   ]
  }
 }
}
```

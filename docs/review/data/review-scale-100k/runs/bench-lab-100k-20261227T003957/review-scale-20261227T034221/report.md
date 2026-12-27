# lab review-scale (2026-12-27T00:42:36+00:00)

Verdict: **PASS**. Run manifest bench-lab-100k-20261227T003957; workers: 2; the nodes on cpuset 4-7; no k6.

Full review (lifecycle and entitlements): 2313 accounts in 78.1 s, 29.62 accounts/s.

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 1.5 | 1.8 | 513.6 | 514.0 |
| billing-worker | 19.5 | 53.9 | 89.4 | 90.0 |
| db | 57.2 | 90.6 | 1766.6 | 1877.0 |
| ingress | 0.2 | 0.9 | 90.8 | 93.0 |
| mcp | 0.3 | 0.3 | 151.0 | 151.0 |
| platform: argocd | 4.0 | 9.7 | 537.9 | 642.0 |
| platform: cert-manager | 0.5 | 0.6 | 144.0 | 144.0 |
| platform: cnpg-system | 0.5 | 0.8 | 98.1 | 99.0 |
| platform: keda | 1.0 | 1.3 | 172.9 | 174.0 |
| platform: kube-system | 1.4 | 2.0 | 135.6 | 136.0 |
| platform: monitoring | 8.7 | 12.8 | 1268.3 | 1293.0 |
| web | 0.2 | 0.2 | 7.1 | 8.0 |
| worker | 45.5 | 54.8 | 205.5 | 228.0 |
| (all nodes) | 197.6 | 378.1 | 8016.5 | 8187.1 |

```
{
 "checks": {
  "completed": true,
  "reconciles": true,
  "digest equals the first count's": true
 },
 "facts": {
  "business date": "2026-12-21",
  "lifecycle (s)": 77.1,
  "entitlements (s)": 1.036,
  "whole wake-up (s)": 205.7,
  "durations": {
   "billing": 0.0,
   "requests": 0.01,
   "prepaid_renewals": 0.57,
   "lifecycle": 77.1,
   "prepaid_commands": 68.479,
   "entitlements": 1.036,
   "dunning": 41.353,
   "notifications": 17.105,
   "deliveries": 0.003,
   "housekeeping": 0.0
  },
  "accounts (coordinator, pool)": {
   "lifecycle": {
    "coordinator": 1184,
    "pool": 1129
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
    1833,
    "5b05b701cbe7ba6a87bdf287c6aff495"
   ]
  }
 }
}
```

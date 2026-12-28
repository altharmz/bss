# lab review-scale (2026-12-27T21:41:59+00:00)

Verdict: **PASS**. Run manifest bench-lab-10k-20261227T213934; workers: 1; the nodes on cpuset 4-7; no k6.

Full review (lifecycle and entitlements): 768 accounts in 52.8 s, 14.55 accounts/s.

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 13.1 | 275.2 | 512.4 | 514.0 |
| db | 46.6 | 61.7 | 683.9 | 725.0 |
| ingress | 0.2 | 1.7 | 116.2 | 122.0 |
| mcp | 0.2 | 0.3 | 160.0 | 160.0 |
| platform: argocd | 3.1 | 7.9 | 582.2 | 666.0 |
| platform: cert-manager | 0.5 | 0.8 | 102.0 | 103.0 |
| platform: cnpg-system | 0.4 | 0.7 | 34.2 | 38.0 |
| platform: keda | 0.9 | 1.7 | 87.5 | 91.0 |
| platform: kube-system | 1.3 | 1.8 | 89.1 | 91.0 |
| platform: monitoring | 8.0 | 12.2 | 1221.4 | 1248.0 |
| web | 0.2 | 0.2 | 7.0 | 7.0 |
| worker | 50.9 | 98.8 | 181.4 | 185.0 |
| (all nodes) | 185.4 | 369.9 | 7334.6 | 7430.2 |

```
{
 "checks": {
  "completed": true,
  "reconciles": true,
  "digest equals the first count's": true
 },
 "facts": {
  "business date": "2026-12-22",
  "lifecycle (s)": 46.59,
  "entitlements (s)": 6.232,
  "whole wake-up (s)": 353.1,
  "durations": {
   "billing": 190.815,
   "requests": 0.009,
   "prepaid_renewals": 14.96,
   "lifecycle": 46.59,
   "prepaid_commands": 60.191,
   "entitlements": 6.232,
   "dunning": 0.055,
   "notifications": 34.264,
   "deliveries": 0.003,
   "housekeeping": 0.0
  },
  "accounts (coordinator, pool)": {
   "lifecycle": {
    "coordinator": 768,
    "pool": 0
   },
   "entitlements": {
    "coordinator": 688,
    "pool": 0
   }
  },
  "review digest": {
   "events": [
    0,
    "d41d8cd98f00b204e9800998ecf8427e"
   ],
   "attempts": [
    883,
    "8d44de0dc9712fb24381fe18e0d65782"
   ],
   "messages": [
    3691,
    "3553390f710810a29a4a13f66885a9eb"
   ],
   "zero": [
    6957,
    "f32618216aa6470062d4e95e57d537bc"
   ],
   "products": [
    8003,
    "ac312a9f3e5fbf00fc74fb44156091b1"
   ]
  }
 }
}
```

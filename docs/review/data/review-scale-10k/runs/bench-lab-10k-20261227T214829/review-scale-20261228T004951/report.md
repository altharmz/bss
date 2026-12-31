# lab review-scale (2026-12-27T21:50:04+00:00)

Verdict: **PASS**. Run manifest bench-lab-10k-20261227T214829; workers: 2; the nodes on cpuset 4-7; no k6.

Full review (lifecycle and entitlements): 768 accounts in 29.2 s, 26.3 accounts/s.

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 1.4 | 1.6 | 514.0 | 514.0 |
| billing-worker | 26.4 | 52.9 | 90.4 | 91.0 |
| db | 66.2 | 90.0 | 1234.1 | 1274.0 |
| ingress | 0.2 | 1.7 | 115.8 | 118.0 |
| mcp | 0.2 | 0.3 | 160.0 | 160.0 |
| platform: argocd | 3.5 | 7.9 | 605.9 | 677.0 |
| platform: cert-manager | 0.5 | 0.8 | 102.0 | 102.0 |
| platform: cnpg-system | 0.4 | 0.6 | 33.6 | 34.0 |
| platform: keda | 0.9 | 1.0 | 89.1 | 91.0 |
| platform: kube-system | 1.2 | 1.4 | 88.3 | 90.0 |
| platform: monitoring | 7.5 | 10.0 | 1212.4 | 1233.0 |
| web | 0.2 | 0.2 | 7.0 | 7.0 |
| worker | 47.4 | 66.0 | 181.1 | 184.0 |
| (all nodes) | 213.3 | 302.1 | 7927.3 | 7995.4 |

```
{
 "checks": {
  "completed": true,
  "reconciles": true,
  "digest equals the first count's": true
 },
 "facts": {
  "business date": "2026-12-22",
  "lifecycle (s)": 24.698,
  "entitlements (s)": 4.489,
  "whole wake-up (s)": 237.7,
  "durations": {
   "billing": 99.48,
   "requests": 0.007,
   "prepaid_renewals": 14.631,
   "lifecycle": 24.698,
   "prepaid_commands": 60.189,
   "entitlements": 4.489,
   "dunning": 0.057,
   "notifications": 34.151,
   "deliveries": 0.003,
   "housekeeping": 0.0
  },
  "accounts (coordinator, pool)": {
   "lifecycle": {
    "coordinator": 388,
    "pool": 380
   },
   "entitlements": {
    "coordinator": 423,
    "pool": 265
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
    3712,
    "d4bcbef465601e01a45848e57a29fd9f"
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

# lab review-scale (2026-12-27T21:56:15+00:00)

Verdict: **PASS**. Run manifest bench-lab-10k-20261227T215442; workers: 4; the nodes on cpuset 4-7; no k6.

Full review (lifecycle and entitlements): 768 accounts in 17.9 s, 42.91 accounts/s.

| Component | CPU avg % | CPU max % | RAM avg MiB | RAM max MiB |
|---|---|---|---|---|
| api | 10.0 | 121.9 | 513.0 | 513.0 |
| billing-worker | 54.6 | 138.8 | 270.7 | 273.0 |
| db | 77.4 | 134.4 | 1256.9 | 1301.0 |
| ingress | 0.2 | 1.3 | 116.4 | 119.0 |
| mcp | 0.2 | 0.3 | 160.0 | 160.0 |
| platform: argocd | 3.3 | 7.2 | 631.0 | 679.0 |
| platform: cert-manager | 0.5 | 0.8 | 102.1 | 103.0 |
| platform: cnpg-system | 0.4 | 0.8 | 35.0 | 35.0 |
| platform: keda | 0.9 | 1.4 | 90.7 | 93.0 |
| platform: kube-system | 1.2 | 1.6 | 86.4 | 88.0 |
| platform: monitoring | 8.1 | 12.9 | 1243.2 | 1276.0 |
| web | 0.2 | 0.2 | 7.0 | 7.0 |
| worker | 49.8 | 95.2 | 181.2 | 184.0 |
| (all nodes) | 223.4 | 373.0 | 8165.8 | 8292.4 |

```
{
 "checks": {
  "completed": true,
  "reconciles": true,
  "digest equals the first count's": true
 },
 "facts": {
  "business date": "2026-12-22",
  "lifecycle (s)": 14.431,
  "entitlements (s)": 3.451,
  "whole wake-up (s)": 186.8,
  "durations": {
   "billing": 59.789,
   "requests": 0.012,
   "prepaid_renewals": 14.682,
   "lifecycle": 14.431,
   "prepaid_commands": 60.189,
   "entitlements": 3.451,
   "dunning": 0.059,
   "notifications": 34.224,
   "deliveries": 0.005,
   "housekeeping": 0.0
  },
  "accounts (coordinator, pool)": {
   "lifecycle": {
    "coordinator": 205,
    "pool": 563
   },
   "entitlements": {
    "coordinator": 301,
    "pool": 387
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
    3730,
    "766052e085f9aa8d277ca416eaa4fac0"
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

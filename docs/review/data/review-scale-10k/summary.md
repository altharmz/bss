# review-scale-10k

Medians over the runs, with the minimum and maximum in brackets; latency in ms,
throughput in requests a second, CPU in % of one CPU, memory in MiB.

**One run of each: no figure here has a measured spread** (#862).

## lab, 10k, workers 1

1 run (review-scale-20261228T004156); passed 1, reconciled 1; revision 6e0b10ce9da0; start state daaca850.
Full review (lifecycle and entitlements): 768 accounts in 52.8 s, 14.55 accounts/s.

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 13.1 | 275.2 | 512 | 514 |
| db | 46.6 | 61.7 | 684 | 725 |
| ingress | 0.2 | 1.7 | 116 | 122 |
| mcp | 0.2 | 0.3 | 160 | 160 |
| platform: argocd | 3.1 | 7.9 | 582 | 666 |
| platform: cert-manager | 0.5 | 0.8 | 102 | 103 |
| platform: cnpg-system | 0.4 | 0.7 | 34 | 38 |
| platform: keda | 0.9 | 1.7 | 88 | 91 |
| platform: kube-system | 1.3 | 1.8 | 89 | 91 |
| platform: monitoring | 8.0 | 12.2 | 1221 | 1248 |
| web | 0.2 | 0.2 | 7 | 7 |
| worker | 50.9 | 98.8 | 181 | 185 |
| (whole system) | 185.4 | 369.9 | 7335 | 7430 |

## lab, 10k, workers 2

1 run (review-scale-20261228T004951); passed 1, reconciled 1; revision 6e0b10ce9da0; start state daaca850.
Full review (lifecycle and entitlements): 768 accounts in 29.2 s, 26.30 accounts/s.

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 1.4 | 1.6 | 514 | 514 |
| billing-worker | 26.4 | 52.9 | 90 | 91 |
| db | 66.2 | 90.0 | 1234 | 1274 |
| ingress | 0.2 | 1.7 | 116 | 118 |
| mcp | 0.2 | 0.3 | 160 | 160 |
| platform: argocd | 3.5 | 7.9 | 606 | 677 |
| platform: cert-manager | 0.5 | 0.8 | 102 | 102 |
| platform: cnpg-system | 0.4 | 0.6 | 34 | 34 |
| platform: keda | 0.9 | 1.0 | 89 | 91 |
| platform: kube-system | 1.2 | 1.4 | 88 | 90 |
| platform: monitoring | 7.5 | 10.0 | 1212 | 1233 |
| web | 0.2 | 0.2 | 7 | 7 |
| worker | 47.4 | 66.0 | 181 | 184 |
| (whole system) | 213.3 | 302.1 | 7927 | 7995 |

## lab, 10k, workers 4

1 run (review-scale-20261228T005559); passed 1, reconciled 1; revision 6e0b10ce9da0; start state daaca850.
Full review (lifecycle and entitlements): 768 accounts in 17.9 s, 42.91 accounts/s.

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 10.0 | 121.9 | 513 | 513 |
| billing-worker | 54.6 | 138.8 | 271 | 273 |
| db | 77.4 | 134.4 | 1257 | 1301 |
| ingress | 0.2 | 1.3 | 116 | 119 |
| mcp | 0.2 | 0.3 | 160 | 160 |
| platform: argocd | 3.3 | 7.2 | 631 | 679 |
| platform: cert-manager | 0.5 | 0.8 | 102 | 103 |
| platform: cnpg-system | 0.4 | 0.8 | 35 | 35 |
| platform: keda | 0.9 | 1.4 | 91 | 93 |
| platform: kube-system | 1.2 | 1.6 | 86 | 88 |
| platform: monitoring | 8.1 | 12.9 | 1243 | 1276 |
| web | 0.2 | 0.2 | 7 | 7 |
| worker | 49.8 | 95.2 | 181 | 184 |
| (whole system) | 223.4 | 373.0 | 8166 | 8292 |

## Scaling efficiency, lab 10k

| N | Efficiency |
|---|---|
| 1 | 1.00 |
| 2 | 0.90 |
| 4 | 0.74 |

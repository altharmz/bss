# review-scale-100k

Medians over the runs, with the minimum and maximum in brackets; latency in ms,
throughput in requests a second, CPU in % of one CPU, memory in MiB.

**One run of each: no figure here has a measured spread** (#862).

## lab, 100k, workers 1

1 run (review-scale-20261227T033431); passed 1, reconciled 1; revision 6e0b10ce9da0; start state b6f4efe4.
Full review (lifecycle and entitlements): 2313 accounts in 135.0 s, 17.13 accounts/s.

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 1.7 | 5.9 | 512 | 513 |
| db | 46.8 | 64.4 | 1847 | 1985 |
| ingress | 0.2 | 1.8 | 91 | 96 |
| mcp | 0.3 | 0.3 | 151 | 151 |
| platform: argocd | 2.5 | 9.9 | 486 | 503 |
| platform: cert-manager | 0.5 | 0.6 | 144 | 144 |
| platform: cnpg-system | 0.5 | 0.9 | 100 | 101 |
| platform: keda | 1.1 | 1.7 | 173 | 174 |
| platform: kube-system | 1.5 | 1.8 | 135 | 139 |
| platform: monitoring | 7.9 | 10.0 | 1274 | 1309 |
| web | 0.2 | 0.2 | 7 | 7 |
| worker | 50.2 | 70.7 | 199 | 228 |
| (whole system) | 149.7 | 191.9 | 8019 | 8117 |

## lab, 100k, workers 2

1 run (review-scale-20261227T034221); passed 1, reconciled 1; revision 6e0b10ce9da0; start state b6f4efe4.
Full review (lifecycle and entitlements): 2313 accounts in 78.1 s, 29.62 accounts/s.

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 1.5 | 1.8 | 514 | 514 |
| billing-worker | 19.5 | 53.9 | 89 | 90 |
| db | 57.2 | 90.6 | 1767 | 1877 |
| ingress | 0.2 | 0.9 | 91 | 93 |
| mcp | 0.3 | 0.3 | 151 | 151 |
| platform: argocd | 4.0 | 9.7 | 538 | 642 |
| platform: cert-manager | 0.5 | 0.6 | 144 | 144 |
| platform: cnpg-system | 0.5 | 0.8 | 98 | 99 |
| platform: keda | 1.0 | 1.3 | 173 | 174 |
| platform: kube-system | 1.4 | 2.0 | 136 | 136 |
| platform: monitoring | 8.7 | 12.8 | 1268 | 1293 |
| web | 0.2 | 0.2 | 7 | 8 |
| worker | 45.5 | 54.8 | 206 | 228 |
| (whole system) | 197.6 | 378.1 | 8016 | 8187 |

## lab, 100k, workers 4

1 run (review-scale-20261227T034939); passed 1, reconciled 1; revision 6e0b10ce9da0; start state b6f4efe4.
Full review (lifecycle and entitlements): 2313 accounts in 49.0 s, 47.20 accounts/s.

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 2.4 | 13.5 | 514 | 514 |
| billing-worker | 39.3 | 137.7 | 268 | 271 |
| db | 61.6 | 142.0 | 1854 | 1998 |
| ingress | 0.2 | 0.8 | 92 | 93 |
| mcp | 0.3 | 0.3 | 151 | 151 |
| platform: argocd | 3.5 | 10.5 | 558 | 649 |
| platform: cert-manager | 0.5 | 0.7 | 144 | 144 |
| platform: cnpg-system | 0.5 | 0.9 | 100 | 101 |
| platform: keda | 1.1 | 1.4 | 174 | 175 |
| platform: kube-system | 1.4 | 1.8 | 138 | 138 |
| platform: monitoring | 8.6 | 12.2 | 1258 | 1267 |
| web | 0.2 | 0.2 | 7 | 8 |
| worker | 49.4 | 78.8 | 199 | 220 |
| (whole system) | 204.9 | 388.4 | 8385 | 8507 |

## Scaling efficiency, lab 100k

| N | Efficiency |
|---|---|
| 1 | 1.00 |
| 2 | 0.86 |
| 4 | 0.69 |

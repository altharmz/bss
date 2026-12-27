# billing-scale-100k

Medians over the runs, with the minimum and maximum in brackets; latency in ms,
throughput in requests a second, CPU in % of one CPU, memory in MiB.

**One run of each: no figure here has a measured spread** (#862).

## lab, 100k, workers 1

1 run (billing-scale-20261227T020233); passed 1, reconciled 1; revision 6e0b10ce9da0; start state b6f4efe4.
Daily run: 100000 accounts in 1814.9 s, 55.10 accounts/s.

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 1.5 | 1.7 | 548 | 549 |
| db | 50.7 | 58.0 | 2509 | 2535 |
| ingress | 0.1 | 0.3 | 89 | 95 |
| mcp | 0.3 | 0.3 | 151 | 151 |
| platform: argocd | 2.9 | 21.3 | 565 | 646 |
| platform: cert-manager | 0.5 | 0.8 | 143 | 145 |
| platform: cnpg-system | 0.5 | 0.6 | 97 | 102 |
| platform: keda | 1.0 | 1.3 | 171 | 174 |
| platform: kube-system | 1.4 | 1.7 | 135 | 138 |
| platform: monitoring | 8.0 | 13.7 | 1210 | 1251 |
| web | 0.2 | 0.2 | 7 | 8 |
| worker | 49.7 | 51.5 | 182 | 183 |
| (whole system) | 181.2 | 347.9 | 8634 | 8854 |

## lab, 100k, workers 2

1 run (billing-scale-20261227T023649); passed 1, reconciled 1; revision 6e0b10ce9da0; start state b6f4efe4.
Daily run: 100000 accounts in 983.5 s, 101.68 accounts/s.

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 1.5 | 1.8 | 545 | 546 |
| billing-worker | 47.4 | 49.9 | 92 | 94 |
| db | 88.7 | 95.2 | 2080 | 2101 |
| ingress | 0.1 | 0.4 | 89 | 95 |
| mcp | 0.3 | 0.3 | 151 | 151 |
| platform: argocd | 2.8 | 15.6 | 564 | 650 |
| platform: cert-manager | 0.5 | 0.7 | 144 | 145 |
| platform: cnpg-system | 0.5 | 0.7 | 97 | 98 |
| platform: keda | 1.0 | 1.3 | 172 | 174 |
| platform: kube-system | 1.4 | 1.6 | 136 | 138 |
| platform: monitoring | 8.0 | 11.6 | 1228 | 1245 |
| web | 0.2 | 0.2 | 7 | 8 |
| worker | 47.4 | 50.2 | 180 | 181 |
| (whole system) | 254.6 | 292.1 | 8304 | 8450 |

## lab, 100k, workers 4

1 run (billing-scale-20261227T025726); passed 1, reconciled 1; revision 6e0b10ce9da0; start state b6f4efe4.
Daily run: 100000 accounts in 610.3 s, 163.85 accounts/s.

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 1.4 | 1.8 | 546 | 546 |
| billing-worker | 115.4 | 126.1 | 274 | 278 |
| db | 130.6 | 144.1 | 1916 | 1944 |
| ingress | 0.1 | 0.3 | 89 | 94 |
| mcp | 0.3 | 0.3 | 151 | 151 |
| platform: argocd | 2.7 | 18.1 | 573 | 714 |
| platform: cert-manager | 0.5 | 0.7 | 144 | 145 |
| platform: cnpg-system | 0.4 | 0.7 | 97 | 99 |
| platform: keda | 1.0 | 1.2 | 172 | 174 |
| platform: kube-system | 1.4 | 1.6 | 136 | 139 |
| platform: monitoring | 8.4 | 13.1 | 1244 | 1265 |
| web | 0.2 | 0.2 | 7 | 8 |
| worker | 38.2 | 42.9 | 180 | 181 |
| (whole system) | 354.8 | 379.4 | 8377 | 8503 |

## Scaling efficiency, lab 100k

| N | Efficiency |
|---|---|
| 1 | 1.00 |
| 2 | 0.92 |
| 4 | 0.74 |

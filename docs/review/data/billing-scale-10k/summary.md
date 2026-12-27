# billing-scale-10k

Medians over the runs, with the minimum and maximum in brackets; latency in ms,
throughput in requests a second, CPU in % of one CPU, memory in MiB.

**One run of each: no figure here has a measured spread** (#862).

## lab, 10k, workers 1

1 run (billing-scale-20261227T062309); passed 1, reconciled 1; revision 6e0b10ce9da0; start state daaca850.
Daily run: 10000 accounts in 201.2 s, 49.70 accounts/s.

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 23.8 | 250.5 | 514 | 515 |
| db | 42.1 | 50.0 | 1279 | 1292 |
| ingress | 0.3 | 1.5 | 95 | 97 |
| mcp | 0.3 | 0.4 | 154 | 154 |
| platform: argocd | 3.6 | 7.6 | 498 | 596 |
| platform: cert-manager | 0.6 | 0.8 | 116 | 116 |
| platform: cnpg-system | 0.6 | 1.2 | 44 | 45 |
| platform: keda | 1.2 | 2.4 | 130 | 131 |
| platform: kube-system | 1.5 | 2.3 | 132 | 134 |
| platform: monitoring | 8.9 | 15.6 | 1184 | 1219 |
| web | 0.2 | 0.2 | 7 | 7 |
| worker | 55.3 | 95.7 | 180 | 181 |
| (whole system) | 157.7 | 189.2 | 7508 | 7668 |

## lab, 10k, workers 2

1 run (billing-scale-20261227T062826); passed 1, reconciled 1; revision 6e0b10ce9da0; start state daaca850.
Daily run: 10000 accounts in 109.0 s, 91.74 accounts/s.

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 1.5 | 1.8 | 514 | 514 |
| billing-worker | 42.8 | 50.8 | 91 | 91 |
| db | 69.3 | 88.9 | 1778 | 1789 |
| ingress | 0.4 | 2.4 | 97 | 97 |
| mcp | 0.3 | 0.3 | 154 | 154 |
| platform: argocd | 4.4 | 13.5 | 521 | 681 |
| platform: cert-manager | 0.6 | 0.7 | 116 | 116 |
| platform: cnpg-system | 0.5 | 0.7 | 44 | 44 |
| platform: keda | 1.1 | 1.7 | 131 | 131 |
| platform: kube-system | 1.5 | 1.8 | 132 | 132 |
| platform: monitoring | 8.7 | 10.8 | 1168 | 1180 |
| web | 0.2 | 0.2 | 7 | 7 |
| worker | 56.5 | 93.9 | 180 | 180 |
| (whole system) | 244.2 | 266.2 | 8099 | 8245 |

## lab, 10k, workers 4

1 run (billing-scale-20261227T063311); passed 1, reconciled 1; revision 6e0b10ce9da0; start state daaca850.
Daily run: 10000 accounts in 70.7 s, 141.44 accounts/s.

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 1.5 | 1.7 | 513 | 513 |
| billing-worker | 92.5 | 127.0 | 272 | 273 |
| db | 96.7 | 128.6 | 1818 | 1833 |
| ingress | 0.1 | 0.1 | 95 | 95 |
| mcp | 0.3 | 0.3 | 154 | 154 |
| platform: argocd | 7.5 | 11.4 | 512 | 535 |
| platform: cert-manager | 0.5 | 0.5 | 116 | 116 |
| platform: cnpg-system | 0.5 | 0.7 | 44 | 44 |
| platform: keda | 1.1 | 1.2 | 132 | 132 |
| platform: kube-system | 1.5 | 1.7 | 133 | 134 |
| platform: monitoring | 8.4 | 10.3 | 1182 | 1186 |
| web | 0.2 | 0.2 | 7 | 7 |
| worker | 52.2 | 63.7 | 158 | 181 |
| (whole system) | 370.9 | 380.0 | 8437 | 8470 |

## Scaling efficiency, lab 10k

| N | Efficiency |
|---|---|
| 1 | 1.00 |
| 2 | 0.92 |
| 4 | 0.71 |

# billing-keda-10k

Medians over the runs, with the minimum and maximum in brackets; latency in ms,
throughput in requests a second, CPU in % of one CPU, memory in MiB.

**One run of each: no figure here has a measured spread** (#862).

## lab, 10k

1 run (billing-scale-20261227T063640); passed 1, reconciled 1; revision 6e0b10ce9da0; start state daaca850.
Daily run: 10000 accounts in 83.6 s, 119.62 accounts/s.

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 1.6 | 1.7 | 513 | 513 |
| billing-worker | 96.4 | 171.8 | 254 | 364 |
| db | 81.3 | 127.7 | 1823 | 1851 |
| ingress | 0.3 | 1.2 | 94 | 94 |
| mcp | 0.3 | 0.3 | 154 | 154 |
| platform: argocd | 6.4 | 11.3 | 490 | 520 |
| platform: cert-manager | 0.6 | 0.8 | 116 | 116 |
| platform: cnpg-system | 0.6 | 0.8 | 46 | 46 |
| platform: keda | 1.2 | 1.5 | 132 | 133 |
| platform: kube-system | 1.5 | 1.8 | 135 | 135 |
| platform: monitoring | 9.3 | 13.4 | 1165 | 1171 |
| web | 0.2 | 0.2 | 7 | 7 |
| worker | 64.4 | 108.5 | 180 | 180 |
| (whole system) | 345.2 | 381.9 | 8442 | 8594 |

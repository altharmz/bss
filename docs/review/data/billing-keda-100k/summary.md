# billing-keda-100k

Medians over the runs, with the minimum and maximum in brackets; latency in ms,
throughput in requests a second, CPU in % of one CPU, memory in MiB.

**One run of each: no figure here has a measured spread** (#862).

## lab, 100k

1 run (billing-scale-20261227T031156); passed 1, reconciled 1; revision 6e0b10ce9da0; start state b6f4efe4.
Daily run: 100000 accounts in 627.9 s, 159.26 accounts/s.

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 1.4 | 1.7 | 547 | 548 |
| billing-worker | 137.5 | 192.8 | 365 | 368 |
| db | 126.6 | 147.0 | 2073 | 2121 |
| ingress | 0.1 | 0.4 | 89 | 91 |
| mcp | 0.3 | 0.3 | 151 | 151 |
| platform: argocd | 2.8 | 13.5 | 564 | 679 |
| platform: cert-manager | 0.4 | 0.7 | 144 | 144 |
| platform: cnpg-system | 0.5 | 0.7 | 98 | 99 |
| platform: keda | 1.1 | 1.3 | 173 | 174 |
| platform: kube-system | 1.4 | 2.0 | 134 | 136 |
| platform: monitoring | 8.5 | 13.0 | 1230 | 1275 |
| web | 0.2 | 0.2 | 7 | 8 |
| worker | 33.0 | 49.3 | 180 | 181 |
| (whole system) | 360.2 | 399.7 | 8614 | 8749 |

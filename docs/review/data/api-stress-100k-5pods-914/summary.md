# api-stress-100k-5pods-914

Medians over the runs, with the minimum and maximum in brackets; latency in ms,
throughput in requests a second, CPU in % of one CPU, memory in MiB.

**One run of each: no figure here has a measured spread** (#862).

## lab, 100k

1 run (stress-20261231T100705); passed 0, reconciled 1; revision f765b8d598e4; start state b6f4efe4.
Throughput 134.19 requests/s (92.98 answered), errors 30.711 %.

| Load step | Answered/s | Errors | Slowest group's p95 | p99 | Missed targets |
|---|---|---|---|---|---|
| 1x | 53.79 | 0.083 % | 114.8 | 813.6 | ui |
| 2x | 106.35 | 0.016 % | 424.6 | 830.0 | none |
| 3x | 113.46 | 23.626 % | 3459.5 | 4729.4 | list, mcp, read, ui, usage-post, write |
| 5x | 98.30 | 56.882 % | 3920.0 | 5804.5 | list, mcp, read, ui, usage-post, write |

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| auth | 69.6 | 91.6 | 92.1 | 0.01 | 0.000 % |
| list | 67.8 | 1593.0 | 2589.0 | 13.19 | 32.946 % |
| mcp | 50.0 | 1051.2 | 1921.0 | 5.27 | 0.000 % |
| read | 41.5 | 1196.8 | 2164.3 | 65.96 | 33.749 % |
| ui | 64.1 | 1120.8 | 2110.7 | 17.89 | 27.496 % |
| usage-post | 49.2 | 1331.3 | 2356.2 | 13.19 | 34.588 % |
| write | 88.5 | 3213.8 | 4946.2 | 18.68 | 27.432 % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 144.6 | 207.7 | 1523 | 1571 |
| billing-worker | 1.1 | 24.6 | 166 | 191 |
| db | 79.6 | 133.1 | 3318 | 3937 |
| ingress | 16.4 | 31.8 | 166 | 208 |
| mcp | 4.6 | 44.8 | 192 | 218 |
| platform: argocd | 3.4 | 34.4 | 556 | 744 |
| platform: cert-manager | 0.5 | 6.2 | 106 | 122 |
| platform: cnpg-system | 0.7 | 4.0 | 34 | 76 |
| platform: keda | 0.8 | 8.1 | 91 | 108 |
| platform: kube-system | 1.2 | 1.6 | 94 | 112 |
| platform: monitoring | 8.0 | 16.5 | 984 | 1089 |
| web | 0.2 | 0.2 | 6 | 6 |
| worker | 1.7 | 11.2 | 188 | 191 |
| (whole system) | 325.0 | 417.4 | 10539 | 11652 |

Idle before the load (whole system): CPU 63.2 %, memory 8426 MiB.

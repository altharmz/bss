# api-stress-100k

Medians over the runs, with the minimum and maximum in brackets; latency in ms,
throughput in requests a second, CPU in % of one CPU, memory in MiB.

**One run of each: no figure here has a measured spread** (#862).

## compose, 100k

1 run (stress-20261226T224651); passed 0, reconciled 1; revision 6e0b10ce9da0; start state b6f4efe4.
Throughput 141.86 requests/s (109.44 answered), errors 22.852 %.

| Load step | Answered/s | Errors | Slowest group's p95 | p99 | Missed targets |
|---|---|---|---|---|---|
| 1x | 53.39 | 0.003 % | 118.3 | 219.6 | none |
| 2x | 108.95 | 0.052 % | 259.8 | 437.2 | ui |
| 3x | 139.75 | 12.449 % | 1011.9 | 1394.5 | auth, list, read, ui, usage-post, write |
| 5x | 135.65 | 44.719 % | 1672.9 | 2177.5 | auth, list, read, ui, usage-post, write |

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| auth | 126.7 | 679.6 | 879.7 | 0.06 | 16.084 % |
| list | 78.2 | 612.9 | 899.4 | 13.50 | 23.704 % |
| mcp | 59.6 | 398.2 | 590.1 | 5.40 | 0.000 % |
| read | 48.1 | 431.9 | 624.0 | 67.48 | 27.100 % |
| ui | 77.8 | 529.0 | 900.0 | 20.89 | 16.448 % |
| usage-post | 53.6 | 449.2 | 637.0 | 13.50 | 27.320 % |
| write | 116.4 | 1311.2 | 1907.4 | 21.03 | 18.051 % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| lt-app | 184.6 | 268.5 | 923 | 1258 |
| lt-db | 100.1 | 242.3 | 2559 | 2816 |
| lt-mcp | 5.0 | 23.7 | 152 | 156 |
| lt-worker | 1.8 | 40.1 | 91 | 94 |
| (whole system) | 291.6 | 408.7 | 3725 | 4199 |

Idle before the load (whole system): CPU 2.3 %, memory 2463 MiB.

## lab, 100k

1 run (stress-20261227T003914); passed 0, reconciled 1; revision 6e0b10ce9da0; start state b6f4efe4.
Throughput 129.24 requests/s (71.96 answered), errors 44.323 %.

| Load step | Answered/s | Errors | Slowest group's p95 | p99 | Missed targets |
|---|---|---|---|---|---|
| 1x | 54.29 | 0.085 % | 160.4 | 609.8 | list, ui |
| 2x | 85.50 | 15.245 % | 4188.6 | 6383.5 | list, mcp, read, ui, usage-post, write |
| 3x | 84.13 | 40.539 % | 5043.5 | 12130.2 | list, mcp, read, ui, usage-post, write |
| 5x | 63.96 | 70.974 % | 5516.8 | 10022.7 | list, mcp, read, ui, usage-post, write |

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| auth | 75.2 | 99.9 | 131.4 | 0.01 | 0.000 % |
| list | 62.1 | 2114.0 | 5483.1 | 13.17 | 47.134 % |
| mcp | 55.0 | 1496.0 | 9525.2 | 5.27 | 2.004 % |
| read | 35.7 | 1595.1 | 4169.3 | 65.90 | 48.811 % |
| ui | 82.5 | 1576.3 | 3521.2 | 14.58 | 36.633 % |
| usage-post | 45.6 | 1902.1 | 5057.7 | 13.17 | 48.625 % |
| write | 105.8 | 4687.9 | 8697.1 | 17.14 | 41.177 % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 140.4 | 216.2 | 1471 | 1512 |
| billing-worker | 0.8 | 23.8 | 195 | 206 |
| db | 76.9 | 122.3 | 2221 | 2891 |
| ingress | 18.1 | 39.9 | 152 | 237 |
| mcp | 4.9 | 45.2 | 148 | 150 |
| platform: argocd | 5.6 | 72.3 | 535 | 774 |
| platform: cert-manager | 0.8 | 16.7 | 110 | 129 |
| platform: cnpg-system | 1.0 | 8.8 | 55 | 86 |
| platform: keda | 1.0 | 4.1 | 120 | 163 |
| platform: kube-system | 1.5 | 3.8 | 122 | 140 |
| platform: monitoring | 8.7 | 18.3 | 1097 | 1197 |
| web | 0.2 | 0.2 | 8 | 9 |
| worker | 1.3 | 13.3 | 182 | 185 |
| (whole system) | 320.1 | 391.8 | 9336 | 10291 |

Idle before the load (whole system): CPU 50.8 %, memory 8499 MiB.

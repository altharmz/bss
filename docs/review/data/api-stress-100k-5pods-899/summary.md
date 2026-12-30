# api-stress-100k-5pods-899

Medians over the runs, with the minimum and maximum in brackets; latency in ms,
throughput in requests a second, CPU in % of one CPU, memory in MiB.

**One run of each: no figure here has a measured spread** (#862).

## lab, 100k

1 run (stress-20261230T032320); passed 0, reconciled 1; revision 01e4032e96c8; start state b6f4efe4.
Throughput 132.59 requests/s (83.05 answered), errors 37.364 %.

| Load step | Answered/s | Errors | Slowest group's p95 | p99 | Missed targets |
|---|---|---|---|---|---|
| 1x | 54.01 | 0.065 % | 136.7 | 676.2 | ui |
| 2x | 105.42 | 0.608 % | 1507.7 | 2570.5 | list, read, ui, usage-post, write |
| 3x | 92.11 | 35.987 % | 4107.0 | 6081.5 | list, mcp, read, ui, usage-post, write |
| 5x | 80.61 | 64.376 % | 3967.7 | 10026.9 | list, mcp, read, ui, usage-post, write |

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| auth | 73.5 | 91.3 | 94.1 | 0.01 | 0.000 % |
| list | 63.4 | 1630.4 | 2816.9 | 13.20 | 41.195 % |
| mcp | 26.6 | 902.0 | 10015.8 | 5.27 | 34.914 % |
| read | 48.6 | 1243.3 | 2316.7 | 65.99 | 39.687 % |
| ui | 85.6 | 1196.3 | 2249.9 | 16.76 | 30.728 % |
| usage-post | 65.4 | 1434.2 | 2490.9 | 13.20 | 39.035 % |
| write | 125.6 | 3467.1 | 5442.5 | 18.16 | 31.780 % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 144.3 | 202.6 | 1525 | 1566 |
| billing-worker | 2.3 | 55.9 | 211 | 215 |
| db | 80.8 | 122.4 | 2659 | 3032 |
| ingress | 17.1 | 33.9 | 179 | 221 |
| mcp | 4.4 | 47.8 | 167 | 170 |
| platform: argocd | 4.0 | 42.5 | 608 | 930 |
| platform: cert-manager | 0.6 | 4.0 | 145 | 174 |
| platform: cnpg-system | 0.8 | 6.7 | 36 | 53 |
| platform: keda | 0.9 | 3.0 | 105 | 113 |
| platform: kube-system | 1.3 | 2.4 | 125 | 128 |
| platform: monitoring | 7.9 | 14.2 | 1094 | 1162 |
| web | 0.2 | 0.2 | 5 | 5 |
| worker | 1.6 | 11.1 | 183 | 196 |
| (whole system) | 331.6 | 435.3 | 9774 | 10481 |

Idle before the load (whole system): CPU 81.7 %, memory 8574 MiB.

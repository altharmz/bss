# api-stress-10k

Medians over the runs, with the minimum and maximum in brackets; latency in ms,
throughput in requests a second, CPU in % of one CPU, memory in MiB.

**One run of each: no figure here has a measured spread** (#862).

## compose, 10k

1 run (stress-20261229T235910); passed 0, reconciled 1; revision 6d3cc770a5b1; start state daaca850.
Throughput 141.75 requests/s (110.29 answered), errors 22.197 %.

| Load step | Answered/s | Errors | Slowest group's p95 | p99 | Missed targets |
|---|---|---|---|---|---|
| 1x | 54.77 | 0.000 % | 261.8 | 284.2 | none |
| 2x | 108.60 | 0.041 % | 298.6 | 590.8 | none |
| 3x | 141.66 | 11.303 % | 1236.2 | 1703.4 | auth, list, read, ui, usage-post, write |
| 5x | 136.21 | 44.177 % | 1707.5 | 2303.0 | auth, list, read, ui, usage-post, write |

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| auth | 190.6 | 704.6 | 834.6 | 0.06 | 19.463 % |
| list | 68.8 | 653.7 | 981.3 | 13.49 | 26.630 % |
| mcp | 60.3 | 401.1 | 579.9 | 5.40 | 0.000 % |
| read | 56.7 | 455.4 | 661.2 | 67.47 | 25.454 % |
| ui | 75.6 | 622.8 | 1008.0 | 20.48 | 18.488 % |
| usage-post | 68.4 | 492.3 | 683.1 | 13.49 | 25.046 % |
| write | 134.1 | 1315.8 | 2022.2 | 21.36 | 16.484 % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| lt-app | 183.3 | 275.4 | 951 | 1262 |
| lt-db | 98.5 | 184.7 | 1595 | 2008 |
| lt-mcp | 4.8 | 22.0 | 146 | 148 |
| lt-worker | 3.9 | 40.6 | 94 | 95 |
| (whole system) | 290.5 | 408.5 | 2786 | 3506 |

Idle before the load (whole system): CPU 1.3 %, memory 1262 MiB.

## lab, 10k

1 run (stress-20261230T021317); passed 0, reconciled 1; revision 6d3cc770a5b1; start state daaca850.
Throughput 131.35 requests/s (80.57 answered), errors 38.661 %.

| Load step | Answered/s | Errors | Slowest group's p95 | p99 | Missed targets |
|---|---|---|---|---|---|
| 1x | 54.24 | 0.139 % | 127.8 | 823.9 | list, read, ui, usage-post |
| 2x | 103.89 | 1.412 % | 1925.5 | 4116.3 | list, mcp, read, ui, usage-post, write |
| 3x | 87.10 | 38.768 % | 4190.8 | 10016.1 | list, mcp, read, ui, usage-post, write |
| 5x | 77.07 | 65.516 % | 4247.5 | 10009.6 | list, mcp, read, ui, usage-post, write |

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| auth | 72.3 | 86.9 | 98.0 | 0.01 | 0.000 % |
| list | 67.1 | 1878.1 | 3353.8 | 13.20 | 41.662 % |
| mcp | 54.0 | 1335.7 | 10001.5 | 5.28 | 1.697 % |
| read | 40.3 | 1351.7 | 2680.1 | 66.00 | 42.915 % |
| ui | 85.7 | 1365.2 | 2692.1 | 15.81 | 31.722 % |
| usage-post | 54.5 | 1652.4 | 2992.6 | 13.20 | 42.455 % |
| write | 107.8 | 3555.6 | 5845.9 | 17.85 | 34.996 % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 149.9 | 210.9 | 1537 | 1580 |
| db | 80.4 | 115.0 | 2324 | 3043 |
| ingress | 17.4 | 36.1 | 175 | 222 |
| mcp | 5.0 | 45.8 | 164 | 164 |
| platform: argocd | 5.2 | 74.0 | 553 | 754 |
| platform: cert-manager | 0.5 | 8.7 | 157 | 183 |
| platform: cnpg-system | 0.7 | 14.8 | 49 | 59 |
| platform: keda | 1.0 | 3.8 | 132 | 151 |
| platform: kube-system | 1.3 | 3.5 | 115 | 121 |
| platform: monitoring | 8.0 | 17.8 | 1102 | 1157 |
| web | 0.2 | 0.2 | 5 | 5 |
| worker | 3.0 | 28.1 | 196 | 198 |
| (whole system) | 329.7 | 406.4 | 9049 | 9996 |

Idle before the load (whole system): CPU 67.7 %, memory 7872 MiB.

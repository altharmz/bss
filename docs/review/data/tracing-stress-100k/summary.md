# tracing-stress-100k

Medians over the runs, with the minimum and maximum in brackets; latency in ms,
throughput in requests a second, CPU in % of one CPU, memory in MiB.

**One run of each: no figure here has a measured spread** (#862).

## lab, 100k, replicas 1

1 run (stress-20270101T202408); passed 0, reconciled 1; revision 8684868bf32e; start state b6f4efe4.
Throughput 124.85 requests/s (75.87 answered), errors 39.233 %.

| Load step | Answered/s | Errors | Slowest group's p95 | p99 | Missed targets |
|---|---|---|---|---|---|
| 1x | 51.72 | 0.403 % | 215.2 | 379.1 | list, read, ui, usage-post |
| 2x | 86.90 | 11.241 % | 616.5 | 791.7 | list, read, ui, usage-post, write |
| 3x | 86.86 | 36.417 % | 651.8 | 850.0 | list, read, ui, usage-post, write |
| 5x | 77.95 | 63.387 % | 574.8 | 853.2 | list, read, ui, usage-post, write |

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| auth | 74.1 | 91.6 | 96.2 | 0.02 | 0.000 % |
| list | 86.7 | 368.1 | 499.5 | 12.48 | 40.133 % |
| mcp | 58.0 | 266.1 | 391.3 | 4.99 | 0.000 % |
| read | 64.6 | 317.4 | 431.6 | 62.40 | 40.585 % |
| ui | 61.5 | 273.6 | 386.6 | 15.70 | 43.102 % |
| usage-post | 50.8 | 296.0 | 400.4 | 12.48 | 47.158 % |
| write | 101.5 | 585.4 | 818.9 | 16.78 | 35.744 % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 136.7 | 179.3 | 345 | 350 |
| db | 68.4 | 101.9 | 3255 | 3595 |
| ingress | 18.0 | 34.6 | 162 | 200 |
| mcp | 5.2 | 45.2 | 155 | 178 |
| platform: argocd | 3.0 | 16.0 | 619 | 743 |
| platform: cert-manager | 0.4 | 0.8 | 120 | 121 |
| platform: cnpg-system | 0.5 | 0.7 | 58 | 59 |
| platform: keda | 0.9 | 1.2 | 174 | 174 |
| platform: kube-system | 1.3 | 1.6 | 104 | 108 |
| platform: monitoring | 8.9 | 15.2 | 1226 | 1257 |
| platform: traces | 1.4 | 4.4 | 180 | 236 |
| web | 0.2 | 0.2 | 7 | 7 |
| worker | 2.4 | 11.9 | 191 | 193 |
| (whole system) | 295.9 | 389.7 | 11144 | 11660 |

Idle before the load (whole system): CPU 95.8 %, memory 10410 MiB.

## lab, 100k, replicas 2

1 run (stress-20270101T210422); passed 0, reconciled 1; revision 8684868bf32e; start state b6f4efe4.
Throughput 127.07 requests/s (84.38 answered), errors 33.599 %.

| Load step | Answered/s | Errors | Slowest group's p95 | p99 | Missed targets |
|---|---|---|---|---|---|
| 1x | 51.81 | 0.475 % | 140.1 | 489.9 | read, ui |
| 2x | 99.45 | 1.063 % | 592.9 | 1001.9 | list, read, ui, usage-post, write |
| 3x | 98.00 | 29.668 % | 1518.2 | 2145.6 | list, read, ui, usage-post, write |
| 5x | 88.31 | 59.205 % | 1498.7 | 2263.1 | list, read, ui, usage-post, write |

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| auth | 70.2 | 91.3 | 125.6 | 0.02 | 0.000 % |
| list | 80.2 | 705.6 | 1068.4 | 12.50 | 36.880 % |
| mcp | 64.6 | 468.1 | 769.0 | 5.00 | 0.017 % |
| read | 63.6 | 548.0 | 828.7 | 62.48 | 36.128 % |
| ui | 72.0 | 496.9 | 807.3 | 17.02 | 32.201 % |
| usage-post | 54.8 | 568.3 | 837.1 | 12.50 | 40.742 % |
| write | 121.9 | 1291.5 | 2044.0 | 17.55 | 28.131 % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 147.9 | 208.1 | 633 | 651 |
| db | 76.9 | 119.0 | 3369 | 3734 |
| ingress | 18.2 | 32.9 | 172 | 224 |
| mcp | 5.1 | 45.3 | 155 | 165 |
| platform: argocd | 3.9 | 15.5 | 620 | 755 |
| platform: cert-manager | 0.4 | 0.8 | 120 | 120 |
| platform: cnpg-system | 0.6 | 6.6 | 49 | 59 |
| platform: keda | 1.0 | 6.3 | 156 | 173 |
| platform: kube-system | 1.2 | 1.5 | 106 | 109 |
| platform: monitoring | 8.3 | 12.4 | 1220 | 1246 |
| platform: traces | 2.0 | 14.8 | 212 | 299 |
| web | 0.2 | 0.2 | 7 | 7 |
| worker | 1.9 | 11.4 | 193 | 196 |
| (whole system) | 309.0 | 396.5 | 11596 | 12130 |

Idle before the load (whole system): CPU 59.5 %, memory 10592 MiB.

## lab, 100k, replicas 4

1 run (stress-20270101T214140); passed 0, reconciled 1; revision 8684868bf32e; start state b6f4efe4.
Throughput 127.53 requests/s (88.75 answered), errors 30.410 %.

| Load step | Answered/s | Errors | Slowest group's p95 | p99 | Missed targets |
|---|---|---|---|---|---|
| 1x | 51.33 | 0.147 % | 138.2 | 978.1 | read, ui, usage-post |
| 2x | 100.60 | 0.763 % | 1231.0 | 2016.3 | list, read, ui, usage-post, write |
| 3x | 107.96 | 23.728 % | 2760.4 | 3789.3 | list, read, ui, usage-post, write |
| 5x | 95.12 | 55.928 % | 3039.4 | 4367.1 | list, read, ui, usage-post, write |

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| auth | 71.2 | 83.8 | 85.5 | 0.02 | 0.000 % |
| list | 133.6 | 1286.3 | 1966.0 | 12.50 | 34.124 % |
| mcp | 91.4 | 831.4 | 1327.9 | 5.00 | 0.000 % |
| read | 108.2 | 967.5 | 1579.5 | 62.49 | 33.512 % |
| ui | 122.6 | 965.2 | 1665.6 | 17.31 | 27.405 % |
| usage-post | 163.1 | 1076.6 | 1619.6 | 12.50 | 32.215 % |
| write | 205.4 | 2515.4 | 3836.5 | 17.71 | 27.121 % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 110.6 | 195.2 | 1198 | 1237 |
| db | 67.9 | 119.4 | 3363 | 4091 |
| ingress | 10.2 | 17.7 | 155 | 179 |
| mcp | 4.3 | 45.8 | 159 | 183 |
| platform: argocd | 3.7 | 19.9 | 565 | 700 |
| platform: cert-manager | 0.4 | 0.7 | 117 | 118 |
| platform: cnpg-system | 0.9 | 9.6 | 40 | 91 |
| platform: keda | 0.9 | 2.5 | 115 | 120 |
| platform: kube-system | 1.2 | 1.5 | 92 | 106 |
| platform: monitoring | 8.0 | 13.2 | 1208 | 1250 |
| platform: traces | 1.5 | 9.5 | 225 | 297 |
| web | 0.2 | 0.2 | 7 | 7 |
| worker | 1.8 | 9.6 | 194 | 197 |
| (whole system) | 314.4 | 402.5 | 12380 | 12910 |

Idle before the load (whole system): CPU 94.0 %, memory 11053 MiB.

## Scaling efficiency, lab 100k

| N | Efficiency |
|---|---|
| 1 | 1.00 |
| 2 | 0.56 |
| 4 | 0.29 |

# api-scale-100k

Medians over the runs, with the minimum and maximum in brackets; latency in ms,
throughput in requests a second, CPU in % of one CPU, memory in MiB.

**One run of each: no figure here has a measured spread** (#862).

## lab, 100k, replicas 1

1 run (stress-20261227T040646); passed 0, reconciled 1; revision 6e0b10ce9da0; start state b6f4efe4.
Throughput 130.49 requests/s (74.12 answered), errors 43.198 %.

| Load step | Answered/s | Errors | Slowest group's p95 | p99 | Missed targets |
|---|---|---|---|---|---|
| 1x | 54.24 | 0.285 % | 210.7 | 378.0 | read, ui |
| 2x | 87.02 | 14.995 % | 651.3 | 854.5 | list, read, ui, usage-post, write |
| 3x | 82.20 | 42.287 % | 656.8 | 914.4 | list, read, ui, usage-post, write |
| 5x | 73.08 | 67.208 % | 652.9 | 956.2 | list, read, ui, usage-post, write |

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| auth | 74.0 | 96.1 | 131.1 | 0.01 | 0.000 % |
| list | 71.1 | 406.8 | 565.2 | 13.19 | 46.196 % |
| mcp | 65.7 | 293.0 | 426.9 | 5.28 | 0.007 % |
| read | 63.3 | 350.0 | 478.9 | 65.97 | 44.637 % |
| ui | 61.9 | 295.3 | 422.9 | 15.59 | 45.772 % |
| usage-post | 48.9 | 330.5 | 453.6 | 13.19 | 52.000 % |
| write | 97.6 | 628.2 | 896.4 | 17.26 | 39.580 % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 138.6 | 179.5 | 321 | 324 |
| db | 69.2 | 116.6 | 2380 | 2680 |
| ingress | 16.8 | 30.6 | 141 | 167 |
| mcp | 5.1 | 45.8 | 151 | 177 |
| platform: argocd | 2.7 | 18.0 | 564 | 711 |
| platform: cert-manager | 0.5 | 0.8 | 145 | 145 |
| platform: cnpg-system | 0.5 | 0.7 | 97 | 98 |
| platform: keda | 1.1 | 1.4 | 172 | 173 |
| platform: kube-system | 1.5 | 1.8 | 134 | 137 |
| platform: monitoring | 8.7 | 14.3 | 1245 | 1275 |
| web | 0.2 | 0.2 | 7 | 8 |
| worker | 2.6 | 15.9 | 178 | 181 |
| (whole system) | 306.2 | 391.1 | 8395 | 8789 |

Idle before the load (whole system): CPU 72.2 %, memory 7656 MiB.

## lab, 100k, replicas 2

1 run (stress-20261227T173026); passed 0, reconciled 1; revision 6e0b10ce9da0; start state b6f4efe4.
Throughput 134.85 requests/s (93.21 answered), errors 30.877 %.

| Load step | Answered/s | Errors | Slowest group's p95 | p99 | Missed targets |
|---|---|---|---|---|---|
| 1x | 54.24 | 0.147 % | 139.1 | 221.1 | ui |
| 2x | 105.08 | 0.764 % | 503.3 | 888.0 | list, read, ui, usage-post, write |
| 3x | 114.65 | 23.535 % | 1272.3 | 1727.3 | list, read, ui, usage-post, write |
| 5x | 98.94 | 56.860 % | 1404.7 | 1982.2 | list, read, ui, usage-post, write |

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| auth | 73.4 | 93.4 | 93.8 | 0.01 | 0.000 % |
| list | 88.3 | 666.1 | 1000.4 | 13.20 | 35.227 % |
| mcp | 63.3 | 434.3 | 719.4 | 5.28 | 0.000 % |
| read | 76.9 | 512.5 | 781.0 | 66.02 | 32.975 % |
| ui | 78.5 | 468.1 | 737.0 | 18.29 | 31.055 % |
| usage-post | 82.5 | 533.1 | 785.0 | 13.20 | 34.085 % |
| write | 124.3 | 1195.0 | 1737.7 | 18.85 | 26.727 % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 152.7 | 208.5 | 594 | 604 |
| billing-worker | 4.0 | 37.0 | 168 | 181 |
| db | 85.4 | 118.2 | 2541 | 2780 |
| ingress | 16.8 | 30.7 | 139 | 189 |
| mcp | 4.7 | 44.8 | 156 | 174 |
| platform: argocd | 2.8 | 19.7 | 529 | 646 |
| platform: cert-manager | 0.5 | 0.8 | 102 | 103 |
| platform: cnpg-system | 0.7 | 13.7 | 29 | 32 |
| platform: keda | 0.9 | 2.4 | 71 | 75 |
| platform: kube-system | 1.2 | 1.6 | 70 | 73 |
| platform: monitoring | 8.2 | 33.6 | 1113 | 1165 |
| web | 0.2 | 0.2 | 6 | 6 |
| worker | 1.9 | 9.2 | 178 | 179 |
| (whole system) | 320.3 | 403.1 | 8718 | 9095 |

Idle before the load (whole system): CPU 66.7 %, memory 7885 MiB.

## lab, 100k, replicas 3

1 run (stress-20261227T223511); passed 0, reconciled 1; revision 6e0b10ce9da0; start state b6f4efe4.
Throughput 133.65 requests/s (88.29 answered), errors 33.943 %.

| Load step | Answered/s | Errors | Slowest group's p95 | p99 | Missed targets |
|---|---|---|---|---|---|
| 1x | 54.12 | 0.119 % | 137.3 | 304.8 | ui |
| 2x | 105.90 | 0.432 % | 697.4 | 1295.9 | list, read, ui, usage-post, write |
| 3x | 101.27 | 31.079 % | 2235.6 | 3193.4 | list, read, ui, usage-post, write |
| 5x | 91.76 | 59.575 % | 2381.7 | 3332.5 | list, read, ui, usage-post, write |

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| auth | 71.5 | 90.2 | 123.4 | 0.01 | 0.000 % |
| list | 88.8 | 1093.5 | 1672.9 | 13.20 | 35.884 % |
| mcp | 63.1 | 670.6 | 1273.2 | 5.28 | 0.000 % |
| read | 58.4 | 803.3 | 1325.4 | 65.99 | 37.238 % |
| ui | 75.8 | 739.9 | 1267.5 | 17.53 | 30.797 % |
| usage-post | 58.2 | 869.5 | 1388.1 | 13.20 | 39.619 % |
| write | 117.6 | 2033.3 | 3036.2 | 18.44 | 29.422 % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 150.8 | 205.7 | 941 | 959 |
| billing-worker | 1.5 | 34.4 | 176 | 182 |
| db | 83.0 | 120.3 | 2405 | 2735 |
| ingress | 17.7 | 36.2 | 174 | 238 |
| mcp | 4.8 | 45.5 | 159 | 185 |
| platform: argocd | 3.6 | 34.2 | 595 | 773 |
| platform: cert-manager | 0.5 | 0.7 | 120 | 121 |
| platform: cnpg-system | 0.7 | 15.0 | 30 | 35 |
| platform: keda | 1.0 | 3.1 | 74 | 83 |
| platform: kube-system | 1.2 | 2.2 | 80 | 83 |
| platform: monitoring | 8.6 | 16.8 | 1120 | 1189 |
| web | 0.2 | 0.2 | 7 | 7 |
| worker | 1.9 | 9.5 | 184 | 187 |
| (whole system) | 333.9 | 411.7 | 9283 | 9837 |

Idle before the load (whole system): CPU 76.9 %, memory 8294 MiB.

## lab, 100k, replicas 4

1 run (stress-20261227T051331); passed 0, reconciled 1; revision 6e0b10ce9da0; start state b6f4efe4.
Throughput 130.74 requests/s (76.70 answered), errors 41.335 %.

| Load step | Answered/s | Errors | Slowest group's p95 | p99 | Missed targets |
|---|---|---|---|---|---|
| 1x | 54.35 | 0.169 % | 155.5 | 534.7 | read, ui |
| 2x | 95.72 | 7.332 % | 2690.5 | 3929.4 | list, mcp, read, ui, usage-post, write |
| 3x | 79.48 | 43.729 % | 3775.5 | 5787.9 | list, mcp, read, ui, usage-post, write |
| 5x | 77.18 | 65.524 % | 3830.1 | 5456.6 | list, mcp, read, ui, usage-post, write |

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| auth | 76.0 | 101.9 | 114.3 | 0.01 | 0.000 % |
| list | 69.9 | 1623.9 | 2590.9 | 13.20 | 46.485 % |
| mcp | 69.7 | 1050.4 | 1922.5 | 5.28 | 0.015 % |
| read | 63.7 | 1243.1 | 2120.4 | 65.99 | 45.249 % |
| ui | 99.0 | 1216.6 | 2075.0 | 15.60 | 36.133 % |
| usage-post | 79.8 | 1412.1 | 2262.8 | 13.20 | 44.607 % |
| write | 160.7 | 3364.9 | 5138.7 | 17.46 | 37.339 % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 145.8 | 204.4 | 1198 | 1242 |
| billing-worker | 1.5 | 79.8 | 191 | 193 |
| db | 79.6 | 119.5 | 2394 | 2870 |
| ingress | 19.8 | 34.3 | 155 | 208 |
| mcp | 5.3 | 45.3 | 152 | 172 |
| platform: argocd | 6.3 | 65.6 | 568 | 808 |
| platform: cert-manager | 0.5 | 5.2 | 122 | 145 |
| platform: cnpg-system | 0.7 | 6.7 | 73 | 98 |
| platform: keda | 1.0 | 3.6 | 126 | 173 |
| platform: kube-system | 1.5 | 4.1 | 136 | 140 |
| platform: monitoring | 8.6 | 17.6 | 1186 | 1263 |
| web | 0.2 | 0.2 | 7 | 7 |
| worker | 1.3 | 11.2 | 180 | 187 |
| (whole system) | 335.3 | 418.4 | 9684 | 10306 |

Idle before the load (whole system): CPU 81.3 %, memory 8677 MiB.

## Scaling efficiency, lab 100k

| N | Efficiency |
|---|---|
| 1 | 1.00 |
| 2 | 0.63 |
| 3 | 0.40 |
| 4 | 0.26 |

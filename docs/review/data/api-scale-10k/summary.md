# api-scale-10k

Medians over the runs, with the minimum and maximum in brackets; latency in ms,
throughput in requests a second, CPU in % of one CPU, memory in MiB.

**One run of each: no figure here has a measured spread** (#862).

## lab, 10k, replicas 1

1 run (stress-20261228T010907); passed 0, reconciled 1; revision 6e0b10ce9da0; start state daaca850.
Throughput 131.70 requests/s (77.52 answered), errors 41.136 %.

| Load step | Answered/s | Errors | Slowest group's p95 | p99 | Missed targets |
|---|---|---|---|---|---|
| 1x | 54.49 | 0.315 % | 170.5 | 276.6 | ui |
| 2x | 88.20 | 14.199 % | 680.3 | 864.3 | list, read, ui, usage-post, write |
| 3x | 86.22 | 40.224 % | 679.7 | 896.7 | list, read, ui, usage-post, write |
| 5x | 81.21 | 63.929 % | 518.8 | 828.3 | list, read, ui, usage-post, write |

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| auth | 70.8 | 83.9 | 86.7 | 0.01 | 0.000 % |
| list | 76.7 | 373.7 | 507.5 | 13.20 | 43.174 % |
| mcp | 56.3 | 264.3 | 374.5 | 5.28 | 0.000 % |
| read | 66.5 | 320.8 | 427.1 | 66.00 | 42.290 % |
| ui | 56.9 | 284.4 | 390.5 | 16.36 | 45.685 % |
| usage-post | 48.8 | 320.1 | 426.7 | 13.20 | 49.396 % |
| write | 106.6 | 594.4 | 852.1 | 17.65 | 37.226 % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 145.0 | 182.4 | 290 | 293 |
| db | 66.5 | 93.8 | 1090 | 1253 |
| ingress | 15.6 | 27.7 | 169 | 201 |
| mcp | 4.6 | 45.5 | 160 | 176 |
| platform: argocd | 3.0 | 21.8 | 636 | 752 |
| platform: cert-manager | 0.5 | 0.9 | 102 | 103 |
| platform: cnpg-system | 0.4 | 0.6 | 33 | 33 |
| platform: keda | 0.9 | 1.2 | 87 | 88 |
| platform: kube-system | 1.3 | 1.5 | 86 | 89 |
| platform: monitoring | 8.7 | 29.0 | 1198 | 1265 |
| web | 0.2 | 0.2 | 7 | 7 |
| worker | 4.8 | 28.2 | 181 | 181 |
| (whole system) | 305.7 | 389.4 | 8012 | 8256 |

Idle before the load (whole system): CPU 57.6 %, memory 7297 MiB.

## lab, 10k, replicas 2

1 run (stress-20261228T021547); passed 0, reconciled 1; revision 6e0b10ce9da0; start state daaca850.
Throughput 134.37 requests/s (91.00 answered), errors 32.280 %.

| Load step | Answered/s | Errors | Slowest group's p95 | p99 | Missed targets |
|---|---|---|---|---|---|
| 1x | 54.37 | 0.161 % | 135.6 | 221.4 | ui |
| 2x | 103.74 | 2.316 % | 833.9 | 1301.5 | list, read, ui, usage-post, write |
| 3x | 108.89 | 26.611 % | 1334.3 | 1843.1 | list, read, ui, usage-post, write |
| 5x | 96.98 | 57.548 % | 1225.8 | 1787.0 | list, read, ui, usage-post, write |

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| auth | 73.4 | 86.2 | 87.2 | 0.01 | 0.000 % |
| list | 125.7 | 743.7 | 1111.3 | 13.20 | 34.387 % |
| mcp | 82.7 | 454.2 | 700.2 | 5.28 | 0.007 % |
| read | 103.1 | 544.6 | 808.0 | 66.01 | 34.386 % |
| ui | 96.4 | 542.2 | 844.7 | 18.07 | 32.452 % |
| usage-post | 102.5 | 603.2 | 865.9 | 13.20 | 37.821 % |
| write | 150.2 | 1137.3 | 1692.0 | 18.60 | 28.388 % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 159.6 | 207.7 | 595 | 603 |
| db | 81.2 | 106.8 | 1418 | 1678 |
| ingress | 16.3 | 31.5 | 177 | 234 |
| mcp | 4.5 | 45.5 | 160 | 185 |
| platform: argocd | 2.7 | 18.0 | 603 | 757 |
| platform: cert-manager | 0.5 | 0.9 | 102 | 103 |
| platform: cnpg-system | 0.4 | 0.7 | 32 | 33 |
| platform: keda | 0.9 | 1.2 | 88 | 88 |
| platform: kube-system | 1.2 | 1.5 | 87 | 89 |
| platform: monitoring | 8.5 | 14.7 | 1114 | 1173 |
| web | 0.2 | 0.2 | 7 | 7 |
| worker | 4.3 | 19.8 | 181 | 181 |
| (whole system) | 328.8 | 418.0 | 8590 | 9054 |

Idle before the load (whole system): CPU 69.7 %, memory 7404 MiB.

## lab, 10k, replicas 3

1 run (stress-20261228T032316); passed 0, reconciled 1; revision 6e0b10ce9da0; start state daaca850.
Throughput 133.78 requests/s (89.49 answered), errors 33.103 %.

| Load step | Answered/s | Errors | Slowest group's p95 | p99 | Missed targets |
|---|---|---|---|---|---|
| 1x | 54.26 | 0.133 % | 126.9 | 229.8 | ui |
| 2x | 104.93 | 1.185 % | 1116.1 | 1725.1 | list, read, ui, usage-post, write |
| 3x | 105.49 | 28.345 % | 2047.7 | 2908.8 | list, read, ui, usage-post, write |
| 5x | 93.37 | 58.956 % | 2057.4 | 2996.2 | list, read, ui, usage-post, write |

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| auth | 74.4 | 90.6 | 93.5 | 0.01 | 0.000 % |
| list | 125.6 | 1114.0 | 1662.8 | 13.20 | 34.786 % |
| mcp | 85.0 | 685.6 | 1097.0 | 5.28 | 0.000 % |
| read | 87.3 | 778.9 | 1198.4 | 65.99 | 36.179 % |
| ui | 96.3 | 810.2 | 1367.2 | 17.63 | 31.099 % |
| usage-post | 98.8 | 909.5 | 1310.9 | 13.20 | 37.390 % |
| write | 159.0 | 1814.5 | 2733.1 | 18.47 | 29.241 % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 162.2 | 211.1 | 897 | 912 |
| db | 82.6 | 112.9 | 1708 | 2057 |
| ingress | 17.8 | 31.2 | 181 | 229 |
| mcp | 4.6 | 45.5 | 160 | 181 |
| platform: argocd | 3.1 | 16.3 | 603 | 803 |
| platform: cert-manager | 0.5 | 0.9 | 102 | 103 |
| platform: cnpg-system | 0.6 | 6.6 | 29 | 33 |
| platform: keda | 0.9 | 3.2 | 80 | 89 |
| platform: kube-system | 1.2 | 1.7 | 87 | 89 |
| platform: monitoring | 8.3 | 32.9 | 1117 | 1214 |
| web | 0.2 | 0.2 | 7 | 7 |
| worker | 3.3 | 15.3 | 181 | 181 |
| (whole system) | 337.4 | 414.5 | 9298 | 9800 |

Idle before the load (whole system): CPU 64.8 %, memory 7756 MiB.

## lab, 10k, replicas 4

1 run (stress-20261228T043045); passed 0, reconciled 1; revision 6e0b10ce9da0; start state daaca850.
Throughput 133.20 requests/s (87.51 answered), errors 34.304 %.

| Load step | Answered/s | Errors | Slowest group's p95 | p99 | Missed targets |
|---|---|---|---|---|---|
| 1x | 54.40 | 0.034 % | 121.9 | 278.5 | none |
| 2x | 105.14 | 0.814 % | 1250.9 | 1989.8 | list, read, ui, usage-post, write |
| 3x | 102.58 | 29.749 % | 2826.8 | 4110.0 | list, read, ui, usage-post, write |
| 5x | 87.84 | 61.176 % | 2988.6 | 4396.0 | list, mcp, read, ui, usage-post, write |

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| auth | 77.1 | 96.9 | 98.4 | 0.01 | 0.000 % |
| list | 106.9 | 1526.7 | 2448.6 | 13.20 | 36.117 % |
| mcp | 64.3 | 894.7 | 1535.0 | 5.28 | 0.007 % |
| read | 68.8 | 1072.0 | 1775.1 | 65.99 | 38.028 % |
| ui | 95.2 | 1124.2 | 1962.0 | 17.22 | 30.338 % |
| usage-post | 82.6 | 1283.8 | 1999.4 | 13.20 | 38.444 % |
| write | 138.8 | 2548.6 | 3915.0 | 18.30 | 30.224 % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 159.2 | 208.5 | 1182 | 1211 |
| db | 82.9 | 112.2 | 2000 | 2362 |
| ingress | 18.2 | 32.9 | 184 | 265 |
| mcp | 4.6 | 45.5 | 161 | 185 |
| platform: argocd | 3.1 | 12.7 | 608 | 732 |
| platform: cert-manager | 0.5 | 1.0 | 103 | 104 |
| platform: cnpg-system | 0.6 | 6.5 | 30 | 37 |
| platform: keda | 0.8 | 2.5 | 83 | 93 |
| platform: kube-system | 1.2 | 1.7 | 87 | 90 |
| platform: monitoring | 8.5 | 17.9 | 1132 | 1216 |
| web | 0.2 | 0.2 | 7 | 8 |
| worker | 2.9 | 21.6 | 183 | 189 |
| (whole system) | 335.3 | 408.5 | 9855 | 10462 |

Idle before the load (whole system): CPU 60.2 %, memory 8155 MiB.

## Scaling efficiency, lab 10k

| N | Efficiency |
|---|---|
| 1 | 1.00 |
| 2 | 0.59 |
| 3 | 0.39 |
| 4 | 0.28 |

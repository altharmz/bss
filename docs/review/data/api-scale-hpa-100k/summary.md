# api-scale-hpa-100k

Medians over the runs, with the minimum and maximum in brackets; latency in ms,
throughput in requests a second, CPU in % of one CPU, memory in MiB.

**One run of each: no figure here has a measured spread** (#862).

## lab, 100k

1 run (stress-20261227T233706); passed 0, reconciled 1; revision 6e0b10ce9da0; start state b6f4efe4.
Throughput 132.29 requests/s (84.09 answered), errors 36.434 %.

| Load step | Answered/s | Errors | Slowest group's p95 | p99 | Missed targets |
|---|---|---|---|---|---|
| 1x | 54.21 | 0.133 % | 135.0 | 234.6 | ui |
| 2x | 103.08 | 2.367 % | 1685.2 | 2903.5 | list, read, ui, usage-post, write |
| 3x | 95.55 | 33.806 % | 4480.3 | 6260.1 | list, mcp, read, ui, usage-post, write |
| 5x | 83.47 | 62.880 % | 4887.7 | 7307.2 | list, mcp, read, ui, usage-post, write |

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| auth | 72.5 | 89.1 | 94.8 | 0.01 | 0.000 % |
| list | 76.7 | 1788.0 | 3128.1 | 13.20 | 39.112 % |
| mcp | 44.3 | 1031.8 | 2012.2 | 5.28 | 0.000 % |
| read | 46.2 | 1343.4 | 2522.5 | 65.98 | 40.410 % |
| ui | 80.3 | 1244.4 | 2345.0 | 16.50 | 30.938 % |
| usage-post | 58.4 | 1582.6 | 2834.5 | 13.20 | 40.385 % |
| write | 112.1 | 4023.9 | 6351.8 | 18.12 | 32.766 % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 149.9 | 245.1 | 1302 | 1496 |
| billing-worker | 2.4 | 84.3 | 178 | 182 |
| db | 85.4 | 132.6 | 2479 | 3012 |
| ingress | 18.1 | 34.0 | 182 | 235 |
| mcp | 4.6 | 45.7 | 159 | 184 |
| platform: argocd | 5.2 | 91.3 | 600 | 730 |
| platform: cert-manager | 0.6 | 8.9 | 113 | 125 |
| platform: cnpg-system | 0.6 | 7.8 | 28 | 32 |
| platform: keda | 0.8 | 5.2 | 71 | 84 |
| platform: kube-system | 1.3 | 3.3 | 85 | 88 |
| platform: monitoring | 8.5 | 15.3 | 1146 | 1208 |
| web | 0.2 | 0.2 | 7 | 7 |
| worker | 1.5 | 12.5 | 192 | 193 |
| (whole system) | 328.2 | 431.2 | 10031 | 11025 |

Idle before the load (whole system): CPU 73.3 %, memory 8122 MiB.

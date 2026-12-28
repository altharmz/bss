# api-scale-hpa-10k

Medians over the runs, with the minimum and maximum in brackets; latency in ms,
throughput in requests a second, CPU in % of one CPU, memory in MiB.

**One run of each: no figure here has a measured spread** (#862).

## lab, 10k

1 run (stress-20261228T053934); passed 0, reconciled 1; revision 6e0b10ce9da0; start state daaca850.
Throughput 132.41 requests/s (84.61 answered), errors 36.098 %.

| Load step | Answered/s | Errors | Slowest group's p95 | p99 | Missed targets |
|---|---|---|---|---|---|
| 1x | 54.33 | 0.113 % | 123.7 | 251.0 | ui |
| 2x | 102.15 | 2.843 % | 2073.2 | 3492.3 | list, mcp, read, ui, usage-post, write |
| 3x | 95.94 | 33.717 % | 3964.3 | 5661.0 | list, mcp, read, ui, usage-post, write |
| 5x | 86.00 | 61.831 % | 3913.7 | 5828.3 | list, mcp, read, ui, usage-post, write |

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| auth | 75.6 | 86.9 | 97.4 | 0.01 | 0.000 % |
| list | 70.6 | 1828.9 | 3253.8 | 13.20 | 40.714 % |
| mcp | 60.8 | 1191.1 | 2312.0 | 5.28 | 0.000 % |
| read | 56.3 | 1389.4 | 2622.0 | 66.01 | 39.855 % |
| ui | 94.4 | 1425.4 | 2614.9 | 16.60 | 31.132 % |
| usage-post | 82.1 | 1704.3 | 3016.2 | 13.20 | 39.000 % |
| write | 148.4 | 3443.9 | 5251.2 | 18.11 | 32.018 % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 151.3 | 250.1 | 1260 | 1477 |
| db | 80.0 | 119.2 | 1795 | 2501 |
| ingress | 17.9 | 34.3 | 185 | 227 |
| mcp | 4.8 | 45.0 | 161 | 181 |
| platform: argocd | 4.4 | 62.7 | 623 | 831 |
| platform: cert-manager | 0.6 | 5.8 | 102 | 106 |
| platform: cnpg-system | 0.6 | 5.7 | 33 | 42 |
| platform: keda | 0.8 | 3.7 | 90 | 107 |
| platform: kube-system | 1.2 | 2.9 | 93 | 99 |
| platform: monitoring | 8.5 | 18.2 | 1117 | 1208 |
| web | 0.2 | 0.2 | 7 | 7 |
| worker | 2.7 | 16.3 | 185 | 192 |
| (whole system) | 336.3 | 417.4 | 9902 | 10788 |

Idle before the load (whole system): CPU 80.3 %, memory 7572 MiB.

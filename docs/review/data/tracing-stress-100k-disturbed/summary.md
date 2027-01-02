# tracing-stress-100k-disturbed

Medians over the runs, with the minimum and maximum in brackets; latency in ms,
throughput in requests a second, CPU in % of one CPU, memory in MiB.

**One run of each: no figure here has a measured spread** (#862).

## lab, 100k, replicas 1

1 run (stress-20270101T184417); passed 0, reconciled 1; revision 8684868bf32e; start state b6f4efe4.
Throughput 122.19 requests/s (63.50 answered), errors 48.032 %.

| Load step | Answered/s | Errors | Slowest group's p95 | p99 | Missed targets |
|---|---|---|---|---|---|
| 1x | 51.62 | 1.192 % | 367.2 | 677.2 | list, read, ui, usage-post, write |
| 2x | 71.93 | 24.104 % | 807.4 | 1028.8 | list, read, ui, usage-post, write |
| 3x | 69.72 | 47.533 % | 736.4 | 972.0 | list, read, ui, usage-post, write |
| 5x | 60.79 | 70.912 % | 702.6 | 1033.8 | list, read, ui, usage-post, write |

| Group | p50 | p95 | p99 | Requests/s | Errors |
|---|---|---|---|---|---|
| auth | 86.4 | 107.5 | 125.2 | 0.02 | 0.000 % |
| list | 47.2 | 415.1 | 619.6 | 12.51 | 59.626 % |
| mcp | 60.7 | 314.6 | 500.1 | 5.00 | 0.000 % |
| read | 65.1 | 415.3 | 618.6 | 62.53 | 49.047 % |
| ui | 59.0 | 338.5 | 509.8 | 13.55 | 51.364 % |
| usage-post | 56.7 | 393.1 | 582.0 | 12.51 | 54.341 % |
| write | 112.5 | 719.6 | 1003.1 | 16.07 | 42.349 % |

| Component | CPU avg | CPU max | Memory avg | Memory max |
|---|---|---|---|---|
| api | 135.2 | 187.7 | 338 | 348 |
| db | 56.5 | 97.0 | 3229 | 3543 |
| ingress | 17.4 | 42.9 | 163 | 200 |
| mcp | 5.7 | 45.1 | 158 | 177 |
| platform: argocd | 3.0 | 12.0 | 614 | 763 |
| platform: cert-manager | 0.4 | 0.7 | 117 | 117 |
| platform: cnpg-system | 0.5 | 0.8 | 57 | 58 |
| platform: keda | 0.9 | 1.2 | 184 | 185 |
| platform: kube-system | 1.9 | 2.8 | 105 | 107 |
| platform: monitoring | 8.1 | 11.8 | 1229 | 1267 |
| platform: traces | 97.7 | 289.1 | 254 | 352 |
| web | 0.2 | 0.2 | 7 | 7 |
| worker | 2.8 | 16.9 | 191 | 196 |
| (whole system) | 319.7 | 467.0 | 10694 | 11262 |

Idle before the load (whole system): CPU 49.2 %, memory 10183 MiB.

## Scaling efficiency, lab 100k

| N | Efficiency |
|---|---|
| 1 | 1.00 |

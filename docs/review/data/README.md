# Benchmark data for the Architecture and Performance Review

Measured results the review (#793) is built on: Compose against the Kubernetes lab, at
10k and 100k subscribers (#791, #826). Every run here is a controlled run (K-17 in
[decisions/platform.md](../../decisions/platform.md#k-17-controlled-measurements)): it
started from a copy of a frozen template of its dataset, on a pinned business date, with
its revision, images, configuration and start state recorded in a run manifest. How the
runs are made: [loadtest.md](../../loadtest.md#api-benchmark-791) and
[lab.md](../../lab.md#api-benchmark); the readings: [loadtest-results.md](../../loadtest-results.md#compose-against-kubernetes-791).

## Layout

Each benchmark has a directory, written by `make bench-summary NAME=<benchmark>`:

| File | What |
|---|---|
| `summary.md` | per platform and dataset: the median over the runs with the minimum and maximum in brackets, of p50, p95 and p99 per request group (ms), the requests a second, the errors, the CPU (% of one CPU) and memory (MiB) per component, the whole system and its idle cost |
| `summary.json` | the same, as numbers (`median`, `min`, `max`, `runs` for each value) |
| `runs/<manifest>/manifest.json` | the run manifest: revision, images (by content), configuration hash, dataset and dump SHA-256, business date, start state, host, cpusets, tool versions |
| `runs/<manifest>/reconcile-start.json` | `make reconcile` on the start state, before anything ran |
| `runs/<manifest>/<run>/report.json`, `report.md` | the run's own report: k6's whole-run numbers per group, the CPU and memory per container or component, the idle cost, the checks and the verdict |
| `runs/<manifest>/<run>/k6-summary.json` | k6's end-of-test summary (setup's data, the operators' sessions, removed) |
| `runs/<manifest>/<run>/reconcile-after.json` | `make reconcile` after the run; it must hold against the start |

`platform` in a manifest is `compose` (the load-test stack, `make loadtest-bench-api`) or
`lab` (the k3d cluster, `make lab-bench-api`). k6's raw CSV output, the samples and the
logs stay on the workstation (`loadtest/out/`); they hold nothing the summary needs.
Nothing here is secret or personal: the dataset is synthetic, the operators and tokens
were throwaway ones, and the names of the workstation's other containers are reduced to
their count.

## Benchmarks

| Directory | Benchmark | Runs | Read it in |
|---|---|---|---|
| [api-steady-10k](api-steady-10k/summary.md) | k6's `steady` mix at 1x for 30 min (`SCENARIO=steady`), `10k` dataset, business date 22 December 2026, revision `f5bd417`; the usage feed off; the system under test on CPUs `4-7`, k6 on `8-9`; the lab's api at 5 pods | 3 Compose, 3 lab | [loadtest-results.md](../../loadtest-results.md#compose-against-kubernetes-791) |
| [api-steady-10k-disturbed](api-steady-10k-disturbed/summary.md) | the same benchmark's two runs that stood out (one per platform), rerun from a fresh prepare and left out of `api-steady-10k`; kept for the record | 1 Compose, 1 lab | the same section, "Two disturbed runs" |

The rest of #791's campaign (steady at 100k, stress, horizontal scaling, the billing and
review scaling, ingestion, the combined night and the soak) is #862 (#826 added the
`REPLICAS=` option the horizontal scaling benchmark needs); each adds a directory and a
row here.

A steady run's numbers in `summary.md` are over its steady window, from 60 s after the
first paced request to the last; its `report.md` keeps k6's whole-run numbers. Raw files
of every run (k6's CSV, the samples, the logs) are kept on the workstation in
`~/.local/share/bss/loadtest/reports-791/`.

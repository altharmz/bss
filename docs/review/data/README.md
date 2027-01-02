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
| [api-steady-100k](api-steady-100k/summary.md) | the same at 1x on `100k` (the dump `seed100k-settled-20261220`, business date 20 December 2026), revision `6e0b10ce` | 1 Compose, 1 lab | [loadtest-results.md](../../loadtest-results.md#compose-against-kubernetes-at-100k-862) |
| [api-stress-100k](api-stress-100k/summary.md) | k6's `stress` steps 1x, 2x, 3x and 5x (`SCENARIO=stress`), otherwise as `api-steady-100k` | 1 Compose, 1 lab | the same |
| [api-steady-100k-disturbed](api-steady-100k-disturbed/summary.md) | two earlier Compose runs, left out: the lab's worker was busy during the first; the workstation was in use around the second and its state was not recorded. Both missed the error target | 2 Compose | "Set-aside runs", below |
| [api-stress-100k-disturbed](api-stress-100k-disturbed/summary.md) | four Compose runs, left out by the validity rule | 4 Compose | the same |
| [api-stress-10k](api-stress-10k/summary.md) | `stress` on `10k` (`seed10k-20261221`, business date 22 December 2026), revision `6d3cc770`; the lab's api at 5 pods | 1 Compose, 1 lab | [loadtest-results.md](../../loadtest-results.md#compose-against-kubernetes-at-100k-862) |
| [api-stress-100k-5pods-899](api-stress-100k-5pods-899/summary.md) | `api-stress-100k`'s lab run at revision `01e4032e`, with #899's liveness probe; its report lists the restarts, the database's one by the kernel (#914) | 1 lab | the same |
| [api-stress-100k-5pods-914](api-stress-100k-5pods-914/summary.md) | the same at revision `f765b8d5`, with #914's memory limit of 5 GiB for the database: no restart of it | 1 lab | the same |
| [soak-100k](soak-100k/summary.md) | the 1x mix for 6 h with the usage feed on (`SCENARIO=soak DURATION=6h`), `100k`, revision `6d3cc770` | 1 Compose | the same |
| [billing-night-100k](billing-night-100k/summary.md) | 20 % of the mix for 2 h, one daily run of 100,000 accounts (5 November 2026) and a `pg_dump` (`SCENARIO=billing-night`), `100k`, revision `6d3cc770` | 1 Compose | the same |
| [billing-night-100k-911](billing-night-100k-911/summary.md) | the same with #911, whose pauses let the usage feed run during billing: master at `fbc8d575` (the manifest's `1cb64847` adds only a document) | 1 Compose | the same |
| [ingestion-100k](ingestion-100k/runs/bench-compose-100k-20261229T215915/report.md) | the usage feed at 70 records/s for 60 min, the worker alone (`make loadtest-ingest`); the run's own files, `make bench-summary` does not read them | 1 Compose | the same |
| [api-scale-100k](api-scale-100k/summary.md) | `api-stress-100k`'s lab run with the api held at 1, 2, 3 and 4 pods (`REPLICAS=`) | 4 lab, one per count | [loadtest-results.md](../../loadtest-results.md#compose-against-kubernetes-at-100k-862) |
| [api-scale-hpa-100k](api-scale-hpa-100k/summary.md) | the same with the count left to the autoscaler, 2 to 5 pods (`REPLICAS=hpa`); summarized apart | 1 lab | the same |
| [api-scale-10k](api-scale-10k/summary.md), [api-scale-hpa-10k](api-scale-hpa-10k/summary.md) | the same two on `10k` (`seed10k-20261221`, business date 22 December 2026) | 5 lab, one per count | the same |
| [billing-scale-100k](billing-scale-100k/summary.md) | one daily billing run of 100,000 accounts (the catch-up of 5 November 2026) with 1, 2 and 4 workers held (`make lab-bench-scale NAME=billing-scale`); no k6 | 3 lab, one per count | [loadtest-results.md](../../loadtest-results.md#compose-against-kubernetes-at-100k-862) |
| [billing-keda-100k](billing-keda-100k/summary.md) | the same run with the pool left to KEDA, from 0; summarized apart, as KEDA chooses the count | 1 lab | the same |
| [billing-scale-10k](billing-scale-10k/summary.md), [billing-keda-10k](billing-keda-10k/summary.md) | the same two on `10k`: the scheduled run of 22 December 2026, 10,000 accounts | 4 lab, one per count | the same |
| [review-scale-100k](review-scale-100k/summary.md) | the full prepaid review of 21 December 2026 with 1, 2 and 4 workers held (`make lab-bench-scale NAME=review-scale`): the lifecycle and entitlement passes, 2,313 accounts; no k6 | 3 lab, one per count | the same |
| [review-scale-10k](review-scale-10k/summary.md) | the same on `10k`, 22 December 2026: 768 accounts | 3 lab, one per count | the same |
| [tracing-steady-100k](tracing-steady-100k/summary.md) | `steady` at 1x for 10 min with tracing off, at 10 % and at 100 % of the requests (`make lab-traces-on SAMPLE=`), `100k`, business date 20 December 2026, revision `8684868b`, the api at 5 pods (#938) | 13 lab: 5, 5 and 3 | [loadtest-results.md](../../loadtest-results.md#tracing-its-overhead-and-what-limits-the-api-938) |
| [tracing-stress-100k](tracing-stress-100k/summary.md) | `stress` in steps of 4 min with 10 % traced and the api held at 1, 2 and 4 pods; where the traced requests' time went is in each `report.json` (`traces`), the connections and requests in flight per step in `connections.json` | 3 lab, one per count | the same |
| [tracing-steady-100k-disturbed](tracing-steady-100k-disturbed/summary.md), [tracing-stress-100k-disturbed](tracing-stress-100k-disturbed/summary.md) | set aside: a run at 10 % that began with Tempo still loading what a crash had left; a stress run at full sampling in which Tempo was killed six times | 2 lab | the same |
| [statements-before-100k](statements-before-100k/summary.md), [statements-after-100k](statements-after-100k/summary.md) | `steady` at 1x for 10 min before (`dccf2e5f`) and after (`b16dc1f0`) the cut in round trips per request, tracing off, `100k`, business date 20 December 2026, the api at 5 pods (#952) | 6 lab, 3 and 3 | [loadtest-results.md](../../loadtest-results.md#fewer-statements-per-request-952) |
| [final-validation-100k](final-validation-100k/suite.md) | not a benchmark: the nine reliability and scaling experiments of the final validation (#793), 1 January 2027, `100k`, revision `fbc8d575`, one report each. `suite.md` is the suite's own summary; its `node-stop` stopped in its preparation, and [node-stop.md](final-validation-100k/node-stop.md) is the later run alone | 1 lab | [the review, section 14](../architecture-performance-100k.md#14-validation) |

## #862's campaign

Reduced on 26 December 2026 to **one run per benchmark**, so none of its figures has a
measured spread, and "spot-check the spread" does not apply. A run is repeated only when
it is invalid, never for its figures; a missed target stays a result.

**Validity rule**, fixed after the first three 100k runs and before every later one (#862,
26 December). A run is invalid when, during its load, Windows enters or leaves standby, or
Windows' own processes use more than 1.5 CPUs in three or more minutes, or a fixed CPU
probe takes more than 1.5 times its median over the run in three or more minutes. Windows'
CPU use and the probe are recorded beside each run.

**Set-aside runs.** Every one of them reconciled:

| Run | Why |
|---|---|
| `steady-20261226T115455` | the lab was not idle (its worker was catching up renewals, about 0.9 CPU); before the rule |
| `steady-20261226T125059` | the workstation was in use and no host record exists, so it is no evidence either way; before the rule |
| `stress-20261226T133639` | standby entered and left during step 1x; no host record; before the rule |
| `stress-20261226T184804` | standby entered during step 2x |
| `stress-20261226T195047` | standby left and entered; 16 busy and 10 slow minutes |
| `stress-20261226T212502` | standby left; 8 busy and 5 slow minutes |
| `stress-20261228T065033` | the lab's `10k` half, first attempt: 8 busy and 6 slow minutes |
| `stress-20261229T062904` | Compose's `10k` half, first attempt: 11 busy and 7 slow minutes |
| `billing-night-20261231T160333` | the first complete night with #911: standby left and entered twice, 8 minutes before the end; it had passed, with a lag of at most 123.9 s |

Three more nights with #911 were stopped before their end on 31 December, so they have no report.

The cause of the errors in the two steady runs is not proven: a rerun with a quiet lab had
more of them, the valid run on a quiet workstation had none.

The rest of #791's campaign (steady at 100k, stress, horizontal scaling, the billing and
review scaling, ingestion, the combined night and the soak) is #862 (#826 added the
`REPLICAS=` option the horizontal scaling benchmark needs); each adds a directory and a
row here.

A steady run's numbers in `summary.md` are over its steady window, from 60 s after the
first paced request to the last; its `report.md` keeps k6's whole-run numbers. Raw files
of every run (k6's CSV, the samples, the logs) are kept on the workstation in
`~/.local/share/bss/loadtest/reports-791/`, `reports-862/` and `reports-938/`.

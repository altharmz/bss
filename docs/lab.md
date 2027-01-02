# Kubernetes lab: the local k3d cluster

The Kubernetes lab runs bss on a local multi-node k3s cluster, created with k3d in Docker
(#774). On it run PostgreSQL (through CloudNativePG), the migration Job, the api, the
worker and the MCP connector, all from manifests in this repository (#775), and the admin
UI behind one ingress host, `https://bss.lab.localhost:8443` (#776; HTTPS since #787,
[TLS](#tls)), with Prometheus and Grafana beside them (#779, [Monitoring](#monitoring)). The api scales on CPU within the
connection budget, disruption budgets and a spread over the agents keep the workloads
serving through a drain, and scripted experiments prove it under load (#780,
[Availability](#availability), [Experiments](#experiments)). Argo CD can build the whole
lab from git, read anonymously from the public repository (#785, [GitOps](#gitops)), and
pin it for a controlled measurement (#786, [Measurement mode](#measurement-mode)). Later
work adds the measurements at 10k and 100k subscribers. The decisions behind it are in
[decisions/platform.md](decisions/platform.md) (K-03 for k3d). The lab is additive:
Docker Compose (`make up`), the load tests and production are unchanged (K-01).

The short path from a fresh clone is the README's
[Quick Start](../README.md#kubernetes-lab); the story and the results are the
[case study](case-study/README.md). This page is the runbook: what every target does,
the parts it installs, [Troubleshooting](#troubleshooting) and [Clean-up](#clean-up).

## Every target

`make help GROUP=lab` prints the same list with each target's variables. The lab-only
targets run from the clone itself but `make lab-e2e`, and the ones that run `make reconcile`
(the experiments and the controlled runs), which use a workspace's Compose project: in a
plain clone `make local-workspace NAME=<name>` creates one without GitHub or an account
([worktrees.md](worktrees.md#local-workspace)); run those targets in it.

| Target | Use it to | Section |
|---|---|---|
| `make lab-tools` | install the pinned tools and schemas (once, and after a pin changes) | [Tools](#tools) |
| `make lab-check` | check the manifests offline; the commit hook runs it | [Checks](#checks) |
| `make lab-up` | create the cluster, or start it | [Lifecycle targets](#lifecycle-targets) |
| `make lab-stop`, `make lab-start` | free the CPU and memory, and resume | [Lifecycle targets](#lifecycle-targets) |
| `make lab-status` | see the nodes, the registry and the `KUBECONFIG` | [Lifecycle targets](#lifecycle-targets) |
| `make lab-down` | delete the cluster | [Clean-up](#clean-up) |
| `make lab-build` | build the bss and web images of the clone and push them to the lab registry | [Install](#install) |
| `make lab-secrets` | create the lab's Secrets in the cluster | [Secrets](#secrets) |
| `make lab-gitops` | install everything through Argo CD from git (the usual way) | [GitOps](#gitops) |
| `make lab-apply` | install bss without Argo CD (the imperative way) | [Install](#install) |
| `make lab-monitoring`, `make lab-autoscaling`, `make lab-tls` | add Prometheus and Grafana, KEDA, cert-manager to an imperative lab | [Monitoring](#monitoring), [Autoscaling](#autoscaling), [TLS](#tls) |
| `make lab-ca` | export the in-cluster CA's certificate to trust it | [TLS](#tls) |
| `make lab-smoke` | run the API, certificate, web and MCP smokes through the ingress | [Smoke tests](#smoke-tests) |
| `make lab-e2e` | run the Playwright CSP smoke over every screen (in a workspace) | [Playwright smoke](#playwright-smoke) |
| `make lab-netcheck` | prove the NetworkPolicies with real connections | [Proving it](#proving-it) |
| `make lab-monitoring-check` | check the Prometheus targets, the alert rules and the stack's memory | [Monitoring](#monitoring) |
| `make lab-monitoring-generate` | regenerate the rules and dashboards after a change to `ops/monitoring` | [Monitoring](#monitoring) |
| `make lab-logs-on`, `make lab-logs-off`, `make lab-logs-check` | turn the optional Loki and Alloy profile on, off, and check it | [Logs (optional)](#logs-optional) |
| `make lab-traces-on`, `make lab-traces-off`, `make lab-traces-check` | turn the optional Tempo profile and bss's tracing on, off, and check it | [Traces (optional)](#traces-optional) |
| `make lab-restore`, `make lab-dump` | load a dataset's dump into the lab, or save the lab's database | [Restore a dataset](#restore-a-dataset) |
| `make lab-experiment` | run one failure, scaling or memory experiment | [Experiments](#experiments) |
| `make lab-experiments` | run the experiment suite unattended, each from a controlled state | [Experiments](#experiments) |
| `make lab-bench-prepare`, `make lab-bench-release` | enter and leave measurement mode | [Measurement mode](#measurement-mode) |
| `make lab-bench-api` | run the API benchmark against the load-test stack's figures | [API benchmark](#api-benchmark) |
| `make lab-bench-scale` | time the daily billing run or the full prepaid review per worker count, each a controlled run | [Worker scaling benchmarks](#worker-scaling-benchmarks) |

## Prerequisites

- **Linux on amd64**, natively or in WSL2. `make lab-tools` refuses other platforms.
- **Docker**, running for your user. Nothing else needs to be installed, and no step
  needs `sudo`.
- **20 GB of memory for Docker.** The lab is sized for a 20 GB WSL allocation. You set
  it yourself, in `%UserProfile%\.wslconfig` on Windows (`[wsl2]` section,
  `memory=20GB`), followed by `wsl --shutdown`. `make lab-up` reads the allocation
  (`docker info`) and prints a warning below the target. It never changes the setting. A
  20 GB allocation shows up in Docker as about 19 GiB, so the warning starts below 18 GiB.
- **Free local ports** 5050 (the registry), 8480 and 8443 (the ingress, HTTP and HTTPS),
  all bound to 127.0.0.1 only.

## Tools

`make lab-tools` installs the lab's command-line tools into `~/.local/bin` (set `LAB_BIN`
to use another directory). Each tool is pinned to one version and checked against its
SHA-256 before anything is installed:

| Tool | Version | Used for |
|---|---|---|
| kubectl | v1.37.4 | talking to the cluster (same minor version as its k3s) |
| k3d | v5.9.0 | creating and running the cluster |
| kustomize | v5.8.3 | rendering the manifests |
| helm | v4.3.3 | the third-party charts |
| kubeconform | v0.8.0 | validating manifests against the Kubernetes schemas |
| kube-linter | v0.8.3 | checking manifests for security and reliability issues |

The pins and checksums are in `scripts/lab.py` (`TOOLS`). They are the upstream published
checksums; for kube-linter, which publishes no checksum file, the pin is the digest in its
Sigstore bundle. A wrong checksum stops the install and installs no tool at all.
Verified downloads are cached in `~/.cache/bss/lab-tools`, so running the target again
works offline. To upgrade a tool, change its version, URL and checksum together in one
commit.

The same target installs the schemas that `make lab-check` validates against into
`~/.local/share/bss/lab/schemas` (see [Checks](#checks)).

If `~/.local/bin` is not on your `PATH`, the targets still find the tools. To use them
by hand, add it to your `PATH`.

## The cluster

`deploy/k3d/cluster.yaml` describes the cluster `bss-lab`:

- **1 server and 3 agents.** k3s on `rancher/k3s:v1.37.4-k3s1`, pinned by digest.
- **A local registry**, `k3d-bss-lab-registry`, at `localhost:5050` from the workstation
  and `k3d-bss-lab-registry:5000` inside the cluster. A later target pushes the bss
  image there (K-05). Its image is pinned by digest too.
- **At most 256 processes per pod** (kubelet `podPidsLimit`, set with
  `--kubelet-arg=pod-max-pids=256`), so a runaway pod cannot exhaust a node.
- **Traefik is kept.** It is k3s's bundled ingress controller, reachable on
  `127.0.0.1:8443` (HTTPS) and `127.0.0.1:8480` (plain HTTP). It serves the lab's ingress
  hosts (see [Access](#access) and [TLS](#tls)). `make lab-up` publishes a port this file
  names on the load balancer of a cluster created before it (`k3d cluster edit
  --port-add`; the nodes and their data stay), as it did for 8443 in #787.
- **Its own kubeconfig.** The kubeconfig is written to
  `~/.local/share/bss/lab/kubeconfig`. `~/.kube/config` and your current context are not
  touched. To use kubectl by hand, run
  `export KUBECONFIG=~/.local/share/bss/lab/kubeconfig`. `make lab-up` prints that line
  and drops k3d's own hint (`export KUBECONFIG=$(k3d kubeconfig write bss-lab)`), which
  would write a second kubeconfig (#832).

## Lifecycle targets

| Target | What it does |
|---|---|
| `make lab-up` | Warns if Docker's memory is below the target. Pulls the pinned images, retrying a flaky connection. Creates the cluster, or starts it if it is stopped, and waits up to 5 minutes for 4 Ready nodes. Prints the time taken. |
| `make lab-stop` | Stops the node, load balancer and registry containers. This frees their CPU and memory. The cluster and its data are kept. |
| `make lab-start` | Resumes a stopped lab and waits for its nodes. |
| `make lab-down` | Deletes the cluster, its registry and the lab kubeconfig. |
| `make lab-status` | Shows the running nodes, the registry and the `KUBECONFIG` to export. |

`make help GROUP=lab` lists these targets. None of them is a human-only `ops` target, and
none of them changes a production path.

## Checks

`make lab-check` checks the manifests without a cluster, in about a second. The commit
hook runs it when a commit changes `deploy/`, a compose file, `mk/lab.mk`, a lab script
(`scripts/lab*.py`) or one of the two `ops/monitoring` files the lab's monitoring is
generated from (`alerts.yml`, `grafana-dashboard.json`), before any test run. When
nothing relevant changed, it does not run and adds no time. After a pass it does not run
again on the same content. It runs these checks and reports every failure:

| Check | What fails it |
|---|---|
| render | `kustomize build` fails for an overlay in `deploy/k8s/overlays`, for the `local` overlay with a component from `deploy/k8s/components` (such as the `loadtest` component, K-04), or for `deploy/k8s/monitoring`, `deploy/k8s/autoscaling` or `deploy/k8s/tls` |
| kubeconform | an object that does not match its schema; strict, so an unknown or misspelt field fails too. An object whose kind has no pinned schema fails as well |
| kube-linter | a finding from the reviewed configuration `deploy/kube-linter.yaml`. The images are pinned by a digest first, as `make lab-apply` deploys them |
| no Secret in the render | any `Secret` in a render: the lab's secrets are created in the cluster (K-12) |
| secrets under `deploy/` | a file that holds private-key material, a `Secret` with `data` or `stringData`, or a sealed secret. Only the file and the reason are printed, never the value |
| overlay rule | an overlay that patches anything but sizing (K-04) |
| compose drift | a setting that `compose.prod.yaml` gives the app, the worker or mcp but the matching lab workload does not get (from its ConfigMap, its env or a Secret key). The exceptions are listed in `DRIFT_ALLOWED` in `scripts/lab_checks.py`, each with a reason. An exception that is no longer needed fails too |
| lab targets | a target in `mk/lab.mk` outside the `lab` group of `make help`, for example in `ops` |
| monitoring files generated | `deploy/k8s/monitoring/rules.yaml` or a dashboard differs from what `make lab-monitoring-generate` writes from `ops/monitoring` and `scripts/lab_monitoring.py` ([Monitoring](#monitoring)) |
| monitoring chart images | an image of the monitoring chart, rendered offline with `stack-values.yaml`, without a digest |
| KEDA chart images | an image of the KEDA chart, rendered offline with `deploy/k8s/autoscaling/keda-values.yaml`, without a digest ([Autoscaling](#autoscaling)) |
| cert-manager chart images | an image of the cert-manager chart, rendered offline with `deploy/k8s/tls/cert-manager-values.yaml`, without a digest (the ACME solver's, which the controller names in an argument, included; [TLS](#tls)) |
| Loki and Alloy chart images | an image of either chart of the logs profile, rendered offline with its values in `deploy/k8s/logs`, without a digest ([Logs (optional)](#logs-optional)) |
| Tempo chart images | the same for the traces profile's chart and `deploy/k8s/traces` ([Traces (optional)](#traces-optional)) |
| Argo CD app-of-apps | `deploy/argocd/apps` does not render with placeholder digests (with the optional profiles off and on), an Application or AppProject (or `deploy/argocd/namespace.yaml`) does not match its schema, or the render holds a Secret ([GitOps](#gitops)) |
| Argo CD split | the kustomizations of `bss-database`, `bss`, `bss-monitoring`, `bss-autoscaling` and `bss-tls` do not hold every object of the renders they split exactly once, unchanged but for Argo CD's sync options |
| Argo CD and CloudNativePG chart images | an image of either chart, rendered offline with its values in `deploy/argocd`, without a digest |

The checks need no network. kubeconform reads only the schemas that `make lab-tools`
installed:

- the Kubernetes v1.37.4 schemas of the kinds in use, pinned by SHA-256;
- the CloudNativePG and Traefik CRD schemas, generated from their verified manifests;
- the ServiceMonitor, PodMonitor and PrometheusRule schemas, generated from the CRDs in
  the verified kube-prometheus-stack chart;
- the ScaledObject schema, generated from the verified CRD manifest of KEDA's release;
- the Certificate and ClusterIssuer schemas (and cert-manager's other kinds), generated
  from the verified CRD manifest of cert-manager's release;
- the Application and AppProject schemas, generated from the verified CRD manifests of
  Argo CD's release.

The tools run with an unreachable proxy, so an attempt to fetch anything fails instead
of passing. Missing or outdated schemas fail the check with "run make lab-tools".
kube-linter's `schema-validation` check is never enabled, because it downloads schemas
while it runs.

A new kind needs its schema pinned in `CORE_SCHEMAS` (or a CRD source in
`CRD_SOURCES`) in `scripts/lab_checks.py`, then `make lab-tools`.

The pre-push hook also scans `deploy/`. A push is refused when one of its commits adds
or changes a file there that holds private-key material, a `Secret` with data or a sealed
secret. The hook names the commit, the file and the reason.

## From a clean clone

```sh
make lab-tools     # once; about 2 minutes on a slow connection, seconds when cached
make lab-check     # the manifests, offline (the commit hook runs it too)
make lab-up        # 4 Ready nodes
make lab-status
make lab-secrets   # then bss itself, through Argo CD:
make lab-build
make lab-gitops
make lab-smoke
make lab-stop      # at the end of the day; make lab-start the next
make lab-down      # remove it all
```

The first `make lab-up` pulls about 0.5 GB of images, so its time depends mostly on the
network. Measured times are recorded in the pull request that introduced the lab (#774).
With the tools and Docker images already cached, `make lab-up lab-secrets lab-build
lab-gitops` takes 7 to 11 minutes on a fresh cluster: 433 s in #785 ([GitOps](#gitops)),
660 s from a fresh anonymous clone on 23 December 2026 (#792: `lab-up` 50 s,
`lab-secrets` 3 s, `lab-build` 63 s, `lab-gitops` 544 s; `make lab-tools` took 16 s from
its cache and `make lab-check` 14 s). `make lab-gitops` dominates: Argo CD syncs its waves
in turn (the platform charts, then `bss-database`, `bss` and `bss-tls`, then
`bss-monitoring` and `bss-autoscaling`), and a new cluster pulls every image into its
nodes' containerd again, whatever Docker has cached. A cold machine adds the downloads.

To run `kubectl` by hand, export the two variables first (the README's Quick Start does):
`export PATH="$HOME/.local/bin:$PATH"` if `~/.local/bin` is not on it yet ([Tools](#tools)),
and `export KUBECONFIG=~/.local/share/bss/lab/kubeconfig`, the line `make lab-up` prints.

## Running bss on the lab

`deploy/k8s` holds the manifests, rendered with Kustomize:

- **`base/`** describes the system: the namespace `bss`, the ServiceAccounts and
  NetworkPolicies, the configuration, the database, the migration Job, the three
  workloads with the worker's billing workers, the admin UI and the ingress.
- **`overlays/local/`** is the lab. It may change only sizing, replicas, placement,
  storage and PostgreSQL parameters, and name the lab registry (K-04). Today it sets the
  registry for both images, the `local-path` storage class and a 20 GiB database volume.
  `scripts/test_lab_manifests.py` rejects anything else.

| Workload | What runs | Replicas | Probes |
|---|---|---|---|
| `bss-db` (CloudNativePG `Cluster`) | PostgreSQL 16, database and owner `bss` | 1 instance | the operator's; liveness only after 5 minutes of failures (`livenessProbeTimeout: 300`) |
| `bss-migrate` (Job) | `alembic upgrade head` | runs once per install | none (it ends) |
| `api` | `uvicorn app.main:app`, 2 processes per pod | 2 to 5, by its autoscaler | startup and readiness on `/healthz`, liveness on `/livez` |
| `worker` | `python -m app.worker` | 2, one active | startup and liveness: `/tmp/worker-alive` newer than 3 minutes |
| `billing-worker` | `python -m app.worker --role pool` | 0 to 4, by KEDA on the accounts due ([Autoscaling](#autoscaling)) | startup and liveness: `/tmp/worker-alive` newer than 3 minutes |
| `mcp` | `uvicorn bss_mcp.main:app` | 1, `Recreate` | startup, readiness and liveness on `/healthz` |
| `web` | nginx serving the built UI (the `bss-web` image) | 2 | startup, readiness and liveness on `/` |

Every pod meets the `restricted` Pod Security profile, which the namespace enforces,
audits and warns about. The pods run as a non-root user, on a read-only root filesystem,
with no capabilities, the `RuntimeDefault` seccomp profile, their own ServiceAccount with
no token, and an `emptyDir` for `/tmp`. NetworkPolicies allow only the paths each
workload needs (see [Security](#security)). The bss pods run as user 1000; `web` runs as nginx's user 101. Requests and limits follow the Docker Compose figures
(`compose.prod.yaml`, and the load test for the 100k billing run).

- **The worker.** Both replicas run. The advisory lock lets one of them own billing; the
  other backs off at every wake-up and takes over when the owner's connection is gone.
  On a stop it finishes the account in hand within a 60-second grace period.
- **The billing workers** (#782). See [The billing-worker pool](#the-billing-worker-pool).
- **The MCP connector.** It keeps its tokens and OAuth clients in SQLite on a
  `ReadWriteOnce` volume (`mcp-data`), so it runs one pod and replaces it with
  `Recreate`. It reaches the app through the `api` Service only.
- **The database.** The app connects to the operator's read-write Service, `bss-db-rw`.
  The `postgres` superuser has no password and cannot be reached over the network.
- **The admin UI.** `docker/web/Dockerfile` builds the UI from `frontend/` and `spec/`
  (`npm ci`, `npm run build`, on the Node image of the compose `web` service) and serves
  it with `nginxinc/nginx-unprivileged`, pinned by digest, on port 8080 as user 101. Its
  `nginx.conf` does what the shared Caddy does in production: every unknown path gets
  `index.html` (client-side routes), `index.html` is `no-cache`, `/assets/*` is cached for
  a year, and every answer carries the headers of `frontend/security-headers.json`
  (`docker/web/security-headers.conf`, checked against the file by
  `scripts/test_web_image.py`). The pid and temporary files are in `/tmp`, so the root
  filesystem stays read-only. Docker Compose and production do not use this image.

### Install

On a running lab (`make lab-up`), from a clone:

```sh
make lab-build     # build the bss and web images, push them to the lab registry
make lab-secrets   # create the lab's Secrets in the cluster
make lab-apply     # CloudNativePG, the database, the migration Job, api, worker, billing-worker, mcp, web
```

- **`make lab-build`** builds two images of this clone: the runtime image (the `runtime`
  target of the Dockerfile) and the web image (`docker/web/Dockerfile`). It tags both
  with the commit (`-dirty` when there are uncommitted changes), which is also the UI's
  `bss-build` marker, pushes them to `localhost:5050` and prints their digests. The
  digests are recorded in `~/.local/share/bss/lab/image.json`, outside the repository.
  The first build of the web image downloads the UI's npm packages, about 2 minutes.
- **`make lab-apply`** installs the CloudNativePG operator 1.31.0 first: its release
  manifest, checked against its published SHA-256 (cached in `~/.cache/bss/lab-tools`),
  with the operator image pinned by digest. It then renders the `local` overlay, points
  every workload at its recorded digest and applies the result in order: the database
  (waiting until it is Ready) with the Services and the ingress, the migration Job (until
  it is Completed; a failed migration stops the install and prints its log), then the
  Deployments (until each has rolled out). It prints the time taken and the URL. The
  digests are never written to git (K-05).
  Run it again after every `make lab-build`; the migration Job is replaced each time.

The first install pulls the operator and PostgreSQL images, so its time depends mostly
on the network. Measured on a fresh lab (#775): `make lab-apply` took 186 s to Ready,
including the image pulls; the migration Job itself took 21 s.

`make lab-apply`, `make lab-monitoring`, `make lab-autoscaling` and `make lab-tls` are the
imperative install. [GitOps](#gitops) installs the same system, and the monitoring stack,
KEDA and cert-manager, from git through Argo CD: `make lab-up lab-secrets lab-build lab-gitops`. A lab uses one
or the other; the imperative targets refuse a lab that Argo CD manages.

### Access

Everything is served on one host, **`https://bss.lab.localhost:8443`**, by Traefik
(`deploy/k8s/base/ingress.yaml`), with a certificate from the in-cluster CA ([TLS](#tls)).
Names under `.localhost` mean this machine (RFC 6761): browsers and curl send them to
`127.0.0.1` without any `hosts` entry. The system resolver leaves them to the DNS server,
which in WSL may stop answering them (it did on 25 December 2026, #824), so the lab's
scripts answer `.localhost` names themselves (`scripts/lab.py`). The routes follow the shared
Caddy of production:

| Path | Goes to | Security headers |
|---|---|---|
| `/mcp`, `/authorize`, `/token`, `/register`, `/revoke`, `/login`, the four `/.well-known/` paths of the connector, each exactly (case-sensitive) | `mcp` | none: the login page sends its own CSP |
| `/healthz`, `/billing-status`, exactly | `api` | none, as for the external monitor in production |
| `/tmf-api/...`, `/internal/...` | `api` | from Traefik's `security-headers` Middleware |
| everything else (`/`, `/catalog`, `/MCP`, `/mcp/x`, ...) | `web` (the UI) | from the web image |

The two sources of the security headers both equal `frontend/security-headers.json`
(`scripts/test_lab_manifests.py`, `scripts/test_web_image.py`), and `make lab-smoke`
compares what is served with the file.

The MCP connector's public URL (`MCP_PUBLIC_URL`, its OAuth issuer) is the same HTTPS
host, so MCP clients connect to `https://bss.lab.localhost:8443/mcp`. Until #787 the lab had
no TLS and the connector answered as `http://localhost:8480`, because the MCP SDK refuses a
plain-HTTP issuer on any other name (RFC 8414 asks for HTTPS); that second name is gone.
The same routes also answer over plain HTTP on `http://bss.lab.localhost:8480`, for the
load and the browser smoke ([TLS](#tls) says why). A browser that has seen the site over
HTTPS keeps to it for a year (the `Strict-Transport-Security` header), and therefore cannot
open the HTTP port: use the HTTPS URL.

To sign in to the UI, create a user in the api pod (the password is read from stdin):

```sh
export KUBECONFIG=~/.local/share/bss/lab/kubeconfig
kubectl -n bss exec -i deploy/api -- python -m app.users create <name> --role admin
```

### Secrets

`make lab-secrets` creates two Secrets in the namespace `bss`, and only there (K-12):

| Secret | Keys | Used by |
|---|---|---|
| `bss-db-credentials` | `username` (`bss`), `password` | the database owner; `DATABASE_URL` of api, worker, billing-worker and the migration Job |
| `bss-app-secrets` | `BSS_SERVICE_SECRET`, `BSS_SMOKE_SECRET`, `BSS_METRICS_TOKEN` | api; mcp (the service secret and the metrics token) |

Each value is 43 random URL-safe characters (Python's `secrets.token_urlsafe(32)`). The
values are passed to `kubectl` on its standard input: they never appear on a command
line, in a file or in the output. A Secret that already exists is kept, so the database
keeps the password it was created with. To start again with new secrets, rebuild the lab
(`make lab-down`, `make lab-up`). Nothing under `deploy/` holds a Secret, and a test
checks it.

To read a value by hand, for example the database password:

```sh
export KUBECONFIG=~/.local/share/bss/lab/kubeconfig
kubectl -n bss get secret bss-db-credentials -o jsonpath='{.data.password}' | base64 -d
```

### Restore a dataset

```sh
make lab-restore NAME=seed100k
```

This replaces the lab database with `~/.local/share/bss/loadtest/<NAME>.dump`, a dump
written by `make loadtest-dump` (see [loadtest.md](loadtest.md)). The measured datasets'
dumps are not published; `make loadtest-seed` builds a dataset of any size on the
load-test stack (the commands are in the README's
[Kubernetes lab](../README.md#kubernetes-lab) section, "Datasets"). It stops api and the
worker, copies the dump into the database pod's volume, recreates the database `bss`
empty, creates the dump's extensions as the superuser, restores everything else as
`bss` (the owner of every table, as under Docker Compose), runs `ANALYZE` and deletes the
copy. It then runs the migration Job and starts the workloads again, and prints the time
taken. Measured (#775): `seed100k` (a 554 MB dump, a 4.2 GB database) restored, migrated
and served in 556 s. After a restore the worker catches billing up to today, as it does
under Docker Compose.

```sh
make lab-dump NAME=seed100k-lab-settled-20261219
```

writes the lab database as it is now to `~/.local/share/bss/loadtest/<NAME>.dump`
(`pg_dump -Fc` in the database pod; the workloads keep running, pg_dump reads one
snapshot; an existing dump is never overwritten), for `make lab-restore NAME=` later
(`seed100k` settled: 594 MiB in 259 s, #780). After
a restore of an older dump the worker's first wake-up renews the missed prepaid periods of
the whole gap: on `seed100k` (last billed 4 November) it took about 2 h 55 min on
19 December (#780). Dump the dataset once it has settled and restore that dump before each
run of the same day, as the load tests do with their settled dumps
([loadtest.md](loadtest.md)).

To check the restored money with `make reconcile` ([loadtest.md](loadtest.md)), forward
the database to an address the task's containers reach and pass the URL in the
environment, never printed:

```sh
export KUBECONFIG=~/.local/share/bss/lab/kubeconfig
kubectl -n bss port-forward --address 172.17.0.1 svc/bss-db-rw 15432:5432 &
P="$(kubectl -n bss get secret bss-db-credentials -o jsonpath='{.data.password}' | base64 -d)"
make reconcile STACK=dev RECONCILE_URL="postgresql://bss:${P}@172.17.0.1:15432/bss"
```

On `seed100k` it gives the result Docker Compose gives. Before migration 0121 every check
passed but `line_tax`, with the 526 legacy refund lines of #797; a restore migrates to head,
which repairs them.

### Smoke tests

```sh
make lab-smoke
```

This runs the smoke tests of Docker Compose and of a deploy against the lab:

1. `scripts/smoke.sh` against the api, through `kubectl port-forward` on
   `127.0.0.1:8481` (the port must be free): its `/` is the app's own root, which the
   ingress gives to the UI.
2. The certificate `https://bss.lab.localhost:8443` serves, verified against the
   in-cluster CA alone (read from the cluster as `make lab-ca` exports it) and the host
   name; the issuer is printed. The smokes below run over HTTPS and trust that CA and no
   other (`CURL_CA_BUNDLE`, `SSL_CERT_FILE`), so a certificate of any other issuer fails
   them.
3. Through the ingress, `scripts/web-smoke.sh`, the web smoke of `make deploy`:
   `index.html` of the build the lab deploys (the `bss-build` marker is the `make lab-build`
   tag of the web image the root Application's values name on a GitOps lab, or of the
   recorded build `make lab-apply` applies; a digest other than the recorded one is looked
   up among the lab registry's tags, and an unknown one fails the smoke, #830), a deep
   link and a hashed asset, `/internal` and `/tmf-api` answered by the app, the smoke
   secret read-only, `/healthz` open, and the served security headers of `/` and
   `/internal/v1/context` compared with `frontend/security-headers.json`, value for value.
   The smoke secret is read from the cluster's Secret into the script's environment,
   never printed.
4. Through the ingress, the MCP smoke as `make mcp-smoke` runs it (discovery and the 401
   challenge, the prepaid tools with a throwaway write token, and the OAuth login with
   throwaway accounts; the token is revoked and the accounts disabled afterwards), with
   the routing checks of its Caddy mode: `/MCP`, `/mcp/x` and other near misses reach the
   UI, not the connector.

### Playwright smoke

```sh
make web-install   # once per worktree: the UI's packages, which Playwright runs from
make lab-e2e
```

This runs `frontend/e2e/csp.spec.ts` in the official Playwright image of `make web-e2e`
(pinned by digest in `compose.override.yaml`) against `http://bss.lab.localhost:8480`, on
the host network where the ingress listens. It uses the plain-HTTP port: the image's
Chromium trusts no CA of ours, and ignoring certificate errors would check nothing that
`make lab-smoke` does not already check over HTTPS ([TLS](#tls)). It checks the security headers of `/`, signs
in as a throwaway admin and opens every screen of the sidebar, failing on any CSP
violation. The admin is created in the api pod with a random password, which is changed
through the UI's endpoints (a new user must change it at the first sign-in), and is
disabled afterwards whether the run passed or not. It needs no
seeded data, so it runs on an empty lab or a restored dataset. The data-dependent
`make web-e2e` suite stays on the seeded Compose stack.

### Connections

Portability rule 5 says pools derive from PostgreSQL's `max_connections`. The budget,
checked by `scripts/test_lab_manifests.py` against the rendered manifests, counts every
workload at its most: the api at its autoscaler's maximum, and each Deployment with the
one extra pod a rollout, a deleted pod's replacement or an eviction runs beside the old
one while that one still holds its connections.

| Who | Connections |
|---|---|
| api: (5 pods at the autoscaler's maximum + 1 during a rollout) x 2 processes x (a pool of 10 + the log-level poller) | 132 |
| worker: (2 pods + 1 during a rollout) x (its connection + the poller) | 6 |
| billing workers: (4 pods at KEDA's maximum + 1 during a rollout) x (its connection + the poller) | 10 |
| the migration Job, 3 for tools (a restore, `psql`, reconciliation), 5 for the operator | 9 |
| **Total**, of `max_connections` 160 less 3 reserved for the superuser | **157 of 157** |

The autoscaler's maximum is not chosen but derived: what is left after the worker and the
others, in whole api pods, less the rollout's pod (`api_max_replicas` in
`scripts/lab_manifests.py`). The test fails when `maxReplicas` differs from it, so a change
to `max_connections`, the processes or the pool sizes changes the maximum with it. With
`max_connections` 100 it would be 2, the minimum, which is why #780 raised it to 150.

The database's memory limit (5 GiB) follows from `max_connections` too (#914):
`database_memory_needed` in `scripts/lab_manifests.py` counts the shared memory, 19 MiB for
each connection, one maintenance operation and a fixed rest, 4.6 GiB in all, and a test
fails when the limit is below it.

The billing workers come after the api at its maximum (#782): `pool_max_replicas` is what
is left, (157 - 147) / 2 = 5 pods less the rollout's one at that count, so **4**. #782
raised `max_connections` from 150 to 160 for it; at 150 nothing would be left. KEDA's
`maxReplicaCount` is this number (#784): the test fails when it differs, and the budget
counts the pool at it.

### Security

The namespace follows the security baseline of K-11 ([decisions/platform.md](decisions/platform.md)):
Pod Security Admission, a ServiceAccount per workload and default-deny NetworkPolicies.
It needs no policy engine or other controller: k3s enforces NetworkPolicies itself.

- **Pod Security Admission.** The namespace enforces the `restricted` profile. A pod that
  runs as root, keeps capabilities, allows privilege escalation or has no seccomp profile
  is rejected when it is created.
- **ServiceAccounts.** `api`, `worker`, `billing-worker`, `mcp`, `web` and `bss-migrate` each run under
  their own ServiceAccount (`deploy/k8s/base/serviceaccounts.yaml`). No Role is bound to
  them, and neither the account nor the pod mounts a token
  (`automountServiceAccountToken: false` on both), because no bss process calls the
  Kubernetes API. The database pods are the exception. CloudNativePG creates them, and
  their instance manager reads its `Cluster` through the API, so they keep the token of
  the account the operator gives them.
- **NetworkPolicies** (`deploy/k8s/base/networkpolicies.yaml`). `default-deny` blocks
  every connection into and out of every pod in `bss`. The other policies each allow one
  workload's paths, and a connection must be allowed at both ends.

| From | To | Port | Why |
|---|---|---|---|
| the ingress controller (Traefik, `kube-system`) | `web`, `api`, `mcp` | 8080 | the routes of [Access](#access) |
| `mcp` | `api` | 8080 | the connector calls the app |
| `api`, `worker`, `billing-worker`, the migration Job | the database | 5432 | the only clients of PostgreSQL |
| the CloudNativePG operator (`cnpg-system`) | the database pods | 8000 | the operator reads each instance's status |
| the database pods | each other | 5432, 8000 | replication, for the failover experiment's second instance |
| the database pods | the Kubernetes API (private addresses only) | 443, 6443 | the instance manager watches its `Cluster` |
| Prometheus (`monitoring`, #779) | `api`, `mcp`; the database pods | 8080; 9187 | metrics, ready before the monitoring stack exists |
| every pod | cluster DNS (`kube-system`) | 53 | name lookups |

Everything else is denied. That includes `web` or `mcp` to the database, `worker`,
`billing-worker` or `web` to `api`, any other pod or namespace to the workloads, and every pod to the
internet. `kubectl port-forward` (used by `make lab-smoke`, the restore and the
reconciliation) and `kubectl exec` enter the pod directly and need no rule.

A new pod gets its rules a few seconds after it starts: about 4 s measured on the lab.
Until then the database rejects it. The api retries through its readiness probe. The
worker would otherwise wait for its next wake-up, after its startup probe gives up, and
the migration Job runs only once. So both start with a `wait-for-database` init container
that waits up to 2 minutes for the database port.

#### Proving it

```sh
make lab-netcheck
```

This tries every path in the table above, and the denied ones, with a real connection.
It runs on a lab installed with `make lab-apply` or `make lab-gitops` and takes about a
minute. An idle lab's billing-worker pool is at 0 under KEDA (#784), so the run holds it at
one worker (KEDA's `autoscaling.keda.sh/paused-replicas`, as `make lab-restore` does) and
gives it back to KEDA afterwards, also when a check fails, on Ctrl-C, SIGTERM or SIGHUP. A
pool that is already busy is held at its count; a hold already in place at 1 or more is
left alone, and one at 0 is put back. Without KEDA an empty pool is scaled to 1 and back
to 0 (#816):

- **From a running workload** (api, worker, billing-worker, mcp, web, the database), it runs
  `kubectl exec` in a Ready pod of that workload. The connection then has that pod's own
  address and labels. The probe is Python in the bss image, bash's `/dev/tcp` in the
  database image, and busybox `nc` in the web image.
- **From the migration Job, another pod in `bss`, another namespace and Prometheus**,
  none of which has a running pod, it uses short-lived probe pods. They have those
  labels and the bss image, and they are deleted afterwards. They also end by themselves
  after 10 minutes. The namespace `bss-netcheck`, and `monitoring` while #779 has not
  created it, exist only during the run.
- **From the ingress controller**, it sends a request through Traefik to each backend's
  route. A 502, 503 or 504 means Traefik could not reach the pods.
- **From the CloudNativePG operator**, it asks for a reconcile (an annotation on the
  `Cluster`, removed afterwards). The operator then calls every instance's status
  endpoint. Its `Cluster` stays healthy only if it reaches them all.

k3s's policy controller rejects a denied connection, so the client sees "connection
refused". A closed port gives the same answer. A denial therefore counts only when an
allowed path reached the same port of the same target in the same run. For the internet
(1.1.1.1:443, by address so DNS plays no part), a probe pod in a namespace without
policies is that control. A denial without a passing control is reported as
`no control` and fails the run.

Then it checks the pods. Every bss pod must run under its own ServiceAccount and mount
no token; the database pods are listed as `exempt`. A privileged pod must be rejected by
Pod Security Admission. That test is a server-side dry run, so it passes through
admission without creating anything. The command prints both tables and exits non-zero
on any failure. Measured on the lab (#778): all 47 checks passed in about 25 seconds; with the billing workers (#782), 52 in 30 seconds.
The table is in the pull request.

### Monitoring

Prometheus and Grafana run in the namespace `monitoring`, from git (K-13 in
[decisions/platform.md](decisions/platform.md)). Install them after `make lab-apply`:

```sh
make lab-monitoring         # the stack, then the bss monitors, rules and dashboards
make lab-monitoring-check   # every target up, the rules loaded, the memory budget
```

`make lab-monitoring` installs kube-prometheus-stack from the pinned chart (its version
and SHA-256 are in `scripts/lab_monitoring.py`) with `deploy/k8s/monitoring/stack-values.yaml`:

- **Prometheus** with 3 days of retention (at most 4 GB) on a 5 GiB volume, scraping
  every 30 seconds;
- **Grafana** at `https://grafana.lab.localhost:8443` ([TLS](#tls)), as the user `admin`;
- the **operator**, **kube-state-metrics** and a **node exporter** on every node.

There is no Alertmanager: the lab sends no notifications, and an alert's state is read
in Prometheus. The chart's monitors for the control-plane parts that k3s runs inside its
own process (scheduler, controller manager, proxy, etcd) are turned off, because they
have no endpoint of their own. The kubelet's and the API server's series are cut down to
what the chart's rules and dashboards read. Every image is pinned by digest, and nothing
is downloaded at run time: no Grafana plugins, update checks or news feed.

The Grafana password is generated by `make lab-monitoring` into the Secret
`grafana-admin`, in the cluster only (K-12). A later run keeps it. Read it with:

```sh
kubectl --kubeconfig ~/.local/share/bss/lab/kubeconfig -n monitoring \
  get secret grafana-admin -o jsonpath='{.data.admin-password}' | base64 -d; echo
```

Then it applies `deploy/k8s/monitoring` with kustomize:

| File | What it holds |
|---|---|
| `monitors.yaml` | ServiceMonitors for the api (job `bss-app`) and mcp (`bss-mcp`) on `/metrics`, with the `BSS_METRICS_TOKEN` of `bss-app-secrets`; a PodMonitor for CloudNativePG's exporter on every database instance (`bss-db`, port 9187) |
| `rules.yaml` | the PrometheusRule `bss-alerts`: the groups of `ops/monitoring/alerts.yml`, unchanged |
| `dashboards/` | the Grafana dashboards, one ConfigMap shown in the folder `bss` |
| `namespace.yaml` | the namespace, with the `privileged` Pod Security profile (below) |

The `job` labels are the ones in `ops/monitoring/prometheus-scrape.example.yml`, so the
same alert rules work under Compose and on the lab. The worker serves no `/metrics`. Its
series (`bss_worker_connected`, its longest statement, the queues and the billing run)
are read from the database by the api, as under Compose ([infra.md](decisions/infra.md#metrics-2026-11-07)).
The worker therefore has no target of its own; when it stops, `BssWorkerDown` fires
after 10 minutes. Its pods' memory, CPU and restarts come from the kubelet and
kube-state-metrics.

The dashboards:

| Dashboard | Shows |
|---|---|
| bss | `ops/monitoring/grafana-dashboard.json`, the Compose dashboard, with the lab's data source |
| bss lab: API | requests, 5xx ratio, latency and the in-flight bound per api pod; CPU; replicas |
| bss lab: billing pool | the worker replicas, the lock holder's longest statement, the billing workers, `bss_billing_accounts_due` (#782) and `bss_review_accounts_due` (#783), the billing run, the queues |
| bss lab: ingestion lag | the age of the latest usage record, rows written, the usage-driven queues, the DEFAULT partition |
| bss lab: memory per pod | working set per pod against its limit, per namespace, the monitoring stack against its budget; restarts and OOM kills |
| bss lab: PostgreSQL | connections against `max_connections`, transactions, cache hits, size, lock waits, writes |

**Generated, never copied.** `rules.yaml` and the first dashboard are generated from
`ops/monitoring`, and the lab's own dashboards from `DASHBOARDS` in
`scripts/lab_monitoring.py`. After a change to either, run:

```sh
make lab-monitoring-generate
```

`make lab-check` and `scripts/test_lab_monitoring.py` fail when a committed file differs
from what it writes. `ops/monitoring` itself is not changed by the lab.

**The check.** `make lab-monitoring-check` reads Prometheus through a port-forward. It
fails when any active target is down, when a bss job has no target, when the `bss` rule
group does not hold exactly the alerts of `ops/monitoring/alerts.yml`, or when the
stack's memory (`kubectl top`) is above 1.25 GB. It also lists the firing alerts and
runs every dashboard query. Queries without data are listed but do not fail the check,
because an idle lab leaves some series unset (no 5xx, no MCP calls).

**Pod security.** The node exporters read the nodes' `/proc` and `/sys` on the host
network, which only the `privileged` profile allows. The namespace `monitoring` is
therefore not `restricted` like `bss` (K-11); the exception is written in
`namespace.yaml`. The NetworkPolicies in `bss` already let Prometheus in this namespace
reach the api and mcp on 8080 and the database on 9187 ([Security](#security)).

Measured on the lab (#779): every target up, the 16 bss alerts loaded, the stack at
0.97 GB of its 1.25 GB budget. The figures and dashboards are in the pull request.

### Logs (optional)

Loki and Alloy collect the lab's pod logs while the logs profile is on (K-13 in
[decisions/platform.md](decisions/platform.md), #788). They are off by default: the
profile is for investigations, such as a failure experiment or a memory issue, and its
budget is 700 MB. It exists only on a lab Argo CD manages ([GitOps](#gitops)):

```sh
make lab-logs-on       # Loki, Alloy and Grafana's Loki data source; waits until Synced and Healthy
make lab-logs-check    # a request's id found in Grafana; the memory budget
make lab-logs-off      # everything of it deleted, the stored logs included
```

`LOGS=1` does the same from the other entry points: `make lab-gitops LOGS=1` installs the
profile with Argo CD, and `make lab-up LOGS=1` turns it on when it starts a GitOps lab.
On a fresh cluster the one variable serves the whole line,
`make lab-up lab-secrets lab-build lab-gitops LOGS=1`. `make lab-gitops` without `LOGS`
keeps the profile as it is; `LOGS=0` turns it off (then `make lab-logs-off` removes the
namespace).

`make lab-logs-on` sets the root Application's `logs` value. The app-of-apps then renders
the Application `logs` (wave 0) and gives the Application `kube-prometheus-stack` a second
values file:

| Part | What it is |
|---|---|
| Loki 3.7.11 | chart `loki` 22.6.0 from `grafana-community.github.io/helm-charts`, `deploy/k8s/logs/loki-values.yaml`: one pod, a single binary on a 2 GiB volume, 3 days of retention (as Prometheus), one tenant, no gateway, caches, canary or usage reports |
| Alloy v1.23.0 | chart `alloy` 1.17.0 from `grafana.github.io/helm-charts`, `deploy/k8s/logs/alloy-values.yaml`: one pod that reads every container's log through the Kubernetes API and pushes it to Loki |
| the Loki data source | `deploy/k8s/logs/grafana-values.yaml`: Grafana's data sources, Prometheus as before and Loki (uid `loki`) |

Loki's community chart is used because the `loki` chart in Grafana's own repository is
now the chart of Grafana Enterprise Logs. Before it sets the value, `make lab-logs-on`
checks that each repository's index gives the pinned version the SHA-256 pinned in
`scripts/lab_logs.py`, as `make lab-gitops` does for the platform charts. Both images are
pinned by digest, and `make lab-check` renders both charts offline and fails on an image
without one.

**What Alloy keeps.** Every line gets the labels `namespace`, `pod`, `container` and `app`
(`app.kubernetes.io/name`). bss's lines are JSON (`app/logsetup.py`), and Alloy parses
them: `level` and `process` (`app`, `worker`, `mcp`) become labels, the request id and the
logger become structured metadata, and the line's `ts` becomes its time. The request id
is not a label, because it has a new value for every request and Loki would open a stream
per request. Other lines are kept as they are.

**Find a request.** The api returns every request's id in `X-Request-Id`. In Grafana
(`https://grafana.lab.localhost:8443`, Explore, data source Loki):

```text
{namespace="bss"} | request_id="599f23b61ba24d3194ad9e200f535022"
```

`{namespace="bss", process="worker", level="ERROR"}` shows the worker's errors, and
`{namespace="keda"}` KEDA's lines. `make lab-logs-check` takes that path: it sends `GET
/billing-status` through the ingress over HTTPS, reads the response's `X-Request-Id`,
queries Grafana's Loki data source (`/api/ds/query`, as the admin of the Secret
`grafana-admin`) until the lines arrive, and prints them. It fails when none arrives
within 2 minutes, or when the profile's memory (`kubectl top`) is over 700 MB.

**Security.** The namespace `logs` enforces the `restricted` Pod Security profile. Alloy
needs no host path because it reads the logs through the API, not from the nodes' files,
so one pod serves the whole cluster. Its ClusterRole allows only listing and watching
pods and reading their logs, not the chart's default reading of every Secret and
ConfigMap. Loki mounts no ServiceAccount token. A default-deny ingress policy covers the
namespace, and one rule lets Alloy and Grafana (in `monitoring`) reach Loki's port 3100.
Nothing is sent to the internet: both have their usage reports off.

**Off means gone.** `make lab-logs-off` clears the value. Argo CD prunes the Application
`logs`, and its `resources-finalizer.argocd.argoproj.io` finalizer deletes everything it
created: Loki's StatefulSet, whose volume claim goes with it (`whenDeleted: Delete`),
Alloy, and their cluster-wide role and binding. The target then deletes the namespace
`logs` and fails unless no Application, namespace, pod, volume or cluster role of the
profile is left. Grafana loses its Loki data source with the same sync.

Measured on the lab (#788, the 100k dataset, every bss workload running): `make
lab-logs-on` took 81 s and `make lab-logs-off` 95 s; `make lab-gitops LOGS=1` on a settled
lab 166 s. After `make lab-smoke`, `make lab-logs-check` found the request's line through
Grafana 7 to 53 s after the request (Alloy batches and its API streams reconnect), and
the profile used 208 to 239 MB (Loki about 110 MiB, Alloy 80 to 120 MiB) of its 700 MB,
at about 0.1 CPU. The lab wrote about 9,000 lines in 15 minutes, most of them the
worker's. After `make lab-logs-off` no Application, namespace, pod, volume or cluster
role of the profile was left, and Grafana listed only Prometheus.

Turn the profile off before a controlled run (K-17, [Measurement mode](#measurement-mode)):
it reads every pod's log through the API server, which a measurement should not share.
`make lab-logs-on` refuses while Argo CD's automated sync is paused.

### Traces (optional)

Tempo and the spans of bss are off by default (K-13, #937). On a lab that Argo CD manages,
with images built from a commit that has `app/tracing.py` (#935, `make lab-build`):

```sh
make lab-traces-on             # every tenth request; SAMPLE=1 traces all of them
make lab-traces-check          # an MCP call's trace, from the tool down to its SQL
make lab-traces-off            # bss stops sending, Tempo and its volume are deleted
```

`TRACES=1` (with `SAMPLE=` if wanted) does the same on `make lab-gitops` and `make lab-up`.
`make lab-gitops` without `TRACES` keeps the profile as it is. Turning it on or off, or
changing `SAMPLE`, restarts the api, the workers and the MCP connector, which get the
collector's address in their environment.

To look at traces, open Grafana, **Explore**, and choose **Tempo**:

| To find | Query |
|---|---|
| one request, when it was sampled | `{ span.bss.request_id = "<its X-Request-Id>" }` |
| slow requests of one route | `{ name = "GET /tmf-api/customer/v5/customer" && duration > 500ms }` |
| long waits for a database connection | `{ name = "db.pool.wait" && duration > 50ms }` |
| the accounts of one billing run that failed | `{ span.bss.run_date = "2026-12-20" && span.bss.outcome = "failed" }` |

A traced request's log lines carry its `trace_id`, so a line found in Loki leads to its trace.
A span never holds a name, a number, an id of a customer or a parameter
([platform.md](decisions/platform.md), K-13, "Tracing").

- **Kept:** 24 hours, on a 2 GB volume that goes with the profile.
- **Memory budget:** 300 MB, checked by `make lab-traces-check`.
- **Intake:** 1 MB of spans a second, with bursts of 2 MB (#948). Tempo refuses what is beyond
  it, and bss drops those spans; no request waits or fails. The steady load at `SAMPLE=1` stays
  under it. `make lab-traces-check` prints how many spans Tempo refused since it started: if it
  is not `none`, a trace may lack spans, so lower `SAMPLE` and take the traces again.
- **Network:** only the api, the connector and the workers reach Tempo's port 4318, and only
  Grafana its port 3200. `make lab-netcheck` tries those paths too while the profile is on.

### Availability

`deploy/k8s/base/availability.yaml` and `limits.yaml` (#780):

- **The api's autoscaler.** A HorizontalPodAutoscaler scales `api` on CPU, at 70 % of the
  500m request, from 2 pods to 5. The maximum comes from the connection budget
  ([Connections](#connections)). The Deployment has no `replicas` in git, so applying the
  manifests never resets what the autoscaler chose (K-14). After `make lab-restore`, which
  scales the api to 0, `make lab-apply` and the restore set it back to the minimum,
  because an autoscaler never scales up from 0. Scaling in waits for 5 minutes of lower
  load. k3s's bundled metrics-server provides the CPU figures. A rollout of the api adds
  one pod and removes none first (`maxSurge` 1, `maxUnavailable` 0).
- **Disruption budgets.** `api`, `worker` and `web` each have a PodDisruptionBudget with
  `maxUnavailable: 1`: a drain or an eviction takes one pod of each at a time and waits
  for its replacement to be Ready before it takes the next. A pod that is not Ready may
  always go (`unhealthyPodEvictionPolicy: AlwaysAllow`), so a broken pod never blocks a
  drain. `mcp` has none, because it is one pod on a `ReadWriteOnce` volume.
  CloudNativePG gives the database its own budget (`bss-db-primary`).
- **Spread over the agents.** `api`, `worker` and `web` run on nodes without the
  `node-role.kubernetes.io/control-plane` label, the three agents of the lab, and a
  topology spread constraint keeps the difference between any two agents at one pod at
  most (`maxSkew: 1`, `DoNotSchedule`). A cordoned or drained node is left out of that
  count (`nodeTaintsPolicy: Honor`), so the replacements go to the other agents.
  `mcp` stays where its local volume is. The database is placed by its operator.
- **LimitRange and ResourceQuota.** A container that names no resources (a pod the operator
  or a tool creates) gets 50m and 64 MiB requested and 250m and 256 MiB as limits; no
  container may ask for more than 4 CPUs or 5 GiB, the database's size. The quota of the namespace is what it
  holds at its most: every Deployment at its maximum with a rollout's pod, two database
  instances (the failover experiment, K-06) and the operator's Job pod, the migration
  Job and `make lab-netcheck`'s probe pods, with the billing workers at their maximum (4
  and a rollout's fifth), about 24 pods, 6.3 CPUs and 11.3 GiB requested and 34.7 CPUs
  and 26.1 GiB as limits. `scripts/test_lab_manifests.py` computes that from the rendered manifests
  and fails when the quota is below it.

To watch the autoscaler:

```sh
export KUBECONFIG=~/.local/share/bss/lab/kubeconfig
kubectl -n bss get hpa api --watch
```

### The billing-worker pool

`deploy/k8s/base/billing-worker.yaml` (#782) runs billing workers of the pool,
`python -m app.worker --role pool`, beside the two `worker` replicas. The worker holding
the billing lock is the **coordinator**: it starts, takes over and closes the daily runs
and drains each run's queue itself. The billing workers only claim and bill queued
accounts of the running run, one transaction per account; a killed one rolls its account
back into the queue ([billing-worker.md](billing-worker.md#the-billing-queue-and-the-pool)).
When no billing account is claimable they help with the full prepaid review of a business
date the same way (#783, [billing-worker.md](billing-worker.md#the-full-prepaid-review-in-the-pool)).
The standby `worker` stays passive, so "N workers" is the coordinator plus N-1 billing
workers.

- **Replicas**: none in git (K-14). KEDA scales the pool from 0 to `pool_max_replicas`
  (4, [Connections](#connections)) on the accounts due ([Autoscaling](#autoscaling)).
  Without KEDA the Deployment keeps the count it has: 1 when it is first created. A run
  finishes with 0 billing workers as well, because the coordinator drains the queue
  itself.
- **Its pod**: its own ServiceAccount without a token, a NetworkPolicy that allows the
  database on 5432 and nothing else (no ingress), the worker's liveness probe (the file
  is touched every 2 s while idle and after every account), 60 s of grace (SIGTERM
  finishes the account in hand; more than the slowest account measured plus
  `lock_timeout`, [Autoscaling](#autoscaling)), 100m and 192 MiB requested, 1 CPU and 512 MiB as limits,
  no disruption budget (the coordinator finishes a run without it).
- **Database settings**: `max_connections` 160, and server TCP keepalives (60 s idle, 10 s
  interval, 3 probes) so that the claim of a vanished client (a lost node) is released;
  the billing workers' own sessions end after 60 s idle in a transaction.
- **`make lab-restore`** stops every workload with a database session by label (api, the
  worker and the billing workers) before it replaces the database. It first pauses the
  ScaledObject at 0 (KEDA's `autoscaling.keda.sh/paused-replicas` annotation), so KEDA
  starts no billing worker during the restore, and gives the pool back to KEDA at the
  end. Without KEDA it sets the pool's previous count back.

### Autoscaling

KEDA scales the `billing-worker` Deployment (K-15 in
[decisions/platform.md](decisions/platform.md)). Install it after `make lab-monitoring`,
whose Prometheus it reads:

```sh
make lab-autoscaling   # KEDA, then the ScaledObject of the billing workers
kubectl --kubeconfig ~/.local/share/bss/lab/kubeconfig -n bss \
  get scaledobject/billing-worker hpa/keda-hpa-billing-worker deployment/billing-worker
```

`make lab-autoscaling` installs KEDA 2.21.2 from the pinned chart (its version and SHA-256
are in `scripts/lab_autoscaling.py`) with `deploy/k8s/autoscaling/keda-values.yaml` into
the namespace `keda`, which enforces the `restricted` profile. Two pods run: the operator
(the scaling loop and the triggers' queries) and the metrics API server, which serves the
values to the HorizontalPodAutoscaler KEDA creates. Both images are pinned by digest. The
operator watches only `bss`, and the admission webhooks are off (one pod less; the manifest
tests check the one ScaledObject instead). Measured: about 40 MiB and 30 MiB of memory.
Then it applies `deploy/k8s/autoscaling/scaledobject.yaml` and waits until KEDA serves
the external metrics API and the ScaledObject is Ready. The ScaledObject is kept out of
`deploy/k8s/base`, as the monitors are, so bss deploys on a cluster without KEDA.

| Setting | Value | Why |
|---|---|---|
| Triggers | Prometheus: `max(bss_billing_accounts_due{job="bss-app"})` with a threshold of 1,000 accounts per billing worker, and `max(bss_review_accounts_due{job="bss-app"})` with 250 | the queues themselves, counted with the accounts in flight (#782, #783), read through the api's `/metrics`: no new path to the database. 1,000 accounts are about 20 s of one drainer's billing, 250 about 12 s of its review, so a 100k run and the 00:30 review both ask for the maximum |
| Bounds | 0 to 4 | 0 when nothing is due; 4 is `pool_max_replicas` ([Connections](#connections)) |
| Polling | every 15 s | a run's backlog is visible within a minute: the api caches the count 30 s and Prometheus scrapes every 30 s |
| Cooldown | 300 s to 0; the HPA's scale-in stabilization 300 s | a run that pauses (a takeover, a retry) does not lose its pool |
| Missing or stale metric | an error, never 0: `ignoreNullValues: "false"`, and each query returns nothing when its newest sample is older than 90 s (three missed scrapes) | Prometheus returns a sample up to 5 minutes old when no staleness marker was written (after a restart, for example) |
| Fallback | after 3 failed polls, at least 2 billing workers, and never fewer than the pool already has (`currentReplicasIfHigher`) | a blind autoscaler should not take workers from a run in flight. KEDA applies a fallback only to a pool above 0 (an HPA at 0 replicas computes nothing): a pool at 0 stays at 0 and the coordinator drains alone, as under Docker Compose |
| Grace period | 60 s | a stopped billing worker finishes the account in hand: at most a wait of `lock_timeout` (30 s) for the account's lock plus the slowest account measured (#784, [lab-experiments.md](lab-experiments.md)) |

Scaling in is safe by construction: the count includes the accounts whose transactions
are open, a billing worker told to stop (SIGTERM) finishes the account in hand, and a kill
only rolls that account back into the queue. `make lab-restore`, `billing-scale` and
`review-scale` hold the pool at a fixed count with the annotation
`autoscaling.keda.sh/paused-replicas` and remove it afterwards. The billing pool
dashboard shows the count KEDA sets beside the available billing workers and the
accounts due.

`make lab-experiment NAME=billing-autoscale` checks all of this on one daily run
([Experiments](#experiments)).

### TLS

The lab's hosts are served over HTTPS on `127.0.0.1:8443` with certificates that
cert-manager issues from a CA created inside the cluster (K-12 in
[decisions/platform.md](decisions/platform.md), #787). No key, certificate or Secret of it
is in git: three objects describe the CA, and cert-manager makes the rest on the cluster.

| Host | Serves | Certificate (namespace/Secret) |
|---|---|---|
| `https://bss.lab.localhost:8443` | the UI, the API and the MCP connector ([Access](#access)) | `bss/bss-tls` |
| `https://grafana.lab.localhost:8443` | Grafana ([Monitoring](#monitoring)) | `monitoring/grafana-tls` |
| `https://argocd.lab.localhost:8443` | Argo CD ([GitOps](#gitops)) | `argocd/argocd-ingress-tls` |

On a GitOps lab the Applications `cert-manager` (wave 0) and `bss-tls` (wave 2) install it.
On an imperative lab, after `make lab-apply`:

```sh
make lab-tls   # cert-manager, the CA and the certificates; waits until they are Ready
make lab-ca    # the CA's certificate to ~/.local/share/bss/lab/ca.crt
```

`make lab-tls` installs cert-manager v1.21.4 from the pinned chart (its version and
SHA-256, and those of the release's CRD manifest, are in `scripts/lab_tls.py`) with
`deploy/k8s/tls/cert-manager-values.yaml` into the namespace `cert-manager`, which
enforces the `restricted` profile. Three pods run: the controller, the webhook and the CA
injector (which writes the webhook configurations' CA bundles; Argo CD ignores those
fields). Their images, and the ACME solver's, are pinned by digest. The startup check
Job and the metrics monitors are off. Then it applies `deploy/k8s/tls` and waits until
every certificate is Ready. A certificate whose namespace does not exist yet (Argo CD's
on an imperative lab, Grafana's before `make lab-monitoring`) is skipped and named; run
the target again after that install. The kustomization is kept out of
`deploy/k8s/base`, as the monitors are, so bss deploys on a cluster without
cert-manager; there, and until a certificate is Ready, Traefik serves its own
self-signed default certificate, which no client trusts.

The chain (`deploy/k8s/tls/issuers.yaml`, `certificates.yaml`):

- **`lab-selfsigned`**, a self-signing ClusterIssuer, signs one certificate: the root.
- **`lab-ca`**, the root: ECDSA P-256, valid 10 years, its key only in the Secret `lab-ca`
  of the namespace `cert-manager`. A rebuilt lab has a new CA, so nothing outside the
  cluster depends on it for long.
- **The ClusterIssuer `lab-ca`** issues each host's certificate from it: ECDSA P-256,
  one DNS name, 90 days, renewed by cert-manager a third before the end. Each is written
  to the namespace of the Ingress that serves its host, which names the Secret in its
  `tls`.

**Trusting the CA.** `make lab-ca` reads only the CA's certificate (`tls.crt`, never the
key) from the cluster, writes it to `~/.local/share/bss/lab/ca.crt` and checks that the
bss host serves a certificate of it. To open the UI in a browser without a warning,
import that file as a trusted root authority, if you choose to:

- **Windows** (a browser on the WSL2 host): copy the file to Windows, open it, *Install
  Certificate*, *Current User*, *Trusted Root Certification Authorities*. Chrome and Edge
  use that store. Firefox has its own: *Settings*, *Privacy & Security*, *View
  Certificates*, *Authorities*, *Import*.
- **Linux**: `certutil -d sql:$HOME/.pki/nssdb -A -t C,, -n "bss lab CA" -i
  ~/.local/share/bss/lab/ca.crt` for Chrome; Firefox as above.

The CA can sign a certificate for any name, and its key is on the cluster: trust it only
on a workstation whose lab you run yourself, and remove it after `make lab-down`. For a
single tool, pass the file instead (`curl --cacert ~/.local/share/bss/lab/ca.crt ...`).

**Who uses which port.** `make lab-smoke` checks the certificate against the CA and runs
the web and MCP smokes over HTTPS ([Smoke tests](#smoke-tests)), and the MCP connector's
OAuth issuer is the HTTPS URL. Traefik attaches every route to both of its entry points,
so the same routes answer over plain HTTP on `127.0.0.1:8480`. That port stays for two
callers on purpose:

- **k6 in the experiments and measurements** ([Experiments](#experiments)). Their
  results are compared with runs measured before TLS existed (#780 to #786), and TLS
  termination would add Traefik's handshakes and encryption to the measured path. A
  measurement of HTTPS itself is a run of its own, not a side effect of this one.
- **The Playwright smoke** ([Playwright smoke](#playwright-smoke)): the image's Chromium
  trusts no CA of ours, and ignoring certificate errors would test nothing.

The harness's other requests through the ingress (the throwaway admin's first sign-in of
`make lab-e2e`, the catch-up of an experiment, `make lab-netcheck`'s ingress paths) use
the same plain-HTTP port, so they work on a lab without cert-manager.

**A lab from before #787** gains HTTPS without a rebuild: `make lab-up` publishes the
port, and the new revision installs the rest. The MCP connector reads `MCP_PUBLIC_URL` only
when it starts, and a changed ConfigMap does not restart a pod, so restart it once:
`kubectl --kubeconfig ~/.local/share/bss/lab/kubeconfig -n bss rollout restart
deployment/mcp`.

Measured on the lab (#787), turning an existing GitOps lab to the new revision: `make
lab-gitops` took 193 s until every Application was Synced and Healthy, the four
certificates Ready within it; cert-manager's pods use about 28 MiB (the controller),
47 MiB (the CA injector) and 13 MiB (the webhook). `make lab-smoke` passed over HTTPS, and
curl with the exported CA verified all three hosts (without it, curl refuses the
certificate).

### GitOps

Argo CD builds the whole lab from git (K-14 in [decisions/platform.md](decisions/platform.md)).
From a fresh cluster:

```sh
make lab-up lab-secrets lab-build lab-gitops               # master
make lab-gitops REVISION=<commit or branch>                # another revision, or new digests
```

`make lab-gitops` installs Argo CD 3.6.6 from the pinned chart (argo-cd 10.20.12; its
version and SHA-256 are in `scripts/lab_gitops.py`) with `deploy/argocd/argocd-values.yaml`
into the namespace `argocd`, which enforces the `restricted` profile. Then it creates one
Application, the root `lab`, and waits until every Application is Synced and Healthy. The
root reads the app-of-apps `deploy/argocd/apps` (a Helm chart of Applications) from
`https://github.com/altharmz/bss` at `REVISION` (default `master`), anonymously over
HTTPS. Its Helm values are the only state that is not in git: the revision, which every
Application reads, and the digests of the last `make lab-build`, which reach the bss
Application as its image override (K-05). After a new `make lab-build`, run
`make lab-gitops` again: it updates the values and Argo CD rolls the workloads out.

It is done only when the lab runs the commit that `REVISION` names on GitHub at that moment,
which it prints (#949). Argo CD looks for a moved branch every few minutes only, and until then
every Application is Synced and Healthy at the old commit; the command asks it to look at
once. A branch that moves again meanwhile ends it with a message: run it again.

| Wave | Application | What it deploys |
|---|---|---|
| 0 | `cloudnative-pg` | the CloudNativePG operator 1.31.0 (chart 0.30.0, `deploy/argocd/cloudnative-pg-values.yaml`) |
| 0 | `kube-prometheus-stack` | Prometheus and Grafana (chart 96.8.2, `deploy/k8s/monitoring/stack-values.yaml`), into `monitoring` |
| 0 | `keda` | KEDA 2.21.2 (`deploy/k8s/autoscaling/keda-values.yaml`), into `keda` |
| 0 | `cert-manager` | cert-manager v1.21.4 (`deploy/k8s/tls/cert-manager-values.yaml`), into `cert-manager` |
| 0 | `logs` | only with the logs profile on: Loki and Alloy (`deploy/k8s/logs`), into `logs` ([Logs (optional)](#logs-optional)) |
| 1 | `bss-database` | the namespace `bss`, its ServiceAccounts, NetworkPolicies, ConfigMaps, limits and quota, and the database (`deploy/argocd/bss-database`) |
| 2 | `bss` | the migration Job as a PreSync hook, then the Deployments, Services, ingress, autoscaler and disruption budgets (`deploy/argocd/bss`) |
| 2 | `bss-tls` | the in-cluster CA and the lab hosts' certificates of `deploy/k8s/tls` ([TLS](#tls)) |
| 3 | `bss-monitoring` | the monitors, alert rules and dashboards of `deploy/k8s/monitoring` |
| 3 | `bss-autoscaling` | the ScaledObject of `deploy/k8s/autoscaling` |

How it is put together:

- **Nothing in git is written twice.** The platform Applications use the same chart
  versions and values files as `make lab-apply`, `lab-monitoring`, `lab-autoscaling` and
  `lab-tls` (a test holds the versions equal). The bss Applications are kustomizations
  over `deploy/k8s/overlays/local`, `deploy/k8s/monitoring`, `deploy/k8s/autoscaling` and
  `deploy/k8s/tls` that each keep a part. `make lab-check` and the tests fail unless the parts hold every
  object of those renders exactly once, unchanged.
- **Why two bss Applications.** A PreSync hook runs before anything of its Application is
  applied. If the database were in the Application of the migration, a fresh cluster's
  migration would wait for a database that is never created. So `bss-database` creates
  the database and what the migration needs first, and the migration is the PreSync hook
  of `bss`. A failed migration fails the sync of `bss` before any Deployment changes; Argo
  CD retries the sync up to 5 times, then it stays failed until a new revision or new image
  digests (`make lab-build lab-gitops`). `make lab-gitops` alone does not repeat it: a failed
  migration is a finding.
- **A slow connection.** The root `lab` starts a wave once the one before is Healthy, and its
  sync fails when an Application goes Degraded, as a long image pull can make it. Argo CD
  retries 5 times and then never repeats that commit by itself. `make lab-gitops` starts the
  root's sync again whenever that happened, in the same call and in a later one (#927).
  After its 30 minutes it stops; run it again, the pulled images are kept.
- **The waves wait for health.** Argo CD has no health check for Applications by
  default; the values add one, so the root starts a wave once the Applications of the
  wave before report Healthy (Argo CD's own check for a CloudNativePG Cluster keeps
  `bss-database` Progressing until the database is Ready). An Application that has just
  synced can still report Healthy for a moment, before the health of what it created is
  known: on the fresh cluster `bss` started 5 s after the sync of `bss-database` and
  about 70 s before the database was Ready. The migration covers that itself: its init
  container waits up to 2 minutes for the database, and a failed sync is retried.
  Nothing in `bss-database` needs a running workload to be Healthy (a
  HorizontalPodAutoscaler, a disruption budget or an unclaimed volume would), so the
  database wave cannot wait for the wave after it.
- **Autoscalers and Argo CD do not fight.** `api` (its HorizontalPodAutoscaler) and
  `billing-worker` (KEDA) have no `replicas` in git, and the `bss` Application ignores
  `/spec/replicas` for both (`RespectIgnoreDifferences`), so neither a sync nor a
  self-heal resets their counts.
- **The data outlives the Applications.** The namespace `bss` (with the Secrets of
  `make lab-secrets`) and the database carry `Prune=false,Delete=false`.
- **Every Application syncs automatically and heals itself.** A change made by hand to
  something git describes is undone within seconds; a self-heal applies only what drifted,
  so it does not run the migration again, while a sync of a new revision or new digests
  (or one started by hand) does. `make lab-restore` and
  `make lab-experiment` change such things (replica counts, a held worker, a patched
  ScaledObject or Prometheus), so on a lab Argo CD manages they turn automated sync off
  for every Application while they run and give it back to the root afterwards, which
  brings the lab back to git. Measurements run paused anyway (K-17, [Measurement
  mode](#measurement-mode)).

What Argo CD can reach and hold:

- **No credential.** No repository, credential template or cluster credential is
  configured, and the project `bss-lab` allows only the public repository and the six
  chart repositories as sources (the logs profile's two among them). `make lab-gitops` fails if a repository or credential
  Secret exists in `argocd`. The Secrets there are Argo CD's own, generated in the
  cluster: its server key, the Redis password and the admin password.
- **The charts it fetches are the pinned ones.** Argo CD downloads the platform charts
  itself and does not check a digest, so `make lab-gitops` first reads each repository's
  index and refuses to continue unless the pinned version's digest there is the SHA-256
  pinned in `scripts/lab_*.py`. Every image is pinned by digest; `make lab-check` renders
  the Argo CD and CloudNativePG charts offline and fails on one without.
- **No write-back.** Nothing writes to the repository: Argo CD only reads, and Argo CD
  Image Updater is not installed. The digests stay in the cluster's root Application.
- **No Dex, no notifications, no ApplicationSets** (their controller runs 0 replicas), and
  no commit server; the chart's NetworkPolicies, with all other ingress to `argocd`
  denied. Redis comes from Docker Hub (the same digest as the chart's default mirror,
  which timed out from the nodes). Measured: about 420 MiB for the four pods (the
  application controller 275 MiB, the repository server 86 MiB, the server 41 MiB, Redis
  17 MiB).

The UI is at **`https://argocd.lab.localhost:8443`** (user `admin`; [TLS](#tls)).
The password is generated by Argo CD at its first start:

```sh
kubectl --kubeconfig ~/.local/share/bss/lab/kubeconfig -n argocd \
  get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d; echo
kubectl --kubeconfig ~/.local/share/bss/lab/kubeconfig -n argocd get applications
```

Measured on a fresh cluster (#785, revision `81d5120`): `make lab-up lab-secrets lab-build
lab-gitops` took 433 s, of which `make lab-gitops` took 324 s until every Application was
Synced and Healthy (the image builds came from Docker's cache; every image was pulled into
the new nodes). The platform wave took about 90 s, `bss-database` 5 s, `bss` 87 s (the
migration, then the rollouts) and the last wave 2 s. Re-running `make lab-gitops` on a
settled lab takes about 30 s. A `make lab-restore` of the 100k dataset under Argo CD took
482 s, paused and resumed as described above.

![The Argo CD applications view after make lab-gitops on a fresh cluster: eight Applications, all Healthy and Synced](images/lab-argocd-applications.png)

`make lab-gitops` refuses a lab that the imperative targets installed (a Helm release of
`make lab-monitoring`, `lab-autoscaling` or `lab-tls`, or the CloudNativePG operator of
`make lab-apply`): GitOps starts from a fresh cluster (`make lab-down`). Restore a dataset
afterwards with `make lab-restore`.

### Measurement mode

A controlled run on the lab (K-17 in [decisions/platform.md](decisions/platform.md), #786;
the run manifest and the comparison are in
[loadtest.md](loadtest.md#controlled-runs)) starts with:

```sh
make lab-bench-prepare DATASET=100k DATE=2026-12-20 [REVISION=<commit SHA>] [SETTLED=1]
# ... the measurement, its results stored beside the run manifest ...
make lab-bench-prepare DATASET=100k DATE=2026-12-20     # the next run: the same start
make lab-bench-release                                  # back to master, on the clock
```

It needs a lab Argo CD manages (`make lab-gitops`). `make lab-bench-prepare`:

1. writes the business date to the ConfigMap `bss-loadtest` in the cluster
   (`WORKER_FAKE_NOW`: DATE at 00:31 in the billing time zone, as on Compose);
2. pins the root Application to a commit: `REVISION=`, or the commit Argo CD has synced,
   for every Application, and turns on the **loadtest component**
   (`deploy/k8s/components/loadtest`, the root's `loadtest` value): the api, the worker and
   the billing workers run with `APP_ENV=test`, as on the load-test stack, and the workers
   read `WORKER_FAKE_NOW` from the ConfigMap. Once every Application is Synced and Healthy
   at the commit, it pauses automated sync for all of them until the release, so nothing
   moves under the measurement;
3. renders the pinned commit's `deploy/` (from `git archive`, not the checkout) as the
   Applications do, with the deployed digests, and hashes it: the `configuration` of the
   manifest;
4. stops the workloads with a database session (KEDA holds the billing-worker pool at 0)
   and, the first time (or with `FRESH=1`, or when the dump changed), restores the
   dataset's dump into `bss`, runs the pinned commit's migration Job and freezes the
   database as the template `bench_<dataset>` (renamed, `IS_TEMPLATE`, no sessions, the
   dump's name and SHA-256 in its comment). Then it drops `bss` and creates it from the
   template with `STRATEGY FILE_COPY`, timed, and runs the migration Job;
5. measures the start state (the rows of every table, `make reconcile`'s checks and
   digest) before any workload starts;
6. starts the workloads at their counts again (KEDA gets the pool back), checks the
   worker's clock in its pod and that every bss pod runs the deployed digests, and writes
   `loadtest/out/bench-lab-<dataset>-<time>/manifest.json`.

The workloads keep the database name and settings of a normal install: the copy is `bss`,
so nothing but the component changes for a measurement. `make lab-bench-release` sets
the root back to the revision it followed before the first prepare (normally `master`)
with the component off and automated sync on, and removes the ConfigMap once every
Application is back. The templates stay in the database volume for the next session
(`DROP_TEMPLATES=1` drops them); the database stays the last copy, and the worker carries
on from it on the system clock.

**`SETTLED=1`** (#824) copies from the dataset's template **settled on DATE**,
`bench_<dataset>_<date>`, instead. The first time (and with `FRESH=1`, or for another bss
image or dataset template) the prepare makes it: a copy of the dataset's template with the
workloads started on the date until the lock holder logs a quiet wake-up (no date billed,
no request, no prepaid work, not the full review, under 30 s) with the review queue empty,
then stopped and frozen. On the day after the dump that is the date's renewal of every
prepaid account in one wake-up (the clock stands still, so the prepaid pass's 60 s budget
never runs out) and a second wake-up over the accounts it changed: about two hours at
100k, 8 minutes at 10k. A copy of the settled template starts with a first wake-up of
about a second instead. The lock holder's wake-up lines and warnings of the settle are in
`settle-worker.log` beside the run manifest, and the template's comment (the manifest's
`dataset.frozen.settled`) records the date, the image, the revision and each wake-up.
`make lab-experiments` always prepares with `SETTLED=1`.

Notes:

- Do not run `make lab-restore` or `make lab-apply` in measurement mode: they apply the
  checkout's manifests, without the component. `make lab-bench-prepare` replaces the
  restore for a controlled run.
- The template and the copy need the dataset's size twice in the database volume (the
  100k database is 4.1 GB; the volume is 20 GiB), three times with `SETTLED=1`.
- A pod of the component started without the ConfigMap fails (`CreateContainerConfigError`):
  the clock is never the system's by accident.

Measured on 21 December 2026 (#786, revision `00c359d`, DATE=2026-12-20, the 100k
dataset `seed100k-lab-settled-20261219`):

| Step | Time |
|---|---|
| The first prepare (the pin, the restore of the dump into the template, the copy, the start state) | 780 s |
| The template: restore, migration and freeze | 539 s |
| The copy of the 4.1 GB template (`FILE_COPY`), three prepares | 31.6 s, 29.5 s, 28.9 s (with the drop: 32.1, 30.7, 29.9 s) |
| A later prepare (the template kept) | 159 s and 211 s |

The two later prepares started from one state: 11,590,974 rows in 114 tables, the same
billing digest (the daily run of 4 November: 2,407 lines, 1,067 bills, 100,000 outcomes)
and the same reconciliation (every check passes but `line_tax`, the 526 legacy refund
lines of #797), start state `ed73e5f5`, and `make loadtest-bench-compare` found them
identical in every field. A copy is about 18 times faster than the restore it replaces.

At 10k (`seed10k-20261221`, DATE=2026-12-22, revision `43f3c6b`) the template took 68 s,
the copies 6.0 s and 3.8 s, and the prepares 242 s and 143 s. Both started from the start
state the load-test stack prepares from the same dump (`daaca850`, 1,204,202 rows; at
100k `ed73e5f5` on both as well), and `make loadtest-bench-compare VARY=platform` found
the lab's and the stack's runs comparable ([loadtest.md](loadtest.md#controlled-runs)).

### API benchmark

The lab's side of the API benchmark (#791; the stack's side and the summary are in
[loadtest.md](loadtest.md#api-benchmark-791)):

```sh
make lab-bench-api SCENARIO=steady DATASET=10k DATE=2026-12-22 RUNS=3 REVISION=<commit SHA>
```

`make lab-bench-api SCENARIO=steady|stress|smoke DATASET= DATE= [RUNS=3] [REVISION=]
[DURATION=] [STEP=10m] [REPLICAS=N|hpa]` (`scripts/lab_bench_api.py`; STEP: the minutes of
each load step of a stress run) runs, RUNS times:

1. `make lab-bench-prepare` ([measurement mode](#measurement-mode)) at REVISION, which
   must be a commit on GitHub (Argo CD reads it there); the stack's runs give the same
   revision when they run from that commit;
2. the lab's node containers (`k3d-bss-lab-*` but the registry) pinned to `LAB_SUT_CPUS`
   (default `4-7`, the load-test stack's cpuset) with `docker update`; k6 keeps `8-9`
   (`LAB_K6_CPUS`). Each node's own cpuset is put back at the end of the run (an empty one,
   every CPU, as `0-11`);
3. the wait for the first wake-up's review and an idle billing pool, then the api held at
   its autoscaler's maximum (5 pods), as in the 1x experiments; with `REPLICAS=N` held at
   N pods instead (the autoscaler's minimum and maximum both N, N above 5 too), with
   `REPLICAS=hpa` left to its autoscaler (2 to 5 pods). The autoscaler's minimum and
   maximum are put back at the end;
4. 120 s of samples with no load: the idle cost of the whole lab (`docker stats` of the
   node containers);
5. k6's scenario through the ingress, as the experiments run it (one client address,
   throwaway operators and read-only MCP tokens, disabled and revoked at the end); every
   15 s `kubectl top pods -A`, summed per component (`api`, `worker`, `billing-worker`,
   `web`, `mcp`, `db`, `ingress` and `platform: <namespace>`), and the node containers'
   `docker stats`;
6. `make reconcile`, which must hold against the start state;
7. `report.json` and `report.md` in `<manifest dir>/<scenario>-<time>/`, in the stack's
   format (the groups from k6's summary), for `make bench-summary`. A steady run passes when
   its steady window does, from 60 s after the first paced request ([K-17](decisions/platform.md#k-17-controlled-measurements));
   the whole run's verdict and errors are beside it. Its `scale` records
   the api's pods: `replicas` (the count held) and `autoscaler: held`, or with
   `REPLICAS=hpa` `autoscaler: free` with the autoscaler's `min` and `max`; both with the
   fewest and most api pods the samples saw (`api_pods_min`, `api_pods_max`). Its
   `restarts` lists the containers that restarted during the load, in every namespace, with
   the reason, exit code and time of the last one, and the node containers that started
   again; they are reported, not part of the verdict.

With the [traces profile](#traces-optional) on (#938), the run is traced at the share of
`make lab-traces-on SAMPLE=`. The run manifest then names the tracing component and the share,
and the report has `scale.sample` (0 with the profile off, for `make bench-summary BY=sample`)
and `traces`: for up to 300 traced requests of the run, or of each load step of a stress run,
their median and p95 and how their time divides into waiting for a pooled connection, SQL and
the rest (Python, and waiting for a CPU). A stress run also records the components' and the
nodes' CPU per load step (`step_components`, `step_totals`).
Trace 10 % in a load test: `SAMPLE=1` costs the api a quarter more CPU, which changes what is
measured. Tempo itself holds at `SAMPLE=1` (#948).

The horizontal scaling benchmark (#826) runs the same scenario at 1 to 4 pods and
summarizes them by the count held:

```sh
for n in 1 2 3 4; do
  make lab-bench-api SCENARIO=steady DATASET=100k DATE=2026-12-22 RUNS=3 REVISION=<commit SHA> REPLICAS=$n
done
make bench-summary NAME=api-scaling-100k BY=replicas RUNS="<the twelve run dirs>"
make lab-bench-api SCENARIO=steady DATASET=100k DATE=2026-12-22 RUNS=3 REVISION=<commit SHA> REPLICAS=hpa
```

`BY=replicas` refuses a run whose report records no `replicas` (one from before #826, or
an autoscaler run), so the autoscaler's runs are summarized on their own (without `BY=`),
beside the held counts.

After the last run `make lab-bench-release` gives the lab back to the revision Argo CD
followed. The usage feed is off, as on the stack.

### Worker scaling benchmarks

```sh
make lab-bench-scale NAME=billing-scale DATASET=100k DATE=2026-12-20 WORKERS="1 2 4 keda"
make lab-bench-scale NAME=review-scale DATASET=100k DATE=2026-12-21 WORKERS="1 2 4"
make bench-summary NAME=billing-scale-100k BY=workers RUNS="<the run dirs of the counts>"
```

`make lab-bench-scale NAME=billing-scale|review-scale DATASET= DATE= [WORKERS=] [DUMP=]
[REVISION=]` (#862, `scripts/lab_bench_scale.py`) is `billing-scale` and `review-scale` of
the [experiments](#experiments) as controlled runs. Each count (the coordinator and count - 1
billing workers) starts from its own `make lab-bench-prepare` with the worker held at 0, on
the node cpuset of the API benchmark, with no k6:

- **billing-scale** times one daily run on the harness's clock. When only DATE is unbilled
  (`10k`, DATE=2026-12-22) that is the date's own run in the worker's first wake-up; on a
  dataset with an older gap (`100k`) it is the operator's catch-up of the first unbilled
  date, requested once the first wake-up has ended. `keda` in WORKERS leaves the pool to KEDA,
  from 0; its report records `autoscaler: free` and no count, so summarize it without `BY=`.
- **review-scale** reads the lifecycle and entitlement passes' seconds from the worker's first
  wake-up on DATE, the date's full review. DATE must be after the date the dump is settled
  on. The workers' clock runs from DATE (`WORKER_FAKE_CLOCK=running`, for the run only), so
  the prepaid commands between the two passes stop at their 60 s budget.

`make reconcile` runs after each count, and the digest of the billed date or of the review
must be the first count's. The report (`<manifest dir>/<name>-<time>/`) has the accounts, the
seconds, the CPU and memory per component and the count under `scale.workers`. A count that
fails does not stop the next. `make lab-bench-release` runs at the end.

### Experiments

```sh
make lab-experiment NAME=pod-kill
make lab-experiment NAME=drain
make lab-restore NAME=<settled dump>        # see "Restore a dataset"
make lab-experiment NAME=worker-baseline    # the uninterrupted run, the reference
make lab-restore NAME=<settled dump>        # the same starting point again
make lab-experiment NAME=worker-failover    # compared with the latest worker-baseline
make lab-restore NAME=<settled dump>
make lab-experiment NAME=worker-coordinator-failover   # the same, with billing workers
make lab-experiment NAME=autoscale
make lab-experiment NAME=billing-scale WORKERS="1 2 4"  # restores DUMP= itself, no load
make lab-experiment NAME=review-scale WORKERS="1 2 4"   # the full prepaid review, the same way
make lab-experiment NAME=billing-autoscale              # KEDA's scaling (restores DUMP= itself, no load)
make lab-experiment NAME=worker-memory VARIANTS=default,trim  # memory per worker pod (restores DUMP= itself)
make lab-experiment NAME=rollout            # a new release through Argo CD (#790; GitOps lab)
make lab-experiment NAME=rollback           # a release that fails readiness, rolled back by Argo CD
make lab-experiment NAME=node-stop          # an agent's container stopped
make lab-experiment NAME=db-failover        # CloudNativePG promotes the replica (2 instances)
make lab-experiment NAME=db-outage          # the database cut off for 2 minutes
make lab-experiments DATASET=100k DATE=2026-12-20   # the nine, unattended (below)
```

`scripts/lab_experiment.py` runs one experiment against the lab as installed and serving
a restored dataset (`make lab-restore NAME=seed100k`). Each takes 20 to 75 minutes:

| Experiment | The disruption | Failure window | Recovery |
|---|---|---|---|
| `pod-kill` | one Ready api pod, chosen at random, deleted with no grace period (`--grace-period=0 --force`) | errors below 0.1 % | a replacement Ready within 60 s |
| `drain` | `kubectl drain` of the agent with the most bss pods that holds neither the database nor mcp; only the `api`, `worker` and `web` pods are evicted, through their disruption budgets | zero failed requests | every evicted pod running on another node, the time recorded; the node is uncordoned afterwards |
| `worker-baseline` | none: the operator's catch-up of the first unbilled date, run to its end | no account billed twice | the run completed |
| `worker-failover` | the same catch-up; when 10 % of its accounts are done, the worker that holds the billing lock is deleted with no grace period | no account billed twice | another worker holds the lock within one wake-up (75 s), the run completes, and its digest equals the latest `worker-baseline` of the same date |
| `worker-coordinator-failover` (#782) | `worker-failover` with at least one billing worker Ready: the coordinator (the lock holder) is killed while the pool bills | no account billed twice | as `worker-failover`, and the billing workers billed accounts while no coordinator held the lock |
| `autoscale` | k6's stress scenario: 1x, 2x, 3x and 5x of the mix, 4 minutes each | none (a ceiling to find) | the api scaled out above 2 pods, never above 5, back at 2 afterwards, and the database's client connections never above the budget |
| `rollout` (#790) | a new release (the deployed bss image with one more label, so a new digest) set on the Application `bss` and synced by Argo CD; the api rolls with `maxSurge: 1`, `maxUnavailable: 0` | no failed request (mcp apart) | the sync succeeded and every api, worker, billing-worker and mcp pod runs the new digest, Ready |
| `rollback` (#790) | a release whose `/healthz` answers 503 (the deployed image with `BSS_HEALTH_DRILL=unhealthy`), synced; when its api pod is not Ready 90 s after it was created, Argo CD's rollback to the previous history entry | no failed request (mcp apart); no pod of the release ever Ready or a ready endpoint | the rollback succeeded and the release of git is back, every pod Ready, within 180 s of it; the first failed probe, the detection and the recovery times recorded |
| `node-stop` (#790) | `docker stop` of the agent with the most bss pods that holds no bss pod on a volume claim (not the database's or mcp's; Prometheus's only when every agent holds one); the lab's single Traefik and CoreDNS are moved off it first | every failed request (mcp apart) started before Kubernetes took the node's api and web pods out of the endpoints, or was Traefik's 502 or 504 within 3 s of that (#930), or got no answer (a keep-alive connection through the stopped node); the window lasts at least 240 s, until those connections are gone (#825) | every api, worker and web pod of the node replaced on another node with no step of ours; the times to NotReady, out of the endpoints and replaced recorded; the node started again afterwards |
| `db-failover` (#790) | a second database instance first; then the primary deleted with no grace period, and CloudNativePG promotes the replica | every failed request (mcp apart) answered 503 | a replica promoted; no liveness restart; every api pod Ready within 30 s of the new primary; the billing digest unchanged; back to one instance afterwards |
| `db-outage` (#790) | the NetworkPolicy `bss-db` without its rule for the workloads, then every session of the `bss` role terminated; for 120 s | no app session in `pg_stat_activity` (sampled every 2 s); every api pod unready; every failed request (mcp apart) answered 503 | no liveness restart, the workers retried without crashing; every api pod Ready within 30 s after the cut, the worker holding the billing lock again; the billing digest unchanged |

**The phases.** Every failure experiment runs k6's `steady` mix (`loadtest/k6/main.js`,
as `make loadtest SCENARIO=steady`) from start to end at 1x, the peak, the worker
experiments too: the peak during the daily billing run is a requirement (#806; before it
they ran at 0.2x). They run with the api held at its autoscaler's maximum, the size the peak needs
(the autoscaler's minimum raised to it, Argo CD's sync held, put back after): from its
minimum the autoscaler scaled out about 80 s into the load, and the in-flight bound
answered 503s in the first measured minutes meanwhile. Each is judged in phases with
separate criteria:

1. **Normal operation before**: 5 minutes (`PHASE_SECONDS=`), after k6's setup and a
   minute of warm-up. Every endpoint group meets #281's targets: p95 below 1 s, p99 below
   1.5 s and errors below 0.1 %.
   The worker experiments' daily run is judged by the same targets (#806): all of it in
   `worker-baseline`, and what is before the kill and after the takeover in the failovers.
2. **The failure window**: from the disruption until the recovery below is complete, and
   at least 60 seconds. Its own limit is in the table.
3. **Recovery**: the experiment's times and outcomes, in the table.
4. **Normal operation after**: 5 minutes more, with the same targets as before.
5. **Reconciliation**: `make reconcile` (#773) before the experiment and after it, against
   the lab database through a port-forward. Every check that passed before must pass
   after. A check that failed before must not have more violations: on `seed100k` that is
   `line_tax`, the legacy refund lines of #797. For `worker-failover` the digest of the
   run's date must equal the `worker-baseline` report's (`EXPECT=` names another,
   inside the checkout); for
   `db-failover` and `db-outage` the digest of the latest daily run must be the one before.

The experiment passes when every phase does. Two runs of one billing date bill the same
only from the same starting point, so restore the dataset between `worker-baseline` and
`worker-failover`, best from a settled dump of the same day (`make lab-dump`). After a
restore the worker's first wake-up renews the missed prepaid periods up to today and a
catch-up waits behind it, so both worker experiments first wait (up to 4 hours) until the
billing lock's holder has logged a whole wake-up. Billing follows dates: k6 writes with today's dates, which a run of an
earlier date does not read, so the load does not change the digest.

**The load, from outside the cluster (K-16).** k6 runs with `docker run`, in the pinned
image of the load-test stack, on its own cpuset (`LAB_K6_CPUS`, default `8-9`) and the
host's network, against the ingress at `http://bss.lab.localhost:8480` (plain HTTP, as
before TLS, so the runs stay comparable; the container is given the name, which its
resolver does not know, [TLS](#tls)). Behind the ingress every
request comes from one client address, so the sign-in throttle (20 a minute per address)
allows only paced sign-ins: with `SHARED_ADDRESS=1` k6 signs its operators in 3.2 seconds
apart and the `ui` VUs share their sessions. The operators are throwaway ones: an admin
and 20 users with one random password, created with the users CLI in an api pod and
disabled at the end, as `make lab-e2e` does, with read-only MCP tokens revoked at the end.
The load-test operators' password stays out of it. k6's output is written as CSV with
millisecond timestamps, from which every phase is cut.

**The report.** Each run writes `loadtest/out/lab-<name>-<time>/` (ignored by git):
`report.json` and `report.md` (the verdict, the environment, a table per phase, the
events), k6's CSV, summary and log, the two reconciliations and `samples.jsonl` (every
15 s: the autoscaler's replicas and CPU, the Ready api pods, the database's client
connections). The environment names the Git revision, the image digests and the commit
they were built from, a hash of the rendered manifests, the dataset's latest billing run,
the nodes and the placement of every pod (portability rule 6). The harness deletes any
file that holds one of the run's secrets and fails.

**billing-scale** (#782) is not a failure experiment: no k6, no phases. For each count in
`WORKERS` (default `1 2 4`, each at most the coordinator plus `pool_max_replicas`) it
restores `DUMP` (default `seed100k-lab-settled-20261219`), scales `billing-worker` to the
count less one, waits for the worker's first wake-up, runs `make reconcile`, requests the
operator's catch-up of the first unbilled date as a throwaway admin, times the run on the
harness's clock (from its first sight to its end, read every 2 s; the worker's `started_at`
and `finished_at` are equal under measurement mode, #880) and runs `make reconcile` again with
the first count's report as `EXPECT=`. It passes when every run completed, reconciled as
the experiments do, and has the first count's digest. `billing-worker` goes back to
git's count at the end. The report is `loadtest/out/lab-billing-scale-<time>/`, with a
row per count: seconds, accounts per second and the speed-up against the first count.

Measured (#782, `seed100k`, 5 November, no load): 1,750 s with the coordinator alone,
990 s with one billing worker and 668 s with three (57, 101 and 150 accounts a second),
every digest equal; `worker-coordinator-failover` passed, the billing worker billing 530
accounts in the 13 s without a coordinator.

**review-scale** (#783) measures the full prepaid review the same way. For each count it
restores `DUMP` with the `worker` Deployment held at 0 replicas, scales `billing-worker`
to the count less one and waits for it, runs `make reconcile`, then starts the worker. The
worker's first wake-up is the full review of the date (the dump's sweep is older), and the
billing workers help with its lifecycle and entitlement passes. The harness reads the
passes' seconds from the wake-up's log line (`durations`), the accounts each drainer
reviewed from the logs, the review digest (`loadtest/review-digest.sql`: prepaid product
statuses, the date's lifecycle attempts, zero-balance dates, events and messages) and runs
`make reconcile` again. It passes when every count reconciled as the experiments do and
has the first count's digest. The report is `loadtest/out/lab-review-scale-<time>/`.

**billing-autoscale** (#784, `scripts/lab_billing_autoscale.py`) checks KEDA's scaling of
the pool on one daily run, with no k6 load. It needs `make lab-autoscaling`. It restores
`DUMP` (default `seed100k-lab-settled-20261219`) and waits for the worker's first wake-up,
whose full prepaid review may scale the pool out and back. Then, in phases:

| Phase | What happens | Passes when |
|---|---|---|
| normal operation | the pool watched for 2 minutes | no account due and 0 billing workers in every sample |
| scale-out from 0 | the operator's catch-up of the first unbilled date | billing workers start and reach the maximum; the times are recorded |
| the coordinator killed during scaling | as soon as the pool's Deployment asks for more billing workers than are Ready, the worker holding the billing lock is deleted with no grace period | fewer billing workers than the maximum were Ready just after the kill (the pool was still scaling out), the standby holds the lock within one wake-up, and the run continues after the takeover (attempt + 1, completed) |
| scale-in with claimed accounts | with 20 % of the run done, the ScaledObject's maximum is cut to 1, so the HPA terminates the other billing workers; their open transactions are sampled just before, and the maximum is set back from git afterwards | the terminated billing workers had open transactions, each logged the signal and then its share of the run (it finished its account and stopped), within its grace period |
| the metric missing, then stale | Prometheus is stopped, the api's ServiceMonitor deleted and Prometheus started again: its last samples stay visible to a plain query until they are 5 minutes old (stale), then are gone (removed); the ServiceMonitor is applied again from git | the fallback became active and held at least 2 billing workers, the pool was never scaled in, a stale sample was seen and refused by the triggers' guard, the fallback followed within 60 s of the sample going stale (3 failed polls; right after the restart the last sample is still younger than 90 s, a valid value, so the fallback may end until then) and held through the stale and the removed metric |
| recovery | the run's end, then the pool | the run completed, every account billed and none left in the queue, none billed twice, the pool back at 0 within the cooldown (plus the metric's 2 minutes of delay), and the grace period above the slowest account logged plus `lock_timeout` |
| reconciliation | `make reconcile` before and after | what passed before passes after, and the digest of the date equals the single-process run's: the newest `billing-scale` 1-worker report of the date in `loadtest/out`, or `EXPECT=` |

Every 5 s the harness records the Deployment's replicas and Ready pods, the ScaledObject's
`Active` and `Fallback` conditions, the HPA's desired count and the queues on the
database (`samples.jsonl`). It reads every billing worker's log every 5 s, and over and
over while a terminated one stops (`kubectl logs -f` runs out of the nodes' inotify
instances), and writes Prometheus's answers during the metric phase (`probes.json`). The
report is
`loadtest/out/lab-billing-autoscale-<time>/`: the phases, a timeline of the pool every
30 s, and a link to the billing pool dashboard in Grafana over the run's window.
Prometheus and the ServiceMonitor are put back even when the experiment fails.

**worker-memory** (#683, `scripts/lab_worker_memory.py`) reads every worker pod's memory
through a day's work, one allocator variant after the other (`VARIANTS`, default
`default,trim`; the variants of `make loadtest-worker-soak`), with no k6 load. Per variant
it sets the variant's environment on the `worker` and `billing-worker` Deployments
(`kubectl set env`), restores `DUMP` (every pod starts again, so memory starts from zero),
holds the pool at `POOL` billing workers (default 3, KEDA paused there) and then: the
worker's first wake-up (the full prepaid review, drained with the pool), the operator's
catch-up of the first unbilled date (the daily run, drained with the pool) and
`STEADY_SECONDS` (default 1800) of ordinary wake-ups. Every 15 s it reads each worker
process's own report (`worker_memory`: what `/metrics` exports as
`bss_worker_memory_rss_bytes` and the memory dashboard draws per pod). Afterwards the
variables are removed again (the Deployments as in git) and the pool goes back to KEDA.
The report, `loadtest/out/lab-worker-memory-<time>/`, gives per variant and pod the peak
and the last RSS of each phase and the limit, the review's and the run's duration, and a
link to the memory dashboard over the variant's window. Two variants take about two hours.

**The reliability experiments** (#790, `scripts/lab_reliability.py`) need a lab Argo CD
manages for `rollout` and `rollback` (`make lab-gitops`); each leaves the lab as it found
it, also when it fails: the Application's images back and synced, the node started, one
database instance, the NetworkPolicy as before. How they were decided, and why mcp is
judged apart (one pod with `Recreate`, so a release replaces it with a gap), is in K-16 of
[decisions/platform.md](decisions/platform.md). The failure window's report adds mcp's
requests and failures and the failed requests by HTTP status (0: no answer).

**The suite.** `make lab-experiments DATASET=10k|100k DATE=YYYY-MM-DD` runs `pod-kill`,
`drain`, `node-stop`, `rollout`, `rollback`, `db-failover`, `db-outage`,
`worker-failover` and `billing-autoscale` unattended (`ONLY="<names>"` a part, in that
order). Each starts from `make lab-bench-prepare`'s controlled state ([Measurement
mode](#measurement-mode): Argo CD pinned and paused, the database copied from the frozen
template of the dataset's dump, `DUMP=`, a run manifest). `worker-failover` and
`billing-autoscale` compare their digest with an uninterrupted run of the same date from
the same start, so `worker-baseline` runs first as their reference unless `EXPECT=` names
one; `billing-autoscale` skips its own restore. Every copy comes from the template settled
on DATE (`SETTLED=1`, [Measurement mode](#measurement-mode), #824): the first suite on a
date and image makes it first (about two hours at 100k: the day after the dump renews every
prepaid account), then each copy's first wake-up takes about a second, and the billing
experiments' catch-up starts at the next wake-up. The 1x experiments still wait, before they
start, until a whole wake-up is done, the review queue empty and the billing pool at 0:
they measure the api without the billing work (the worker experiments measure the 1x peak
during it, #806). The
catch-up asks for the first unbilled date before the workers' business date. `DATE=` is
never the dump's own day: the worker's clock would precede the history it settled, and
every wake-up fails. An experiment that fails or breaks does not stop the suite; a wait on
the worker that times out keeps the lock holder's wake-up lines and warnings in the report
(`timeout-<pod>.log`). At the end `make lab-bench-release` gives the lab back to the
revision Argo CD followed. Besides each experiment's report the suite writes
`loadtest/out/lab-experiments-<time>/` (`suite.md`, `suite.json`): a row per experiment
with its verdict, summary, report, run manifest and start state, and links to the API,
PostgreSQL and billing pool dashboards in Grafana over its window.

**Results** (#780, #782, #783, #784, #683 and #790, `seed100k` on the lab): [lab-experiments.md](lab-experiments.md).

### Look around

```sh
export KUBECONFIG=~/.local/share/bss/lab/kubeconfig
kubectl -n bss get cluster,job,deploy,pods,pvc
kubectl -n bss logs deploy/worker
```

Which worker owns billing (exactly one row while both run):

```sh
kubectl -n bss exec bss-db-1 -c postgres -- psql -d bss -c \
  "SELECT a.application_name, a.client_addr FROM pg_locks l JOIN pg_stat_activity a USING (pid)
   WHERE l.locktype = 'advisory' AND l.objid = 1651733249 AND l.objsubid = 1 AND l.granted"
```

## Troubleshooting

Start with `make lab-status`, then look at the namespace in question
(`export KUBECONFIG=~/.local/share/bss/lab/kubeconfig`; `kubectl -n bss get pods`,
`kubectl -n argocd get applications`). The usual cases:

| Symptom | Cause | What to do |
|---|---|---|
| `make lab-up` warns that Docker has less memory than the target | the WSL2 allocation is below 20 GB | set `memory=20GB` in `%UserProfile%\.wslconfig` and run `wsl --shutdown` ([Prerequisites](#prerequisites)); the lab may start below it, but the monitoring stack, Argo CD and a 100k dataset will not all fit |
| `make lab-up` warns about `fs.inotify.max_user_instances`; a node keeps restarting and `docker logs k3d-bss-lab-agent-<n>` ends with `inotify_init: too many open files` | the four nodes share the host root's inotify instances, and the lab at rest holds about 112 of the default 128 | `sudo sysctl fs.inotify.max_user_instances=512` (keep it with a file in `/etc/sysctl.d/`). Without root: stop the lab's other containers, then `make lab-stop` and `make lab-start` |
| `make lab-up` fails on a port | 5050, 8480 or 8443 is taken on 127.0.0.1 | `ss -ltnp` names the process; free the port and run `make lab-up` again |
| `make lab-up` stops on an image pull | a flaky connection to a registry (it retries first) | run it again: the pulled images are kept |
| `make lab-check` says "run make lab-tools" | the schemas are missing or older than the pins | `make lab-tools` |
| `make lab-gitops` refuses the lab | the lab was installed with `make lab-apply` (and its siblings) | a lab is either imperative or GitOps: `make lab-down`, `make lab-up`, then the Quick Start |
| `make lab-apply`, `lab-monitoring`, `lab-autoscaling` or `lab-tls` refuses the lab | Argo CD manages it | use `make lab-gitops`; Argo CD installs the same parts |
| An Application stays `Progressing` or `Degraded` | a workload is not Ready: often the migration (the PreSync hook of `bss`) or a pod that does not fit | `kubectl -n bss get pods`, `kubectl -n bss logs job/bss-migrate`, `kubectl -n bss describe pod <pod>` (`Insufficient memory` means the Docker allocation); a failed sync is retried 5 times. After that `make lab-gitops` starts the root `lab` again; a failed `bss` needs a new revision or new digests ([GitOps](#gitops)) |
| Applications `OutOfSync` and nothing heals them | automated sync is paused: an experiment or a controlled run stopped half-way | `make lab-bench-release` after measurement mode; otherwise `make lab-gitops`, which gives the root its automated sync back |
| A bss pod in `CreateContainerConfigError` | the loadtest component is on and the ConfigMap `bss-loadtest` is gone | `make lab-bench-release` ([Measurement mode](#measurement-mode)) |
| The browser warns about the certificate | the in-cluster CA is not trusted | `make lab-ca`, then import the file, or pass `--cacert` to curl ([TLS](#tls)) |
| The browser cannot open `http://bss.lab.localhost:8480` | it saw the HTTPS site and keeps to it (HSTS) | use `https://bss.lab.localhost:8443` |
| `make lab-smoke`: `WEB SMOKE FAILED: GET / does not carry build <tag>` | the lab serves another `index.html` than the web image it deploys: a rollout still in progress, or a web pod on an older image (the smoke expects the build of the deployed web image, not the last `make lab-build`, so a root Application put back on earlier digests by `make lab-bench-release` passes, #830) | `kubectl -n bss get pods -l app.kubernetes.io/component=web -o wide` and `kubectl -n argocd get applications`; once the rollout is done, run it again |
| `make lab-smoke`: `the lab deploys ...bss-web@sha256:...; the lab registry has no tag for it` | the deployed web digest is neither the recorded build nor a tag in the lab registry (a tag pushed again, or a recreated registry) | `make lab-build`, then `make lab-gitops` (or `make lab-apply`); on a lab you share, check first what it should serve |
| `make lab-e2e`, `make lab-experiment` or `make lab-bench-prepare` says it needs a workspace, or `task-compose: primary checkout is administration-only` | the target uses a workspace's packages or Compose project (`make reconcile`) | run it in a workspace: `make local-workspace NAME=<name>` in a plain clone, then `cd` to the printed path |
| The worker is busy for hours after `make lab-restore` | its first wake-up renews every prepaid period since the dump's last day | expected (about 3 hours for `seed100k` from 4 November); dump the settled database with `make lab-dump` and restore that one next time ([Restore a dataset](#restore-a-dataset)) |
| Grafana shows no data for a panel | the series has not occurred (no 5xx, no MCP calls), or the time range is outside Prometheus's 3 days | `make lab-monitoring-check` lists the queries without data and fails only on a target that is down |

## Clean-up

| What | How | What stays |
|---|---|---|
| End of the day | `make lab-stop`; `make lab-start` resumes | everything |
| The logs profile | `make lab-logs-off` | nothing of it: Loki's volume and namespace go too |
| Measurement mode | `make lab-bench-release` (`DROP_TEMPLATES=1` also drops the frozen templates) | the last copy of the database, which the worker carries on from |
| The whole lab | `make lab-down` | see below |

`make lab-down` deletes the cluster with its volumes (the database, Prometheus, mcp's
tokens), the registry and the lab's kubeconfig. It keeps what lives outside the cluster;
remove these by hand if you want everything gone:

| Path or object | What it is |
|---|---|
| `~/.local/bin/{kubectl,k3d,kustomize,helm,kubeconform,kube-linter}` | the tools of `make lab-tools` (`LAB_BIN` if you set it) |
| `~/.cache/bss/lab-tools/` | the verified downloads: tools, charts, manifests |
| `~/.local/share/bss/lab/` | the schemas, the recorded image digests (`image.json`) and the exported CA (`ca.crt`) |
| `~/.local/share/bss/loadtest/` | the datasets' dumps (`make loadtest-dump`, `make lab-dump`) |
| `loadtest/out/` in the clone | the experiments' and benchmarks' reports (ignored by git) |
| Docker's images | the pinned k3s, registry and platform images, and the `bss` and `bss-web` builds of `make lab-build` |
| The lab CA in a browser or system store | if you imported it: remove it, since a rebuilt lab has a new CA ([TLS](#tls)) |

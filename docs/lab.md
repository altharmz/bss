# Kubernetes lab: the local k3d cluster

The Kubernetes lab runs bss on a local multi-node k3s cluster, created with k3d in Docker
(#774). On it run PostgreSQL (through CloudNativePG), the migration Job, the api, the
worker and the MCP connector, all from manifests in this repository (#775). Later work
adds Argo CD, autoscaling and the measurements at 10k and 100k subscribers. The decisions behind it are in
[decisions/platform.md](decisions/platform.md) (K-03 for k3d). The lab is additive:
Docker Compose (`make up`), the load tests and production are unchanged (K-01).

## Prerequisites

- **Linux on amd64**, natively or in WSL2. `make lab-tools` refuses other platforms.
- **Docker**, running for your user. Nothing else needs to be installed, and no step
  needs `sudo`.
- **20 GB of memory for Docker.** The lab is sized for a 20 GB WSL allocation. You set
  it yourself, in `%UserProfile%\.wslconfig` on Windows (`[wsl2]` section,
  `memory=20GB`), followed by `wsl --shutdown`. `make lab-up` reads the allocation
  (`docker info`) and prints a warning below the target. It never changes the setting. A
  20 GB allocation shows up in Docker as about 19 GiB, so the warning starts below 18 GiB.
- **Free local ports** 5050 (the registry) and 8480 (the ingress), both bound to
  127.0.0.1 only.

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
  `127.0.0.1:8480`.
- **Its own kubeconfig.** The kubeconfig is written to
  `~/.local/share/bss/lab/kubeconfig`. `~/.kube/config` and your current context are not
  touched. To use kubectl by hand, run
  `export KUBECONFIG=~/.local/share/bss/lab/kubeconfig`.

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

## From a clean clone

```sh
make lab-tools   # once; about 2 minutes on a slow connection, seconds when cached
make lab-up      # 4 Ready nodes
make lab-status
make lab-stop    # at the end of the day; make lab-start the next
make lab-down    # remove it all
```

The first `make lab-up` pulls about 0.5 GB of images, so its time depends mostly on the
network. Measured times are recorded in the pull request that introduced the lab (#774).

## Running bss on the lab

`deploy/k8s` holds the manifests, rendered with Kustomize:

- **`base/`** describes the system and nothing specific to the lab: the namespace `bss`,
  the configuration, the database, the migration Job and the three workloads.
- **`overlays/local/`** is the lab. It may change only sizing, replicas, placement,
  storage and PostgreSQL parameters, and name the lab registry (K-04). Today it sets the
  registry, the `local-path` storage class and a 20 GiB database volume.
  `scripts/test_lab_manifests.py` rejects anything else.

| Workload | What runs | Replicas | Probes |
|---|---|---|---|
| `bss-db` (CloudNativePG `Cluster`) | PostgreSQL 16, database and owner `bss` | 1 instance | the operator's |
| `bss-migrate` (Job) | `alembic upgrade head` | runs once per install | none (it ends) |
| `api` | `uvicorn app.main:app`, 2 processes per pod | 2 | startup and readiness on `/healthz`, liveness on `/livez` |
| `worker` | `python -m app.worker` | 2, one active | startup and liveness: `/tmp/worker-alive` newer than 3 minutes |
| `mcp` | `uvicorn bss_mcp.main:app` | 1, `Recreate` | startup, readiness and liveness on `/healthz` |

Every pod meets the `restricted` Pod Security profile, which the namespace enforces,
audits and warns about. The pods run as a non-root user, on a read-only root filesystem,
with no capabilities, the `RuntimeDefault` seccomp profile, no service account token and
an `emptyDir` for `/tmp`. Requests and limits follow the Docker Compose figures
(`compose.prod.yaml`, and the load test for the 100k billing run).

- **The worker.** Both replicas run. The advisory lock lets one of them own billing; the
  other backs off at every wake-up and takes over when the owner's connection is gone.
  On a stop it finishes the account in hand within a 60-second grace period.
- **The MCP connector.** It keeps its tokens and OAuth clients in SQLite on a
  `ReadWriteOnce` volume (`mcp-data`), so it runs one pod and replaces it with
  `Recreate`. It reaches the app through the `api` Service only.
- **The database.** The app connects to the operator's read-write Service, `bss-db-rw`.
  The `postgres` superuser has no password and cannot be reached over the network.

### Install

On a running lab (`make lab-up`), from a clone:

```sh
make lab-build     # build the bss image, push it to the lab registry, print its digest
make lab-secrets   # create the lab's Secrets in the cluster
make lab-apply     # CloudNativePG, the database, the migration Job, api, worker, mcp
```

- **`make lab-build`** builds the runtime image of this clone (the `runtime` target of the
  Dockerfile), tags it with the commit (`-dirty` when there are uncommitted changes),
  pushes it to `localhost:5050` and prints its digest. The digest is recorded in
  `~/.local/share/bss/lab/image.json`, outside the repository.
- **`make lab-apply`** installs the CloudNativePG operator 1.31.0 first: its release
  manifest, checked against its published SHA-256 (cached in `~/.cache/bss/lab-tools`),
  with the operator image pinned by digest. It then renders the `local` overlay, points
  every workload at the recorded digest and applies the result in order: the database
  (waiting until it is Ready), the migration Job (until it is Completed; a failed
  migration stops the install and prints its log), then the Deployments (until each has
  rolled out). It prints the time taken. The digest is never written to git (K-05).
  Run it again after every `make lab-build`; the migration Job is replaced each time.

The first install pulls the operator and PostgreSQL images, so its time depends mostly
on the network. Measured on a fresh lab (#775): `make lab-apply` took 186 s to Ready,
including the image pulls; the migration Job itself took 21 s.

### Secrets

`make lab-secrets` creates two Secrets in the namespace `bss`, and only there (K-12):

| Secret | Keys | Used by |
|---|---|---|
| `bss-db-credentials` | `username` (`bss`), `password` | the database owner; `DATABASE_URL` of api, worker and the migration Job |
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
written by `make loadtest-dump` (see [loadtest.md](loadtest.md)). It stops api and the
worker, copies the dump into the database pod's volume, recreates the database `bss`
empty, creates the dump's extensions as the superuser, restores everything else as
`bss` (the owner of every table, as under Docker Compose), runs `ANALYZE` and deletes the
copy. It then runs the migration Job and starts the workloads again, and prints the time
taken. Measured (#775): `seed100k` (a 554 MB dump, a 4.2 GB database) restored, migrated
and served in 556 s. After a restore the worker catches billing up to today, as it does
under Docker Compose.

To check the restored money with `make reconcile` ([loadtest.md](loadtest.md)), forward
the database to an address the task's containers reach and pass the URL in the
environment, never printed:

```sh
export KUBECONFIG=~/.local/share/bss/lab/kubeconfig
kubectl -n bss port-forward --address 172.17.0.1 svc/bss-db-rw 15432:5432 &
P="$(kubectl -n bss get secret bss-db-credentials -o jsonpath='{.data.password}' | base64 -d)"
make reconcile STACK=dev RECONCILE_URL="postgresql://bss:${P}@172.17.0.1:15432/bss"
```

On `seed100k` it gives the result Docker Compose gives: every check passes but
`line_tax`, with the 526 legacy refund lines of #797.

### Smoke tests

```sh
make lab-smoke
```

This runs the Docker Compose smoke tests against the lab: `scripts/smoke.sh` against the
api, then the MCP smoke as `make mcp-smoke` runs it (discovery and the 401 challenge, the
prepaid tools with a throwaway write token, and the OAuth login with throwaway accounts;
the token is revoked and the accounts disabled afterwards). Until the ingress of #776, it
reaches the lab through `kubectl port-forward` on `127.0.0.1:8481` (api) and
`127.0.0.1:8482` (mcp); `MCP_PUBLIC_URL` names the second, so both ports must be free.

### Connections

Portability rule 5 says pools derive from PostgreSQL's `max_connections`. The budget, checked by
`scripts/test_lab_manifests.py` against the rendered manifests:

| Who | Connections |
|---|---|
| api: 2 pods x 2 processes x (a pool of 10 + the log-level poller) | 44 |
| worker: 2 pods x (its connection + the poller) | 4 |
| the migration Job, 3 for tools (a restore, `psql`, reconciliation), 5 for the operator | 9 |
| **Total**, of `max_connections` 100 less 3 reserved for the superuser | **57 of 97** |

A change to replicas, processes or pool sizes that goes over the limit fails the test.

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

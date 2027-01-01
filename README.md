# bss

A **billing and subscriber management system** for a telecom-style subscription
business, built on the **TM Forum SID** data model and the **TMF Open APIs**. It is
demo-sized but rule-complete: every money rule is enforced in code and proven by tests.

- **Backend**: FastAPI + PostgreSQL 16 (psycopg 3, hand-written Alembic migrations).
  Money is `Decimal`; the only wall-clock reader is `app/clock.py`.
- **Billing worker**: a separate process (same image) that runs the daily billing run:
  pro-rata recurring charges and refunds, bills on each account's cycle day, settlement,
  catch-up and retry.
- **Admin console**: React + TypeScript (Vite) for operators: subscribers, catalog,
  billing runs, financial accounts.
- **MCP connector** (`bss_mcp/`): the API as tools for Claude, ChatGPT, Cursor, with
  OAuth 2.1 or static tokens and `read`/`write` scopes ([docs/mcp.md](docs/mcp.md)).

## What is built

| Area | Contents |
|---|---|
| TMF620 Product Catalog | specifications, offerings, prices (monthly recurring), categories, catalogs; deleting entries nothing references; import/export jobs |
| TMF622 Product Ordering | orders that add and end products, synchronous processing |
| TMF629 / TMF632 | customers; individuals and organizations |
| TMF637 Product Inventory | products (read-only; only orders create or end them) |
| TMF666 Account | billing accounts with balance and credit limit; financial, party and settlement accounts; bill formats and presentation media; billing cycle specification |
| TMF676 Payment (v4) | payments allocated to bills; refunds paid out of unused credit |
| TMF678 Customer Bill | bills, applied billing rates, bill cycles, on-demand bills |
| TMF635 / TMF639 | usage records from the network feed; SIM, eSIM and IMSI resources |
| TMF654 / TMF670 (v4) | prepaid balances, top-ups and adjustments; saved cards |
| TMF681 (v4) | customer SMS and email message log |
| Internal API (`/internal/v1`) | what the admin UI needs beyond TMF: charges, transactions, settlement, billing runs, porting, prepaid lifecycle settings, account security |
| Prepaid MVNO (epic #182) | prepaid plans and pay-as-you-go on a direct T-Mobile connection; network, tax, payment and messaging behind placeholder adapters ([decision](docs/decisions/prepaid.md#prepaid-mvno-on-t-mobile-scope-and-integration-pattern-2026-11-05-epic-182)) |

The vendored specs in `spec/` are the contract: every response in the test suite is
validated against them. Every operation the app serves is cross-checked against its
vendored spec when `make docs` generates the [API reference](docs/api/README.md).
The [TMF conformance statement](docs/tmf-conformance.md) lists API coverage, links the
decisions and test evidence for deviations, and maps the BSS to ODA components.
Implementation and test status
per item: run `make progress` to write `.progress/PROGRESS.md` and
`.progress/status.json` locally; these reports are not committed.

Out of scope: real connections to T-Mobile, a tax engine, a payment gateway and an
SMS/email provider (placeholders today); vouchers and PIN cards; self-care; real-time
online charging; extending postpaid (dunning, external bill delivery)
([docs/overview.md](docs/overview.md#scope)).

## Quick start

Everything runs in containers; Node never runs on the host. Keep the repository in the
Linux filesystem (not under `/mnt/c`), or hot reload breaks. These targets run in a linked
worktree with its own ports and development secrets: `make local-workspace NAME=<name>`
creates one from a plain clone, without GitHub or an account, and prints its path
(`make local-workspace-remove NAME=<name>` removes it); the project's agents use
`make start-task` instead ([docs/worktrees.md](docs/worktrees.md#local-workspace)). The
Kubernetes lab below runs from the clone itself.

```bash
make local-workspace NAME=dev   # once, in the clone: prints the workspace to cd into
cd ../bss-agents/local-dev/repo # (beside the clone, named after it)
make up            # app + local postgres, migrated, hot reload on http://localhost:8081 (APP_PORT)
make migrate       # schema to head (make up does it too)
make seed          # demo data through the public TMF API (local only; re-run is a no-op)
make web-install   # once: npm ci into the node_modules volume
make web-dev       # admin UI on http://localhost:5173
```

The task's development secrets are generated outside the worktree; a worktree that holds
a `.env` file is refused. Never read or commit `.env*`.

## Kubernetes lab

The same image also runs on a local multi-node Kubernetes cluster (k3s in Docker, through
k3d): PostgreSQL through CloudNativePG, the api with an autoscaler, the billing worker with
a KEDA-scaled pool, the MCP connector and the admin UI behind one HTTPS ingress, with
Prometheus and Grafana, all deployed by Argo CD from this public repository. Failure
experiments and controlled benchmarks against Docker Compose run on it at 10k and 100k
subscribers. The story and the results: [docs/case-study/](docs/case-study/README.md);
the runbook: [docs/lab.md](docs/lab.md); the decisions:
[docs/decisions/platform.md](docs/decisions/platform.md). Docker Compose and production
are unchanged by it.

**Prerequisites.** Linux on amd64, natively; Docker running for your user;
**20 GB of memory for Docker** the local ports 5050, 8480 and 8443 free (bound to 127.0.0.1 only);
network access to GitHub and the public image and chart registries. No `sudo`, no
account, token or key is needed.

**Quick Start**, from a fresh clone:

```sh
git clone https://github.com/altharmz/bss.git && cd bss
make lab-tools     # the pinned, SHA-256-verified kubectl, k3d, kustomize, helm, kubeconform, kube-linter in ~/.local/bin
export PATH="$HOME/.local/bin:$PATH"                  # for kubectl by hand; the make targets find the tools without it
make lab-check     # the manifests, offline (about 15 s)
make lab-up        # the cluster: 1 server, 3 agents, a local registry; waits for 4 Ready nodes
export KUBECONFIG=~/.local/share/bss/lab/kubeconfig   # the lab's kubeconfig, as lab-up prints it
make lab-secrets   # random Secrets, created in the cluster only
make lab-build     # the bss and web images of this clone, pushed to the lab registry
make lab-gitops    # Argo CD installs everything else from this repository; waits until every Application is Synced and Healthy
make lab-smoke     # the API, the certificate, the web and the MCP smokes through the ingress
```

Expected times: `make lab-up lab-secrets lab-build lab-gitops` takes **7 to 11 minutes**
on a fresh cluster with the tools and Docker images already cached: 433 s in #785 and
660 s in #792 (`lab-up` 50 s, `lab-secrets` 3 s, `lab-build` 63 s, `lab-gitops` 544 s).
`make lab-gitops` dominates: Argo CD syncs its waves in turn (the platform charts, then
`bss-database`, `bss`, then `bss-monitoring` and `bss-autoscaling`), and a new cluster
pulls every platform image into its nodes again, whatever Docker has cached. A cold
machine adds the downloads: `make lab-tools` about 2 minutes on a slow connection (seconds
from its cache), the first `make lab-up` about 0.5 GB of images, the first `make
lab-build` about 2 minutes of the UI's npm packages. On a very slow connection
`make lab-gitops` can time out and need its sync restarted by hand (#927). The lab then uses about half a CPU
and 8.6 GiB idle ([measured](docs/loadtest-results.md#compose-against-kubernetes-791)).

**Open it.** Hosts under `.localhost` resolve to this machine without a `hosts` entry:

| URL | What | Sign in |
|---|---|---|
| `https://bss.lab.localhost:8443` | the admin UI, the TMF API (`/tmf-api/...`) and the MCP connector (`/mcp`) | create a user: `kubectl -n bss exec -i deploy/api -- python -m app.users create <name> --role admin` (password from stdin) |
| `https://grafana.lab.localhost:8443` | Grafana: the bss, API, billing pool, ingestion, memory and PostgreSQL dashboards | `admin`; password in the Secret `monitoring/grafana-admin` |
| `https://argocd.lab.localhost:8443` | Argo CD | `admin`; password in the Secret `argocd/argocd-initial-admin-secret` |

The `kubectl` commands use the two exports of the Quick Start: `~/.local/bin` on `PATH`
(Ubuntu adds it by itself only at a later login) and the lab's kubeconfig. Use the one
`make lab-up` prints, `~/.local/share/bss/lab/kubeconfig`; your own `~/.kube/config` is
not touched. The certificates come from a CA created inside the
cluster: `make lab-ca` exports it to `~/.local/share/bss/lab/ca.crt` for a browser or
`curl --cacert` ([docs/lab.md](docs/lab.md#tls)).

**Datasets.** The lab starts with an empty database. The datasets of the measurements
are not published (the dumps stay on the author's workstation); the generator rebuilds
them from a fixed seed, so the same command gives the same mix. On the load-test stack,
in a workspace from `make local-workspace NAME=<name>` (see the Quick start above):

```sh
make loadtest-up                                                   # the load-test stack
make loadtest-secret                                               # once: the load-test operators' password, outside the repository
make loadtest-seed N=10000 DAYS=35 USAGE_DAYS=7 PROCESSES=4 SEED_ARGS="--stop-after 31"   # the 10k dataset
make loadtest-dump NAME=seed10k                                    # to ~/.local/share/bss/loadtest/seed10k.dump
make lab-restore NAME=seed10k                                      # into the lab; migrated, workloads started again
```

The measured datasets were built this way and stopped after 31 simulated days; `N=100000`
builds the 100k dataset, which took about 19 hours on the workstation
([docs/loadtest.md](docs/loadtest.md#the-100k-dataset-293-finished-2026-11-10)). The
controlled runs take a regenerated dump with `DUMP=seed10k`. Experiments and benchmarks:
[docs/lab.md](docs/lab.md#experiments).

**Stop and clean up.** `make lab-stop` frees the CPU and memory and keeps everything;
`make lab-start` resumes. `make lab-down` deletes the cluster, its registry and the lab's
kubeconfig ([what stays](docs/lab.md#clean-up)).

## Checks and deploy

```bash
make lint && make test   # ruff; the full suite (pytest, one throwaway database per test); the commit hook runs the affected tests only
make check               # on demand: lint, test (ci), docs-check, web-lint, web-test, web-e2e
make verify              # = make deploy: ship to the VPS and smoke-test it there
```

VPS is a small server, bss runs next to it under
strict limits, and PostgreSQL, Caddy and backups belong to the separate **vps-infra**
project. Images are built locally and shipped (`make deploy`, `scripts/deploy.sh`);
**never build on the VPS**. Details: [docs/operations.md](docs/operations.md);
rules: [CLAUDE.md](CLAUDE.md).

## Repository layout

| Path | What |
|---|---|
| `app/` | FastAPI app: `api/` (TMF), `internal/`, `ordering/`, `billing/`, `worker/`, `repository/` |
| `alembic/versions/` | migrations; those on `master` are immutable |
| `bss_mcp/` | MCP connector service |
| `frontend/` | admin UI |
| `deploy/` | the Kubernetes lab: the k3d cluster, the Kustomize base and `local` overlay, monitoring, autoscaling, TLS and the Argo CD app-of-apps ([docs/lab.md](docs/lab.md)) |
| `loadtest/` | the dataset generator, the k6 scenarios and the benchmark and reconciliation tools ([docs/loadtest.md](docs/loadtest.md)) |
| `ops/staging-data/` | dry-run-first data-quality scripts for the deployed stand, run by the human |
| `tests/` | pytest suite, contract client, seed, doc and progress collectors |
| `spec/` | vendored TMF specs (pinned) and our internal API spec |
| `scripts/` | deploy, smoke tests, hooks, doc and progress generators |
| `docs/` | documentation ([index](docs/README.md)), decisions, generated API and DB reference |

## Documentation

- [docs/README.md](docs/README.md): reading order. Start with
  [overview.md](docs/overview.md), [domain.md](docs/domain.md),
  [billing-worker.md](docs/billing-worker.md), [ui.md](docs/ui.md).
- [docs/api/](docs/api/README.md), [docs/db/](docs/db/README.md): generated reference
  (`make docs`).
- [docs/case-study/](docs/case-study/README.md): the Kubernetes lab as a case study, and
  [docs/lab.md](docs/lab.md), its runbook. What it measured and what should come next:
  the [Architecture and Performance Review](docs/review/architecture-performance-100k.md).
- [docs/decisions/](docs/decisions/README.md): decision records by area. They bind as much
  as [CLAUDE.md](CLAUDE.md), which holds the working rules for humans and the coding agent
  (workflow, commands, rules, next steps).

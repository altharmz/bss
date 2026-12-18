# Kubernetes lab: the local k3d cluster

The Kubernetes lab runs bss on a local multi-node k3s cluster, created with k3d in Docker
(#774). The cluster is the base for the lab's later work: workloads, Argo CD, the database
operator and the measurements at 10k and 100k subscribers. The decisions behind it are in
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

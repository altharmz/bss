"""lab.py: the local Kubernetes lab on k3d - pinned tools and the cluster lifecycle (#774).

Usage: lab.py tools | up | stop | start | down | status | build | secrets | apply
              | restore NAME | dump NAME | smoke | e2e | check | netcheck | monitoring
              | monitoring-generate | monitoring-check | autoscaling | tls | ca
              | experiment NAME | bench-scale NAME | logs-on | logs-off | logs-check
              | traces-on | traces-off | traces-check

`tools` installs kubectl, k3d, kustomize, helm, kubeconform and kube-linter into
~/.local/bin (LAB_BIN overrides), each pinned to one version and verified by SHA-256
before it is installed; a wrong checksum installs nothing. No root is needed. It also
installs the schemas `check` (make lab-check, scripts/lab_checks.py, #777) validates
against, so the checks need no network.
The lifecycle commands drive the k3d cluster described by deploy/k3d/cluster.yaml. Its
kubeconfig is written to ~/.local/share/bss/lab/kubeconfig, never merged into
~/.kube/config. `up` warns when Docker has less memory than the lab's 20 GB target; it
reads the allocation only and changes no workstation setting. On a cluster created before
a port deploy/k3d/cluster.yaml names (HTTPS, #787), `up` publishes it with k3d.
The bss workloads on the cluster (build, secrets, apply, restore, smoke; #775; e2e, #776;
dump, #780)
are in scripts/lab_workloads.py; `netcheck` (make lab-netcheck, #778), the network paths and
pod security proven on the cluster, in scripts/lab_netcheck.py; `monitoring`,
`monitoring-generate` and `monitoring-check` (#779), Prometheus and Grafana, in
scripts/lab_monitoring.py; `autoscaling` (#784), KEDA and the billing workers'
ScaledObject, in scripts/lab_autoscaling.py; `tls` and `ca` (#787), cert-manager, the
in-cluster CA and its exported certificate, in scripts/lab_tls.py; `logs-on`, `logs-off`
and `logs-check` (#788), the optional logs profile (Loki and Alloy), in scripts/lab_logs.py,
which `up` also turns on with LOGS=1 on a lab Argo CD manages; `traces-on`, `traces-off` and
`traces-check` (#937), the optional traces profile (Tempo), in scripts/lab_traces.py (TRACES=1).
Decisions: docs/decisions/platform.md (K-03). Guide: docs/lab.md.
"""

import hashlib
import io
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLUSTER_CONFIG = ROOT / "deploy" / "k3d" / "cluster.yaml"
CLUSTER = "bss-lab"
REGISTRY = "k3d-bss-lab-registry"
NODES = 4  # 1 server and 3 agents (cluster.yaml)
READY_TIMEOUT = 300  # seconds; the acceptance target is 4 Ready nodes within 5 minutes

GIB = 1024**3
MEMORY_TARGET_GIB = 20
# A 20 GB WSL allocation reports about 19 GiB to Docker (the kernel keeps the rest), so the
# warning starts below 90 % of the target rather than at the target itself.
MEMORY_WARN_BELOW = int(MEMORY_TARGET_GIB * GIB * 0.9)

DATA_HOME = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
CACHE_HOME = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
KUBECONFIG = DATA_HOME / "bss" / "lab" / "kubeconfig"
DOWNLOADS = CACHE_HOME / "bss" / "lab-tools"


# RFC 6761: a name under .localhost is this machine. glibc's resolver leaves it to the DNS
# server ("hosts: files dns"); WSL's answered it until 25 December 2026, then failed with
# "Temporary failure in name resolution", and every request of the harness to
# bss.lab.localhost failed with it (#824). The harness's own lookups answer it locally.
_SYSTEM_GETADDRINFO = socket.getaddrinfo


def _getaddrinfo(host, *args, **kwargs):
    if isinstance(host, str) and (host == "localhost" or host.endswith(".localhost")):
        host = "127.0.0.1"
    return _SYSTEM_GETADDRINFO(host, *args, **kwargs)


socket.getaddrinfo = _getaddrinfo


@dataclass(frozen=True)
class Tool:
    """One pinned tool: the download, its SHA-256, and the binary inside it.

    `member` is the binary's path inside a .tar.gz download, or None when the download is
    the binary itself."""

    name: str
    version: str
    url: str
    sha256: str
    member: str | None = None


# linux/amd64 only (the lab runs in WSL2 or on a Linux workstation). The checksums are the
# upstream published ones (kube-linter: the digest in its Sigstore bundle).
TOOLS = (
    Tool(
        "kubectl",
        "v1.37.4",
        "https://dl.k8s.io/release/v1.37.4/bin/linux/amd64/kubectl",
        "dbb78632a3ce9f64c5dbe98bf4200d3063ef67f806745cdf95caf0e1497f4ca8",
    ),
    Tool(
        "k3d",
        "v5.9.0",
        "https://github.com/k3d-io/k3d/releases/download/v5.9.0/k3d-linux-amd64",
        "06d8f25bc3a971c4eb29e0ff08429b180402db0f4dec838c9eac427e296800a0",
    ),
    Tool(
        "kustomize",
        "v5.8.3",
        "https://github.com/kubernetes-sigs/kustomize/releases/download/"
        "kustomize%2Fv5.8.3/kustomize_v5.8.3_linux_amd64.tar.gz",
        "cb9e31198d3f63b44848bd0afc4c8efc56e6cfef9c93a4a39a211940e6decd61",
        "kustomize",
    ),
    Tool(
        "helm",
        "v4.3.3",
        "https://get.helm.sh/helm-v4.3.3-linux-amd64.tar.gz",
        "6cdf79e68da335e67f615c89c9ff090ff4733dbfef5ee8fd5f93ffbdd7460656",
        "linux-amd64/helm",
    ),
    Tool(
        "kubeconform",
        "v0.8.0",
        "https://github.com/yannh/kubeconform/releases/download/v0.8.0/"
        "kubeconform-linux-amd64.tar.gz",
        "9bc2bffbf71f261128533edaf912153948b7ff238f9a531ae6d34466ec287883",
        "kubeconform",
    ),
    Tool(
        "kube-linter",
        "v0.8.3",
        "https://github.com/stackrox/kube-linter/releases/download/v0.8.3/kube-linter-linux",
        "618d299a3e2839c8ca9d86fce0db617be0fba41f0fecbbbfb7fbf1c04299fae1",
    ),
)


class LabError(Exception):
    pass


def bin_dir():
    return Path(os.environ.get("LAB_BIN") or Path.home() / ".local" / "bin")


# --- tools ---------------------------------------------------------------------------


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def fetch(tool, downloads):
    """The verified download of `tool`: from the cache when its checksum still matches,
    otherwise from `tool.url`. A wrong checksum raises and leaves nothing cached."""
    cached = downloads / f"{tool.name}-{tool.version}-{tool.sha256[:12]}"
    if cached.is_file() and sha256(cached.read_bytes()) == tool.sha256:
        return cached.read_bytes()
    if not tool.url.startswith(("https://", "file://")):
        raise LabError(f"{tool.name}: refusing a non-HTTPS download URL")
    data = download(tool)
    actual = sha256(data)
    if actual != tool.sha256:
        raise LabError(
            f"{tool.name} {tool.version}: checksum mismatch "
            f"(expected {tool.sha256}, got {actual}); nothing installed"
        )
    downloads.mkdir(parents=True, exist_ok=True)
    cached.write_bytes(data)
    return data


# A plain client name: charts.jetstack.io answers Python's default one with 403 (#787).
USER_AGENT = "bss-lab-tools"


def request(url):
    """A GET of `url` with the lab's client name."""
    return urllib.request.Request(url, headers={"User-Agent": USER_AGENT})  # noqa: S310


def download(tool, attempts=3):
    """The bytes at `tool.url`, retried on network errors (never on a checksum mismatch)."""
    print(f"lab-tools: downloading {tool.name} {tool.version}")
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(request(tool.url), timeout=120) as response:  # noqa: S310 - https or file
                return response.read()
        except OSError as error:  # URLError, timeouts and TLS errors are OSErrors
            if attempt == attempts:
                raise LabError(f"{tool.name}: download failed: {error}") from None
            time.sleep(2 * attempt)
    raise AssertionError("unreachable")


def binary(tool, data):
    """The executable inside a verified download."""
    if tool.member is None:
        return data
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        try:
            member = archive.getmember(tool.member)
        except KeyError:
            raise LabError(f"{tool.name}: {tool.member} is not in the download") from None
        if not member.isfile():
            raise LabError(f"{tool.name}: {tool.member} is not a regular file")
        return archive.extractfile(member).read()


def install(tools, target, downloads):
    """Verify every download first, then install the binaries: one bad checksum installs
    no tool at all."""
    binaries = [(tool, binary(tool, fetch(tool, downloads))) for tool in tools]
    target.mkdir(parents=True, exist_ok=True)
    for tool, content in binaries:
        final = target / tool.name
        with tempfile.NamedTemporaryFile(dir=target, prefix=f".{tool.name}.", delete=False) as f:
            f.write(content)
        Path(f.name).chmod(0o755)
        os.replace(f.name, final)
        print(f"lab-tools: {tool.name} {tool.version} -> {final}")


def cmd_tools():
    machine = platform.machine().lower()
    if platform.system() != "Linux" or machine not in ("x86_64", "amd64"):
        raise LabError(
            f"lab-tools supports linux/amd64 only (this is {platform.system()}/{machine})"
        )
    target = bin_dir()
    install(TOOLS, target, DOWNLOADS)
    import lab_checks  # noqa: PLC0415 - it imports this module

    lab_checks.install_schemas()  # make lab-check runs offline from these (#777)
    if str(target) not in os.environ.get("PATH", "").split(os.pathsep):
        print(f"lab-tools: add {target} to PATH to use the tools outside make")
    return 0


# --- memory --------------------------------------------------------------------------


def parse_mem_total(text):
    """Docker's MemTotal (`docker info --format '{{.MemTotal}}'`) in bytes, or None."""
    value = text.strip()
    return int(value) if value.isdigit() and int(value) > 0 else None


def memory_warning(total):
    """The warning for Docker's memory `total` in bytes, or None when it meets the target."""
    if total is None:
        return (
            f"lab-up: warning: could not read Docker's memory; the lab targets "
            f"{MEMORY_TARGET_GIB} GB (docs/lab.md)"
        )
    if total < MEMORY_WARN_BELOW:
        return (
            f"lab-up: warning: Docker has {total / GIB:.1f} GiB of memory, below the lab's "
            f"{MEMORY_TARGET_GIB} GB target. The lab may run out of memory at 100k; raise "
            f"the WSL allocation yourself (docs/lab.md). Nothing was changed."
        )
    return None


def docker_memory():
    result = run(["docker", "info", "--format", "{{.MemTotal}}"], check=False, capture=True)
    return parse_mem_total(result.stdout) if result.returncode == 0 else None


# --- inotify -------------------------------------------------------------------------

INOTIFY = Path("/proc/sys/fs/inotify/max_user_instances")
# Every node runs as the host's root and they share its instances: the lab at rest holds
# about 112 of the kernel's default 128 (two per pod, about ten per node).
INOTIFY_WARN_BELOW = 256


def inotify_warning(limit):
    """The warning for a host with `limit` inotify instances per user (None: unknown), or
    None when the lab has room. Out of them, a stopped node does not start again: its
    kubelet fails (#825)."""
    if limit is None or limit >= INOTIFY_WARN_BELOW:
        return None
    return (
        f"lab-up: warning: fs.inotify.max_user_instances is {limit}, about what the lab "
        f"holds at rest; a node may fail to start (make lab-experiment NAME=node-stop). "
        f"Raise it yourself (docs/lab.md, Troubleshooting). Nothing was changed."
    )


def inotify_instances():
    try:
        return int(INOTIFY.read_text())
    except (OSError, ValueError):
        return None


# --- lifecycle -----------------------------------------------------------------------


def run(args, check=True, capture=False, env=None):
    return subprocess.run(  # noqa: S603 - fixed tool names and arguments
        args, check=check, capture_output=capture, text=True, env=env
    )


def tool(name):
    """The lab's copy of a tool, or the one on PATH."""
    own = bin_dir() / name
    if own.is_file() and os.access(own, os.X_OK):
        return str(own)
    found = shutil.which(name)
    if not found:
        raise LabError(f"{name} is not installed: run make lab-tools")
    return found


def require_docker():
    if (
        shutil.which("docker") is None
        or run(["docker", "info"], check=False, capture=True).returncode
    ):
        raise LabError("Docker is not running: the lab needs a working docker (docs/lab.md)")


def cluster_state():
    """None when the cluster does not exist, else (running servers, running agents)."""
    listed = run([tool("k3d"), "cluster", "list", "-o", "json"], capture=True).stdout
    for cluster in json.loads(listed or "[]"):
        if cluster.get("name") == CLUSTER:
            return cluster.get("serversRunning", 0), cluster.get("agentsRunning", 0)
    return None


def registry_exists():
    listed = run([tool("k3d"), "registry", "list", "-o", "json"], capture=True).stdout
    return any(entry.get("name") == REGISTRY for entry in json.loads(listed or "[]"))


def write_kubeconfig():
    KUBECONFIG.parent.mkdir(parents=True, exist_ok=True)
    config = run([tool("k3d"), "kubeconfig", "get", CLUSTER], capture=True).stdout
    with tempfile.NamedTemporaryFile("w", dir=KUBECONFIG.parent, delete=False) as f:
        f.write(config)
    Path(f.name).chmod(0o600)
    os.replace(f.name, KUBECONFIG)


def kubectl(*args, capture=True, check=True):
    return run(
        [tool("kubectl"), "--kubeconfig", str(KUBECONFIG), *args], check=check, capture=capture
    )


def ready_nodes(listing):
    """The names of the Ready nodes in a `kubectl get nodes -o json` listing."""
    ready = []
    for node in json.loads(listing).get("items", []):
        conditions = node.get("status", {}).get("conditions", [])
        if any(c.get("type") == "Ready" and c.get("status") == "True" for c in conditions):
            ready.append(node["metadata"]["name"])
    return ready


def wait_ready(started):
    while True:
        result = kubectl("get", "nodes", "-o", "json", check=False)
        count = len(ready_nodes(result.stdout)) if result.returncode == 0 else 0
        elapsed = time.monotonic() - started
        if count >= NODES:
            print(f"lab: {count}/{NODES} nodes Ready after {elapsed:.0f} s")
            return
        if elapsed > READY_TIMEOUT:
            raise LabError(
                f"only {count}/{NODES} nodes Ready after {READY_TIMEOUT} s (make lab-status)"
            )
        time.sleep(3)


# The images k3d itself runs beside the nodes (its version's own tags, pinned with k3d).
K3D_IMAGES = ("ghcr.io/k3d-io/k3d-proxy:5.9.0", "ghcr.io/k3d-io/k3d-tools:5.9.0")


def config_images(text):
    """The images deploy/k3d/cluster.yaml names (the k3s nodes and the registry)."""
    return re.findall(r"^\s*image:\s*(\S+)\s*$", text, re.M)


def pull_images(attempts=5):
    """Pull every lab image before k3d needs it, retrying a flaky registry connection:
    k3d gives up on the first failed pull and rolls the whole cluster back."""
    for image in (*config_images(CLUSTER_CONFIG.read_text()), *K3D_IMAGES):
        if run(["docker", "image", "inspect", image], check=False, capture=True).returncode == 0:
            continue
        for attempt in range(1, attempts + 1):
            print(f"lab-up: pulling {image}")
            if run(["docker", "pull", "--quiet", image], check=False, capture=True).returncode == 0:
                break
            if attempt == attempts:
                raise LabError(f"could not pull {image} after {attempts} attempts")
            time.sleep(5 * attempt)


LOAD_BALANCER = f"k3d-{CLUSTER}-serverlb"
# A port of the load balancer in deploy/k3d/cluster.yaml: `- port: HOST:HOSTPORT:PORT`
# with the node filter `loadbalancer`.
LB_PORT = re.compile(r"^  - port: (\S+):(\d+):(\d+)\n    nodeFilters:\n      - loadbalancer$", re.M)


def config_ports(text):
    """The load balancer's ports deploy/k3d/cluster.yaml names: (host, host port, port)."""
    return LB_PORT.findall(text)


def missing_ports(ports, bindings):
    """The `ports` (config_ports) the load balancer does not publish; `bindings`: its
    container's HostConfig.PortBindings."""
    return [
        (host, host_port, port)
        for host, host_port, port in ports
        if {"HostIp": host, "HostPort": host_port} not in (bindings.get(f"{port}/tcp") or [])
    ]


def add_missing_ports():
    """Publish the ports a cluster created before them lacks (HTTPS since #787): k3d
    replaces the load balancer, the nodes and their data stay."""
    inspected = run(
        ["docker", "inspect", "-f", "{{json .HostConfig.PortBindings}}", LOAD_BALANCER],
        capture=True,
    ).stdout
    for host, host_port, port in missing_ports(
        config_ports(CLUSTER_CONFIG.read_text()), json.loads(inspected or "{}") or {}
    ):
        print(f"lab-up: publishing {host}:{host_port} -> {port} on the load balancer")
        run(
            [
                tool("k3d"), "cluster", "edit", CLUSTER,
                "--port-add", f"{host}:{host_port}:{port}@loadbalancer",
            ]
        )  # fmt: skip


# k3d's own closing hint after `cluster create` (`You can now use it like this:`, then
# `export KUBECONFIG=$(k3d kubeconfig write bss-lab)` and `kubectl cluster-info`): it
# names another kubeconfig than the lab's, so lab-up drops it and prints its own (#832).
K3D_HINT = re.compile(
    r"You can now use it like this:|^export KUBECONFIG=\$\(|^kubectl cluster-info$"
)


def without_k3d_hint(lines):
    """`lines` without k3d's kubeconfig hint."""
    return (line for line in lines if not K3D_HINT.search(line.rstrip("\n")))


def create_cluster(args):
    """Run `k3d cluster create` (`args`), streaming its output without its hint."""
    with subprocess.Popen(  # noqa: S603 - fixed tool names and arguments
        args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    ) as process:
        for line in without_k3d_hint(process.stdout):
            sys.stdout.write(line)
            sys.stdout.flush()
    if process.returncode:
        raise subprocess.CalledProcessError(process.returncode, args)


def cmd_up():
    require_docker()
    for warning in (memory_warning(docker_memory()), inotify_warning(inotify_instances())):
        if warning:
            print(warning, file=sys.stderr)
    started = time.monotonic()
    state = cluster_state()
    if state is None:
        pull_images()
        create_cluster([tool("k3d"), "cluster", "create", "--config", str(CLUSTER_CONFIG)])
    elif state != (1, NODES - 1):
        print(f"lab-up: {CLUSTER} exists but is stopped; starting it")
        start_cluster()
    else:
        print(f"lab-up: {CLUSTER} is already running")
    add_missing_ports()
    write_kubeconfig()
    wait_ready(started)
    print(f"lab-up: export KUBECONFIG={KUBECONFIG}")
    if (os.environ.get("LOGS") or "").strip():
        import lab_logs  # noqa: PLC0415 - it imports this module

        lab_logs.after_up()
    if (os.environ.get("TRACES") or "").strip():
        import lab_traces  # noqa: PLC0415 - it imports this module

        lab_traces.after_up()
    return 0


def start_cluster():
    if registry_exists():
        run(["docker", "start", REGISTRY], capture=True)
    run([tool("k3d"), "cluster", "start", CLUSTER])


def cmd_stop():
    require_docker()
    if cluster_state() is None:
        print(f"lab-stop: no {CLUSTER} cluster")
        return 0
    run([tool("k3d"), "cluster", "stop", CLUSTER])
    if registry_exists():
        run(["docker", "stop", REGISTRY], capture=True)
    print("lab-stop: cluster and registry stopped (make lab-start resumes)")
    return 0


def cmd_start():
    require_docker()
    if cluster_state() is None:
        raise LabError(f"no {CLUSTER} cluster: run make lab-up")
    started = time.monotonic()
    start_cluster()
    write_kubeconfig()
    wait_ready(started)
    return 0


def cmd_down():
    require_docker()
    if cluster_state() is not None:
        run([tool("k3d"), "cluster", "delete", CLUSTER])
    if registry_exists():
        run([tool("k3d"), "registry", "delete", REGISTRY])
    # k3d keeps a network it did not create itself, such as one left by a failed create.
    network = f"k3d-{CLUSTER}"
    if run(["docker", "network", "inspect", network], check=False, capture=True).returncode == 0:
        run(["docker", "network", "rm", network], capture=True)
    KUBECONFIG.unlink(missing_ok=True)
    print("lab-down: cluster and registry removed")
    return 0


def cmd_status():
    require_docker()
    state = cluster_state()
    if state is None:
        print(f"lab-status: no {CLUSTER} cluster (make lab-up)")
        return 0
    servers, agents = state
    print(f"lab-status: {CLUSTER}: {servers}/1 servers and {agents}/{NODES - 1} agents running")
    print(f"lab-status: registry {REGISTRY}: {'present' if registry_exists() else 'missing'}")
    if servers:
        write_kubeconfig()
        kubectl("get", "nodes", "-o", "wide", capture=False, check=False)
        print(f"lab-status: export KUBECONFIG={KUBECONFIG}")
    return 0


def workloads(name):
    """A command of scripts/lab_workloads.py, imported only when it runs."""

    def command(*args):
        import lab_workloads  # noqa: PLC0415 - it imports this module

        return getattr(lab_workloads, f"cmd_{name}")(*args)

    return command


def checks():
    """make lab-check: scripts/lab_checks.py, imported only when it runs (#777)."""
    import lab_checks  # noqa: PLC0415 - it imports this module

    return lab_checks.cmd_check()


def monitoring(name):
    """make lab-monitoring, lab-monitoring-generate and lab-monitoring-check:
    scripts/lab_monitoring.py, imported only when it runs (#779)."""

    def command():
        import lab_monitoring  # noqa: PLC0415 - it imports this module

        return getattr(lab_monitoring, f"cmd_{name}")()

    return command


def autoscaling():
    """make lab-autoscaling: scripts/lab_autoscaling.py, imported only when it runs (#784)."""
    import lab_autoscaling  # noqa: PLC0415 - it imports this module

    return lab_autoscaling.cmd_install()


def tls(name):
    """make lab-tls and make lab-ca: scripts/lab_tls.py, imported only when it runs (#787)."""

    def command():
        import lab_tls  # noqa: PLC0415 - it imports this module

        return getattr(lab_tls, f"cmd_{name}")()

    return command


def logs(name):
    """make lab-logs-on, lab-logs-off and lab-logs-check: scripts/lab_logs.py, imported only
    when it runs (#788)."""

    def command():
        import lab_logs  # noqa: PLC0415 - it imports this module

        return getattr(lab_logs, f"cmd_{name}")()

    return command


def traces(name):
    """make lab-traces-on, lab-traces-off and lab-traces-check: scripts/lab_traces.py,
    imported only when it runs (#937)."""

    def command():
        import lab_traces  # noqa: PLC0415 - it imports this module

        return getattr(lab_traces, f"cmd_{name}")()

    return command


def experiment(name):
    """make lab-experiment: scripts/lab_experiment.py, imported only when it runs (#780)."""
    import lab_experiment  # noqa: PLC0415 - it imports this module

    return lab_experiment.cmd_experiment(name)


def suite():
    """make lab-experiments: scripts/lab_suite.py, imported only when it runs (#790). Not
    paused around: each experiment's make lab-bench-prepare pins and pauses Argo CD."""
    import lab_suite  # noqa: PLC0415 - it imports this module

    return lab_suite.cmd_suite()


def bench_api():
    """make lab-bench-api: scripts/lab_bench_api.py, imported only when it runs (#791). Not
    paused around: each run's make lab-bench-prepare pins and pauses Argo CD."""
    import lab_bench_api  # noqa: PLC0415 - it imports this module

    return lab_bench_api.cmd_bench_api()


def bench_scale(name):
    """make lab-bench-scale: scripts/lab_bench_scale.py, imported only when it runs (#862).
    Not paused around: each count's make lab-bench-prepare pins and pauses Argo CD."""
    import lab_bench_scale  # noqa: PLC0415 - it imports this module

    return lab_bench_scale.cmd_bench_scale(name)


def gitops():
    """make lab-gitops: scripts/lab_gitops.py, imported only when it runs (#785)."""
    import lab_gitops  # noqa: PLC0415 - it imports this module

    return lab_gitops.cmd_install()


def gitops_paused(name, command):
    """`command` with Argo CD's automated sync paused while it runs, on a lab Argo CD
    manages (#785): make lab-restore and lab-experiment change what git describes."""

    def run(*args):
        import lab_gitops  # noqa: PLC0415 - it imports this module

        with lab_gitops.paused(f"lab-{name}"):
            return command(*args)

    return run


def bench(name):
    """make lab-bench-prepare and lab-bench-release: scripts/lab_bench.py, imported only
    when it runs (#786). Not paused around: they pin and pause Argo CD themselves."""

    def command():
        import lab_bench  # noqa: PLC0415 - it imports this module

        return getattr(lab_bench, f"cmd_{name}")()

    return command


def netcheck():
    """make lab-netcheck: scripts/lab_netcheck.py, imported only when it runs (#778)."""
    import lab_netcheck  # noqa: PLC0415 - it imports this module

    return lab_netcheck.cmd_netcheck()


COMMANDS = {
    "tools": cmd_tools,
    "up": cmd_up,
    "stop": cmd_stop,
    "start": cmd_start,
    "down": cmd_down,
    "status": cmd_status,
    "build": workloads("build"),
    "secrets": workloads("secrets"),
    "apply": workloads("apply"),
    "restore": gitops_paused("restore", workloads("restore")),
    "dump": workloads("dump"),
    "smoke": workloads("smoke"),
    "e2e": workloads("e2e"),
    "check": checks,
    "netcheck": netcheck,
    "monitoring": monitoring("install"),
    "monitoring-generate": monitoring("generate"),
    "monitoring-check": monitoring("check"),
    "autoscaling": autoscaling,
    "tls": tls("install"),
    "ca": tls("ca"),
    "experiment": gitops_paused("experiment", experiment),
    "experiments": suite,
    "gitops": gitops,
    "bench-prepare": bench("prepare"),
    "bench-release": bench("release"),
    "bench-api": bench_api,
    "bench-scale": bench_scale,
    "logs-on": logs("on"),
    "logs-off": logs("off"),
    "logs-check": logs("check"),
    "traces-on": traces("on"),
    "traces-off": traces("off"),
    "traces-check": traces("check"),
}
ARGUMENTS = {
    "restore": "NAME",
    "dump": "NAME",
    "experiment": "NAME",
    "bench-scale": "NAME",
}  # commands that take one argument


def usage():
    return " | ".join(
        f"{name} {ARGUMENTS[name]}" if name in ARGUMENTS else name for name in COMMANDS
    )


def main(argv):
    if len(argv) < 2 or argv[1] not in COMMANDS or len(argv) != 2 + (argv[1] in ARGUMENTS):
        print(f"usage: lab.py {usage()}", file=sys.stderr)
        return 2
    try:
        return COMMANDS[argv[1]](*argv[2:])
    except LabError as error:
        print(f"lab-{argv[1]}: {error}", file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as error:
        print(f"lab-{argv[1]}: {error.cmd[0]} failed (exit {error.returncode})", file=sys.stderr)
        return 1


if __name__ == "__main__":
    # lab_workloads imports this module as `lab`: one module, so its LabError is caught above
    sys.modules.setdefault("lab", sys.modules[__name__])
    sys.exit(main(sys.argv))

"""lab_workloads.py: bss on the k3d lab - image, secrets, install, restore and smoke (#775).

Commands, run through scripts/lab.py (make lab-build, lab-secrets, lab-apply,
lab-restore, lab-smoke):

- build: builds the runtime image from this clone, pushes it to the lab registry and
  records its digest outside the repository (~/.local/share/bss/lab/image.json).
- secrets: creates the lab's Secrets in the cluster only, with random values of at least
  32 characters; existing ones are kept, so the database keeps its password.
- apply: installs the pinned CloudNativePG operator, then the `local` overlay with the
  recorded digest (never written to git): the database, the migration Job, then api,
  worker and mcp; prints the time until everything is Ready.
- restore NAME: replaces the lab database with ~/.local/share/bss/loadtest/<NAME>.dump,
  then migrates it and starts the workloads again.
- smoke: scripts/smoke.sh and the MCP smoke (as make mcp-smoke runs it) against the lab,
  through port-forwards until the ingress of #776.

Decisions: docs/decisions/platform.md (K-04 to K-08, K-12). Guide: docs/lab.md.
"""

import json
import os
import re
import secrets
import socket
import subprocess
import time
from contextlib import contextmanager
from datetime import UTC, datetime

import lab
import lab_manifests as manifests

NAMESPACE = "bss"
PUSH_REGISTRY = "localhost:5050"  # the lab registry from the workstation
IMAGE_STATE = lab.DATA_HOME / "bss" / "lab" / "image.json"
LOCAL_IMAGE = "k3d-bss-lab-registry:5000/bss"  # what the overlay names (deploy/k8s/overlays/local)
DUMPS = lab.DATA_HOME / "bss" / "loadtest"  # make loadtest-dump's directory
WORKLOADS = ("api", "worker", "mcp")
# Port-forwards of lab-smoke; MCP_PUBLIC_URL (deploy/k8s/base/config.yaml) names the mcp one
API_PORT = 8481
MCP_PORT = 8482

# The CloudNativePG operator: the upstream release manifest, verified by its published
# SHA-256, with its image pinned by digest (public-repository rules).
CNPG = lab.Tool(
    "cloudnative-pg",
    "1.31.0",
    "https://github.com/cloudnative-pg/cloudnative-pg/releases/download/v1.31.0/cnpg-1.31.0.yaml",
    "8c21ba315125dc9b32f7c7e91dd25afd417b13865d5d4b1fd924b3387a404520",
)
CNPG_IMAGE = "ghcr.io/cloudnative-pg/cloudnative-pg:1.31.0"
CNPG_DIGEST = "sha256:6ed63fb1eabc68487e1abdc5ca70973ccb8caced885f887a8953f0260ca9293e"

# The Secrets the manifests reference by name (K-12). Every generated value is URL-safe:
# the database password is part of DATABASE_URL.
APP_SECRETS = ("BSS_SERVICE_SECRET", "BSS_SMOKE_SECRET", "BSS_METRICS_TOKEN")
SECRET_BYTES = 32  # token_urlsafe(32) is 43 characters; the app needs at least 32


def generate_secrets():
    """{Secret name: (type, data)} with fresh random values."""
    return {
        "bss-db-credentials": (
            "kubernetes.io/basic-auth",
            {"username": "bss", "password": secrets.token_urlsafe(SECRET_BYTES)},
        ),
        "bss-app-secrets": (
            "Opaque",
            {name: secrets.token_urlsafe(SECRET_BYTES) for name in APP_SECRETS},
        ),
    }


def secret_manifest(name, kind, data):
    return {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {
            "name": name,
            "namespace": NAMESPACE,
            "labels": {"app.kubernetes.io/part-of": "bss"},
        },
        "type": kind,
        "stringData": data,
    }


# --- kubectl ---------------------------------------------------------------------------


def kubectl(*args, check=True, capture=True, stdin=None, text_input=None, env=None):
    """kubectl on the lab's kubeconfig. Input goes through stdin, never the command line."""
    return subprocess.run(  # noqa: S603 - the lab's kubectl and fixed arguments
        [lab.tool("kubectl"), "--kubeconfig", str(lab.KUBECONFIG), *args],
        check=check,
        capture_output=capture,
        text=stdin is None,
        stdin=stdin,
        input=text_input,
        env=env,
    )


def apply(items, attempts=1):
    """Apply manifests (dicts) as one List through stdin; retried while a freshly started
    operator's webhook is not answering yet."""
    payload = json.dumps({"apiVersion": "v1", "kind": "List", "items": items})
    for attempt in range(1, attempts + 1):
        result = kubectl("apply", "-f", "-", text_input=payload, check=False)
        if result.returncode == 0:
            print(result.stdout, end="")
            return
        if attempt == attempts:
            raise lab.LabError(f"kubectl apply failed: {result.stderr.strip()}")
        time.sleep(5)


def require_cluster():
    lab.require_docker()
    state = lab.cluster_state()
    if state is None or state[0] == 0:
        raise lab.LabError("the lab is not running: make lab-up")
    lab.write_kubeconfig()


def exists(kind, name):
    return kubectl("-n", NAMESPACE, "get", kind, name, check=False).returncode == 0


# --- build -----------------------------------------------------------------------------


def git(*args):
    return subprocess.run(  # noqa: S603 - fixed git arguments
        ["git", "-C", str(lab.ROOT), *args],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def repo_digest(repo_digests, repository):
    """The digest of `repository` in `docker image inspect`'s RepoDigests."""
    for entry in repo_digests:
        name, _, digest = entry.partition("@")
        if name == repository and re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            return digest
    raise lab.LabError(f"no digest for {repository} after the push")


def cmd_build():
    require_cluster()
    revision = git("rev-parse", "HEAD")
    dirty = bool(git("status", "--porcelain"))
    repository = f"{PUSH_REGISTRY}/bss"
    tag = f"{repository}:{revision[:12]}{'-dirty' if dirty else ''}"
    lab.run(["docker", "build", "--target", "runtime", "-t", tag, str(lab.ROOT)])
    lab.run(["docker", "push", "--quiet", tag])
    listed = lab.run(
        ["docker", "image", "inspect", "--format", "{{json .RepoDigests}}", tag], capture=True
    ).stdout
    digest = repo_digest(json.loads(listed), repository)
    state = {
        "image": f"{LOCAL_IMAGE}@{digest}",
        "digest": digest,
        "revision": revision,
        "dirty": dirty,
        "built": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    IMAGE_STATE.parent.mkdir(parents=True, exist_ok=True)
    IMAGE_STATE.write_text(json.dumps(state, indent=2) + "\n")
    print(f"lab-build: {tag} pushed; digest {digest}")
    return 0


def built_image():
    try:
        return json.loads(IMAGE_STATE.read_text())["image"]
    except (OSError, ValueError, KeyError):
        raise lab.LabError("no lab image recorded: run make lab-build") from None


# --- secrets ---------------------------------------------------------------------------


def cmd_secrets():
    require_cluster()
    kubectl("apply", "-f", str(manifests.BASE / "namespace.yaml"), capture=False)
    for name, (kind, data) in generate_secrets().items():
        if exists("secret", name):
            print(f"lab-secrets: {name} exists, kept")
            continue
        apply([secret_manifest(name, kind, data)])
        print(f"lab-secrets: {name} created in the cluster ({len(data)} keys)")
    return 0


# --- apply -----------------------------------------------------------------------------


def operator_manifest():
    """The verified CloudNativePG release manifest with its image pinned by digest."""
    text = lab.fetch(CNPG, lab.DOWNLOADS).decode()
    if CNPG_IMAGE not in text:
        raise lab.LabError(f"{CNPG_IMAGE} is not in the CloudNativePG manifest")
    return text.replace(CNPG_IMAGE, f"{CNPG_IMAGE}@{CNPG_DIGEST}")


def install_operator():
    print(f"lab-apply: CloudNativePG {CNPG.version}")
    kubectl(
        "apply",
        "--server-side",
        "--force-conflicts",
        "-f",
        "-",
        text_input=operator_manifest(),
    )
    kubectl(
        "-n",
        "cnpg-system",
        "rollout",
        "status",
        "deployment/cnpg-controller-manager",
        "--timeout=300s",
        capture=False,
    )


def phases(docs):
    """The rendered manifests in install order: everything but the workloads (the database
    first among them), the migration Job, then the Deployments."""
    jobs = [d for d in docs if d["kind"] == "Job"]
    deployments = [d for d in docs if d["kind"] == "Deployment"]
    rest = [d for d in docs if d["kind"] not in ("Job", "Deployment")]
    return rest, jobs, deployments


def rendered(image):
    docs = manifests.render(manifests.LOCAL, lab.tool("kustomize"))
    return manifests.set_image(docs, LOCAL_IMAGE, image)


def require_secrets():
    missing = [name for name in generate_secrets() if not exists("secret", name)]
    if missing:
        raise lab.LabError(f"missing Secrets {', '.join(missing)}: run make lab-secrets")


def migrate(jobs):
    """Replace the migration Job (its pod template is immutable) and wait for it."""
    for job in jobs:
        name = job["metadata"]["name"]
        kubectl("-n", NAMESPACE, "delete", "job", name, "--ignore-not-found", "--wait")
        apply([job])
        deadline = time.monotonic() + job["spec"].get("activeDeadlineSeconds", 900) + 60
        while time.monotonic() < deadline:
            status = json.loads(kubectl("-n", NAMESPACE, "get", "job", name, "-o", "json").stdout)
            if status.get("status", {}).get("succeeded"):
                print(f"lab-apply: job/{name} Completed")
                break
            if status.get("status", {}).get("failed"):
                kubectl(
                    "-n", NAMESPACE, "logs", f"job/{name}", "--tail=50", capture=False, check=False
                )
                raise lab.LabError(f"job/{name} failed (logs above)")
            time.sleep(3)
        else:
            raise lab.LabError(f"job/{name} did not finish in time")


def start_workloads(deployments):
    apply(deployments)
    for deployment in deployments:
        kubectl(
            "-n",
            NAMESPACE,
            "rollout",
            "status",
            f"deployment/{deployment['metadata']['name']}",
            "--timeout=600s",
            capture=False,
        )


def cmd_apply():
    started = time.monotonic()
    require_cluster()
    image = built_image()
    install_operator()
    rest, jobs, deployments = phases(rendered(image))
    require_secrets()
    apply(rest, attempts=12)
    kubectl(
        "-n",
        NAMESPACE,
        "wait",
        "--for=condition=Ready",
        "cluster/bss-db",
        "--timeout=600s",
        capture=False,
    )
    migrate(jobs)
    start_workloads(deployments)
    print(f"lab-apply: {image} Ready after {time.monotonic() - started:.0f} s")
    return 0


# --- restore ---------------------------------------------------------------------------

# Run in the database pod as postgres. The dump is streamed into the data volume (outside
# PGDATA), the database recreated empty and owned by bss, the dump's extensions created by
# the superuser, and everything else restored as bss, so the app owns its tables as it
# does under Docker Compose.
RESTORE_SCRIPT = r"""
set -euo pipefail
d=/var/lib/postgresql/data
trap 'rm -f "$d/restore.dump" "$d/restore.all" "$d/restore.list"' EXIT
cat > "$d/restore.dump"
dropdb --force --if-exists bss
createdb --owner=bss bss
pg_restore -l "$d/restore.dump" > "$d/restore.all"
extension='s/^[0-9]*; [0-9]* [0-9]* EXTENSION - \([A-Za-z0-9_]*\).*$/\1/p'
for ext in $(sed -n "$extension" "$d/restore.all"); do
  psql -X -q -v ON_ERROR_STOP=1 -d bss -c "CREATE EXTENSION IF NOT EXISTS \"$ext\""
done
grep -v ' EXTENSION ' "$d/restore.all" > "$d/restore.list"
pg_restore -L "$d/restore.list" --no-owner --no-privileges --role=bss --exit-on-error -j 2 \
  -d bss "$d/restore.dump"
psql -X -q -d bss -c ANALYZE
"""
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def dump_path(name):
    if not name or not NAME.fullmatch(name):
        raise lab.LabError("NAME=<dump name> is required (letters, digits, . _ -)")
    path = DUMPS / f"{name}.dump"
    if not path.is_file() or not path.stat().st_size:
        raise lab.LabError(f"no {path} (make loadtest-dump writes one)")
    return path


def cmd_restore(name):
    dump = dump_path(name)
    started = time.monotonic()
    require_cluster()
    image = built_image()
    _, jobs, deployments = phases(rendered(image))
    kubectl("-n", NAMESPACE, "scale", "deployment/api", "deployment/worker", "--replicas=0")
    kubectl(
        "-n",
        NAMESPACE,
        "wait",
        "--for=delete",
        "pod",
        "-l",
        "app.kubernetes.io/component in (api,worker)",
        "--timeout=120s",
        check=False,
    )
    primary = kubectl(
        "-n", NAMESPACE, "get", "cluster", "bss-db", "-o", "jsonpath={.status.currentPrimary}"
    ).stdout.strip()
    if not primary:
        raise lab.LabError("the database has no primary: make lab-apply")
    print(f"lab-restore: restoring {dump.name} into {primary}")
    with dump.open("rb") as stream:
        kubectl(
            "-n",
            NAMESPACE,
            "exec",
            "-i",
            primary,
            "-c",
            "postgres",
            "--",
            "bash",
            "-c",
            RESTORE_SCRIPT,
            stdin=stream,
            capture=False,
        )
    migrate(jobs)
    start_workloads(deployments)
    print(f"lab-restore: {name} restored and served after {time.monotonic() - started:.0f} s")
    return 0


# --- smoke -----------------------------------------------------------------------------


@contextmanager
def port_forward(service, port):
    """kubectl port-forward of service:8080 to 127.0.0.1:port while the block runs."""
    process = subprocess.Popen(  # noqa: S603 - the lab's kubectl and fixed arguments
        [
            lab.tool("kubectl"),
            "--kubeconfig",
            str(lab.KUBECONFIG),
            "-n",
            NAMESPACE,
            "port-forward",
            "--address",
            "127.0.0.1",
            f"service/{service}",
            f"{port}:8080",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=1).close()
                break
            except OSError:
                if process.poll() is not None or time.monotonic() > deadline:
                    error = process.stderr.read().decode() if process.poll() is not None else ""
                    raise lab.LabError(
                        f"port-forward to {service} failed {error}".strip()
                    ) from None
                time.sleep(0.5)
        yield f"http://127.0.0.1:{port}"
    finally:
        process.terminate()
        process.wait(timeout=10)


def script(*args, env=None):
    subprocess.run(  # noqa: S603 - repository scripts with fixed arguments
        [*args], check=True, cwd=lab.ROOT, env={**os.environ, **(env or {})}
    )


def in_pod(workload, *args, text_input=None, check=True):
    return kubectl(
        "-n",
        NAMESPACE,
        "exec",
        "-i",
        f"deployment/{workload}",
        "--",
        *args,
        text_input=text_input,
        check=check,
    )


def prepaid_smoke(mcp):
    """The prepaid tools with a throwaway write token, revoked afterwards (make mcp-smoke)."""
    created = in_pod(
        "mcp",
        "python",
        "-m",
        "bss_mcp.tokens",
        "create",
        f"smoke-{os.getpid()}",
        "--scope",
        "write",
    )
    token = created.stdout.splitlines()[0] if created.stdout else ""
    found = re.search(r"^id (\S+) ", created.stderr, re.M)
    if not token or not found:
        raise lab.LabError("could not create the smoke token")
    try:
        script("python3", "scripts/mcp-prepaid-smoke.py", mcp, env={"MCP_SMOKE_TOKEN": token})
    finally:
        in_pod("mcp", "python", "-m", "bss_mcp.tokens", "revoke", found.group(1), check=False)


def oauth_smoke(mcp):
    """The OAuth login with throwaway mcp and user accounts (random passwords, never
    printed), disabled afterwards whatever the result (make mcp-smoke)."""
    run = f"smoke-{os.getpid()}-{int(time.time())}"
    users = {f"mcp-{run}": "mcp", f"ui-{run}": "user"}
    passwords = {name: secrets.token_urlsafe(24) for name in users}
    try:
        for name, role in users.items():
            in_pod(
                "api",
                "python",
                "-m",
                "app.users",
                "create",
                name,
                "--role",
                role,
                text_input=passwords[name] + "\n",
            )
        mcp_user, ui_user = users
        script(
            "python3",
            "scripts/mcp-oauth-smoke.py",
            mcp,
            "local",
            env={
                "MCP_SMOKE_USER": mcp_user,
                "MCP_SMOKE_PASSWORD": passwords[mcp_user],
                "MCP_SMOKE_UI_USER": ui_user,
                "MCP_SMOKE_UI_PASSWORD": passwords[ui_user],
            },
        )
    finally:
        for name in users:
            in_pod("api", "python", "-m", "app.users", "disable", name, check=False)
    pruned = in_pod("mcp", "python", "-m", "bss_mcp.tokens", "prune-smoke-clients").stdout
    if not re.search(r"^pruned [1-9]", pruned, re.M):
        raise lab.LabError("the smoke client registration was not pruned")


def cmd_smoke():
    require_cluster()
    with port_forward("api", API_PORT) as api, port_forward("mcp", MCP_PORT) as mcp:
        script("scripts/smoke.sh", api)
        script("scripts/mcp-smoke.sh", mcp, "local")
        prepaid_smoke(mcp)
        oauth_smoke(mcp)
    print("lab-smoke: passed")
    return 0

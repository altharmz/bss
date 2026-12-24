"""lab_workloads.py: bss on the k3d lab - image, secrets, install, restore and smoke (#775).

Commands, run through scripts/lab.py (make lab-build, lab-secrets, lab-apply,
lab-restore, lab-smoke, lab-e2e):

- build: builds the runtime image and the admin UI's web image (docker/web, #776) from
  this clone, pushes both to the lab registry and records their digests outside the
  repository (~/.local/share/bss/lab/image.json).
- secrets: creates the lab's Secrets in the cluster only, with random values of at least
  32 characters; existing ones are kept, so the database keeps its password.
- apply: installs the pinned CloudNativePG operator, then the `local` overlay with the
  recorded digests (never written to git): the database, the migration Job, then api,
  worker, mcp and web, and the ingress; prints the time until everything is Ready.
- restore NAME: replaces the lab database with ~/.local/share/bss/loadtest/<NAME>.dump,
  then migrates it and starts the workloads again.
- smoke: scripts/smoke.sh against the api (a port-forward), then over HTTPS through the
  ingress (its certificate verified against the in-cluster CA, #787) the web smoke of a
  deploy (UI, API routes, security headers; the UI's bss-build marker is the build of the
  web image the lab deploys, #830) and the MCP smoke (as make mcp-smoke runs it,
  with the routing checks of the Caddy mode).
- e2e: the Playwright CSP smoke (frontend/e2e/csp.spec.ts) in the official image against
  the ingress host over plain HTTP, signed in as a throwaway admin disabled afterwards.

Decisions: docs/decisions/platform.md (K-04 to K-08, K-12). Guide: docs/lab.md.
"""

import base64
import copy
import json
import os
import re
import secrets
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import lab
import lab_manifests as manifests
import lab_tls

NAMESPACE = "bss"
PUSH_REGISTRY = "localhost:5050"  # the lab registry from the workstation
IMAGE_STATE = lab.DATA_HOME / "bss" / "lab" / "image.json"
# What the overlay names (deploy/k8s/overlays/local); the image in the base -> its build
LOCAL_IMAGE = "k3d-bss-lab-registry:5000/bss"
LOCAL_WEB_IMAGE = "k3d-bss-lab-registry:5000/bss-web"
DUMPS = lab.DATA_HOME / "bss" / "loadtest"  # make loadtest-dump's directory
# The ingress host (deploy/k8s/base/ingress.yaml) over HTTPS on Traefik's lab port
# (deploy/k3d/cluster.yaml, #787), which is also the connector's public URL (MCP_PUBLIC_URL,
# deploy/k8s/base/config.yaml); and the same routes over plain HTTP, for the load (k6) and
# the browser smoke, whose Chromium trusts no CA of ours (docs/lab.md, "TLS").
INGRESS_URL = lab_tls.url()
MCP_URL = INGRESS_URL
HTTP_URL = f"http://bss.lab.localhost:{lab_tls.HTTP_PORT}"
API_PORT = 8481  # lab-smoke's port-forward to the api, for scripts/smoke.sh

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


# The images lab-build builds: (name in the registry, image the overlay names, docker
# build arguments before the context; BUILD is replaced by the build's name).
BUILDS = (
    ("bss", LOCAL_IMAGE, ("--target", "runtime")),
    (
        "bss-web",
        LOCAL_WEB_IMAGE,
        ("-f", str(lab.ROOT / "docker" / "web" / "Dockerfile"), "--build-arg", "BSS_BUILD"),
    ),
)


def build_push(name, arguments, build):
    """Build one image, push it to the lab registry; its digest."""
    repository = f"{PUSH_REGISTRY}/{name}"
    tag = f"{repository}:{build}"
    arguments = [f"BSS_BUILD={build}" if a == "BSS_BUILD" else a for a in arguments]
    lab.run(["docker", "build", *arguments, "-t", tag, str(lab.ROOT)])
    lab.run(["docker", "push", "--quiet", tag])
    listed = lab.run(
        ["docker", "image", "inspect", "--format", "{{json .RepoDigests}}", tag], capture=True
    ).stdout
    digest = repo_digest(json.loads(listed), repository)
    print(f"lab-build: {tag} pushed; digest {digest}")
    return digest


def cmd_build():
    require_cluster()
    revision = git("rev-parse", "HEAD")
    dirty = bool(git("status", "--porcelain"))
    # the tag of both images and the web image's bss-build marker (scripts/web-smoke.sh)
    build = f"{revision[:12]}{'-dirty' if dirty else ''}"
    images = {
        local: f"{local}@{build_push(name, arguments, build)}" for name, local, arguments in BUILDS
    }
    state = {
        "images": images,
        "build": build,
        "revision": revision,
        "dirty": dirty,
        "built": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    IMAGE_STATE.parent.mkdir(parents=True, exist_ok=True)
    IMAGE_STATE.write_text(json.dumps(state, indent=2) + "\n")
    return 0


def built_state():
    """What lab-build recorded: {"images": {overlay image: reference}, "build": ...}."""
    try:
        state = json.loads(IMAGE_STATE.read_text())
        images = state["images"]
        if {local for _, local, _ in BUILDS} - set(images) or not state["build"]:
            raise KeyError("images")
    except (OSError, ValueError, KeyError, TypeError):
        raise lab.LabError("no lab images recorded: run make lab-build") from None
    return state


def built_images():
    return built_state()["images"]


# Every manifest type a push may store, so the registry answers a HEAD with its digest.
MANIFEST_TYPES = ", ".join(
    (
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    )
)


def registry_call(path, method="GET"):
    """One call to the lab registry's v2 API from the workstation: (headers, body)."""
    url = f"http://{PUSH_REGISTRY}/v2/{path}"
    headers = {"User-Agent": lab.USER_AGENT, "Accept": MANIFEST_TYPES}
    request = urllib.request.Request(url, headers=headers, method=method)  # noqa: S310 - fixed http host
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
            return response.headers, response.read()
    except OSError as error:
        raise lab.LabError(f"the lab registry at {PUSH_REGISTRY}: {path}: {error}") from None


def registry_tags(name, digest, call=registry_call):
    """The tags of `name` in the lab registry whose manifest is `digest`."""
    _, body = call(f"{name}/tags/list")
    tags = json.loads(body).get("tags") or []
    found = []
    for tag in sorted(tags):
        headers, _ = call(f"{name}/manifests/{tag}", method="HEAD")
        if headers.get("Docker-Content-Digest") == digest:
            found.append(tag)
    return found


def expected_build(call=registry_call):
    """The bss-build marker the web image the lab deploys carries (#830): its make
    lab-build tag. The deployed web image is the root Application's on a lab Argo CD
    manages, else the one make lab-build recorded (what make lab-apply applies). When it is
    the recorded one, the recorded build; otherwise the registry's tag of that digest (a
    root put back on earlier digests, as make lab-bench-release does). Never guessed."""
    web = deployed_images()[LOCAL_WEB_IMAGE]
    try:
        built = built_state()
    except lab.LabError:
        built = None
    if built is not None and built["images"][LOCAL_WEB_IMAGE] == web:
        return built["build"]
    repository, _, digest = web.partition("@")
    if repository != LOCAL_WEB_IMAGE or not digest:
        raise lab.LabError(f"the lab deploys {web}, not a make lab-build image by digest")
    tags = registry_tags("bss-web", digest, call)
    if len(tags) != 1:
        named = ", ".join(tags) if tags else "no tag"
        raise lab.LabError(
            f"the lab deploys {web}; the lab registry has {named} for it, so the build "
            "GET / should carry is unknown: make lab-build and make lab-gitops (or "
            "make lab-apply) deploy a known one"
        )
    return tags[0]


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


def rendered(images):
    docs = manifests.render(manifests.LOCAL, lab.tool("kustomize"))
    for local, reference in images.items():
        manifests.set_image(docs, local, reference)
    return docs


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


def floor_replicas(deployment, docs):
    """The count to restore a Deployment that git gives no `replicas` (K-14) to: its
    autoscaler's minimum. None for the others, whose count the apply sets."""
    if "replicas" in deployment["spec"]:
        return None
    hpa = manifests.autoscaler(docs, deployment["metadata"]["name"])
    return hpa["spec"]["minReplicas"] if hpa else None


def start_workloads(deployments, docs):
    """Apply the Deployments and wait for each. An autoscaled one that a restore scaled to
    0 is set to its autoscaler's minimum first: an autoscaler never scales up from 0, and
    the apply leaves a count that git does not name alone."""
    apply(deployments)
    for deployment in deployments:
        least = floor_replicas(deployment, docs)
        name = deployment["metadata"]["name"]
        if least is not None:
            current = kubectl(
                "-n", NAMESPACE, "get", "deployment", name, "-o", "jsonpath={.spec.replicas}"
            ).stdout.strip()
            if int(current or 0) < least:
                kubectl("-n", NAMESPACE, "scale", f"deployment/{name}", f"--replicas={least}")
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


def refuse_when_managed(target):
    import lab_gitops  # noqa: PLC0415 - it imports this module

    lab_gitops.refuse_when_managed(target)


def deployed_images():
    """The images by digest running on the lab: the root Application's on a lab Argo CD
    manages (#785), else make lab-build's."""
    import lab_gitops  # noqa: PLC0415 - it imports this module

    return lab_gitops.deployed_images() or built_images()


def cmd_apply():
    started = time.monotonic()
    require_cluster()
    refuse_when_managed("make lab-apply")
    images = built_images()
    install_operator()
    docs = rendered(images)
    rest, jobs, deployments = phases(docs)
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
    start_workloads(deployments, docs)
    print(f"lab-apply: {', '.join(images.values())} Ready after {time.monotonic() - started:.0f} s")
    print(f"lab-apply: the UI, the API and the MCP connector at {INGRESS_URL} (make lab-tls)")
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


def cmd_dump(name):
    """The lab database, as it is now, written to ~/.local/share/bss/loadtest/<NAME>.dump
    for `make lab-restore NAME=` (#780: a dataset settled once and restored before each
    run of the same day). The workloads keep running: pg_dump reads one snapshot. An
    existing dump is never overwritten."""
    if not name or not NAME.fullmatch(name):
        raise lab.LabError("NAME=<dump name> is required (letters, digits, . _ -)")
    path = DUMPS / f"{name}.dump"
    if path.exists():
        raise lab.LabError(f"{path} exists: choose another NAME=")
    started = time.monotonic()
    require_cluster()
    primary = kubectl(
        "-n", NAMESPACE, "get", "cluster", "bss-db", "-o", "jsonpath={.status.currentPrimary}"
    ).stdout.strip()
    if not primary:
        raise lab.LabError("the database has no primary: make lab-apply")
    DUMPS.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f".{path.name}.partial")
    print(f"lab-dump: dumping bss from {primary}")
    try:
        with partial.open("wb") as stream:
            subprocess.run(  # noqa: S603 - the lab's kubectl and fixed arguments
                [
                    lab.tool("kubectl"), "--kubeconfig", str(lab.KUBECONFIG), "-n", NAMESPACE,
                    "exec", primary, "-c", "postgres", "--", "pg_dump", "-Fc", "-d", "bss",
                ],
                check=True,
                stdout=stream,
            )  # fmt: skip
        partial.rename(path)
    finally:
        partial.unlink(missing_ok=True)
    size = path.stat().st_size / 2**20
    print(f"lab-dump: {path} ({size:.0f} MiB) after {time.monotonic() - started:.0f} s")
    return 0


# The Deployments whose pods hold database sessions, stopped for a restore (the billing
# workers of #782 included); the migration Job is not running then.
DATABASE_USERS = "app.kubernetes.io/component in (api,worker,billing-worker)"


def hold(deployment):
    """A copy of the Deployment at 0 replicas."""
    held = copy.deepcopy(deployment)
    held["spec"]["replicas"] = 0
    return held


def cmd_restore(name, held=()):
    """Restore the dump `name` and start the workloads again; the Deployments named in
    `held` stay at 0 replicas (lab-experiment's review-scale starts the worker itself,
    #783)."""
    import lab_autoscaling  # noqa: PLC0415 - it imports this module

    dump = dump_path(name)
    started = time.monotonic()
    require_cluster()
    docs = rendered(deployed_images())
    _, jobs, deployments = phases(docs)
    # KEDA would start billing workers again while the database is replaced: it holds the
    # pool at 0 until the restore is done (#784). Without KEDA the pool gets its count back.
    pool = lab_autoscaling.POOL
    previous = kubectl(
        "-n", NAMESPACE, "get", "deployment", pool, "-o", "jsonpath={.spec.replicas}", check=False
    ).stdout.strip()
    keda = lab_autoscaling.pause(0)
    # every workload with a database session: api, the worker and its billing workers
    kubectl("-n", NAMESPACE, "scale", "deployment", "-l", DATABASE_USERS, "--replicas=0")
    kubectl(
        "-n",
        NAMESPACE,
        "wait",
        "--for=delete",
        "pod",
        "-l",
        DATABASE_USERS,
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
    deployments = [hold(d) if d["metadata"]["name"] in held else d for d in deployments]
    start_workloads(deployments, docs)
    if pool not in held:
        if keda:
            lab_autoscaling.resume()
            print(f"lab-restore: {pool} given back to KEDA")
        elif previous and previous != "0":
            kubectl("-n", NAMESPACE, "scale", f"deployment/{pool}", f"--replicas={previous}")
    print(f"lab-restore: {name} restored and served after {time.monotonic() - started:.0f} s")
    return 0


# --- smoke -----------------------------------------------------------------------------


@contextmanager
def port_forward(service, port, namespace=NAMESPACE, target=8080, address="127.0.0.1"):
    """kubectl port-forward of service:target to address:port while the block runs."""
    process = subprocess.Popen(  # noqa: S603 - the lab's kubectl and fixed arguments
        [
            lab.tool("kubectl"),
            "--kubeconfig",
            str(lab.KUBECONFIG),
            "-n",
            namespace,
            "port-forward",
            "--address",
            address,
            f"service/{service}",
            f"{port}:{target}",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                socket.create_connection((address, port), timeout=1).close()
                break
            except OSError:
                if process.poll() is not None or time.monotonic() > deadline:
                    error = process.stderr.read().decode() if process.poll() is not None else ""
                    raise lab.LabError(
                        f"port-forward to {service} failed {error}".strip()
                    ) from None
                time.sleep(0.5)
        yield f"http://{address}:{port}"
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


def prepaid_smoke(mcp, trust=None):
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
        script(
            "python3",
            "scripts/mcp-prepaid-smoke.py",
            mcp,
            env={"MCP_SMOKE_TOKEN": token, **(trust or {})},
        )
    finally:
        in_pod("mcp", "python", "-m", "bss_mcp.tokens", "revoke", found.group(1), check=False)


def oauth_smoke(mcp, trust=None):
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
                **(trust or {}),
            },
        )
    finally:
        for name in users:
            in_pod("api", "python", "-m", "app.users", "disable", name, check=False)
    pruned = in_pod("mcp", "python", "-m", "bss_mcp.tokens", "prune-smoke-clients").stdout
    if not re.search(r"^pruned [1-9]", pruned, re.M):
        raise lab.LabError("the smoke client registration was not pruned")


def cluster_secret(name, key):
    """One value of a lab Secret, for a smoke's environment; never printed."""
    encoded = kubectl(
        "-n", NAMESPACE, "get", "secret", name, "-o", f"jsonpath={{.data.{key}}}"
    ).stdout.strip()
    if not encoded:
        raise lab.LabError(f"no {key} in the Secret {name}: run make lab-secrets")
    return base64.b64decode(encoded).decode()


def cmd_smoke():
    require_cluster()
    build = expected_build()  # resolved first: an unknown build fails before any smoke
    print(f"lab-smoke: the lab deploys web build {build}")
    with port_forward("api", API_PORT) as api:
        script("scripts/smoke.sh", api)  # the API contract: / is the app's own root here
    # Over HTTPS: the certificate must verify against the in-cluster CA alone, for the host
    # (#787); the smoke scripts' curl and Python trust that CA and nothing else.
    cafile = lab_tls.ca_file()
    cert = lab_tls.served("bss.lab.localhost", cafile=cafile)
    print(f"lab-smoke: {INGRESS_URL} serves {lab_tls.summary(cert)}")
    trust = lab_tls.trust_env(cafile)
    smoke_secret = cluster_secret("bss-app-secrets", "BSS_SMOKE_SECRET")
    script(
        "scripts/web-smoke.sh",
        INGRESS_URL,
        build,
        env={"BSS_SMOKE_SECRET": smoke_secret, **trust},
    )
    # the Caddy mode adds the routing checks: only the connector's exact paths reach it
    script("scripts/mcp-smoke.sh", MCP_URL, "caddy", env=trust)
    prepaid_smoke(MCP_URL, trust)
    oauth_smoke(MCP_URL, trust)
    print(f"lab-smoke: passed over HTTPS through {INGRESS_URL}")
    return 0


# --- e2e -------------------------------------------------------------------------------

E2E_SPEC = "e2e/csp.spec.ts"  # every screen under the CSP, signed in; needs no seeded data


def playwright_image():
    """The Playwright image of make web-e2e (compose.override.yaml), pinned by digest."""
    text = (lab.ROOT / "compose.override.yaml").read_text()  # Compose's own tags: no yaml
    found = re.search(r"(?m)^  e2e:\n    image: (\S+@sha256:[0-9a-f]{64})$", text)
    if not found:
        raise lab.LabError("no e2e image pinned by digest in compose.override.yaml")
    return found.group(1)


def node_modules_volume():
    """The UI packages of this task worktree (make web-install), as make web-e2e uses them."""
    try:
        task = json.loads((lab.ROOT / ".task" / "runtime.json").read_text())["task_id"]
    except (OSError, ValueError, KeyError):
        raise lab.LabError(
            "make lab-e2e runs in a workspace (make local-workspace, or make start-task)"
        ) from None
    volume = f"bss-{task}_web_node_modules"
    listed = lab.run(
        ["docker", "volume", "ls", "-q", "--filter", f"name=^{re.escape(volume)}$"],
        capture=True,
    ).stdout.split()
    if volume not in listed:
        raise lab.LabError(f"no UI packages ({volume}): run make web-install")
    return volume


def playwright_command(image, volume, credentials):
    """docker run of the Playwright smoke on the host network, where the ingress listens;
    the throwaway credentials are mounted read-only where e2e/auth.ts reads them."""
    return [
        "docker",
        "run",
        "--rm",
        "--network",
        "host",
        "--user",
        "1000:1000",
        "--shm-size",
        "1g",
        "--workdir",
        "/web",
        "-e",
        "HOME=/tmp",
        "-e",
        f"E2E_BASE_URL={HTTP_URL}",
        "-v",
        f"{lab.ROOT / 'frontend'}:/web",
        "-v",
        f"{volume}:/web/node_modules",
        "-v",
        f"{credentials}:/web/.e2e:ro",
        image,
        "npx",
        "playwright",
        "test",
        E2E_SPEC,
    ]


def ui_request(path, body, cookie=None):
    """A JSON POST of the UI to the app through the ingress: (status, Set-Cookie)."""
    request = urllib.request.Request(  # noqa: S310 - the lab's fixed http URL
        f"{HTTP_URL}{path}",
        data=json.dumps(body).encode(),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Bss-Request": "1",  # the UI's CSRF header
            **({"Cookie": cookie} if cookie else {}),
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - as above
            return response.status, response.headers.get("Set-Cookie", "")
    except urllib.error.HTTPError as error:
        return error.code, ""


def first_password(name, initial, password):
    """A new UI user must change the password the CLI set at the first sign-in; done here
    through the UI's own endpoints, so the browser signs in to the app directly."""
    status, cookie = ui_request("/internal/v1/session", {"username": name, "password": initial})
    if status != 200 or not cookie:
        raise lab.LabError(f"the throwaway admin could not sign in ({status})")
    status, _ = ui_request(
        "/internal/v1/session/password",
        {"currentPassword": initial, "newPassword": password},
        cookie=cookie.split(";", 1)[0],
    )
    if status != 204:
        raise lab.LabError(f"the throwaway admin's password change answered {status}")


def cmd_e2e():
    require_cluster()
    image, volume = playwright_image(), node_modules_volume()
    name = f"e2e-{os.getpid()}-{int(time.time())}"
    initial, password = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    try:
        in_pod(
            "api",
            "python",
            "-m",
            "app.users",
            "create",
            name,
            "--role",
            "admin",
            text_input=initial + "\n",
        )
        first_password(name, initial, password)
        # the mount point, made by this user (Docker would create it as root); gitignored
        (lab.ROOT / "frontend" / ".e2e").mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="bss-lab-e2e-") as directory:
            credentials = Path(directory)
            credentials.chmod(0o755)  # the container's user 1000 reads it
            account = {"username": name, "password": password}
            (credentials / "credentials.json").write_text(
                json.dumps({"admin": account, "user": account})
            )
            lab.run(playwright_command(image, volume, credentials))
    finally:
        in_pod("api", "python", "-m", "app.users", "disable", name, check=False)
    print(f"lab-e2e: passed through {HTTP_URL}")
    return 0

"""lab_tls.py: HTTPS for the lab's hosts with cert-manager and an in-cluster CA (K-12, #787).

Usage: lab_tls.py install | ca

- install (make lab-tls): cert-manager from the pinned chart (verified by its SHA-256)
  with deploy/k8s/tls/cert-manager-values.yaml into the namespace `cert-manager`, then the
  kustomization deploy/k8s/tls: a self-signed root, the ClusterIssuer `lab-ca` it backs,
  and a certificate per lab host, each in the namespace of its Ingress. It waits until
  every certificate is Ready. A certificate whose namespace does not exist yet (Argo CD's
  on an imperative lab, Grafana's before make lab-monitoring) is skipped and named; run
  the target again after that install. On a GitOps lab the Applications cert-manager and
  bss-tls install the same, and this target refuses.
- ca (make lab-ca): the CA's certificate - never its key - from the cluster to
  ~/.local/share/bss/lab/ca.crt, for a browser or a tool to trust if the user chooses.

The helpers below give the harness the same trust: `ca_file()` and `context()` for urllib,
`trust_env()` for the smoke scripts (curl and Python), `served()` for the certificate a host
serves. The CA's key stays in the Secret `lab-ca` of the namespace cert-manager.

Decisions: docs/decisions/platform.md (K-12). Guide: docs/lab.md ("TLS").
"""

import base64
import json
import os
import socket
import ssl
import tempfile
import time
import urllib.request
from pathlib import Path

import lab
import lab_manifests as manifests

NAMESPACE = "cert-manager"
RELEASE = "cert-manager"
TLS = manifests.TLS
VALUES = TLS / "cert-manager-values.yaml"
CA_SECRET = "lab-ca"  # noqa: S105 - the CA's Secret in NAMESPACE, a name
ISSUER = "lab-ca"  # the ClusterIssuer of every lab host's certificate
CA_FILE = lab.DATA_HOME / "bss" / "lab" / "ca.crt"
HTTPS_PORT = 8443  # Traefik's HTTPS entry point on the workstation (deploy/k3d/cluster.yaml)
HTTP_PORT = 8480  # its plain-HTTP one
# Each lab host, the namespace of its Ingress and the Secret its certificate is written to
# (deploy/k8s/tls/certificates.yaml).
HOSTS = {
    "bss.lab.localhost": ("bss", "bss-tls"),
    "grafana.lab.localhost": ("monitoring", "grafana-tls"),
    "argocd.lab.localhost": ("argocd", "argocd-ingress-tls"),
}
PEM_CERTIFICATE = "-----BEGIN CERTIFICATE-----"
READY_TIMEOUT = 300

CHART = lab.Tool(
    "cert-manager-chart",
    "v1.21.4",
    "https://charts.jetstack.io/charts/cert-manager-v1.21.4.tgz",
    "5c5c7bc9ef81192ea5b4e3f32cf5d1524557d39c26b86ef4f3ebd96429750ae2",
)
# The CRDs of the same release as a plain manifest, for make lab-check's schemas: the
# chart's copies are Helm templates.
CRDS = lab.Tool(
    "cert-manager-crds",
    "v1.21.4",
    "https://github.com/cert-manager/cert-manager/releases/download/v1.21.4/cert-manager.crds.yaml",
    "da2c15be1b5d1a52fcbf295a4415a56efb8b2bee42735c637bace517a047af4a",
)


def url(host="bss.lab.localhost"):
    """The HTTPS URL of a lab host on Traefik's lab port."""
    return f"https://{host}:{HTTPS_PORT}"


def kubectl(*args, check=True):
    return lab.kubectl(*args, check=check)


# --- the CA ----------------------------------------------------------------------------------


def ca_pem(encoded):
    """The CA certificate from the Secret's base64 `tls.crt`: one PEM certificate and
    nothing else (never a key)."""
    try:
        pem = base64.b64decode(encoded, validate=True).decode("ascii")
    except ValueError:
        raise lab.LabError(f"the Secret {CA_SECRET} holds no readable certificate") from None
    if not pem.startswith(PEM_CERTIFICATE) or "PRIVATE KEY" in pem:
        raise lab.LabError(f"the Secret {CA_SECRET}'s tls.crt is not a PEM certificate")
    try:
        ssl.PEM_cert_to_DER_cert(pem.strip())  # exactly one certificate
    except ValueError:
        raise lab.LabError(f"the Secret {CA_SECRET}'s tls.crt is not one certificate") from None
    return pem


def cluster_ca():
    """The lab CA's certificate as the cluster has it; only `tls.crt` is read."""
    result = kubectl(
        "-n", NAMESPACE, "get", "secret", CA_SECRET, "-o", "jsonpath={.data.tls\\.crt}",
        check=False,
    )  # fmt: skip
    if result.returncode or not result.stdout.strip():
        raise lab.LabError(
            f"no lab CA (the Secret {CA_SECRET} in {NAMESPACE}): make lab-tls, or make lab-gitops"
        )
    return ca_pem(result.stdout.strip())


_CA = {}


def ca_file(target=CA_FILE):
    """The CA certificate written to `target` (once per process), for curl, Python and k6."""
    if target not in _CA:
        pem = cluster_ca()
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=target.parent, delete=False) as f:
            f.write(pem)
        Path(f.name).chmod(0o644)  # a public certificate
        os.replace(f.name, target)
        _CA[target] = target
    return _CA[target]


def context(cafile=None):
    """An SSL context that trusts the lab CA alone and checks the host name."""
    return ssl.create_default_context(cafile=str(cafile or ca_file()))


def urlopen(request, timeout):
    """urllib's urlopen through the lab CA, for an https:// lab URL."""
    return urllib.request.urlopen(request, timeout=timeout, context=context())  # noqa: S310


def trust_env(cafile=None):
    """The environment that makes curl and Python's ssl, httpx and requests trust the lab CA
    (alone) in a smoke script."""
    path = str(cafile or ca_file())
    return {"CURL_CA_BUNDLE": path, "SSL_CERT_FILE": path, "REQUESTS_CA_BUNDLE": path}


def served(host, port=HTTPS_PORT, cafile=None, address="127.0.0.1"):
    """The certificate `host` serves on `port`, verified against the lab CA and the host
    name: {"subject", "issuer", "notAfter", "dns"}. LabError when it does not verify."""
    try:
        with (
            socket.create_connection((address, port), timeout=10) as raw,
            context(cafile).wrap_socket(raw, server_hostname=host) as tls,
        ):
            cert = tls.getpeercert()
    except ssl.SSLCertVerificationError as error:
        raise lab.LabError(f"{host}:{port} serves no certificate of the lab CA: {error}") from None
    except OSError as error:
        raise lab.LabError(f"{host}:{port}: {error}") from None
    return describe(cert)


def summary(cert):
    """One line about a served certificate (served()'s result)."""
    names = ", ".join(cert["dns"])
    return f"a certificate for {names} until {cert['notAfter']}, issued by {cert['issuer']}"


def describe(cert):
    def name(rdns):
        return ", ".join(f"{k}={v}" for rdn in rdns for k, v in rdn)

    return {
        "subject": name(cert.get("subject", ())),
        "issuer": name(cert.get("issuer", ())),
        "notAfter": cert.get("notAfter", ""),
        "dns": [v for k, v in cert.get("subjectAltName", ()) if k == "DNS"],
    }


# --- install ---------------------------------------------------------------------------------


def chart_file(directory):
    """The verified chart, written to `directory` for helm."""
    path = Path(directory) / f"cert-manager-{CHART.version}.tgz"
    path.write_bytes(lab.fetch(CHART, lab.DOWNLOADS))
    return path


def helm(*args):
    return lab.run([lab.tool("helm"), "--kubeconfig", str(lab.KUBECONFIG), *args])


def namespace_exists(name):
    return kubectl("get", "namespace", name, check=False).returncode == 0


def certificates():
    """{(namespace, name): Ready status} of every cert-manager Certificate on the lab."""
    result = kubectl("get", "certificates.cert-manager.io", "-A", "-o", "json", check=False)
    if result.returncode or not result.stdout.strip():
        return {}
    found = {}
    for item in json.loads(result.stdout).get("items", []):
        conditions = item.get("status", {}).get("conditions", [])
        ready = next((c["status"] for c in conditions if c.get("type") == "Ready"), "Unknown")
        found[(item["metadata"]["namespace"], item["metadata"]["name"])] = ready
    return found


def placeable(docs, exists=namespace_exists):
    """(the documents to apply, the skipped ones' identities): a namespaced object whose
    namespace does not exist (and is not created here) waits for its own install."""
    created = {d["metadata"]["name"] for d in docs if d["kind"] == "Namespace"}
    keep, skipped = [], []
    for doc in docs:
        namespace = doc["metadata"].get("namespace")
        if namespace is None or namespace in created or exists(namespace):
            keep.append(doc)
        else:
            skipped.append(f"{doc['kind']}/{namespace}/{doc['metadata']['name']}")
    return keep, skipped


def wait_ready(wanted, timeout=READY_TIMEOUT, every=3.0):
    deadline = time.monotonic() + timeout
    while True:
        states = certificates()
        if all(states.get(key) == "True" for key in wanted):
            return
        if time.monotonic() > deadline:
            pending = sorted(
                f"{ns}/{name}" for ns, name in wanted if states.get((ns, name)) != "True"
            )
            raise lab.LabError(f"certificates not Ready after {timeout} s: {', '.join(pending)}")
        time.sleep(every)


def cmd_install():
    import lab_workloads as workloads  # noqa: PLC0415 - it imports this module

    started = time.monotonic()
    workloads.require_cluster()
    workloads.refuse_when_managed("make lab-tls")
    docs = manifests.render(TLS, lab.tool("kustomize"))
    workloads.apply([d for d in docs if d["kind"] == "Namespace"])
    print(f"lab-tls: cert-manager chart {CHART.version}")
    with tempfile.TemporaryDirectory(prefix="bss-lab-cert-manager-") as directory:
        helm(
            "upgrade", "--install", RELEASE, str(chart_file(directory)),
            "--namespace", NAMESPACE, "--values", str(VALUES),
            "--wait", "--timeout", "10m", "--hide-notes",
        )  # fmt: skip
    keep, skipped = placeable([d for d in docs if d["kind"] != "Namespace"])
    workloads.apply(keep, attempts=12)  # the webhook answers a few seconds after it is Ready
    wanted = [
        (d["metadata"]["namespace"], d["metadata"]["name"])
        for d in keep
        if d["kind"] == "Certificate"
    ]
    wait_ready(wanted)
    for host, (namespace, secret) in HOSTS.items():
        if (namespace, secret) in wanted:
            cert = served(host)
            print(f"lab-tls: {url(host)} serves {summary(cert)}")
    for item in skipped:
        print(f"lab-tls: {item} skipped: its namespace does not exist yet (run make lab-tls again)")
    print(f"lab-tls: {len(wanted)} certificates Ready after {time.monotonic() - started:.0f} s")
    print(f"lab-tls: make lab-ca exports the CA certificate to {CA_FILE}")
    return 0


def cmd_ca():
    import lab_workloads as workloads  # noqa: PLC0415 - it imports this module

    workloads.require_cluster()
    _CA.pop(CA_FILE, None)
    path = ca_file()
    cert = served("bss.lab.localhost", cafile=path)
    print(f"lab-ca: the lab CA's certificate (no key) -> {path}")
    print(f"lab-ca: {url()} serves {summary(cert)}")
    print("lab-ca: to trust it in a browser, import the file as a trusted root authority")
    print('  (docs/lab.md, "TLS"); a rebuilt lab has a new CA, so export it again then')
    return 0

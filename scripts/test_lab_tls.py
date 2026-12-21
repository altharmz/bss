"""TLS on the lab (#787, K-12): the rendered CA chain and certificates of deploy/k8s/tls
against the hosts the Ingresses serve, no key in git, cert-manager's values, and the
harness's trust in the in-cluster CA (the exported certificate, the smoke's environment,
the verification of a served certificate against a CA made here with openssl).
No cluster; the rendered cases need kustomize (make lab-tools, or one on PATH).
"""

import base64
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import lab  # noqa: E402
import lab_checks as checks  # noqa: E402
import lab_manifests as manifests  # noqa: E402
import lab_monitoring as monitoring  # noqa: E402
import lab_tls as tls  # noqa: E402
import lab_workloads as workloads  # noqa: E402

ROOT = SCRIPTS.parent
DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")


def rendered(directory):
    return manifests.render(directory, lab.tool("kustomize"))


class CaChainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = rendered(manifests.TLS)
        cls.issuers = {d["metadata"]["name"]: d for d in cls.docs if d["kind"] == "ClusterIssuer"}
        cls.certificates = {
            d["metadata"]["name"]: d for d in cls.docs if d["kind"] == "Certificate"
        }

    def test_a_self_signed_root_backs_the_issuer_of_the_lab_hosts(self):
        self.assertEqual(set(self.issuers), {"lab-selfsigned", tls.ISSUER})
        self.assertEqual(self.issuers["lab-selfsigned"]["spec"], {"selfSigned": {}})
        root = self.certificates[tls.CA_SECRET]["spec"]
        self.assertTrue(root["isCA"])
        self.assertEqual(
            root["issuerRef"],
            {"group": "cert-manager.io", "kind": "ClusterIssuer", "name": "lab-selfsigned"},
        )
        self.assertEqual(root["privateKey"], {"algorithm": "ECDSA", "size": 256})
        # a ClusterIssuer reads its CA from cert-manager's own namespace
        self.assertEqual(self.certificates[tls.CA_SECRET]["metadata"]["namespace"], tls.NAMESPACE)
        self.assertEqual(
            self.issuers[tls.ISSUER]["spec"], {"ca": {"secretName": root["secretName"]}}
        )
        self.assertEqual(root["secretName"], tls.CA_SECRET)

    def test_only_the_root_is_signed_by_the_self_signed_issuer(self):
        for name, certificate in self.certificates.items():
            if name == tls.CA_SECRET:
                continue
            with self.subTest(name):
                spec = certificate["spec"]
                self.assertNotIn("isCA", spec)
                self.assertEqual(
                    spec["issuerRef"],
                    {"group": "cert-manager.io", "kind": "ClusterIssuer", "name": tls.ISSUER},
                )
                self.assertEqual(spec["privateKey"], {"algorithm": "ECDSA", "size": 256})

    def test_one_certificate_per_lab_host_in_its_ingress_namespace(self):
        hosts = {
            certificate["spec"]["dnsNames"][0]: (
                certificate["metadata"]["namespace"],
                certificate["spec"]["secretName"],
            )
            for name, certificate in self.certificates.items()
            if name != tls.CA_SECRET
        }
        self.assertEqual(hosts, tls.HOSTS)
        for name, certificate in self.certificates.items():
            if name != tls.CA_SECRET:
                self.assertEqual(len(certificate["spec"]["dnsNames"]), 1, name)

    def test_the_ingresses_name_the_certificates_of_their_hosts(self):
        """bss's Ingresses (the base), Grafana's (the monitoring chart's values) and Argo
        CD's (its chart's values) serve the Secret of their host's certificate."""
        local = rendered(manifests.LOCAL)
        for ingress in (d for d in local if d["kind"] == "Ingress"):
            namespace, secret = tls.HOSTS["bss.lab.localhost"]
            self.assertEqual(ingress["metadata"]["namespace"], namespace)
            self.assertEqual(
                ingress["spec"]["tls"], [{"hosts": ["bss.lab.localhost"], "secretName": secret}]
            )
        grafana = yaml.safe_load(monitoring.VALUES.read_text())["grafana"]["ingress"]
        self.assertEqual(
            grafana["tls"],
            [{"hosts": grafana["hosts"], "secretName": tls.HOSTS[grafana["hosts"][0]][1]}],
        )
        self.assertEqual(tls.HOSTS[grafana["hosts"][0]][0], monitoring.NAMESPACE)
        import lab_gitops  # noqa: PLC0415 - only for its values

        argocd = yaml.safe_load(lab_gitops.VALUES.read_text())["server"]["ingress"]
        host = argocd["hostname"]
        self.assertEqual(argocd["extraTls"], [{"hosts": [host], "secretName": tls.HOSTS[host][1]}])
        self.assertEqual(tls.HOSTS[host][0], lab_gitops.NAMESPACE)
        # not the Secret Argo CD's server reads its own certificate from
        self.assertNotEqual(tls.HOSTS[host][1], "argocd-server-tls")
        self.assertNotIn("tls", argocd)

    def test_the_urls_name_the_https_port_of_the_cluster(self):
        cluster = yaml.safe_load((ROOT / "deploy" / "k3d" / "cluster.yaml").read_text())
        ports = {p["port"] for p in cluster["ports"]}
        self.assertIn(f"127.0.0.1:{tls.HTTPS_PORT}:443", ports)
        self.assertIn(f"127.0.0.1:{tls.HTTP_PORT}:80", ports)
        self.assertEqual(monitoring.GRAFANA_URL, tls.url("grafana.lab.localhost"))
        stack = yaml.safe_load(monitoring.VALUES.read_text())
        self.assertEqual(
            stack["grafana"]["grafana.ini"]["server"]["root_url"], f"{monitoring.GRAFANA_URL}/"
        )
        import lab_gitops  # noqa: PLC0415 - only for its constants

        self.assertEqual(lab_gitops.URL, tls.url("argocd.lab.localhost"))
        argocd = yaml.safe_load(lab_gitops.VALUES.read_text())
        self.assertEqual(argocd["configs"]["cm"]["url"], lab_gitops.URL)

    def test_no_private_key_or_secret_is_in_git(self):
        self.assertFalse([d for d in self.docs if d["kind"] == "Secret"])
        for path in sorted((ROOT / "deploy").rglob("*")):
            if path.is_file():
                with self.subTest(str(path.relative_to(ROOT))):
                    self.assertEqual(
                        checks.secret_findings(path.name, path.read_text(errors="replace")), []
                    )


class CertManagerValuesTests(unittest.TestCase):
    values = yaml.safe_load(tls.VALUES.read_text())

    def test_every_image_is_pinned_by_digest(self):
        for path in (
            ("image",),
            ("webhook", "image"),
            ("cainjector", "image"),
            ("acmesolver", "image"),
        ):
            node = self.values
            for key in path:
                node = node[key]
            self.assertRegex(node["digest"], DIGEST, path)

    def test_crds_with_the_release_and_no_hook_job(self):
        self.assertEqual(self.values["crds"], {"enabled": True, "keep": False})
        self.assertFalse(self.values["startupapicheck"]["enabled"])
        self.assertFalse(self.values["prometheus"]["enabled"])

    def test_every_pod_has_a_memory_limit(self):
        for component in (self.values, self.values["webhook"], self.values["cainjector"]):
            self.assertIn("memory", component["resources"]["limits"])

    def test_the_namespace_is_restricted(self):
        namespace = manifests.find(rendered(manifests.TLS), "Namespace", tls.NAMESPACE)
        labels = namespace["metadata"]["labels"]
        for mode in ("enforce", "audit", "warn"):
            self.assertEqual(labels[f"pod-security.kubernetes.io/{mode}"], "restricted")

    def test_the_chart_and_crds_are_pinned(self):
        for tool in (tls.CHART, tls.CRDS):
            self.assertTrue(tool.url.startswith("https://"))
            self.assertRegex(tool.sha256, r"^[0-9a-f]{64}$")
            self.assertIn(tool.version, tool.url)
        self.assertIn(tls.CRDS, checks.CRD_SOURCES)
        self.assertIn(tls.CHART, checks.CHARTS)


class CaExportTests(unittest.TestCase):
    PEM = "-----BEGIN CERTIFICATE-----\nMIIBszCCAVmgAwIBAgIUQ==\n-----END CERTIFICATE-----\n"

    def test_only_the_certificate_is_read_never_the_key(self):
        calls = []

        def kubectl(*args, check=True):
            calls.append(args)
            return SimpleNamespace(returncode=0, stdout=base64.b64encode(b"x").decode())

        with patch.object(tls, "kubectl", kubectl), patch.object(tls, "ca_pem", lambda e: e):
            tls.cluster_ca()
        (args,) = calls
        self.assertIn("jsonpath={.data.tls\\.crt}", args)
        self.assertNotIn("key", " ".join(args))
        self.assertNotIn("yaml", args)
        self.assertNotIn("json", args)

    def test_a_key_or_anything_but_one_certificate_is_refused(self):
        key = "-----BEGIN EC PRIVATE KEY-----\nAAAA\n-----END EC PRIVATE KEY-----\n"
        for text in (key, self.PEM + key, "not base64 at all", ""):
            with self.subTest(text[:20]), self.assertRaises(lab.LabError):
                tls.ca_pem(
                    base64.b64encode(text.encode()).decode()
                    if text != "not base64 at all"
                    else text
                )

    def test_a_missing_ca_says_how_to_install_it(self):
        with (
            patch.object(tls, "kubectl", return_value=SimpleNamespace(returncode=1, stdout="")),
            self.assertRaisesRegex(lab.LabError, "make lab-tls"),
        ):
            tls.cluster_ca()

    def test_the_smoke_scripts_trust_the_lab_ca_alone(self):
        env = tls.trust_env(Path("/x/ca.crt"))
        self.assertEqual(
            env,
            {
                "CURL_CA_BUNDLE": "/x/ca.crt",
                "SSL_CERT_FILE": "/x/ca.crt",
                "REQUESTS_CA_BUNDLE": "/x/ca.crt",
            },
        )

    def test_a_namespace_that_does_not_exist_waits_for_its_install(self):
        docs = [
            {"kind": "Namespace", "metadata": {"name": "cert-manager"}},
            {"kind": "ClusterIssuer", "metadata": {"name": "lab-ca"}},
            {"kind": "Certificate", "metadata": {"name": "a", "namespace": "cert-manager"}},
            {"kind": "Certificate", "metadata": {"name": "b", "namespace": "bss"}},
            {"kind": "Certificate", "metadata": {"name": "c", "namespace": "argocd"}},
        ]
        keep, skipped = tls.placeable(docs, exists=lambda name: name == "bss")
        self.assertEqual(
            [d["metadata"]["name"] for d in keep], ["cert-manager", "lab-ca", "a", "b"]
        )
        self.assertEqual(skipped, ["Certificate/argocd/c"])


@unittest.skipIf(shutil.which("openssl") is None, "needs openssl")
class ServedCertificateTests(unittest.TestCase):
    """served() against a TLS server here, with a CA and a host certificate made by
    openssl: it verifies the chain against the given CA alone and the host name."""

    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        d = Path(cls.directory.name)

        def openssl(*args):
            subprocess.run(["openssl", *args], cwd=d, check=True, capture_output=True)  # noqa: S603, S607

        for ca in ("ca", "other"):
            openssl(
                "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                "-keyout", f"{ca}.key", "-out", f"{ca}.crt", "-days", "2", "-subj", f"/CN={ca}",
                "-addext", "basicConstraints=critical,CA:TRUE",
                "-addext", "keyUsage=critical,keyCertSign,cRLSign",
            )  # fmt: skip
        openssl(
            "req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
            "-keyout", "host.key", "-out", "host.csr", "-subj", "/CN=bss.lab.localhost",
        )  # fmt: skip
        (d / "ext").write_text("subjectAltName=DNS:bss.lab.localhost\n")
        openssl(
            "x509", "-req", "-in", "host.csr", "-CA", "ca.crt", "-CAkey", "ca.key",
            "-CAcreateserial", "-out", "host.crt", "-days", "1", "-extfile", "ext",
        )  # fmt: skip
        cls.ca, cls.other = d / "ca.crt", d / "other.crt"
        server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server.load_cert_chain(d / "host.crt", d / "host.key")
        import socket  # noqa: PLC0415

        cls.listener = socket.create_server(("127.0.0.1", 0))
        cls.port = cls.listener.getsockname()[1]

        def serve():
            while True:
                try:
                    connection, _ = cls.listener.accept()
                except OSError:
                    return
                try:
                    with server.wrap_socket(connection, server_side=True):
                        pass
                except (OSError, ssl.SSLError):
                    connection.close()

        threading.Thread(target=serve, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.listener.close()
        cls.directory.cleanup()

    def test_a_certificate_of_the_lab_ca_for_the_host_verifies(self):
        cert = tls.served("bss.lab.localhost", port=self.port, cafile=self.ca)
        self.assertEqual(cert["issuer"], "commonName=ca")
        self.assertEqual(cert["dns"], ["bss.lab.localhost"])

    def test_another_ca_or_another_host_is_refused(self):
        with self.assertRaisesRegex(lab.LabError, "no certificate of the lab CA"):
            tls.served("bss.lab.localhost", port=self.port, cafile=self.other)
        with self.assertRaisesRegex(lab.LabError, "no certificate of the lab CA"):
            tls.served("grafana.lab.localhost", port=self.port, cafile=self.ca)


class SmokeTests(unittest.TestCase):
    def prepaid_smoke(self, base):
        return subprocess.run(  # noqa: S603 - the interpreter and a repository script
            [sys.executable, "-B", str(SCRIPTS / "mcp-prepaid-smoke.py"), base],
            env={"MCP_SMOKE_TOKEN": "t", "PATH": "/usr/bin:/bin"},
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )

    def test_the_prepaid_smoke_takes_the_lab_host_and_still_refuses_a_deployed_one(self):
        """#787: the lab's MCP URL is https://bss.lab.localhost:8443, a loopback name
        (RFC 6761); any other host is still refused before a request is sent."""
        refused = self.prepaid_smoke("https://bss.example.org")
        self.assertIn("needs a localhost base URL", refused.stderr)
        # past the guard: it tries to connect (port 9 is closed) instead of refusing
        local = self.prepaid_smoke("http://bss.lab.localhost:9")
        self.assertNotEqual(local.returncode, 0)
        self.assertNotIn("needs a localhost base URL", local.stderr)

    def test_the_smoke_verifies_the_certificate_before_the_https_smokes(self):
        events = []
        with (
            patch.object(workloads, "require_cluster"),
            patch.object(workloads, "built_state", return_value={"build": "b"}),
            patch.object(workloads, "port_forward") as forward,
            patch.object(
                workloads, "script", side_effect=lambda *a, env=None: events.append((a[0], env))
            ),
            patch.object(workloads, "cluster_secret", return_value="s"),
            patch.object(
                workloads, "prepaid_smoke", side_effect=lambda m, t: events.append(("prepaid", t))
            ),
            patch.object(
                workloads, "oauth_smoke", side_effect=lambda m, t: events.append(("oauth", t))
            ),
            patch.object(tls, "ca_file", return_value=Path("/x/ca.crt")),
            patch.object(
                tls,
                "served",
                side_effect=lambda h, cafile: (
                    events.append(("served", h)) or {"dns": ["h"], "notAfter": "n", "issuer": "i"}
                ),
            ),
        ):
            forward.return_value.__enter__.return_value = "http://127.0.0.1:8481"
            self.assertEqual(workloads.cmd_smoke(), 0)
        names = [e[0] for e in events]
        self.assertEqual(
            names,
            [
                "scripts/smoke.sh",
                "served",
                "scripts/web-smoke.sh",
                "scripts/mcp-smoke.sh",
                "prepaid",
                "oauth",
            ],
        )
        trust = tls.trust_env(Path("/x/ca.crt"))
        for name, env in events[2:]:
            with self.subTest(name):
                self.assertLessEqual(trust.items(), env.items())
        self.assertTrue(workloads.INGRESS_URL.startswith("https://"))
        self.assertEqual(workloads.MCP_URL, workloads.INGRESS_URL)


if __name__ == "__main__":
    unittest.main()

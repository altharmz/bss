"""lab_checks.py: the lab's manifest and secret checks (#777).

One deliberately broken fixture per check: a copy of deploy/ (or of compose.prod.yaml or
mk/lab.mk) with one mistake must fail exactly that check, and the repository as it is must
pass all of them. The cases that run kustomize, kubeconform and kube-linter need
`make lab-tools` (the tools and the schemas) and are skipped without it; the rest need
nothing. No test uses the network: the schema install runs against file:// URLs.
"""

import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

import yaml

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import lab  # noqa: E402
import lab_checks as checks  # noqa: E402
import lab_monitoring as monitoring  # noqa: E402
import lab_workloads  # noqa: E402

ROOT = SCRIPTS.parent
IDENTITY = ("-c", "user.name=t", "-c", "user.email=t@t")
# Built here, never written as one string: the repository holds no private-key marker.
KEY_MARKER = "-----BEGIN " + "RSA PRIVATE KEY-----"


def installed():
    """Whether make lab-tools ran: the three tools and current schemas."""
    try:
        for name in ("kustomize", "kubeconform", "kube-linter"):
            lab.tool(name)
        checks.schema_dir()
    except lab.LabError:
        return False
    return True


TOOLS = installed()
needs_tools = unittest.skipUnless(TOOLS, "needs make lab-tools (the tools and the schemas)")


def git(directory, *args):
    return subprocess.run(  # noqa: S603
        ["git", *IDENTITY, *args],  # noqa: S607
        cwd=directory,
        capture_output=True,
        text=True,
        check=True,
    ).stdout


class Fixture(unittest.TestCase):
    """A copy of deploy/, compose.prod.yaml and mk/lab.mk to break one thing in."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="bss-lab-checks-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        shutil.copytree(ROOT / "deploy", self.root / "deploy")
        shutil.copy(ROOT / "compose.prod.yaml", self.root / "compose.prod.yaml")
        (self.root / "mk").mkdir()
        shutil.copy(ROOT / "mk" / "lab.mk", self.root / "mk" / "lab.mk")
        self.deploy = self.root / "deploy"
        self.k8s = self.deploy / "k8s"
        # without the loadtest component (#786), which would repeat every failure of the
        # local overlay under its own render; the tests of components write their own
        shutil.rmtree(self.k8s / "components")

    def edit(self, relative, old, new):
        path = self.root / relative
        text = path.read_text()
        self.assertIn(old, text, f"the fixture no longer has {old!r} in {relative}")
        path.write_text(text.replace(old, new, 1))

    def write(self, relative, text):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def failures(self):
        """{check name: message} of every failed check over the fixture."""
        found = checks.run_checks(
            k8s=self.k8s,
            deploy=self.deploy,
            compose=self.root / "compose.prod.yaml",
            lab_mk=self.root / "mk" / "lab.mk",
            linter_config=self.deploy / "kube-linter.yaml",
            report=lambda line: None,
        )
        return dict(found)

    def assertFails(self, expected, contains):
        found = self.failures()
        self.assertEqual(sorted(found), sorted(expected), found)
        for name in expected:
            self.assertIn(contains, found[name])


@needs_tools
class ChecksTests(Fixture):
    def test_the_repository_passes_every_check(self):
        lines = []
        found = checks.run_checks(report=lines.append)
        self.assertEqual(found, [])
        self.assertTrue(any("kubeconform overlays/local: ok" in line for line in lines), lines)

    def test_the_unchanged_fixture_passes(self):
        self.assertEqual(self.failures(), {})

    def test_render_a_missing_resource(self):
        self.edit("deploy/k8s/base/kustomization.yaml", "  - web.yaml\n", "  - gone.yaml\n")
        self.assertFails(["render overlays/local"], "gone.yaml")

    def test_kubeconform_an_unknown_field_is_refused_strictly(self):
        self.edit("deploy/k8s/base/worker.yaml", "  replicas: 2\n", "  replica: 2\n")
        self.assertFails(["kubeconform overlays/local"], "additional properties 'replica'")

    def test_kubeconform_a_crd_field_against_the_operator_schema(self):
        self.edit("deploy/k8s/base/database.yaml", "  instances: 1", "  instance: 1")
        self.assertFails(["kubeconform overlays/local"], "Cluster bss-db is invalid")

    def test_kubeconform_a_kind_without_a_pinned_schema(self):
        self.write(
            "deploy/k8s/base/policy.yaml",
            "apiVersion: scheduling.k8s.io/v1\nkind: PriorityClass\nmetadata:\n"
            "  name: bss-high\nvalue: 1000\n",
        )
        self.edit(
            "deploy/k8s/base/kustomization.yaml",
            "  - web.yaml\n",
            "  - web.yaml\n  - policy.yaml\n",
        )
        self.assertFails(["kubeconform overlays/local"], "could not find schema for PriorityClass")

    def test_kube_linter_a_writable_root_filesystem(self):
        self.edit(
            "deploy/k8s/base/web.yaml",
            "readOnlyRootFilesystem: true",
            "readOnlyRootFilesystem: false",
        )
        self.assertFails(["kube-linter overlays/local"], "no-read-only-root-fs")

    def test_kube_linter_uses_the_reviewed_config(self):
        config = yaml.safe_load((self.deploy / "kube-linter.yaml").read_text())
        self.assertNotIn("schema-validation", config["checks"].get("include", []))
        self.assertFalse(config["checks"].get("addAllBuiltIn"))
        config["checks"]["exclude"] = []  # the reviewed exclusion is what keeps the Job valid
        (self.deploy / "kube-linter.yaml").write_text(yaml.safe_dump(config))
        self.assertFails(["kube-linter overlays/local"], "job-ttl-seconds-after-finished")

    def test_a_secret_with_data_under_deploy(self):
        self.write(
            "deploy/k8s/base/secret.yaml",
            "apiVersion: v1\nkind: Secret\nmetadata:\n  name: bss-app-secrets\n"
            "stringData:\n  BSS_SERVICE_SECRET: not-a-real-value\n",
        )
        self.edit(
            "deploy/k8s/base/kustomization.yaml",
            "  - web.yaml\n",
            "  - web.yaml\n  - secret.yaml\n",
        )
        found = self.failures()
        # kubeconform refuses it too: no Secret schema is pinned, as none may be rendered
        expected = [
            "kubeconform overlays/local",
            "no Secret in overlays/local",
            "secrets under deploy/",
        ]
        self.assertEqual(sorted(found), expected)
        self.assertIn(
            "deploy/k8s/base/secret.yaml: a Secret with stringData", found["secrets under deploy/"]
        )
        self.assertNotIn("not-a-real-value", "".join(found.values()))

    def test_an_empty_secret_in_the_render(self):
        self.write(
            "deploy/k8s/base/secret.yaml", "apiVersion: v1\nkind: Secret\nmetadata:\n  name: x\n"
        )
        self.edit(
            "deploy/k8s/base/kustomization.yaml",
            "  - web.yaml\n",
            "  - web.yaml\n  - secret.yaml\n",
        )
        found = self.failures()
        self.assertEqual(
            sorted(found), ["kubeconform overlays/local", "no Secret in overlays/local"]
        )
        self.assertIn("Secret/x", found["no Secret in overlays/local"])

    def test_a_private_key_anywhere_under_deploy(self):
        self.write("deploy/k3d/tls.key", f"{KEY_MARKER}\nMIIB\n")
        self.assertFails(
            ["secrets under deploy/"], "deploy/k3d/tls.key: holds private-key material"
        )

    def test_the_overlay_rule(self):
        self.edit(
            "deploy/k8s/overlays/local/kustomization.yaml",
            "        path: /spec/storage/storageClass\n",
            "        path: /spec/bootstrap/initdb/database\n",
        )
        self.assertFails(["overlay rule (K-04)"], "overlays/local: patches: Cluster add")

    def test_compose_drift(self):
        self.edit(
            "compose.prod.yaml",
            "      LOG_LEVEL: info\n",
            "      LOG_LEVEL: info\n      NEW_SETTING: x\n",
        )
        self.assertFails(["compose drift"], "app: NEW_SETTING is in compose.prod.yaml")

    def test_lab_targets_not_in_ops(self):
        self.edit("mk/lab.mk", "lab-status: ## [lab]", "lab-status: ## [ops]")
        self.assertFails(["lab targets not in ops"], "lab-status is in the ops group")

    def test_a_component_is_rendered_and_checked_with_the_local_overlay(self):
        self.write(
            "deploy/k8s/components/loadtest/kustomization.yaml",
            "apiVersion: kustomize.config.k8s.io/v1alpha1\nkind: Component\npatches:\n"
            "  - target:\n      kind: Deployment\n      name: worker\n    patch: |-\n"
            "      - op: add\n        path: /spec/template/spec/containers/0/envFrm\n"
            "        value: []\n",
        )
        self.assertFails(
            ["kubeconform overlays/local+components/loadtest", "overlay rule (K-04)"], "envFrm"
        )

    def test_a_second_component_breaks_the_overlay_rule(self):
        self.write(
            "deploy/k8s/components/fast-clock/kustomization.yaml",
            "apiVersion: kustomize.config.k8s.io/v1alpha1\nkind: Component\nlabels:\n"
            "  - pairs: {clock: fast}\n",
        )
        self.assertFails(["overlay rule (K-04)"], "the only component allowed is loadtest")

    def test_a_hand_edited_monitoring_rule_is_out_of_date(self):
        self.edit("deploy/k8s/monitoring/rules.yaml", "for: 5m", "for: 1m")
        self.assertFails(["monitoring files generated"], "make lab-monitoring-generate")

    def test_a_monitor_field_against_the_chart_s_schema(self):
        self.edit(
            "deploy/k8s/monitoring/monitors.yaml", "      interval: 30s", "      intervl: 30s"
        )
        self.assertFails(["kubeconform monitoring"], "intervl")

    def test_a_chart_image_by_tag_is_refused(self):
        self.edit(
            "deploy/k8s/monitoring/stack-values.yaml",
            "  image:\n    sha: ",
            "  image:\n    shaa: ",
        )
        self.assertFails(["monitoring chart images by digest"], "not pinned by digest")

    def test_the_tools_get_no_network(self):
        environment = checks.offline_env()
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
            self.assertEqual(environment[key], checks.OFFLINE)
        self.assertEqual(environment["NO_PROXY"], "")


class SchemaTests(unittest.TestCase):
    def test_file_names_follow_kubeconform(self):
        cases = {
            ("ConfigMap", "v1"): "configmap-v1.json",
            ("Deployment", "apps/v1"): "deployment-apps-v1.json",
            ("Ingress", "networking.k8s.io/v1"): "ingress-networking-v1.json",
            ("Cluster", "postgresql.cnpg.io/v1"): "cluster-postgresql-v1.json",
            ("Middleware", "traefik.io/v1alpha1"): "middleware-traefik-v1alpha1.json",
        }
        for (kind, version), name in cases.items():
            self.assertEqual(checks.schema_name(kind, version), name)

    def test_a_crd_schema_becomes_strict(self):
        crd = {
            "kind": "CustomResourceDefinition",
            "spec": {
                "group": "example.io",
                "names": {"kind": "Thing"},
                "versions": [
                    {
                        "name": "v1",
                        "schema": {
                            "openAPIV3Schema": {
                                "type": "object",
                                "properties": {
                                    "spec": {
                                        "type": "object",
                                        "properties": {
                                            "size": {"type": "string", "nullable": True},
                                            "free": {
                                                "type": "object",
                                                "x-kubernetes-preserve-unknown-fields": True,
                                                "properties": {"a": {"type": "string"}},
                                            },
                                            "list": {
                                                "type": "array",
                                                "items": {
                                                    "type": "object",
                                                    "properties": {"b": {}},
                                                },
                                            },
                                        },
                                    }
                                },
                            }
                        },
                    }
                ],
            },
        }
        ((name, schema),) = checks.crd_schemas(yaml.safe_dump(crd))
        self.assertEqual(name, "thing-example-v1.json")
        spec = schema["properties"]["spec"]
        self.assertIs(schema["additionalProperties"], False)
        self.assertIs(spec["additionalProperties"], False)
        self.assertEqual(spec["properties"]["size"]["type"], ["string", "null"])
        self.assertNotIn("additionalProperties", spec["properties"]["free"])
        self.assertIs(spec["properties"]["list"]["items"]["additionalProperties"], False)

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="bss-lab-schemas-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def serve(self, name, data):
        path = self.root / "remote" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return lab.Tool(f"schema-{name}", "v1", path.as_uri(), hashlib.sha256(data).hexdigest())

    def test_install_verifies_every_source_and_a_bad_one_installs_nothing(self):
        target = self.root / "schemas"
        good = self.serve("configmap-v1", b'{"type": "object"}')
        with contextlib.redirect_stdout(io.StringIO()):
            checks.install_schemas(target, self.root / "cache", core=[good], crds=(), charts=())
        self.assertEqual(json.loads((target / "configmap-v1.json").read_text()), {"type": "object"})
        self.assertEqual(checks.schema_dir(target), target)
        bad = lab.Tool("schema-x", "v1", good.url, "0" * 64)
        with (
            self.assertRaisesRegex(lab.LabError, "checksum mismatch"),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            checks.install_schemas(
                target, self.root / "cache", core=[good, bad], crds=(), charts=()
            )
        self.assertEqual(sorted(p.name for p in target.iterdir()), ["PINS", "configmap-v1.json"])

    def test_the_monitoring_crds_are_read_from_the_chart(self):
        crd = yaml.safe_dump(
            {
                "kind": "CustomResourceDefinition",
                "spec": {
                    "group": "monitoring.coreos.com",
                    "names": {"kind": "PodMonitor"},
                    "versions": [{"name": "v1", "schema": {"openAPIV3Schema": {}}}],
                },
            }
        )
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode="w:gz") as packed:
            for name, text in (
                (f"{monitoring.CHART_CRDS}crd-podmonitors.yaml", crd),
                ("kube-prometheus-stack/templates/other.yaml", "kind: ConfigMap\n"),
            ):
                info = tarfile.TarInfo(name)
                info.size = len(text.encode())
                packed.addfile(info, io.BytesIO(text.encode()))
        texts = checks.crd_texts(monitoring.CHART, archive.getvalue())
        self.assertEqual(texts, [crd])
        self.assertEqual(checks.crd_texts(lab_workloads.CNPG, b"kind: X\n"), ["kind: X\n"])

    def test_an_unquoted_equals_sign_in_a_crd_is_a_string(self):
        crd = (
            "kind: CustomResourceDefinition\nspec:\n  group: g.io\n  names: {kind: T}\n"
            "  versions:\n    - name: v1\n      schema:\n        openAPIV3Schema:\n"
            "          type: string\n          enum:\n            - =\n            - '!='\n"
        )
        ((_, schema),) = checks.crd_schemas(crd)
        self.assertEqual(schema["enum"], ["=", "!="])

    def test_missing_or_stale_schemas_name_make_lab_tools(self):
        with self.assertRaisesRegex(lab.LabError, "run make lab-tools"):
            checks.schema_dir(self.root / "none")
        (self.root / "old").mkdir()
        (self.root / "old" / "PINS").write_text("an earlier pin set\n")
        with self.assertRaisesRegex(lab.LabError, "out of date: run make lab-tools"):
            checks.schema_dir(self.root / "old")

    def test_every_pin_is_a_sha256_over_https(self):
        for tool in [*checks.core_tools(), *checks.CRD_SOURCES]:
            self.assertTrue(tool.url.startswith("https://"), tool.url)
            self.assertRegex(tool.sha256, r"^[0-9a-f]{64}$")
        self.assertIn(checks.SCHEMA_COMMIT, checks.core_tools()[0].url)


class FindingTests(unittest.TestCase):
    def test_secret_findings_name_the_file_and_never_the_value(self):
        cases = {
            "kind: Secret\ndata:\n  password: c2VjcmV0\n": "a Secret with data",
            "kind: Secret\nstringData:\n  password: value\n": "a Secret with stringData",
            "kind: SealedSecret\nspec:\n  encryptedData:\n    a: b\n": "a SealedSecret",
            f"key: |\n  {KEY_MARKER}\n": "private-key material",
        }
        for text, reason in cases.items():
            with self.subTest(reason):
                found = checks.secret_findings("deploy/x.yaml", text)
                self.assertEqual(len(found), 1, found)
                self.assertIn(reason, found[0])
                self.assertTrue(found[0].startswith("deploy/x.yaml: "))
                for value in ("c2VjcmV0", "value", "MIIB"):
                    self.assertNotIn(value, found[0])
        for text in (
            "kind: Secret\nmetadata:\n  name: by-reference-only\n",
            "kind: ConfigMap\ndata:\n  LOG_LEVEL: info\n",
            "secretKeyRef:\n  name: bss-app-secrets\n",
        ):
            self.assertEqual(checks.secret_findings("deploy/x.yaml", text), [])

    def docs(self, **config):
        container = {"envFrom": [{"configMapRef": {"name": "c"}}], "env": [{"name": "B"}]}
        deployments = [
            {
                "kind": "Deployment",
                "metadata": {"name": name},
                "spec": {"template": {"spec": {"containers": [container]}}},
            }
            for name in ("api", "worker", "mcp")
        ]
        return [*deployments, {"kind": "ConfigMap", "metadata": {"name": "c"}, "data": config}]

    def test_drift_every_setting_reaches_its_workload_or_is_allowed(self):
        compose = yaml.safe_dump({"services": {"app": {"environment": {"A": 1, "B": 2, "C": 3}}}})
        self.assertEqual(checks.drift_findings(compose, self.docs(A="1"), {("app", "C"): "r"}), [])
        found = checks.drift_findings(compose, self.docs(A="1"), {})
        self.assertEqual(len(found), 1)
        self.assertIn("app: C is in compose.prod.yaml but not in Deployment/api", found[0])

    def test_drift_a_stale_allowance_or_an_unknown_service(self):
        compose = yaml.safe_dump(
            {"services": {"app": {"environment": {"A": 1}}, "cron": {"environment": {"A": 1}}}}
        )
        found = checks.drift_findings(
            compose, self.docs(A="1"), {("app", "A"): "now in the lab", ("app", "Z"): "gone"}
        )
        self.assertEqual(
            found,
            [
                "compose service cron: no lab workload plays it (ROLES in lab_checks.py)",
                "DRIFT_ALLOWED: app A is in the lab now; remove it",
                "DRIFT_ALLOWED: app Z is no longer in compose.prod.yaml",
            ],
        )

    def test_every_allowance_has_a_reason(self):
        for key, reason in checks.DRIFT_ALLOWED.items():
            self.assertGreater(len(reason), 20, key)

    def test_lab_targets(self):
        good = "a: ## [lab] one\nb: ## [lab] two\n"
        self.assertEqual(checks.lab_target_findings(good), [])
        self.assertEqual(
            checks.lab_target_findings("a: ## [lab] one\nb: ## [test] two\n"),
            ["mk/lab.mk: b is in the test group, not lab"],
        )
        self.assertTrue(checks.lab_target_findings("a: ## no group\n"))
        self.assertTrue(checks.lab_target_findings(""))


class CommitRepository(unittest.TestCase):
    """A throwaway repository with one clean commit under deploy/."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="bss-lab-scan-")
        self.addCleanup(directory.cleanup)
        self.repo = Path(directory.name)
        self.environment = {
            key: value for key, value in os.environ.items() if not key.startswith("GIT_")
        }
        self.git("init", "-q")
        self.commit({"deploy/k8s/a.yaml": "kind: ConfigMap\ndata:\n  A: b\n"})

    def git(self, *args):
        return subprocess.run(  # noqa: S603
            ["git", *IDENTITY, *args],  # noqa: S607
            cwd=self.repo,
            capture_output=True,
            text=True,
            check=True,
            env=self.environment,
        ).stdout

    def commit(self, files):
        for name, text in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.git("add", "-A")
        self.git("commit", "-qm", "x")
        return self.git("rev-parse", "HEAD").strip()


class ScanCommitTests(CommitRepository):
    """The pre-push scan (scripts/pre-push.sh) of the deploy/ files a commit adds or changes."""

    def scan(self, commit):
        return subprocess.run(  # noqa: S603
            [sys.executable, "-B", str(SCRIPTS / "lab_checks.py"), "scan-commit", commit],
            cwd=self.repo,
            capture_output=True,
            text=True,
            check=False,
            env=self.environment,
        )

    def test_a_commit_with_secret_material_under_deploy_is_named(self):
        commit = self.commit(
            {
                "deploy/k8s/s.yaml": "kind: Secret\ndata:\n  password: c2VjcmV0\n",
                "deploy/k3d/tls.key": f"{KEY_MARKER}\n",
                "docs/k.md": f"{KEY_MARKER}\n",  # outside deploy/: not this scan's
            }
        )
        result = self.scan(commit)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.splitlines(),
            [
                "deploy/k3d/tls.key: holds private-key material",
                "deploy/k8s/s.yaml: a Secret with data (K-12: lab secrets are generated in the"
                " cluster)",
            ],
        )
        self.assertNotIn("c2VjcmV0", result.stdout)

    def test_a_clean_commit_and_a_deletion_are_not(self):
        clean = self.commit({"deploy/k8s/b.yaml": "kind: ConfigMap\ndata:\n  B: c\n"})
        self.assertEqual(self.scan(clean).stdout, "")
        (self.repo / "deploy/k8s/a.yaml").unlink()
        self.git("add", "-A")
        self.git("commit", "-qm", "rm")
        self.assertEqual(self.scan(self.git("rev-parse", "HEAD").strip()).stdout, "")


class PrePushTests(CommitRepository):
    """scripts/pre-push.sh refuses a push of such a commit, naming the file only."""

    def push(self):
        hook_dir = self.repo / "scripts"
        hook_dir.mkdir(exist_ok=True)
        for name in (
            "pre-push.sh",
            "lab_checks.py",
            "lab.py",
            "lab_autoscaling.py",
            "lab_gitops.py",
            "lab_logs.py",
            "lab_traces.py",
            "lab_manifests.py",
            "lab_monitoring.py",
            "lab_tls.py",
            "lab_workloads.py",
        ):
            shutil.copy(SCRIPTS / name, hook_dir / name)
        head = self.git("rev-parse", "HEAD").strip()
        return subprocess.run(  # noqa: S603
            ["bash", str(hook_dir / "pre-push.sh")],  # noqa: S607
            cwd=self.repo,
            input=f"refs/heads/x {head} refs/heads/x {'0' * 40}\n",
            capture_output=True,
            text=True,
            check=False,
            env=self.environment,
        )

    def test_the_hook_refuses_secret_material_under_deploy(self):
        self.commit({"deploy/k8s/s.yaml": "kind: Secret\nstringData:\n  token: abc123\n"})
        result = self.push()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("deploy/k8s/s.yaml: a Secret with stringData", result.stderr)
        self.assertNotIn("abc123", result.stderr)

    def test_the_hook_passes_clean_manifests(self):
        self.commit({"deploy/k8s/b.yaml": "kind: ConfigMap\ndata:\n  B: c\n"})
        result = self.push()
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()

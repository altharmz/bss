"""lab_workloads.py (#775): the generated secrets, what lab-secrets sends where, the image
digest, the operator pin, the install order and the restore's name check.

No test talks to a cluster or Docker: kubectl is replaced by a recorder.
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import lab  # noqa: E402
import lab_workloads as workloads  # noqa: E402

ROOT = SCRIPTS.parent


def repository_state():
    """Every file git sees in the clone, tracked, untracked and ignored."""
    return subprocess.run(  # noqa: S603 - fixed read-only git command
        ["git", "-C", str(ROOT), "status", "--porcelain", "--ignored", "--untracked-files=all"],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
    ).stdout


class SecretTests(unittest.TestCase):
    def values(self, generated):
        return [
            value
            for _, data in generated.values()
            for key, value in data.items()
            if key != "username"
        ]

    def test_every_secret_is_at_least_32_url_safe_characters(self):
        generated = workloads.generate_secrets()
        self.assertEqual(set(generated), {"bss-db-credentials", "bss-app-secrets"})
        self.assertEqual(
            set(generated["bss-app-secrets"][1]),
            {"BSS_SERVICE_SECRET", "BSS_SMOKE_SECRET", "BSS_METRICS_TOKEN"},
        )
        self.assertEqual(generated["bss-db-credentials"][0], "kubernetes.io/basic-auth")
        self.assertEqual(generated["bss-db-credentials"][1]["username"], "bss")
        for value in self.values(generated):
            self.assertGreaterEqual(len(value), 32)
            self.assertRegex(value, r"^[A-Za-z0-9_-]+$")  # safe inside DATABASE_URL

    def test_values_are_random_never_repeated(self):
        seen = [v for _ in range(50) for v in self.values(workloads.generate_secrets())]
        self.assertEqual(len(seen), len(set(seen)))

    def run_secrets(self, existing):
        calls = []

        def kubectl(*args, text_input=None, **_):
            calls.append((args, text_input))
            missing = args[:3] == ("-n", "bss", "get") and args[4] not in existing
            return SimpleNamespace(returncode=1 if missing else 0, stdout="", stderr="")

        with (
            patch.object(workloads, "require_cluster"),
            patch.object(workloads, "kubectl", side_effect=kubectl),
        ):
            self.assertEqual(workloads.cmd_secrets(), 0)
        return calls

    def test_secrets_go_to_the_cluster_through_stdin_and_nothing_is_written_here(self):
        before = repository_state()
        with tempfile.TemporaryDirectory() as home, patch.dict("os.environ", {"HOME": home}):
            calls = self.run_secrets(existing=())
        self.assertEqual(repository_state(), before)
        applied = [json.loads(text) for args, text in calls if args == ("apply", "-f", "-")]
        self.assertEqual(len(applied), 2)
        for payload in applied:
            (secret,) = payload["items"]
            self.assertEqual(secret["kind"], "Secret")
            self.assertEqual(secret["metadata"]["namespace"], "bss")
            # the values are only in the stdin payload, never on a command line
            for key, value in secret["stringData"].items():
                if key == "username":
                    continue
                self.assertFalse([args for args, _ in calls if any(value in a for a in args)])
        self.assertEqual(calls[0][0][:2], ("apply", "-f"))  # the namespace first
        self.assertTrue(calls[0][0][2].endswith("deploy/k8s/base/namespace.yaml"))

    def test_existing_secrets_are_kept(self):
        calls = self.run_secrets(existing=("bss-db-credentials", "bss-app-secrets"))
        self.assertFalse([args for args, _ in calls if args == ("apply", "-f", "-")])


class BuildTests(unittest.TestCase):
    def test_the_pushed_repository_digest_is_found(self):
        digest = "sha256:" + "b" * 64
        listed = ["other/bss@sha256:" + "c" * 64, f"localhost:5050/bss@{digest}"]
        self.assertEqual(workloads.repo_digest(listed, "localhost:5050/bss"), digest)
        with self.assertRaises(lab.LabError):
            workloads.repo_digest(["localhost:5050/bss@sha256:short"], "localhost:5050/bss")

    def test_without_a_build_apply_says_what_to_run(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(workloads, "IMAGE_STATE", Path(directory) / "image.json"),
            self.assertRaisesRegex(lab.LabError, "make lab-build"),
        ):
            workloads.built_image()

    def test_the_image_state_lives_outside_the_repository(self):
        self.assertFalse(workloads.IMAGE_STATE.is_relative_to(ROOT))


class OperatorTests(unittest.TestCase):
    def test_the_operator_is_verified_and_pinned_by_digest(self):
        self.assertTrue(workloads.CNPG.url.startswith("https://github.com/cloudnative-pg/"))
        self.assertRegex(workloads.CNPG.sha256, r"^[0-9a-f]{64}$")
        self.assertIn(workloads.CNPG.version, workloads.CNPG_IMAGE)
        manifest = f"image: {workloads.CNPG_IMAGE}\nvalue: {workloads.CNPG_IMAGE}\n"
        with patch.object(lab, "fetch", return_value=manifest.encode()) as fetch:
            pinned = workloads.operator_manifest()
        self.assertIs(fetch.call_args.args[0], workloads.CNPG)
        self.assertEqual(pinned.count(f"{workloads.CNPG_IMAGE}@{workloads.CNPG_DIGEST}"), 2)

    def test_a_manifest_without_the_pinned_image_is_refused(self):
        with (
            patch.object(lab, "fetch", return_value=b"image: something/else:1\n"),
            self.assertRaises(lab.LabError),
        ):
            workloads.operator_manifest()


class OrderTests(unittest.TestCase):
    def test_database_before_the_migration_before_the_workloads(self):
        docs = [
            {"kind": "Deployment", "metadata": {"name": "api"}},
            {"kind": "Job", "metadata": {"name": "bss-migrate"}},
            {"kind": "Cluster", "metadata": {"name": "bss-db"}},
            {"kind": "Namespace", "metadata": {"name": "bss"}},
        ]
        rest, jobs, deployments = workloads.phases(docs)
        self.assertEqual([d["kind"] for d in rest], ["Cluster", "Namespace"])
        self.assertEqual([d["kind"] for d in jobs], ["Job"])
        self.assertEqual([d["kind"] for d in deployments], ["Deployment"])

    def test_a_failed_migration_stops_the_install(self):
        job = {"kind": "Job", "metadata": {"name": "bss-migrate"}, "spec": {}}

        def kubectl(*args, **_):
            status = {"status": {"failed": 1}} if "get" in args else {}
            return SimpleNamespace(returncode=0, stdout=json.dumps(status), stderr="")

        with (
            patch.object(workloads, "kubectl", side_effect=kubectl),
            patch.object(workloads, "apply"),
            self.assertRaisesRegex(lab.LabError, "job/bss-migrate failed"),
        ):
            workloads.migrate([job])


class RestoreTests(unittest.TestCase):
    def test_the_dump_name_is_checked(self):
        with tempfile.TemporaryDirectory() as directory:
            dumps = Path(directory)
            (dumps / "seed100k.dump").write_bytes(b"PGDMP")
            (dumps / "empty.dump").write_bytes(b"")
            with patch.object(workloads, "DUMPS", dumps):
                self.assertEqual(workloads.dump_path("seed100k"), dumps / "seed100k.dump")
                for name in ("", "../seed100k", "a/b", "-x", "missing", "empty"):
                    with self.subTest(name), self.assertRaises(lab.LabError):
                        workloads.dump_path(name)

    def test_the_restore_runs_as_bss_without_owners_or_privileges(self):
        script = workloads.RESTORE_SCRIPT
        self.assertIn("createdb --owner=bss bss", script)
        self.assertIn("--no-owner --no-privileges --role=bss --exit-on-error", script)
        self.assertIn("ANALYZE", script)
        self.assertIn("trap 'rm -f", script)  # the copied dump never stays on the volume


if __name__ == "__main__":
    unittest.main()

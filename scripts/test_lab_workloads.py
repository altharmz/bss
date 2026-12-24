"""lab_workloads.py (#775): the generated secrets, what lab-secrets sends where, the image
digests, the operator pin, the install order and the restore's name check; the two
images, the smoke through the ingress and the Playwright run (#776).

No test talks to a cluster or Docker: kubectl is replaced by a recorder.
"""

import base64
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import lab  # noqa: E402
import lab_autoscaling  # noqa: E402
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
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "image.json"
            # none; the state of #775 (the bss image only); the web image missing
            for content in (
                None,
                {"image": "r/bss@sha256:" + "a" * 64, "digest": "sha256:" + "a" * 64},
                {"images": {workloads.LOCAL_IMAGE: "x"}, "build": "abc"},
            ):
                if content is not None:
                    state.write_text(json.dumps(content))
                with (
                    self.subTest(content),
                    patch.object(workloads, "IMAGE_STATE", state),
                    self.assertRaisesRegex(lab.LabError, "make lab-build"),
                ):
                    workloads.built_images()

    def run_build(self, dirty):
        commands = []

        def run(args, capture=False, **_):
            commands.append(args)
            tag = args[-1]
            name = tag.split("/", 1)[1].split(":")[0]
            listed = json.dumps(
                [f"localhost:5050/{name}@sha256:" + ("a" if name == "bss" else "b") * 64]
            )
            return SimpleNamespace(stdout=listed if capture else "")

        revision = "0123456789abcdef"
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(workloads, "IMAGE_STATE", Path(directory) / "image.json"),
            patch.object(workloads, "require_cluster"),
            patch.object(workloads, "git", side_effect=[revision, " M x" if dirty else ""]),
            patch.object(lab, "run", side_effect=run),
        ):
            self.assertEqual(workloads.cmd_build(), 0)
            return commands, workloads.built_state()

    def test_build_pushes_both_images_and_records_their_digests(self):
        commands, state = self.run_build(dirty=True)
        builds = [c for c in commands if c[:2] == ["docker", "build"]]
        self.assertEqual(len(builds), 2)
        self.assertIn("runtime", builds[0])
        web = builds[1]
        self.assertEqual(web[web.index("-f") + 1], str(ROOT / "docker" / "web" / "Dockerfile"))
        # the UI's bss-build marker is the build, which scripts/web-smoke.sh checks
        self.assertIn("BSS_BUILD=0123456789ab-dirty", web)
        self.assertEqual(web[-2:], ["localhost:5050/bss-web:0123456789ab-dirty", str(ROOT)])
        pushes = [c[-1] for c in commands if c[:2] == ["docker", "push"]]
        self.assertEqual(
            pushes,
            ["localhost:5050/bss:0123456789ab-dirty", "localhost:5050/bss-web:0123456789ab-dirty"],
        )
        self.assertEqual(state["build"], "0123456789ab-dirty")
        self.assertEqual(
            state["images"],
            {
                workloads.LOCAL_IMAGE: f"{workloads.LOCAL_IMAGE}@sha256:" + "a" * 64,
                workloads.LOCAL_WEB_IMAGE: f"{workloads.LOCAL_WEB_IMAGE}@sha256:" + "b" * 64,
            },
        )
        _, clean = self.run_build(dirty=False)
        self.assertEqual(clean["build"], "0123456789ab")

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

    def test_an_autoscaled_deployment_at_0_is_raised_to_its_minimum(self):
        api = {"kind": "Deployment", "metadata": {"name": "api"}, "spec": {}}
        worker = {"kind": "Deployment", "metadata": {"name": "worker"}, "spec": {"replicas": 2}}
        hpa = {
            "kind": "HorizontalPodAutoscaler",
            "metadata": {"name": "api"},
            "spec": {
                "scaleTargetRef": {"apiVersion": "apps/v1", "kind": "Deployment", "name": "api"},
                "minReplicas": 2,
            },
        }
        docs = [api, worker, hpa]
        self.assertEqual(workloads.floor_replicas(api, docs), 2)
        self.assertIsNone(workloads.floor_replicas(worker, docs))  # the apply sets it
        calls = []

        def kubectl(*args, **_):
            calls.append(args)
            out = "0" if "get" in args else ""
            return SimpleNamespace(returncode=0, stdout=out, stderr="")

        with (
            patch.object(workloads, "kubectl", side_effect=kubectl),
            patch.object(workloads, "apply"),
        ):
            workloads.start_workloads([api, worker], docs)
        self.assertIn(("-n", "bss", "scale", "deployment/api", "--replicas=2"), calls)
        self.assertFalse([c for c in calls if "scale" in c and "deployment/worker" in c])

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


class SmokeTests(unittest.TestCase):
    def test_lab_smoke_goes_through_the_ingress(self):
        scripts, events = [], []
        secret = "s" * 43

        @contextmanager
        def port_forward(service, port):
            events.append(f"forward {service}")
            yield f"http://127.0.0.1:{port}"
            events.append(f"closed {service}")

        def script(*args, env=None):
            scripts.append((args, env))
            events.append(args[0])

        encoded = SimpleNamespace(stdout=base64.b64encode(secret.encode()).decode())
        with (
            patch.object(workloads, "require_cluster"),
            patch.object(workloads, "expected_build", return_value="abc-dirty"),
            patch.object(workloads, "port_forward", port_forward),
            patch.object(workloads, "script", side_effect=script),
            patch.object(workloads, "kubectl", return_value=encoded) as kubectl,
            patch.object(workloads, "prepaid_smoke") as prepaid,
            patch.object(workloads, "oauth_smoke") as oauth,
            patch.object(workloads.lab_tls, "ca_file", return_value=Path("/x/ca.crt")),
            patch.object(
                workloads.lab_tls,
                "served",
                return_value={"dns": ["h"], "notAfter": "n", "issuer": "i"},
            ),
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(workloads.cmd_smoke(), 0)
        trust = workloads.lab_tls.trust_env(Path("/x/ca.crt"))
        url, mcp = workloads.INGRESS_URL, workloads.MCP_URL
        self.assertEqual(
            [args for args, _ in scripts],
            [
                ("scripts/smoke.sh", "http://127.0.0.1:8481"),
                ("scripts/web-smoke.sh", url, "abc-dirty"),
                ("scripts/mcp-smoke.sh", mcp, "caddy"),
            ],
        )
        # only smoke.sh uses the port-forward; nothing else talks to a port-forward of mcp
        self.assertEqual(events[:3], ["forward api", "scripts/smoke.sh", "closed api"])
        # the smoke secret goes to the web smoke in its environment, never on a command line
        self.assertEqual(scripts[1][1], {"BSS_SMOKE_SECRET": secret, **trust})
        self.assertFalse([a for args, _ in scripts for a in args if secret in a])
        self.assertFalse([a for a in kubectl.call_args.args if secret in a])
        prepaid.assert_called_once_with(mcp, trust)
        oauth.assert_called_once_with(mcp, trust)


WEB = workloads.LOCAL_WEB_IMAGE
APP = workloads.LOCAL_IMAGE
NEW = "sha256:" + "f" * 64  # the last lab-build's web image (image.json)
OLD = "sha256:" + "e" * 64  # the web image the root's earlier values deploy


class FakeRegistry:
    """The lab registry's v2 API: tags of bss-web and their manifest digests."""

    def __init__(self, tags):
        self.tags, self.calls = tags, []

    def __call__(self, path, method="GET"):
        self.calls.append((method, path))
        if path == "bss-web/tags/list":
            return {}, json.dumps({"name": "bss-web", "tags": list(self.tags)}).encode()
        tag = path.rsplit("/", 1)[1]
        return {"Docker-Content-Digest": self.tags[tag]}, b""


class ExpectedBuildTests(unittest.TestCase):
    """make lab-smoke checks the build the lab deploys, not the last lab-build's (#830)."""

    built = {"images": {APP: f"{APP}@sha256:{'a' * 64}", WEB: f"{WEB}@{NEW}"}, "build": "f5bd4173c54e"}

    def expected(self, deployed, registry, built=built):
        def state():
            if built is None:
                raise lab.LabError("no lab images recorded: run make lab-build")
            return built

        with (
            patch.object(workloads, "deployed_images", return_value=deployed),
            patch.object(workloads, "built_state", side_effect=state),
        ):
            return workloads.expected_build(call=registry)

    def test_the_recorded_build_when_the_lab_deploys_it(self):
        registry = FakeRegistry({})
        deployed = dict(self.built["images"])
        self.assertEqual(self.expected(deployed, registry), "f5bd4173c54e")
        self.assertEqual(registry.calls, [])  # no registry call needed

    def test_a_root_back_on_earlier_digests_expects_their_build(self):
        # after make lab-bench-api / lab-bench-release: image.json names the benchmark's
        # build, the root Application the earlier one; GET / carries the earlier one
        registry = FakeRegistry({"e2c46b5314ca": OLD, "f5bd4173c54e": NEW})
        deployed = {APP: f"{APP}@sha256:{'b' * 64}", WEB: f"{WEB}@{OLD}"}
        self.assertEqual(self.expected(deployed, registry), "e2c46b5314ca")
        # without image.json (another workstation's lab-build) the registry still names it
        self.assertEqual(self.expected(deployed, registry, built=None), "e2c46b5314ca")

    def test_an_unknown_deployed_build_fails_and_never_skips(self):
        deployed = {APP: f"{APP}@sha256:{'b' * 64}", WEB: f"{WEB}@{OLD}"}
        for tags in ({"f5bd4173c54e": NEW}, {"x": OLD, "y": OLD}):
            with self.subTest(tags=tags), self.assertRaisesRegex(lab.LabError, "unknown"):
                self.expected(deployed, FakeRegistry(tags))
        with self.assertRaisesRegex(lab.LabError, "not a make lab-build image"):
            self.expected({APP: "a", WEB: "nginx:latest"}, FakeRegistry({}))


class E2ETests(unittest.TestCase):
    def test_playwright_runs_the_pinned_image_against_the_ingress(self):
        image = workloads.playwright_image()
        compose = (ROOT / "compose.override.yaml").read_text()
        self.assertIn(f"image: {image}", compose)
        command = workloads.playwright_command(image, "vol", Path("/e2e/c"))
        self.assertEqual(command[:4], ["docker", "run", "--rm", "--network"])
        self.assertEqual(command[4], "host")  # the ingress listens on the host's 127.0.0.1
        # plain HTTP: the image's Chromium trusts no CA of ours (#787)
        self.assertIn(f"E2E_BASE_URL={workloads.HTTP_URL}", command)
        self.assertIn("/e2e/c:/web/.e2e:ro", command)
        self.assertIn("vol:/web/node_modules", command)
        self.assertEqual(command[-4:], ["npx", "playwright", "test", "e2e/csp.spec.ts"])
        self.assertTrue((ROOT / "frontend" / command[-1]).is_file())

    def test_the_throwaway_admin_is_disabled_even_when_the_run_fails(self):
        calls = []

        def in_pod(workload, *args, text_input=None, check=True):
            calls.append(args[3])
            return SimpleNamespace(stdout="", stderr="")

        def run(args, **_):
            raise subprocess.CalledProcessError(1, args)

        with (
            patch.object(workloads, "require_cluster"),
            patch.object(workloads, "first_password"),
            patch.object(workloads, "playwright_image", return_value="img"),
            patch.object(workloads, "node_modules_volume", return_value="vol"),
            patch.object(workloads, "in_pod", side_effect=in_pod),
            patch.object(lab, "run", side_effect=run),
            self.assertRaises(subprocess.CalledProcessError),
        ):
            workloads.cmd_e2e()
        self.assertEqual(calls, ["create", "disable"])

    def test_the_first_password_change_goes_through_the_ui_endpoints(self):
        calls = []

        def ui_request(path, body, cookie=None):
            calls.append((path, body, cookie))
            if path.endswith("/session"):
                return 200, "bss_session=tok; HttpOnly; Path=/; SameSite=strict"
            return 204, ""

        with patch.object(workloads, "ui_request", side_effect=ui_request):
            workloads.first_password("e2e-x", "initial-password", "new-password-1")
        self.assertEqual(
            calls,
            [
                (
                    "/internal/v1/session",
                    {"username": "e2e-x", "password": "initial-password"},
                    None,
                ),
                (
                    "/internal/v1/session/password",
                    {"currentPassword": "initial-password", "newPassword": "new-password-1"},
                    "bss_session=tok",
                ),
            ],
        )
        with (
            patch.object(workloads, "ui_request", return_value=(401, "")),
            self.assertRaisesRegex(lab.LabError, "could not sign in"),
        ):
            workloads.first_password("e2e-x", "a", "b")

    def test_the_ui_packages_of_this_task_worktree_are_used(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with (
                patch.object(lab, "ROOT", root),
                self.assertRaisesRegex(
                    lab.LabError, r"workspace \(make local-workspace, or make start-task\)"
                ),
            ):
                workloads.node_modules_volume()
            (root / ".task").mkdir()
            (root / ".task" / "runtime.json").write_text(json.dumps({"task_id": "issue-1-x"}))
            volume = "bss-issue-1-x_web_node_modules"
            with (
                patch.object(lab, "ROOT", root),
                patch.object(lab, "run", return_value=SimpleNamespace(stdout="")),
                self.assertRaisesRegex(lab.LabError, "make web-install"),
            ):
                workloads.node_modules_volume()
            with (
                patch.object(lab, "ROOT", root),
                patch.object(lab, "run", return_value=SimpleNamespace(stdout=volume + "\n")),
            ):
                self.assertEqual(workloads.node_modules_volume(), volume)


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

    def test_a_restore_stops_every_workload_with_a_database_session_first(self):
        """api, the worker and the billing workers (#782), by label (a Deployment that is
        not there yet is no error), before the database is touched."""
        calls = []

        def kubectl(*args, **_):
            calls.append(args)
            out = "bss-db-1" if "cluster" in args else ""
            return SimpleNamespace(returncode=0, stdout=out, stderr="")

        with tempfile.TemporaryDirectory() as directory:
            dump = Path(directory) / "seed.dump"
            dump.write_bytes(b"PGDMP")
            with (
                patch.object(workloads, "dump_path", return_value=dump),
                patch.object(workloads, "require_cluster"),
                patch.object(workloads, "built_images", return_value={}),
                patch.object(workloads, "rendered", return_value=[]),
                patch.object(workloads, "kubectl", side_effect=kubectl),
                patch.object(workloads, "migrate"),
                patch.object(workloads, "start_workloads"),
            ):
                self.assertEqual(workloads.cmd_restore("seed"), 0)
        users = "app.kubernetes.io/component in (api,worker,billing-worker)"
        # before it only reads: the pool's count and whether KEDA scales it (#784)
        first = calls.index(("-n", "bss", "scale", "deployment", "-l", users, "--replicas=0"))
        self.assertFalse(any("exec" in c or "scale" in c for c in calls[:first]))
        self.assertEqual(calls[first + 1][:6], ("-n", "bss", "wait", "--for=delete", "pod", "-l"))
        self.assertEqual(calls[first + 1][6], users)
        self.assertTrue(any("exec" in c for c in calls[first + 2 :]))  # the restore comes after

    def restore_calls(self, scaled_object, replicas="1", held=()):
        """The kubectl calls of a restore, with or without the pool's ScaledObject."""
        calls = []

        def kubectl(*args, **_):
            calls.append(args)
            out = ""
            if "cluster" in args:
                out = "bss-db-1"
            elif "scaledobjects.keda.sh" in args and scaled_object:
                out = json.dumps({"metadata": {"name": "billing-worker"}})
            elif "jsonpath={.spec.replicas}" in args:
                out = replicas
            return SimpleNamespace(returncode=0, stdout=out, stderr="")

        with tempfile.TemporaryDirectory() as directory:
            dump = Path(directory) / "seed.dump"
            dump.write_bytes(b"PGDMP")
            with (
                patch.object(workloads, "dump_path", return_value=dump),
                patch.object(workloads, "require_cluster"),
                patch.object(workloads, "built_images", return_value={}),
                patch.object(workloads, "rendered", return_value=[]),
                patch.object(workloads, "kubectl", side_effect=kubectl),
                patch.object(workloads, "migrate"),
                patch.object(
                    workloads, "start_workloads", side_effect=lambda *_: calls.append("start")
                ),
            ):
                self.assertEqual(workloads.cmd_restore("seed", held=held), 0)
        return calls

    def test_keda_holds_the_pool_at_zero_for_the_restore_and_gets_it_back(self):
        """#784: paused at 0 before the workloads are stopped, so KEDA starts no billing
        worker while the database is replaced; resumed once the workloads are started."""
        pause = ("-n", "bss", "annotate", "--overwrite", "scaledobject/billing-worker",
                 "autoscaling.keda.sh/paused-replicas=0")  # fmt: skip
        resume = ("-n", "bss", "annotate", "scaledobject/billing-worker",
                  "autoscaling.keda.sh/paused-replicas-")  # fmt: skip
        calls = self.restore_calls(scaled_object=True)
        stop = next(i for i, c in enumerate(calls) if "-l" in c and "scale" in c)
        self.assertLess(calls.index(pause), stop)
        self.assertGreater(calls.index(resume), calls.index("start"))
        held = self.restore_calls(scaled_object=True, held=("billing-worker",))
        self.assertIn(pause, held)
        self.assertNotIn(resume, held)  # a held pool stays at 0 for the experiment

    def test_without_keda_the_pool_gets_its_count_back(self):
        """git gives billing-worker no replicas (#784): without KEDA a restore sets the
        count it had back, not the 1 a first apply creates."""
        calls = self.restore_calls(scaled_object=False, replicas="3")
        self.assertFalse(any("annotate" in c for c in calls if c != "start"))
        back = ("-n", "bss", "scale", "deployment/billing-worker", "--replicas=3")
        self.assertGreater(calls.index(back), calls.index("start"))
        calls = self.restore_calls(scaled_object=False, replicas="0")
        self.assertFalse(any("deployment/billing-worker" in c for c in calls if c != "start"))

    def test_a_restore_can_hold_a_deployment_at_zero(self):
        """#783: review-scale restores with the worker held, so its first wake-up comes
        after the billing workers are Ready; the others start as rendered."""
        started = []
        docs = [
            {"kind": "Deployment", "metadata": {"name": "worker"}, "spec": {"replicas": 2}},
            {"kind": "Deployment", "metadata": {"name": "api"}, "spec": {"replicas": 2}},
        ]
        with tempfile.TemporaryDirectory() as directory:
            dump = Path(directory) / "seed.dump"
            dump.write_bytes(b"PGDMP")
            with (
                patch.object(workloads, "dump_path", return_value=dump),
                patch.object(workloads, "require_cluster"),
                patch.object(workloads, "deployed_images", return_value={}),
                patch.object(workloads, "rendered", return_value=docs),
                patch.object(
                    workloads,
                    "kubectl",
                    return_value=SimpleNamespace(returncode=0, stdout="bss-db-1", stderr=""),
                ),
                patch.object(workloads, "migrate"),
                patch.object(
                    workloads, "start_workloads", side_effect=lambda d, _: started.extend(d)
                ),
                patch.object(lab_autoscaling, "scaled_object", return_value=None),
            ):
                self.assertEqual(workloads.cmd_restore("seed", held=("worker",)), 0)
        self.assertEqual(
            {d["metadata"]["name"]: d["spec"]["replicas"] for d in started},
            {"worker": 0, "api": 2},
        )
        self.assertEqual(docs[0]["spec"]["replicas"], 2)  # the rendered one is unchanged

    def test_the_restore_runs_as_bss_without_owners_or_privileges(self):
        script = workloads.RESTORE_SCRIPT
        self.assertIn("createdb --owner=bss bss", script)
        self.assertIn("--no-owner --no-privileges --role=bss --exit-on-error", script)
        self.assertIn("ANALYZE", script)
        self.assertIn("trap 'rm -f", script)  # the copied dump never stays on the volume


class DumpTests(unittest.TestCase):
    def test_a_bad_name_or_an_existing_dump_is_refused_before_the_cluster(self):
        with tempfile.TemporaryDirectory() as directory:
            dumps = Path(directory)
            (dumps / "seed100k.dump").write_bytes(b"PGDMP")
            with (
                patch.object(workloads, "DUMPS", dumps),
                patch.object(workloads, "require_cluster", side_effect=AssertionError),
            ):
                for name in ("", "../x", "a/b", "-x"):
                    with self.subTest(name), self.assertRaisesRegex(lab.LabError, "NAME="):
                        workloads.cmd_dump(name)
                with self.assertRaisesRegex(lab.LabError, "exists"):
                    workloads.cmd_dump("seed100k")
            self.assertEqual((dumps / "seed100k.dump").read_bytes(), b"PGDMP")

    def test_the_dump_is_pg_dump_custom_format_and_lands_whole_or_not_at_all(self):
        def kubectl(*args, **_):
            return SimpleNamespace(stdout="bss-db-1")

        def pg_dump(command, stdout, check):
            self.assertEqual(command[-9:], [
                "exec", "bss-db-1", "-c", "postgres", "--", "pg_dump", "-Fc", "-d", "bss",
            ])  # fmt: skip
            stdout.write(b"PGDMP-data")
            if fail:
                raise subprocess.CalledProcessError(1, command)

        with tempfile.TemporaryDirectory() as directory:
            dumps = Path(directory)
            with (
                patch.object(workloads, "DUMPS", dumps),
                patch.object(workloads, "require_cluster"),
                patch.object(workloads, "kubectl", side_effect=kubectl),
                patch.object(workloads.subprocess, "run", side_effect=pg_dump),
                patch("builtins.print"),
            ):
                fail = True
                with self.assertRaises(subprocess.CalledProcessError):
                    workloads.cmd_dump("settled")
                self.assertEqual(list(dumps.iterdir()), [])
                fail = False
                self.assertEqual(workloads.cmd_dump("settled"), 0)
            self.assertEqual((dumps / "settled.dump").read_bytes(), b"PGDMP-data")
            self.assertEqual([p.name for p in dumps.iterdir()], ["settled.dump"])


if __name__ == "__main__":
    unittest.main()

"""Measurement mode on the lab (scripts/lab_bench.py, K-17, #786): the revision pinned, the
loadtest component on and off, the pinned commit's manifests and their hash, the workloads
stopped and started at their counts. No cluster: kubectl and git are replaced.

The run manifest's format and the comparison are tests/ops/test_bench.py's.
"""

import contextlib
import io
import json
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import lab  # noqa: E402
import lab_bench  # noqa: E402
import lab_gitops as gitops  # noqa: E402
import lab_manifests as manifests  # noqa: E402
import lab_workloads as workloads  # noqa: E402

ROOT = SCRIPTS.parent
SHA = "0123456789abcdef0123456789abcdef01234567"
IMAGES = {
    workloads.LOCAL_IMAGE: f"{workloads.LOCAL_IMAGE}@sha256:{'a' * 64}",
    workloads.LOCAL_WEB_IMAGE: f"{workloads.LOCAL_WEB_IMAGE}@sha256:{'b' * 64}",
}


def deploy_archive():
    """deploy/ of this checkout as `git archive` would give it."""
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as tar:
        tar.add(ROOT / "deploy", arcname="deploy")
    return stream.getvalue()


class PinTests(unittest.TestCase):
    def test_the_revision_is_a_full_commit_given_or_the_one_argo_cd_synced(self):
        root = {"status": {"sync": {"revision": SHA}}}
        self.assertEqual(lab_bench.pinned_revision({}, root), SHA)
        self.assertEqual(lab_bench.pinned_revision({"REVISION": "f" * 40}, root), "f" * 40)
        for wanted in ("master", SHA[:12], "../x"):
            with self.subTest(wanted), self.assertRaisesRegex(lab.LabError, "full commit SHA"):
                lab_bench.pinned_revision({"REVISION": wanted}, root)
        with self.assertRaisesRegex(lab.LabError, "synced no commit"):
            lab_bench.pinned_revision({}, {"status": {}})

    def test_the_pin_sets_every_application_s_revision_and_the_component(self):
        self.assertEqual(
            lab_bench.pin_patch(SHA),
            {
                "spec": {
                    "source": {
                        "targetRevision": SHA,
                        "helm": {"valuesObject": {"revision": SHA, "loadtest": True}},
                    },
                    "syncPolicy": {"automated": gitops.AUTOMATED},
                }
            },
        )
        released = lab_bench.pin_patch("master", loadtest=False)["spec"]["source"]
        self.assertEqual(
            released["helm"]["valuesObject"], {"revision": "master", "loadtest": False}
        )

    def test_the_pin_is_checked_on_what_argo_cd_synced(self):
        def app(revision, components=None):
            source = {"kustomize": {"components": components}} if components else {}
            return {"spec": {"source": source}, "status": {"sync": {"revision": revision}}}

        good = {"bss": app(SHA, [lab_bench.COMPONENT]), "bss-database": app(SHA)}
        self.assertEqual(lab_bench.pin_findings(good, SHA), [])
        stale = {"bss": app("f" * 40, [lab_bench.COMPONENT]), "bss-database": app(SHA)}
        self.assertEqual(lab_bench.pin_findings(stale, SHA), [f"bss synced {'f' * 40}, not {SHA}"])
        plain = {"bss": app(SHA), "bss-database": app(SHA)}
        self.assertEqual(lab_bench.pin_findings(plain, SHA), ["bss has no loadtest component"])

    def test_the_business_date_is_the_configmap_the_component_reads(self):
        doc = lab_bench.configmap("2026-12-21T00:31:00+03:00")
        reference = manifests.FAKE_NOW_ENV["valueFrom"]["configMapKeyRef"]
        self.assertEqual(doc["metadata"]["name"], reference["name"])
        self.assertEqual(doc["data"], {reference["key"]: "2026-12-21T00:31:00+03:00"})
        self.assertEqual(doc["metadata"]["namespace"], workloads.NAMESPACE)


class ManifestHashTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.object(lab_bench, "git_archive", return_value=deploy_archive()) as git:
            cls.docs = lab_bench.pinned_docs(SHA, IMAGES, lab.tool("kustomize"))
        cls.archived = git.call_args.args

    def test_the_pinned_commit_s_deploy_is_rendered_with_the_component_and_the_digests(self):
        self.assertEqual(self.archived, (SHA,))
        worker = manifests.find(self.docs, "Deployment", "worker")["spec"]["template"]["spec"]
        self.assertIn(manifests.FAKE_NOW_ENV, worker["containers"][0]["env"])
        self.assertEqual(worker["containers"][0]["image"], IMAGES[workloads.LOCAL_IMAGE])
        kinds = {d["kind"] for d in self.docs}
        self.assertTrue({"ScaledObject", "ServiceMonitor", "Cluster", "Job"} <= kinds, kinds)

    def test_a_traced_run_s_manifests_have_the_tracing_component(self):
        """#938: a run with the traces profile on is another configuration, and says so."""
        with patch.object(lab_bench, "git_archive", return_value=deploy_archive()):
            docs = lab_bench.pinned_docs(SHA, IMAGES, lab.tool("kustomize"), 0.1)
        api = manifests.find(docs, "Deployment", "api")["spec"]["template"]["spec"]
        names = [e["name"] for e in api["containers"][0]["env"]]
        self.assertIn("BSS_TRACING_URL", names)
        self.assertNotIn("BSS_TRACING_URL", json.dumps(self.docs))
        self.assertNotEqual(lab_bench.manifests_sha256(docs), lab_bench.manifests_sha256(self.docs))

    def test_the_hash_ignores_the_order_and_sees_every_change(self):
        digest = lab_bench.manifests_sha256(self.docs)
        self.assertEqual(lab_bench.manifests_sha256(list(reversed(self.docs))), digest)
        changed = json.loads(json.dumps(self.docs))
        manifests.find(changed, "ConfigMap", "bss-config")["data"]["DB_POOL_SIZE"] = "11"
        self.assertNotEqual(lab_bench.manifests_sha256(changed), digest)


class WorkloadTests(unittest.TestCase):
    def fake(self, counts):
        calls = []

        def kubectl(*args, **_):
            calls.append(args)
            if "get" in args and "deployment" in args:
                items = [
                    {"metadata": {"name": n}, "spec": {"replicas": c}} for n, c in counts.items()
                ]
                return SimpleNamespace(returncode=0, stdout=json.dumps({"items": items}), stderr="")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        return calls, kubectl

    def test_stopped_with_their_counts_and_started_at_them_keda_given_the_pool_back(self):
        counts = {"api": 3, "worker": 2, "billing-worker": 1}
        calls, kubectl = self.fake(counts)
        with (
            patch.object(lab_bench.workloads, "kubectl", side_effect=kubectl),
            patch.object(lab_bench.lab_autoscaling, "pause", return_value=True) as pause,
            patch.object(lab_bench.lab_autoscaling, "resume") as resume,
        ):
            found, keda = lab_bench.stop_database_users()
            self.assertEqual((found, keda), (counts, True))
            pause.assert_called_once_with(0)
            self.assertIn("--replicas=0", calls[1])
            calls.clear()
            lab_bench.start_database_users(found, keda)
        resume.assert_called_once_with()
        scaled = [c for c in calls if "scale" in c]
        self.assertEqual(
            [c[3] for c in scaled], ["deployment/api", "deployment/worker"]
        )  # the pool is KEDA's
        self.assertEqual([c[-1] for c in scaled], ["--replicas=3", "--replicas=2"])

    def test_without_keda_the_pool_gets_its_count_back(self):
        calls, kubectl = self.fake({})
        with (
            patch.object(lab_bench.workloads, "kubectl", side_effect=kubectl),
            patch.object(lab_bench.lab_autoscaling, "resume") as resume,
        ):
            lab_bench.start_database_users({"billing-worker": 2, "worker": 0}, False)
        resume.assert_not_called()
        scaled = [(c[3], c[-1]) for c in calls if "scale" in c]
        self.assertEqual(
            scaled,
            [("deployment/billing-worker", "--replicas=2"), ("deployment/worker", "--replicas=0")],
        )
        waited = [c[4] for c in calls if "rollout" in c]
        self.assertEqual(waited, ["deployment/billing-worker"])


def wake_line(tick, ts="2026-12-24T17:30:19.487Z"):
    """A worker's wake-up log line as app/worker/__main__.py writes it."""
    return json.dumps({"ts": ts, "level": "INFO", "msg": f"wake-up: Tick({tick})"})


FIRST = (
    "backed_off=False, gap=None, retried=[], billed=[datetime.date(2026, 12, 22)], requests=[],"
    " prepaid_renewals=[UUID('a')], prepaid_commands=[UUID('b'), UUID('c')], dunning=[],"
    " deliveries=0, reviewed=None, housekeeping=None, stopped=False,"
    " durations={'billing': 121.484, 'prepaid_commands': 98.147}"
)
SECOND = (
    "backed_off=False, gap=None, retried=[], billed=[], requests=[], prepaid_renewals=[],"
    " prepaid_commands=[], dunning=[], deliveries=0, reviewed=1459, housekeeping=None,"
    " stopped=False, durations={'lifecycle': 12.257, 'notifications': 22.157}"
)
THIRD = SECOND.replace("reviewed=1459", "reviewed=2").replace(
    "{'lifecycle': 12.257, 'notifications': 22.157}", "{'lifecycle': 0.014, 'notifications': 1.022}"
)
BACKED_OFF = (
    "backed_off=True, gap=None, retried=[], billed=[], requests=[], prepaid_renewals=[],"
    " prepaid_commands=[], dunning=[], deliveries=0, reviewed=None, housekeeping=None,"
    " stopped=False, durations={}"
)


class SettledTests(unittest.TestCase):
    """SETTLED=1 (#824): a template settled on the business date, so a copy's first wake-up
    is not the two hours of the day after the dump."""

    BASE = {"dataset": "100k", "dump": "seed", "dump_sha256": "d" * 64, "frozen_at": "t1"}
    DAY = lab_bench.bench.business_date("2026-12-20")

    def test_wake_ups_tell_the_settled_one_from_the_work_of_the_date(self):
        log = "\n".join(
            [
                wake_line(BACKED_OFF),
                wake_line(FIRST),
                '{"ts": "x", "msg": "prepaid command 1 needs top-up"}',
                "not json",
                wake_line(SECOND),
                wake_line(THIRD),
            ]
        )
        found = lab_bench.wake_ups(log)
        self.assertEqual([w["reviewed"] for w in found], [None, 1459, 2])
        self.assertEqual([w["quiet"] for w in found], [False, False, True])
        self.assertEqual(found[0]["seconds"], 219.631)
        self.assertEqual(found[2]["durations"], {"lifecycle": 0.014, "notifications": 1.022})

    def test_a_quick_wake_up_with_prepaid_work_or_a_full_review_is_not_settled(self):
        for tick in (
            THIRD.replace("prepaid_commands=[]", "prepaid_commands=[UUID('b')]"),
            THIRD.replace("requests=[]", "requests=[UUID('r')]"),
            THIRD.replace("billed=[]", "billed=[datetime.date(2026, 11, 5)]"),
            THIRD.replace("reviewed=2", "reviewed=None"),
            SECOND,  # quiet in kind but its review passes took 34 s
        ):
            with self.subTest(tick):
                self.assertEqual([w["quiet"] for w in lab_bench.wake_ups(wake_line(tick))], [False])

    def test_the_dunning_pass_of_every_wake_up_does_not_keep_a_copy_unsettled(self):
        """#824: at 100k every settled wake-up took about 37 s, 33 s of them the dunning
        pass's restorations, and the settle waited for ever."""
        tick = THIRD.replace(
            "{'lifecycle': 0.014, 'notifications': 1.022}",
            "{'lifecycle': 0.002, 'dunning': 33.391, 'notifications': 1.662}",
        ).replace("reviewed=2", "reviewed=0")
        [found] = lab_bench.wake_ups(wake_line(tick))
        self.assertTrue(found["quiet"])
        self.assertEqual(found["seconds"], 35.055)

    def test_the_settled_template_is_named_by_dataset_and_date(self):
        self.assertEqual(lab_bench.settled_template_name("100k", self.DAY), "bench_100k_20261220")

    def test_a_settled_template_is_kept_only_for_its_template_date_and_image(self):
        comment = json.dumps(
            {**self.BASE, "settled": {"date": "2026-12-20", "image": "bss@sha256:a"}}
        )
        self.assertTrue(lab_bench.settled_usable(comment, self.BASE, self.DAY, "bss@sha256:a"))
        other_day = lab_bench.bench.business_date("2026-12-21")
        for base, day, image in (
            ({**self.BASE, "frozen_at": "t2"}, self.DAY, "bss@sha256:a"),  # template renewed
            (self.BASE, other_day, "bss@sha256:a"),
            (self.BASE, self.DAY, "bss@sha256:b"),
        ):
            with self.subTest(base=base, day=day, image=image):
                self.assertFalse(lab_bench.settled_usable(comment, base, day, image))
        self.assertFalse(lab_bench.settled_usable(json.dumps(self.BASE), self.BASE, self.DAY, "x"))
        self.assertFalse(lab_bench.settled_usable("", self.BASE, self.DAY, "x"))

    def test_settle_waits_for_a_quiet_wake_up_and_keeps_the_holder_s_log(self):
        logs = iter(
            [
                wake_line(FIRST),
                "\n".join([wake_line(FIRST), wake_line(SECOND)]),
                "\n".join(
                    [wake_line(FIRST), '{"msg": "prepaid command"}', wake_line(SECOND),
                     wake_line(THIRD)]
                ),
            ]
        )  # fmt: skip
        import lab_experiment as ex

        with (
            tempfile.TemporaryDirectory() as temporary,
            patch.object(ex, "lock_address", return_value="10.0.0.1"),
            patch.object(ex, "pods", return_value=[]),
            patch.object(ex, "holder_pod", return_value="worker-a"),
            patch.object(ex, "psql", return_value=[["0"]]),
            patch.object(
                lab_bench, "kubectl", side_effect=lambda *a, **k: SimpleNamespace(stdout=next(logs))
            ),
            patch.object(lab_bench.time, "sleep") as sleep,
        ):
            found, _ = lab_bench.settle(Path(temporary))
            kept = (Path(temporary) / "settle-worker.log").read_text()
        self.assertEqual(len(found), 3)
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(kept.count("wake-up: "), 3)
        self.assertNotIn("prepaid command", kept)

    def test_settle_times_out_naming_the_kept_log(self):
        import lab_experiment as ex

        with (
            tempfile.TemporaryDirectory() as temporary,
            patch.object(ex, "lock_address", return_value=None),
            patch.object(ex, "pods", return_value=[]),
            patch.object(ex, "holder_pod", return_value=None),
            patch.object(ex, "psql", return_value=[["0"]]),
            patch.object(lab_bench.time, "sleep"),
            patch.object(lab_bench.time, "monotonic", side_effect=[0, 10, 20]),
            self.assertRaisesRegex(lab.LabError, r"did not settle within 15 s: 0 whole wake-ups"),
        ):
            lab_bench.settle(Path(temporary), timeout=15)

    def test_an_existing_settled_template_is_copied_without_settling_again(self):
        comment = json.dumps(
            {**self.BASE, "settled": {"date": "2026-12-20", "image": "bss@sha256:a"}}
        )
        with (
            patch.object(lab_bench, "psql", return_value=[[comment]]) as psql,
            patch.object(lab_bench, "settle") as settle,
        ):
            identity, name = lab_bench.ensure_settled(
                "db-1", "100k", self.DAY, self.BASE, "bss@sha256:a", SHA, [], False, ({}, False),
                Path("/nowhere"),
            )  # fmt: skip
        settle.assert_not_called()
        self.assertEqual(name, "bench_100k_20261220")
        self.assertEqual(identity["settled"]["date"], "2026-12-20")
        self.assertEqual(psql.call_count, 1)

    def test_a_stale_settled_template_is_settled_again_and_frozen(self):
        stale = json.dumps({**self.BASE, "settled": {"date": "2026-12-19", "image": "x"}})
        sql = []

        def psql(pod, text, database="postgres"):
            sql.append(text)
            return [[stale]] if "shobj_description" in text else []

        quiet = [{"ts": "t", "seconds": 1.0, "reviewed": 2, "durations": {}, "quiet": True}]
        with (
            patch.object(lab_bench, "psql", side_effect=psql),
            patch.object(lab_bench.workloads, "migrate") as migrate,
            patch.object(lab_bench, "start_database_users") as start,
            patch.object(lab_bench, "stop_database_users") as stop,
            patch.object(lab_bench, "settle", return_value=(quiet, 7000.0)),
        ):
            identity, name = lab_bench.ensure_settled(
                "db-1", "100k", self.DAY, self.BASE, "bss@sha256:a", SHA, ["job"], False,
                ({"worker": 2}, True), Path("/nowhere"),
            )  # fmt: skip
        self.assertTrue(any('DROP DATABASE "bench_100k_20261220"' in t for t in sql))
        self.assertTrue(any('TEMPLATE "bench_100k"' in t for t in sql))
        self.assertIn('RENAME TO "bench_100k_20261220"', sql[-1])
        migrate.assert_called_once_with(["job"])
        start.assert_called_once_with({"worker": 2}, True)
        stop.assert_called_once_with()
        self.assertEqual(identity["settled"]["seconds"], 7000.0)
        self.assertEqual(identity["settled"]["image"], "bss@sha256:a")
        self.assertEqual(identity["dump_sha256"], "d" * 64)
        self.assertTrue(lab_bench.settled_usable(json.dumps(identity), self.BASE, self.DAY,
                                                 "bss@sha256:a"))  # fmt: skip


class CommandTests(unittest.TestCase):
    def test_prepare_and_release_are_lab_targets_outside_the_sync_pause(self):
        for name in ("bench-prepare", "bench-release"):
            self.assertEqual(lab.COMMANDS[name].__qualname__, "bench.<locals>.command")
        text = (ROOT / "mk" / "lab.mk").read_text()
        self.assertIn("lab-bench-prepare: ## [lab]", text)
        self.assertIn("lab-bench-release: ## [lab]", text)

    def test_release_gives_the_pool_back_to_keda_before_waiting_for_argo_cd(self):
        """#824: a settle stopped by a signal left KEDA paused; Argo CD reported the
        ScaledObject Suspended and the release waited for Healthy forever."""
        order = []
        with (
            patch.object(lab_bench.workloads, "require_cluster"),
            patch.object(lab_bench.gitops, "application", return_value={"spec": {}}),
            patch.object(lab_bench, "saved_state", return_value={"previous": "master"}),
            patch.object(lab_bench, "patch_root"),
            patch.object(
                lab_bench.lab_autoscaling, "resume", side_effect=lambda: order.append("resume")
            ),
            patch.object(
                lab_bench.gitops, "wait_settled", side_effect=lambda: order.append("settled")
            ),
            patch.object(lab_bench, "kubectl"),
            patch.object(lab_bench, "STATE", Path(tempfile.mkdtemp()) / "bench.json"),
            patch("builtins.print"),
        ):
            self.assertEqual(lab_bench.cmd_release(), 0)
        self.assertEqual(order, ["resume", "settled"])

    def test_a_prepare_stopped_after_stopping_the_workloads_starts_them_again(self):
        """#824: a settle stopped by a signal left the api at 0 replicas, and mcp, which
        checks its identity against the api, in a crash loop after the release."""
        out = Path(tempfile.mkdtemp())
        root = {"spec": {"source": {"targetRevision": "master"}}}
        environ = {"DATASET": "100k", "DATE": "2026-12-20", "SETTLED": "1"}
        replaced = {
            (lab_bench.workloads, "dump_path"): Path("/x.dump"),
            (lab_bench.workloads, "require_cluster"): None,
            (lab_bench.gitops, "application"): root,
            (lab_bench, "pinned_revision"): SHA,
            (lab_bench, "ensure_commit"): None,
            (lab_bench.gitops, "deployed_images"): IMAGES,
            (lab_bench.bench, "file_sha256"): "d" * 64,
            (lab_bench.workloads, "apply"): None,
            (lab_bench, "patch_root"): None,
            (lab_bench.gitops, "wait_settled"): {},
            (lab_bench, "pin_findings"): [],
            (lab_bench.gitops, "pause"): None,
            (lab_bench, "pinned_docs"): [],
            (lab_bench.workloads, "phases"): ([], [], []),
            (lab_bench, "manifests_sha256"): "h",
            (lab_bench, "primary"): "db-1",
            (lab_bench, "stop_database_users"): ({"api": 2}, True),
        }
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.dict(lab_bench.os.environ, environ))
            stack.enter_context(patch.object(lab_bench.bench, "OUT", out))
            stack.enter_context(patch.object(lab_bench, "STATE", out / "bench.json"))
            stack.enter_context(patch("builtins.print"))
            for (owner, name), value in replaced.items():
                stack.enter_context(patch.object(owner, name, return_value=value))
            stack.enter_context(
                patch.object(lab_bench, "copy_run_database", side_effect=KeyboardInterrupt)
            )
            start = stack.enter_context(patch.object(lab_bench, "start_database_users"))
            with self.assertRaises(KeyboardInterrupt):
                lab_bench.cmd_prepare()
        start.assert_called_once_with({"api": 2}, True)

    def test_a_held_deployment_stays_at_0_after_the_prepare(self):
        """#862: the worker scaling benchmarks start the worker themselves, so the prepare
        must not (and cannot ask a pod for its clock)."""
        with contextlib.ExitStack() as stack:
            out = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            stack.enter_context(
                patch.dict(lab_bench.os.environ, {"DATASET": "10k", "DATE": "2026-12-21"})
            )
            stack.enter_context(patch.object(lab_bench.bench, "OUT", out))
            stack.enter_context(patch.object(lab_bench, "STATE", out / "bench.json"))
            stack.enter_context(patch("builtins.print"))
            root = {"spec": {"source": {"targetRevision": "master"}}}
            for owner, name, value in (
                (lab_bench.workloads, "dump_path", Path("/x.dump")),
                (lab_bench.workloads, "require_cluster", None),
                (lab_bench.gitops, "application", root),
                (lab_bench, "pinned_revision", SHA),
                (lab_bench, "ensure_commit", None),
                (lab_bench.gitops, "deployed_images", IMAGES),
                (lab_bench.bench, "file_sha256", "d" * 64),
                (lab_bench.workloads, "apply", None),
                (lab_bench, "patch_root", None),
                (lab_bench.gitops, "wait_settled", {}),
                (lab_bench, "pin_findings", []),
                (lab_bench.gitops, "pause", None),
                (lab_bench, "pinned_docs", []),
                (lab_bench.workloads, "phases", ([], [], [])),
                (lab_bench, "manifests_sha256", "h"),
                (lab_bench, "primary", "db-1"),
                (lab_bench, "stop_database_users", ({"api": 2, "worker": 2}, True)),
                (lab_bench, "copy_run_database", ({}, "t", 1.0, 1.0, {}, {"sha256": "s"})),
            ):
                stack.enter_context(patch.object(owner, name, return_value=value))
            start = stack.enter_context(patch.object(lab_bench, "start_database_users"))
            asked = stack.enter_context(patch.object(lab_bench.workloads, "in_pod"))
            # the pods' digests are checked next: far enough
            stack.enter_context(patch.object(lab_bench, "wrong_digests", return_value=["x: y"]))
            with self.assertRaisesRegex(lab.LabError, "other images"):
                lab_bench.cmd_prepare(held=("worker",))
        start.assert_called_once_with({"api": 2, "worker": 0}, True)
        asked.assert_not_called()

    def test_prepare_refuses_a_lab_argo_cd_does_not_manage(self):
        environ = {"DATASET": "10k", "DATE": "2026-12-21"}
        with (
            patch.dict(lab_bench.os.environ, environ),
            patch.object(lab_bench.workloads, "dump_path", return_value=Path("/x.dump")),
            patch.object(lab_bench.workloads, "require_cluster"),
            patch.object(lab_bench.gitops, "application", return_value=None),
            self.assertRaisesRegex(lab.LabError, "make lab-gitops first"),
        ):
            lab_bench.cmd_prepare()

    def test_prepare_refuses_a_bad_dataset_or_date_before_touching_the_lab(self):
        for environ in (
            {"DATASET": "1m", "DATE": "2026-12-21"},
            {"DATASET": "10k", "DATE": "yesterday"},
        ):
            with (
                self.subTest(environ),
                patch.dict(lab_bench.os.environ, environ),
                patch.object(lab_bench.workloads, "require_cluster") as cluster,
                self.assertRaises(lab.LabError),
            ):
                lab_bench.cmd_prepare()
            cluster.assert_not_called()


class DigestTests(unittest.TestCase):
    IMAGES = {"bss": "k3d-bss-lab-registry:5000/bss@sha256:good"}

    @staticmethod
    def listed(*containers):
        items = [
            {
                "metadata": {"name": name},
                "status": {
                    "containerStatuses": [
                        {"image": "k3d-bss-lab-registry:5000/bss@sha256:good", "imageID": image}
                    ]
                },
            }
            for name, image in containers
        ]
        return SimpleNamespace(stdout=json.dumps({"items": items}))

    def test_a_container_still_being_created_is_waited_for(self):
        """#790: the prepare failed on billing workers KEDA was starting (no imageID yet)."""
        answers = iter(
            [
                self.listed(("api-a", "registry@sha256:good"), ("billing-worker-b", "")),
                self.listed(
                    ("api-a", "registry@sha256:good"), ("billing-worker-b", "x@sha256:good")
                ),
            ]
        )
        with (
            patch.object(lab_bench, "kubectl", side_effect=lambda *a, **k: next(answers)),
            patch.object(lab_bench.time, "sleep"),
        ):
            self.assertEqual(lab_bench.wrong_digests(self.IMAGES), [])

    def test_another_digest_is_wrong(self):
        with patch.object(
            lab_bench, "kubectl", return_value=self.listed(("api-a", "x@sha256:old"))
        ):
            self.assertEqual(lab_bench.wrong_digests(self.IMAGES), ["api-a: sha256:old"])

    def test_a_container_that_never_gets_an_image_is_reported(self):
        with (
            patch.object(lab_bench, "kubectl", return_value=self.listed(("w-a", ""))),
            patch.object(lab_bench.time, "sleep"),
            patch.object(lab_bench.time, "monotonic", side_effect=[0, 400]),
        ):
            self.assertEqual(lab_bench.wrong_digests(self.IMAGES), ["w-a: no image after 300 s"])


if __name__ == "__main__":
    unittest.main()

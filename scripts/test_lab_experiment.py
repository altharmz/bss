"""The lab's experiment harness (#780): the phase evaluation, the reconciliation rule, the
choices it makes on the cluster and the report format. No cluster: scripts/lab_experiment.py
is fed made-up k6 rows, pods and reports.
"""

import csv
import gzip
import io
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import lab  # noqa: E402
import lab_experiment as experiment  # noqa: E402

COLUMNS = (
    "metric_name,timestamp,metric_value,check,error,error_code,expected_response,group,method,"
    "name,proto,scenario,service,status,subproto,tls_version,url,extra_tags,metadata"
).split(",")


def k6_csv(path, rows):
    """A gzipped k6 CSV of (metric, unix ms, value, extra_tags[, status, url]) rows."""
    text = io.StringIO()
    writer = csv.DictWriter(text, COLUMNS)
    writer.writeheader()
    for metric, ms, value, tags, *more in rows:
        status, url = (*more, "", "")[:2]
        writer.writerow({"metric_name": metric, "timestamp": ms, "metric_value": value,
                         "extra_tags": tags, "status": status, "url": url})  # fmt: skip
    with gzip.open(path, "wt") as stream:
        stream.write(text.getvalue())


def requests(*rows):
    """Requests of (time, group, ms, failed)."""
    found = experiment.Requests()
    for at, grp, ms, failed in rows:
        found.durations.append((at, grp, ms))
        found.failures.append((at, grp, failed))
    return found


class K6CsvTests(unittest.TestCase):
    def test_durations_and_failures_by_group_without_setup(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "k6.csv.gz"
            k6_csv(
                path,
                [
                    ("http_req_duration", 1000500, 12.5, "step=0&grp=read"),
                    ("http_req_failed", 1000500, 0, "step=0&grp=read"),
                    ("http_req_duration", 1001000, 900, "grp=write&step=0"),
                    ("http_req_failed", 1001000, 1, "grp=write&step=0"),
                    ("http_reqs", 1001000, 1, "grp=write&step=0"),
                    ("http_req_duration", 999000, 30, "grp=setup"),
                    ("http_req_failed", 999000, 0, ""),
                ],
            )
            found = experiment.read_k6_csv(path)
        self.assertEqual(found.durations, [(1000.5, "read", 12.5), (1001.0, "write", 900.0)])
        self.assertEqual(found.failures, [(1000.5, "read", False), (1001.0, "write", True)])

    def test_failed_requests_keep_their_status_and_duration(self):
        """#790: the database experiments accept 503 only, and node-stop asks when a failed
        request started, so each failed request keeps its status (0: no answer) and its
        duration, matched by time, group, URL and status."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "k6.csv.gz"
            k6_csv(
                path,
                [
                    ("http_req_duration", 1000500, 12.5, "grp=read", "200", "http://x/a"),
                    ("http_req_failed", 1000500, 0, "grp=read", "200", "http://x/a"),
                    ("http_req_duration", 1001000, 3.5, "grp=write", "503", "http://x/b"),
                    ("http_req_failed", 1001000, 1, "grp=write", "503", "http://x/b"),
                    ("http_req_duration", 1001000, 60000, "grp=read", "0", "http://x/c"),
                    ("http_req_failed", 1001000, 1, "grp=read", "0", "http://x/c"),
                ],
            )
            found = experiment.read_k6_csv(path)
        self.assertEqual(found.failed, [(1001.0, "write", 503, 3.5), (1001.0, "read", 0, 60000.0)])


class PhaseTests(unittest.TestCase):
    def test_a_window_counts_only_its_own_requests(self):
        rows = [(10 + i * 0.1, "read", 100.0 + i, False) for i in range(100)]
        rows += [(5, "read", 9999.0, True), (30, "read", 9999.0, True)]  # outside
        stats = experiment.window_stats(requests(*rows), 10, 20)
        self.assertEqual(stats["total"]["requests"], 100)
        self.assertEqual(stats["total"]["failed"], 0)
        self.assertEqual(stats["groups"]["read"]["p95"], 194.0)
        self.assertEqual(stats["groups"]["read"]["p99"], 198.0)
        self.assertEqual(stats["seconds"], 10)

    def test_normal_operation_meets_every_target_per_group(self):
        good = [(i, "read", 200.0, False) for i in range(1000)]
        good += [(i, "write", 400.0, False) for i in range(1000)]
        criteria = experiment.normal_criteria(experiment.window_stats(requests(*good), 0, 1000))
        self.assertTrue(experiment.verdict(criteria), criteria)

    def test_a_slow_group_fails_normal_operation(self):
        rows = [(i, "read", 200.0, False) for i in range(100)]
        rows += [(i, "list", 1200.0, False) for i in range(100)]  # p95 over 1 s
        criteria = experiment.normal_criteria(experiment.window_stats(requests(*rows), 0, 100))
        self.assertFalse(experiment.verdict(criteria))
        self.assertFalse(criteria["list: p95 < 1 s, p99 < 1.5 s, errors < 0.1 %"])
        self.assertTrue(criteria["read: p95 < 1 s, p99 < 1.5 s, errors < 0.1 %"])

    def test_errors_at_0_1_percent_fail_the_target(self):
        rows = [(i, "read", 10.0, i == 0) for i in range(1000)]  # 1 of 1000
        stats = experiment.window_stats(requests(*rows), 0, 1000)
        self.assertFalse(experiment.error_rate_below(stats, experiment.ERRORS))
        rows = [(i, "read", 10.0, i == 0) for i in range(1001)]
        stats = experiment.window_stats(requests(*rows), 0, 1001)
        self.assertTrue(experiment.error_rate_below(stats, experiment.ERRORS))

    def test_an_empty_window_never_passes(self):
        stats = experiment.window_stats(requests(), 0, 10)
        self.assertFalse(experiment.verdict(experiment.normal_criteria(stats)))
        self.assertFalse(experiment.error_rate_below(stats, experiment.ERRORS))

    def test_a_phase_passes_only_when_every_criterion_is_true(self):
        self.assertTrue(experiment.phase_report({}, {"a": True})["pass"])
        self.assertFalse(experiment.phase_report({}, {"a": True, "b": False})["pass"])
        self.assertFalse(experiment.phase_report({}, {"a": None})["pass"])


def reconcile_report(**checks):
    return {
        "passed": all(v == 0 for v in checks.values()),
        "checks": [
            {"name": name, "status": "pass" if count == 0 else "fail", "violations": count}
            for name, count in checks.items()
        ],
    }


class ReconcileTests(unittest.TestCase):
    def test_every_check_that_passed_before_must_pass_after(self):
        before = reconcile_report(usage_charges=0, line_tax=526, billing_digest=0)
        after = reconcile_report(usage_charges=0, line_tax=526, billing_digest=0)
        criteria = experiment.reconcile_criteria(before, after, expect_digest=False)
        self.assertTrue(experiment.verdict(criteria), criteria)
        self.assertIn("line_tax: no new violations (known, 526 before)", criteria)
        broken = reconcile_report(usage_charges=3, line_tax=526, billing_digest=0)
        self.assertFalse(experiment.verdict(experiment.reconcile_criteria(before, broken, False)))

    def test_a_known_finding_must_not_grow(self):
        before = reconcile_report(line_tax=526)
        grown = reconcile_report(line_tax=527)
        self.assertFalse(experiment.verdict(experiment.reconcile_criteria(before, grown, False)))

    def test_the_digest_counts_only_against_an_expected_run(self):
        before = reconcile_report(billing_digest=0)
        differs = reconcile_report(billing_digest=2)
        self.assertTrue(experiment.verdict(experiment.reconcile_criteria(before, differs, False)))
        criteria = experiment.reconcile_criteria(before, differs, True)
        self.assertEqual(criteria, {"digest equals the uninterrupted run's": False})

    def test_no_report_after_fails(self):
        self.assertFalse(experiment.verdict(experiment.reconcile_criteria({}, None, False)))

    def test_only_the_after_run_is_given_the_expected_digest(self):
        """#782: the EXPECT= of make lab-experiment reaches make reconcile through the
        environment and MAKEFLAGS; it read it for the run before the experiment too and
        failed on the host path. The command line names it every time."""
        calls = []

        def run(args, env, **_):
            calls.append((args, env))
            return SimpleNamespace(stdout="", stderr="", returncode=0)

        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            fake = SimpleNamespace(secrets=[], dir=out, event=lambda _: None)
            with (
                mock.patch.dict(experiment.os.environ, {"EXPECT": "/somewhere/r.json"}),
                mock.patch.object(experiment, "OUT", out),
                mock.patch.object(experiment.workloads, "cluster_secret", return_value="pw"),
                mock.patch.object(experiment.workloads, "port_forward"),
                mock.patch.object(experiment.subprocess, "run", side_effect=run),
            ):
                experiment.reconcile(fake, "before")
                experiment.reconcile(fake, "after", "2026-11-05", out / "base.json")
        (before, env_before), (after, env_after) = calls
        self.assertNotIn("EXPECT", env_before)
        self.assertNotIn("EXPECT", env_after)
        self.assertEqual([a for a in before if a.startswith("EXPECT=")], ["EXPECT="])
        self.assertIn(f"EXPECT={out / 'base.json'}", after)

    def test_the_business_date_of_the_caller_never_chooses_the_digest(self):
        """#786: make lab-bench-prepare's DATE= (the business date) reached make reconcile
        through the environment and gave the start state the digest of that date, not of
        the latest daily run. The command line names DATE every time."""
        calls = []

        def run(args, env, **_):
            calls.append((args, env))
            return SimpleNamespace(stdout="", stderr="", returncode=0)

        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            fake = SimpleNamespace(secrets=[], dir=out, event=lambda _: None)
            with (
                mock.patch.dict(experiment.os.environ, {"DATE": "2026-12-20"}),
                mock.patch.object(experiment, "OUT", out),
                mock.patch.object(experiment.workloads, "cluster_secret", return_value="pw"),
                mock.patch.object(experiment.workloads, "port_forward"),
                mock.patch.object(experiment.subprocess, "run", side_effect=run),
            ):
                experiment.reconcile(fake, "start")
                experiment.reconcile(fake, "after", "2026-11-05")
        (start, env_start), (after, env_after) = calls
        self.assertNotIn("DATE", env_start)
        self.assertNotIn("DATE", env_after)
        self.assertEqual([a for a in start if a.startswith("DATE=")], ["DATE="])
        self.assertEqual([a for a in after if a.startswith("DATE=")], ["DATE=2026-11-05"])


def pod(name, node, component, ip=None):
    return {"name": name, "node": node, "component": component, "ip": ip}


class ChoiceTests(unittest.TestCase):
    NODES = [
        {"name": "server-0", "control_plane": True},
        {"name": "agent-0", "control_plane": False},
        {"name": "agent-1", "control_plane": False},
        {"name": "agent-2", "control_plane": False},
    ]

    def test_the_drained_agent_holds_no_database_or_mcp_and_the_most_pods(self):
        pods = [
            pod("bss-db-1", "agent-0", "database"),
            pod("api-a", "agent-0", "api"),
            pod("api-b", "agent-1", "api"),
            pod("web-a", "agent-1", "web"),
            pod("worker-a", "agent-2", "worker"),
            pod("web-b", "agent-2", "web"),
            pod("worker-b", "agent-2", "worker"),
            pod("mcp-a", "server-0", "mcp"),
            pod("api-c", "server-0", "api"),
        ]
        # agent-2 has more pods, but agent-1 has an api pod: the experiment is the api's
        self.assertEqual(experiment.choose_drain_node(self.NODES, pods), "agent-1")
        pods.append(pod("api-d", "agent-2", "api"))
        self.assertEqual(experiment.choose_drain_node(self.NODES, pods), "agent-2")

    def test_no_agent_when_each_holds_the_database_or_mcp_or_nothing(self):
        pods = [
            pod("bss-db-1", "agent-0", "database"),
            pod("mcp-a", "agent-1", "mcp"),
            pod("api-a", "server-0", "api"),
        ]
        self.assertIsNone(experiment.choose_drain_node(self.NODES, pods))

    def test_the_lock_holder_is_the_worker_at_the_address(self):
        pods = [pod("api-a", "a", "api", "10.0.0.1"), pod("worker-a", "a", "worker", "10.0.0.2")]
        self.assertEqual(experiment.holder_pod("10.0.0.2", pods), "worker-a")
        self.assertIsNone(experiment.holder_pod("10.0.0.1", pods))
        self.assertIsNone(experiment.holder_pod(None, pods))

    def test_the_run_date_is_the_first_unbilled_one_before_today(self):
        day = experiment.run_date_to_bill(date(2026, 11, 4), date(2026, 12, 19))
        self.assertEqual(day, date(2026, 11, 5))
        with self.assertRaisesRegex(lab.LabError, "no unbilled date"):
            experiment.run_date_to_bill(date(2026, 12, 18), date(2026, 12, 19))
        with self.assertRaisesRegex(lab.LabError, "restore a dataset"):
            experiment.run_date_to_bill(None, date(2026, 12, 19))


class AutoscaleTests(unittest.TestCase):
    HPA = {"minReplicas": 2, "maxReplicas": 5}

    def samples(self, replicas, connections=40):
        return [
            {"t": str(i), "replicas": r, "connections": connections} for i, r in enumerate(replicas)
        ]

    def test_out_and_back_in_within_the_bounds(self):
        facts, criteria = experiment.autoscale_report(
            self.samples([2, 3, 5, 5, 3, 2]), self.HPA, 147
        )
        self.assertTrue(experiment.verdict(criteria), criteria)
        self.assertEqual(facts["most replicas seen"], 5)

    def test_never_scaling_out_or_staying_out_fails(self):
        _, criteria = experiment.autoscale_report(self.samples([2, 2, 2]), self.HPA, 147)
        self.assertFalse(criteria["scaled out above the minimum"])
        _, criteria = experiment.autoscale_report(self.samples([2, 4, 4]), self.HPA, 147)
        self.assertFalse(criteria["back at the minimum"])

    def test_above_the_maximum_or_the_connection_budget_fails(self):
        _, criteria = experiment.autoscale_report(self.samples([2, 6, 2]), self.HPA, 147)
        self.assertFalse(criteria["never above the maximum"])
        _, criteria = experiment.autoscale_report(self.samples([2, 3, 2], 148), self.HPA, 147)
        self.assertFalse(criteria["connections within the budget"])

    def test_failed_samples_are_skipped(self):
        samples = self.samples([2, 3, 2]) + [{"t": "x", "error": "kubectl failed"}]
        _, criteria = experiment.autoscale_report(samples, self.HPA, 147)
        self.assertTrue(experiment.verdict(criteria))


class ReportTests(unittest.TestCase):
    def report(self):
        stats = experiment.window_stats(requests((1, "read", 10.0, False)), 0, 60)
        return {
            "experiment": "pod-kill",
            "started": "2026-12-19T10:00:00+00:00",
            "pass": False,
            "summary": "pod-kill: failed recovery: replacement Ready within 60 s.",
            "environment": {
                "revision": "abc",
                "images": {"bss": "sha256:1", "built from": "abc"},
                "manifests_sha256": "f00",
                "dataset": {"latest daily run": "2026-11-05"},
                "load": "k6 steady 1x",
                "k6_cpuset": "8-9",
            },
            "phases": {
                "normal (before)": experiment.phase_report(stats, {"requests measured": True}),
                "recovery": experiment.phase_report(
                    {},
                    {"replacement Ready within 60 s": False},
                    {"replacement Ready after (s)": 75},
                ),
            },
            "events": [{"t": "2026-12-19T10:05:00+00:00", "event": "pod-kill: api-x killed"}],
        }

    def test_markdown_has_the_verdict_environment_phases_and_events(self):
        text = experiment.markdown(self.report())
        self.assertIn("Verdict: **FAIL**", text)
        self.assertIn("| revision | abc |", text)
        self.assertIn("| images | bss sha256:1, built from abc |", text)
        self.assertIn("## normal (before): pass", text)
        self.assertIn("| read | 1 | 0 | 0.000% | 10.0 | 10.0 |", text)
        self.assertIn("## recovery: FAIL", text)
        self.assertIn("| replacement Ready after (s) | 75 |", text)
        self.assertIn("| replacement Ready within 60 s | FAIL |", text)
        self.assertIn("| 2026-12-19T10:05:00+00:00 | pod-kill: api-x killed |", text)

    def test_the_summary_names_every_failed_criterion(self):
        phases = self.report()["phases"]
        self.assertEqual(
            experiment.summary("pod-kill", phases),
            "pod-kill: failed recovery: replacement Ready within 60 s.",
        )
        phases["recovery"]["criteria"]["replacement Ready within 60 s"] = True
        self.assertEqual(
            experiment.summary("pod-kill", phases),
            "pod-kill: every criterion of every phase passed.",
        )

    def test_the_report_is_json(self):
        json.dumps(self.report())


class SecretTests(unittest.TestCase):
    def test_files_with_a_secret_are_deleted_and_named(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "report.json").write_text('{"ok": 1}')
            (root / "k6.log").write_text("token s3cr3t-value here")
            with gzip.open(root / "k6.csv.gz", "wt") as stream:
                stream.write("password other-secret")
            found = experiment.leaked(root, ["s3cr3t-value", "other-secret", ""])
            self.assertEqual(sorted(found), ["k6.csv.gz", "k6.log"])
            self.assertEqual([p.name for p in root.iterdir()], ["report.json"])

    def test_the_summary_loses_setup_data(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "k6-summary.json"
            path.write_text(json.dumps({"metrics": {}, "setup_data": {"sessions": ["cookie"]}}))
            experiment.strip_setup_data(path)
            self.assertEqual(json.loads(path.read_text()), {"metrics": {}})


class K6CommandTests(unittest.TestCase):
    def test_k6_runs_outside_the_cluster_with_secrets_by_name_only(self):
        run = SimpleNamespace(k6="lab-k6-x", label="lab-pod-kill-20261219T100000",
                              stamp="20261219T100000", admin="lx-admin", prefix="lx-",
                              mult=1)  # fmt: skip
        command = experiment.k6_command(run, "grafana/k6@sha256:0", "steady")
        self.assertEqual(command[:2], ["docker", "run"])
        self.assertIn("--cpuset-cpus", command)
        self.assertEqual(command[command.index("--network") + 1], "host")
        # the values come from the environment of the call, never the command line
        self.assertIn("LOADTEST_OPERATOR_PASSWORD", command)
        self.assertIn("LOADTEST_MCP_TOKENS", command)
        self.assertIn("SHARED_ADDRESS=1", command)
        self.assertIn("MULT=1", command)
        # plain HTTP to the ingress host, which the container's resolver is told (#787)
        self.assertIn("BASE=http://bss.lab.localhost:8480", command)
        self.assertEqual(command[command.index("--add-host") + 1], "bss.lab.localhost:127.0.0.1")
        self.assertIn("csv=/out/lab-pod-kill-20261219T100000/k6.csv.gz", command)

    def test_every_experiment_runs_at_the_1x_peak(self):
        """#806: the peak during the daily billing run is a requirement, so the billing
        experiments no longer run at the billing night's 0.2x."""
        with mock.patch.object(
            experiment, "OUT", Path(self.enterContext(tempfile.TemporaryDirectory()))
        ):
            for name in ("pod-kill", "worker-baseline", *experiment.FAILOVERS):
                run = experiment.Run(name)
                self.assertIn(
                    "MULT=1", experiment.k6_command(run, "grafana/k6@sha256:0", "steady"), name
                )

    def test_the_coordinator_variant_kills_the_lock_holder_with_the_pool_running(self):
        """#782: a failover (the lock holder killed, compared with the worker-baseline
        digest) that needs the billing workers and counts their accounts in the gap."""
        self.assertIn("worker-coordinator-failover", experiment.EXPERIMENTS)
        self.assertEqual(experiment.FAILOVERS, ("worker-failover", "worker-coordinator-failover"))
        self.assertEqual(experiment.WITH_POOL, "worker-coordinator-failover")
        with mock.patch.object(experiment, "kube_json", return_value={"status": {}}):
            self.assertEqual(experiment.pool_ready(), 0)
        with mock.patch.object(
            experiment, "kube_json", return_value={"status": {"readyReplicas": 3}}
        ):
            self.assertEqual(experiment.pool_ready(), 3)

    def test_billing_scale_takes_worker_counts_within_the_pool_maximum(self):
        """#782: the coordinator plus up to pool_max_replicas billing workers."""
        self.assertEqual(experiment.scale_counts("1 2 4", 5), [1, 2, 4])
        self.assertEqual(experiment.scale_counts(experiment.SCALE_WORKERS, 5), [1, 2, 4])
        for bad in ("", "0 1", "1 6", "one", "2 x"):
            with self.subTest(bad), self.assertRaisesRegex(experiment.lab.LabError, "WORKERS="):
                experiment.scale_counts(bad, 5)
        self.assertNotIn(experiment.SCALE, experiment.EXPERIMENTS)  # no load, no phases

    def test_a_measured_pool_is_held_by_keda_when_keda_scales_it(self):
        """#784: billing-scale and review-scale hold the pool at their count with KEDA's
        paused-replicas, and give it back afterwards; without KEDA they scale it."""
        for keda in (True, False):
            with (
                self.subTest(keda=keda),
                mock.patch.object(experiment.lab_autoscaling, "pause", return_value=keda) as pause,
                mock.patch.object(experiment.lab_autoscaling, "resume", return_value=keda),
                mock.patch.object(experiment, "kubectl") as kubectl,
                mock.patch.object(experiment, "wait_for"),
            ):
                experiment.scale_pool(3)
                experiment.release_pool(1)
            pause.assert_called_once_with(3)
            scaled = [c.args for c in kubectl.call_args_list]
            if keda:
                self.assertEqual(scaled, [])
            else:
                self.assertEqual(
                    scaled,
                    [
                        ("-n", "bss", "scale", "deployment/billing-worker", "--replicas=3"),
                        ("-n", "bss", "scale", "deployment/billing-worker", "--replicas=1"),
                    ],
                )

    def test_the_billing_scale_report_has_a_row_per_count(self):
        row = {"workers": 2, "seconds": 900.0, "members": 100000, "per_second": 111.1,
               "speedup": 1.9, "attempt": 1, "reconciled": True, "digest_equal": True}  # fmt: skip
        report = {
            "started": "2026-12-20T10:00:00Z", "pass": True, "summary": "ok", "dump": "d",
            "day": "2026-11-05", "environment": {"revision": "abc"}, "runs": [row],
        }  # fmt: skip
        text = experiment.scale_markdown(report)
        self.assertIn("| 2 | 1 | 900.0 | 100000 | 111.1 | 1.9 | 1 | pass | equal |", text)
        self.assertIn("Verdict: **PASS**", text)

    def test_review_scale_reads_the_wake_ups_durations_and_each_drainers_share(self):
        """#783: the passes' times from the worker's first whole wake-up, the accounts each
        drainer reviewed from the logs."""
        back_off = '{"msg": "wake-up: Tick(backed_off=True, gap=None)"}'
        whole = (
            '{"msg": "wake-up: Tick(backed_off=False, gap=None, reviewed=None, stopped=False,'
            " durations={'billing': 0.012, 'lifecycle': 61.5, 'entitlements': 9.25,"
            " 'housekeeping': 0.003})\"}"
        )
        self.assertIsNone(experiment.wake_up_durations(back_off))
        self.assertEqual(
            experiment.wake_up_durations(back_off + "\n" + whole),
            {"billing": 0.012, "lifecycle": 61.5, "entitlements": 9.25, "housekeeping": 0.003},
        )
        logs = "\n".join(
            [
                "the coordinator reviewed 700 accounts of the lifecycle pass (generation 3)",
                "this billing worker reviewed 650 accounts of the lifecycle pass (generation 3)",
                "this billing worker reviewed 640 accounts of the lifecycle pass (generation 3)",
                "this billing worker reviewed 12 accounts of the entitlements pass (generation 4)",
                "this billing worker billed 5 accounts of the run of 2026-12-19 (attempt 1)",
            ]
        )
        self.assertEqual(
            experiment.reviewed_counts(logs),
            {
                ("coordinator", "lifecycle"): 700,
                ("pool", "lifecycle"): 1290,
                ("pool", "entitlements"): 12,
            },
        )
        self.assertNotIn(experiment.REVIEW_SCALE, experiment.EXPERIMENTS)  # no load, no phases

    def test_the_review_scale_report_has_a_row_per_count(self):
        row = {"workers": 4, "lifecycle": 40.0, "entitlements": 6.0, "review": 46.0,
               "speedup": 2.5, "wake_up": 400.0, "messages": 1200, "reconciled": True,
               "digest_equal": True,
               "accounts": {"lifecycle": {"coordinator": 900, "pool": 2700},
                            "entitlements": {"coordinator": 10, "pool": 30}}}  # fmt: skip
        report = {
            "started": "2026-12-20T10:00:00Z", "pass": True, "summary": "ok", "dump": "d",
            "day": "2026-12-20", "environment": {"revision": "abc"}, "runs": [row],
        }  # fmt: skip
        text = experiment.review_markdown(report)
        self.assertIn(
            "| 4 | 3 | 40.0 | 6.0 | 46.0 | 2.5 | lifecycle 900 / 2700 entitlements 10 / 30 |"
            " 400.0 | 1200 | pass | equal |",
            text,
        )

    def test_the_report_names_the_load(self):
        self.assertIn("steady 1x", experiment.load_description("drain", 1))
        self.assertIn("steady 0.2x", experiment.load_description("worker-failover", 0.2))
        self.assertIn("stress 1x, 2x, 3x, 5x", experiment.load_description("autoscale", 1))

    def test_the_k6_image_is_the_load_tests_pinned_one(self):
        self.assertRegex(experiment.k6_image(), r"^ghcr.io/grafana/k6:[\d.]+@sha256:[0-9a-f]{64}$")

    def test_enough_mcp_tokens_for_the_rate_limit(self):
        self.assertEqual(experiment.mcp_tokens(1), 3)  # 120 calls a minute, 40 per token
        self.assertEqual(experiment.mcp_tokens(5), 15)


class SettledTests(unittest.TestCase):
    def test_only_a_whole_wake_up_counts(self):
        back_off = '{"msg": "wake-up: Tick(backed_off=True, gap=None)", "process": "worker"}'
        missed = '{"msg": "billing dates 2026-11-05 to 2026-12-17 were missed"}'
        whole = '{"msg": "wake-up: Tick(backed_off=False, gap=None)", "process": "worker"}'
        self.assertFalse(experiment.settled(""))
        self.assertFalse(experiment.settled(back_off + "\n" + missed))
        self.assertTrue(experiment.settled(missed + "\n" + whole))


class DailyRunTests(unittest.TestCase):
    """#806: a worker-failover passed with 1 % of the requests failed in the daily run
    before the kill, which no phase judged."""

    def test_the_whole_run_is_judged_but_for_the_takeover(self):
        self.assertEqual(experiment.daily_run_windows(10, 90), {"daily run": (10, 90)})
        self.assertEqual(
            list(experiment.daily_run_windows(10, 90, (30, 45)).values()), [(10, 30), (45, 90)]
        )

    def test_a_billing_experiment_hands_its_windows_to_the_run(self):
        ticks = iter(range(100, 200, 10))
        run = SimpleNamespace(
            admin_session=lambda: "c", event=lambda _t: next(ticks), under_peak={}, day=None
        )
        state = {"id": "r", "status": "completed", "attempt": 1, "members": 5, "ok": 5,
                 "failed": 0, "done": 5}  # fmt: skip
        with (
            mock.patch.object(experiment, "psql", side_effect=[[["2026-11-04"]], [["0", "0"]]]),
            mock.patch.object(experiment, "business_today", return_value=date(2026, 12, 20)),
            mock.patch.object(experiment, "catch_up", return_value=(202, b"")),
            mock.patch.object(experiment, "billing_run", return_value=state),
        ):
            experiment.billing_experiment(run, kill=False)
        self.assertEqual(run.under_peak, {"daily run": (110, 120)})


class AtPeakTests(unittest.TestCase):
    def test_the_1x_experiments_hold_the_api_at_its_maximum(self):
        """#790: from 2 pods the autoscaler scaled out 80 s into the load, and the in-flight
        bound answered 503s in the first normal phase; a plain scale to 5 was taken back to
        3 by the autoscaler, so its minimum is raised."""
        self.assertEqual(
            set(experiment.AT_PEAK),
            {
                "pod-kill",
                "drain",
                "worker-baseline",
                *experiment.FAILOVERS,
                *experiment.RELIABILITY,
            },
        )
        self.assertNotIn("autoscale", experiment.AT_PEAK)  # it starts at the minimum
        calls = []

        def kubectl(*args, **_kwargs):
            calls.append(args)

        def kube_json(*args):
            if args[1] == "hpa":
                return {"spec": {"minReplicas": 2, "maxReplicas": 5}}
            return {"status": {"readyReplicas": 5}}

        run = mock.Mock()
        with (
            mock.patch.object(experiment, "kube_json", side_effect=kube_json),
            mock.patch.object(experiment, "kubectl", side_effect=kubectl),
        ):
            least = experiment.api_at_peak(run)
            experiment.hpa_minimum(least)
        patch = ("-n", experiment.NAMESPACE, "patch", "hpa", "api", "--type=merge", "-p")
        self.assertEqual(calls[0], (*patch, '{"spec": {"minReplicas": 5}}'))
        self.assertEqual(least, 2)
        self.assertEqual(calls[1], (*patch, '{"spec": {"minReplicas": 2}}'))
        run.event.assert_called_once()


class BillingIdleTests(unittest.TestCase):
    LIFECYCLE = (
        '{"msg": "the coordinator reviewed 819 accounts of the lifecycle pass (generation 1)"}'
    )
    COMMANDS = '{"msg": "prepaid command 1f48 needs top-up: required 143.02, available 16.98"}'

    def idle(self, replicas=0, queued="0", log=LIFECYCLE):
        with (
            mock.patch.object(
                experiment, "kube_json", return_value={"status": {"replicas": replicas}}
            ),
            mock.patch.object(experiment, "psql", return_value=[[queued]]),
            mock.patch.object(experiment, "lock_address", return_value="10.0.0.1"),
            mock.patch.object(experiment, "pods", return_value=[]),
            mock.patch.object(experiment, "holder_pod", return_value="worker-1"),
            mock.patch.object(experiment, "kubectl", return_value=mock.Mock(stdout=log)),
        ):
            return experiment.billing_idle()

    def test_the_1x_experiments_wait_for_the_review_after_the_restore(self):
        """#790: drain's first normal phase ran under the first wake-up's prepaid review
        with the pool (5 % errors, p95 2.9 s)."""
        self.assertTrue(self.idle())
        self.assertFalse(self.idle(replicas=2))  # the pool still up
        self.assertFalse(self.idle(queued="1780"))  # accounts left to review
        self.assertFalse(self.idle(log=self.COMMANDS))  # the review not started yet

    def test_the_day_s_prepaid_commands_are_not_waited_for(self):
        self.assertTrue(self.idle(log=self.LIFECYCLE + "\n" + self.COMMANDS))


class WorkerWaitTests(unittest.TestCase):
    """#824: the catch-up's date and the worker's log when a wait on it times out."""

    def test_today_is_the_business_date_in_measurement_mode(self):
        pinned = mock.Mock(returncode=0, stdout="2026-12-20T00:31:00+03:00")
        with mock.patch.object(experiment, "kubectl", return_value=pinned):
            self.assertEqual(experiment.business_today(), date(2026, 12, 20))
        late = mock.Mock(returncode=0, stdout="2026-12-20T22:30:00+00:00")  # 01:30 in Istanbul
        with mock.patch.object(experiment, "kubectl", return_value=late):
            self.assertEqual(experiment.business_today(), date(2026, 12, 21))
        absent = mock.Mock(returncode=1, stdout="")
        with mock.patch.object(experiment, "kubectl", return_value=absent):
            self.assertIsInstance(experiment.business_today(), date)

    def test_a_timeout_keeps_the_lock_holder_s_log_and_names_it(self):
        log = "\n".join(
            [
                '{"level": "INFO", "msg": "prepaid command 1 needs top-up"}',
                '{"level": "WARNING", "msg": "slow worker step lifecycle: 812.4 s"}',
                '{"level": "INFO", "msg": "wake-up: Tick(backed_off=False, gap=None)"}',
            ]
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            mock.patch.object(experiment, "ROOT", Path(temporary)),
            mock.patch.object(experiment, "lock_address", return_value="10.0.0.1"),
            mock.patch.object(experiment, "pods", return_value=[]),
            mock.patch.object(experiment, "holder_pod", return_value="worker-1"),
            mock.patch.object(experiment, "kubectl", return_value=mock.Mock(stdout=log)),
            mock.patch.object(experiment.time, "sleep"),
            mock.patch.object(experiment.time, "monotonic", side_effect=[0, 1, 700]),
        ):
            run = mock.Mock(dir=Path(temporary))
            with self.assertRaisesRegex(
                lab.LabError,
                r"the run of 2026-11-05 to start: not within 600 s; the worker's log:"
                r" timeout-worker-1\.log",
            ):
                experiment.wait_for_worker(run, lambda: None, 600, "the run of 2026-11-05 to start")
            kept = (Path(temporary) / "timeout-worker-1.log").read_text()
        self.assertIn("slow worker step lifecycle", kept)
        self.assertIn("wake-up: Tick", kept)
        self.assertNotIn("prepaid command", kept)

    def test_without_a_holder_every_worker_s_log_is_kept(self):
        workers = [
            {"name": "worker-a", "component": "worker"},
            {"name": "api-b", "component": "api"},
        ]
        with (
            tempfile.TemporaryDirectory() as temporary,
            mock.patch.object(experiment, "lock_address", return_value=None),
            mock.patch.object(experiment, "pods", return_value=workers),
            mock.patch.object(experiment, "holder_pod", return_value=None),
            mock.patch.object(experiment, "kubectl", return_value=mock.Mock(stdout="")),
        ):
            kept = experiment.keep_holder_log(mock.Mock(dir=Path(temporary)), "timeout")
        self.assertEqual([p.name for p in kept], ["timeout-worker-a.log"])

    def test_the_billing_experiments_wait_on_the_worker_with_its_log_kept(self):
        """The waits that timed out in #790's suite go through wait_for_worker."""
        import inspect

        import lab_billing_autoscale

        for function in (experiment.billing_experiment, experiment.cmd_experiment,
                         lab_billing_autoscale.cmd_billing_autoscale):  # fmt: skip
            source = inspect.getsource(function)
            with self.subTest(function.__name__):
                self.assertIn("wait_for_worker(", source)
                if "catch_up(" in source:  # the date a catch-up asks for
                    self.assertIn("business_today()", source)


class RunWatchTests(unittest.TestCase):
    """#880: a run's duration comes from the harness's clock. The worker writes started_at
    and finished_at on its own clock, which measurement mode pins: always equal there."""

    def state(self, status, attempt=1):
        return {"id": "r", "status": status, "attempt": attempt, "members": 100, "ok": 100,
                "failed": 0, "done": 100}  # fmt: skip

    def observed(self, readings):
        """A watch created at 1000 s that reads (time, state) each; psql answers a pinned
        clock's times (0 seconds apart) to whoever asks for them."""
        times = [1000, *(t for t, _ in readings)]
        with (
            mock.patch.object(experiment, "psql", return_value=[["0.0", "100", "100", "1"]]),
            mock.patch.object(
                experiment, "billing_run", side_effect=[state for _, state in readings]
            ),
            mock.patch.object(experiment.time, "sleep"),
            mock.patch.object(experiment.time, "time", side_effect=times),
        ):
            watch = experiment.RunWatch("2026-11-05")
            final = watch.wait(3600)
        return watch, final

    def test_a_pinned_clocks_equal_start_and_end_still_give_the_duration(self):
        watch, final = self.observed(
            [
                (1002, None),  # the worker is asleep: no run yet
                (1036, self.state("running")),
                (1040, self.state("running")),
                (1136, self.state("completed")),
            ]
        )
        self.assertEqual(final["status"], "completed")
        self.assertEqual(watch.seconds, 100)
        self.assertEqual(watch.seconds_from_request, 136)
        self.assertIsNotNone(watch.final)

    def test_a_run_resumed_after_a_failure_ends_with_its_last_attempt(self):
        watch, _ = self.observed([(1010, self.state("failed"))])
        with (
            mock.patch.object(
                experiment, "billing_run",
                side_effect=[self.state("running", 2), self.state("completed", 2),
                             self.state("completed", 2)],
            ),
            mock.patch.object(experiment.time, "time", side_effect=[1020, 1030, 1040]),
        ):  # fmt: skip
            self.assertIsNone(watch.observe())
            self.assertEqual(watch.observe()["attempt"], 2)
            watch.observe()  # reading on does not move the end
        self.assertEqual((watch.started, watch.ended), (1010, 1030))

    def test_the_thread_keeps_watching_after_a_failed_read(self):
        readings = [lab.LabError("the database fails over"), self.state("running"),
                    self.state("completed")]  # fmt: skip
        with mock.patch.object(
            experiment, "billing_run", side_effect=[*readings, *[readings[-1]] * 1000]
        ):
            watch = experiment.RunWatch("2026-11-05", every=0.01)
            watch.start()
            experiment.wait_for(lambda: watch.final, 5, "the run to end", every=0.01)
            watch.close()
        self.assertFalse(watch.thread.is_alive())
        self.assertGreater(watch.seconds, 0)


if __name__ == "__main__":
    unittest.main()

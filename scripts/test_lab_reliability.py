"""The reliability experiments of the lab (#790): rollout, rollback, node-stop, db-failover
and db-outage, their steps and how their failure windows and recoveries are judged. No
cluster: scripts/lab_reliability.py is fed made-up pods, policies, samples and k6 rows,
and the cluster calls are replaced."""

import json
import sys
import time
import unittest
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import yaml

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import lab  # noqa: E402

sys.modules.setdefault("lab", lab)

import lab_experiment as ex  # noqa: E402
import lab_reliability as rel  # noqa: E402

BSS = "k3d-bss-lab-registry:5000/bss@sha256:" + "a" * 64
WEB = "k3d-bss-lab-registry:5000/bss-web@sha256:" + "b" * 64
NEW = "sha256:" + "c" * 64
AT = datetime(2026, 12, 22, 10, tzinfo=UTC).timestamp()


def db_policy():
    """The database's NetworkPolicy as git has it (deploy/k8s/base/networkpolicies.yaml)."""
    path = SCRIPTS.parent / "deploy" / "k8s" / "base" / "networkpolicies.yaml"
    for doc in yaml.safe_load_all(path.read_text()):
        if doc and doc["kind"] == "NetworkPolicy" and doc["metadata"]["name"] == "bss-db":
            return doc["spec"]
    raise AssertionError("no bss-db policy")


def requests(*failed, groups=("read",)):
    """k6's requests: one good request per group per second in [0, 100), and the failed
    ones given as (end time, group, status, ms)."""
    found = ex.Requests()
    for at in range(100):
        for grp in groups:
            found.durations.append((at, grp, 50.0))
            found.failures.append((at, grp, False))
    for at, grp, status, ms in failed:
        found.durations.append((at, grp, ms))
        found.failures.append((at, grp, True))
        found.failed.append((at, grp, status, ms))
    return found


def pod(name, component="api", ready=True, restarts=0, digest=NEW, deleting=False, **extra):
    return {
        "name": name,
        "component": component,
        "node": extra.get("node", "agent-0"),
        "ready": ready,
        "deleting": deleting,
        "restarts": restarts,
        "digests": [digest],
        "created": extra.get("created", "2026-12-22T10:00:00Z"),
    }


def fake_run():
    return SimpleNamespace(event=lambda _text: time.time(), stamp="20261222T100000")


class RegistryTests(unittest.TestCase):
    def test_the_five_experiments_are_the_harness_s_reliability_names(self):
        self.assertEqual(tuple(rel.EXPERIMENTS), ex.RELIABILITY)
        for name in ex.RELIABILITY:
            self.assertIn(name, ex.EXPERIMENTS)
        self.assertTrue(rel.EXPERIMENTS["db-failover"].digest_unchanged)
        self.assertTrue(rel.EXPERIMENTS["db-outage"].digest_unchanged)
        self.assertFalse(rel.EXPERIMENTS["rollout"].digest_unchanged)
        for spec in rel.EXPERIMENTS.values():  # each leaves the lab as it found it
            self.assertIsNotNone(spec.undo)

    def test_the_digest_criterion_is_named_by_the_caller(self):
        before = {"checks": [{"name": "billing_digest", "status": "pass", "violations": 0}]}
        after = {"checks": [{"name": "billing_digest", "status": "fail", "violations": 2}]}
        self.assertEqual(
            ex.reconcile_criteria(before, after, True, "digest unchanged"),
            {"digest unchanged": False},
        )


class WindowTests(unittest.TestCase):
    def stats(self, found):
        return ex.window_stats(found, 0, 100)

    def test_no_failed_request_judges_every_group_but_mcp(self):
        found = requests((50, "mcp", 502, 30.0), groups=("read", "mcp"))
        self.assertEqual(
            rel.no_failed_request(self.stats(found)), {"no failed request (mcp apart)": True}
        )
        self.assertEqual(
            rel.apart_facts(self.stats(found)), {"mcp (judged apart): requests, failed": "101, 1"}
        )
        found = requests((50, "read", 503, 30.0), groups=("read", "mcp"))
        self.assertFalse(rel.no_failed_request(self.stats(found))["no failed request (mcp apart)"])

    def test_an_empty_window_never_passes(self):
        self.assertFalse(
            rel.no_failed_request(ex.window_stats(ex.Requests(), 0, 10))[
                "no failed request (mcp apart)"
            ]
        )

    def test_the_database_experiments_accept_only_503(self):
        key = "every failed request answered 503 (mcp apart)"
        found = requests((10, "read", 503, 3.0), (11, "write", 503, 9.0), (12, "mcp", 502, 1.0))
        criteria, facts = rel.only_503(found, 0, 100)
        self.assertTrue(criteria[key])
        self.assertEqual(facts, {"failed requests by status": {"503": 2}})
        for status in (500, 502, 0):  # an error, a proxy's answer, no answer at all
            criteria, _ = rel.only_503(requests((10, "read", status, 3.0)), 0, 100)
            self.assertFalse(criteria[key], status)
        criteria, _ = rel.only_503(requests((150, "read", 500, 3.0)), 0, 100)  # outside
        self.assertTrue(criteria[key])

    def test_a_request_that_started_after_the_endpoints_changed_is_late(self):
        failed = [(20.0, "read", 0, 15000.0), (40.0, "read", 502, 500.0)]
        # the first started at 5 s, before the pods left the endpoints at 30 s
        self.assertEqual(rel.started_before(failed, 30.0), [(40.0, "read", 502, 500.0)])
        self.assertEqual(rel.started_before(failed, 40.0), [])


class ReleaseTests(unittest.TestCase):
    def test_only_the_bss_image_is_replaced(self):
        new = f"k3d-bss-lab-registry:5000/bss@{NEW}"
        self.assertEqual(rel.with_bss_image([BSS, WEB], new), [new, WEB])
        with self.assertRaisesRegex(lab.LabError, "names no"):
            rel.with_bss_image([WEB], new)

    def test_a_release_is_the_deployed_image_with_a_label_and_its_environment(self):
        built = {}

        def run(args, capture=False, **_):
            if args[:2] == ["docker", "build"]:
                built["dockerfile"] = (Path(args[-1]) / "Dockerfile").read_text()
            if args[:3] == ["docker", "image", "inspect"]:
                return SimpleNamespace(stdout=f'["localhost:5050/bss@{NEW}"]')
            return SimpleNamespace(stdout="")

        with mock.patch.object(rel.lab, "run", side_effect=run):
            reference = rel.push_release(BSS, "broken-x", env=rel.DRILL)
        self.assertEqual(reference, f"k3d-bss-lab-registry:5000/bss@{NEW}")
        lines = built["dockerfile"].splitlines()
        self.assertEqual(lines[0], f"FROM localhost:5050/bss@sha256:{'a' * 64}")
        self.assertIn('LABEL org.opencontainers.image.version="broken-x"', lines)
        self.assertIn("ENV BSS_HEALTH_DRILL=unhealthy", lines)

    def test_a_rollback_is_a_sync_of_the_history_entry_s_source(self):
        source = {"repoURL": "r", "path": "deploy/argocd/bss", "kustomize": {"images": [BSS]}}
        options = ["RespectIgnoreDifferences=true"]
        op = rel.sync_operation("abc", options, source)["operation"]
        self.assertEqual(
            op["sync"],
            {"revision": "abc", "syncStrategy": {"hook": {}}, "syncOptions": options,
             "source": source},
        )  # fmt: skip
        self.assertNotIn("source", rel.sync_operation("abc", options)["operation"]["sync"])

    def test_a_sync_carries_the_application_s_options(self):
        """#790: the first rollout's sync had none, applied the api without `replicas` and
        the api fell from 5 pods to 1; RespectIgnoreDifferences keeps the autoscalers'
        counts."""
        app = {
            "spec": {"syncPolicy": {"syncOptions": ["RespectIgnoreDifferences=true"]}},
            "status": {"sync": {"revision": "abc"}},
        }
        with (
            mock.patch.object(rel.gitops, "application", return_value=app),
            mock.patch.object(rel.gitops, "kubectl") as kubectl,
        ):
            rel.start_sync()
        patch = json.loads(kubectl.call_args.args[-1])
        self.assertEqual(
            patch["operation"]["sync"]["syncOptions"], ["RespectIgnoreDifferences=true"]
        )

    def test_a_sync_leaves_the_held_minimum_of_the_api_alone_until_the_end(self):
        """#825: the rollout's sync put the autoscaler's minimum of git back and the api
        fell from the held 5 pods to 4."""
        app = {"spec": {"ignoreDifferences": [{"kind": "Deployment", "name": "api"}]}}

        def patch(*args):
            app["spec"].update(json.loads(args[-1])["spec"])

        with (
            mock.patch.object(rel.gitops, "application", return_value=app),
            mock.patch.object(rel.gitops, "kubectl", side_effect=patch) as kubectl,
        ):
            rel.ignore_minimum(True)
            rel.ignore_minimum(True)
            held = app["spec"]["ignoreDifferences"]
            rel.ignore_minimum(False)
        self.assertEqual(kubectl.call_count, 2)
        self.assertEqual(held, [{"kind": "Deployment", "name": "api"}, rel.HELD_MINIMUM])
        self.assertEqual(held[1]["jsonPointers"], ["/spec/minReplicas"])
        self.assertEqual(app["spec"]["ignoreDifferences"], [{"kind": "Deployment", "name": "api"}])

    def test_only_an_operation_started_after_the_request_counts(self):
        app = {
            "status": {
                "operationState": {"startedAt": "2026-12-22T10:00:00Z", "phase": "Succeeded"}
            }
        }
        at = AT
        self.assertEqual(rel.sync_phase(app, at), "Succeeded")
        self.assertIsNone(rel.sync_phase(app, at + 30))
        self.assertIsNone(rel.sync_phase({"status": {}}, at))

    def test_every_pod_on_the_release_and_ready(self):
        good = [pod("api-a"), pod("worker-a", "worker"), pod("mcp-a", "mcp")]
        self.assertTrue(rel.on_release(good, NEW))
        self.assertFalse(rel.on_release(good + [pod("api-old", digest="sha256:old")], NEW))
        self.assertFalse(rel.on_release(good + [pod("api-b", ready=False)], NEW))
        self.assertFalse(rel.on_release(good + [pod("api-c", deleting=True)], NEW))
        self.assertTrue(rel.on_release(good + [pod("web-a", "web", digest="sha256:web")], NEW))

    def test_a_release_fails_when_its_pod_is_not_ready_in_time(self):
        created = "2026-12-22T10:00:00Z"
        at = AT
        broken = [pod("api-new", ready=False, created=created), pod("api-old", digest="sha256:o")]
        with mock.patch.object(rel, "bss_pods", return_value=broken):
            self.assertIsNone(rel.failed_release(NEW, 90, now=at + 89))
            self.assertEqual(rel.failed_release(NEW, 90, now=at + 90), ("api-new", at))
        with mock.patch.object(rel, "bss_pods", return_value=[pod("api-new", created=created)]):
            self.assertIsNone(rel.failed_release(NEW, 90, now=at + 300))


class HoldSyncTests(unittest.TestCase):
    @staticmethod
    def app(automated=False, phase="Succeeded"):
        spec = {"syncPolicy": {"automated": {"prune": True}} if automated else {}}
        return {"spec": spec, "status": {"operationState": {"phase": phase}}}

    def test_a_pause_is_repeated_until_nothing_runs_or_is_automated(self):
        """#790: a pause right after a resume raced the root's running sync, which gave the
        Applications their automated sync back."""
        states = iter(
            [
                {"lab": self.app(phase="Running"), "bss": self.app()},
                {"lab": self.app(), "bss": self.app(automated=True)},  # given back
                {"lab": self.app(), "bss": self.app()},
            ]
        )
        with (
            mock.patch.object(rel.gitops, "applications", side_effect=lambda: next(states)),
            mock.patch.object(rel.gitops, "pause") as pause,
            mock.patch.object(rel.time, "sleep"),
        ):
            rel.hold_sync()
        pause.assert_called_once_with()

    def test_it_gives_up_when_an_operation_keeps_running(self):
        running = {"lab": self.app(phase="Running")}
        with (
            mock.patch.object(rel.gitops, "applications", return_value=running),
            mock.patch.object(rel.time, "sleep"),
            mock.patch.object(rel.time, "monotonic", side_effect=[0, 0, 400]),
            self.assertRaisesRegex(lab.LabError, "could not be held off"),
        ):
            rel.hold_sync()


class NodeTests(unittest.TestCase):
    NODES = [
        {"name": "server-0", "control_plane": True},
        {"name": "agent-0", "control_plane": False},
        {"name": "agent-1", "control_plane": False},
        {"name": "agent-2", "control_plane": False},
    ]

    @staticmethod
    def cluster_pod(name, node, namespace="bss", claims=False, **labels):
        return {"namespace": namespace, "name": name, "node": node, "labels": labels,
                "claims": claims, "deleting": False}  # fmt: skip

    def pods(self):
        c = self.cluster_pod
        api = {"app.kubernetes.io/component": "api"}
        return [
            c("bss-db-1", "server-0", claims=True, **{"cnpg.io/cluster": "bss-db"}),
            c("api-a", "agent-0", **api),
            c("web-a", "agent-0", **{"app.kubernetes.io/component": "web"}),
            c("traefik-x", "agent-0", "kube-system", **{"app.kubernetes.io/name": "traefik"}),
            c("prometheus-0", "agent-1", "monitoring", claims=True),
            c("api-b", "agent-1", **api),
            c("mcp-a", "agent-2", claims=True, **{"app.kubernetes.io/component": "mcp"}),
            c("api-c", "agent-2", **api),
        ]

    def test_the_stopped_agent_holds_no_pod_on_a_volume_claim(self):
        # agent-1 holds Prometheus' volume, agent-2 mcp's: agent-0, with an api pod
        self.assertEqual(rel.choose_stop_node(self.NODES, self.pods()), "agent-0")
        # a bss pod on a volume claim on every agent: none to stop
        everywhere = self.pods() + [
            self.cluster_pod(name, node, claims=True)
            for name, node in (("x", "agent-0"), ("y", "agent-1"))
        ]
        self.assertIsNone(rel.choose_stop_node(self.NODES, everywhere))

    def test_prometheus_s_agent_when_every_agent_holds_a_volume(self):
        """#790's suite: the database's primary moved to agent-0 after db-failover, mcp on
        agent-2, Prometheus on agent-1: Prometheus stops with its agent, the bss pods
        never do."""
        c = self.cluster_pod
        moved = self.pods() + [c("bss-db-2", "agent-0", claims=True, **{"cnpg.io/cluster": "x"})]
        self.assertEqual(rel.choose_stop_node(self.NODES, moved), "agent-1")
        self.assertEqual(rel.stuck_on(moved, "agent-1"), ["monitoring/prometheus-0"])
        self.assertEqual(rel.stuck_on(moved, "server-0"), ["bss/bss-db-1"])

    def test_errors_only_from_requests_in_flight_on_the_stopped_node(self):
        key = (
            "errors only from requests in flight on the node or sent to it before its pods"
            " left the endpoints and the ingress followed"
        )
        # the pods left the endpoints at 30 s; a 504 that started at 5 s, a request with no
        # answer that started at 40 s (a keep-alive connection through the node)
        found = requests((35.0, "read", 504, 30000.0), (100.0, "write", 0, 60000.0))
        criteria, facts = rel.node_stop_judge(found, 0, 200, 30.0)
        self.assertTrue(criteria[key])
        self.assertEqual(facts["of them, no answer (a connection through the stopped node)"], 1)
        # a 503 that started after the pods were gone is not from the node
        found = requests((35.0, "read", 504, 30000.0), (150.0, "read", 503, 20.0))
        criteria, facts = rel.node_stop_judge(found, 0, 200, 30.0)
        self.assertFalse(criteria[key])
        self.assertEqual(facts["of them, answered otherwise or later"], {"503": 1})
        # never out of the endpoints: never judged a pass
        self.assertFalse(rel.node_stop_judge(requests(), 0, 200, None)[0][key])

    def test_the_ingress_has_a_moment_to_follow_the_endpoints(self):
        """#930: Traefik applies a change of the endpoints up to 2.2 s later (measured)."""
        within = f"of them, 502 or 504 within {rel.INGRESS_LAG:g} s, before the ingress followed"

        def judge(began, status):
            found = requests((began + 20.0, "read", status, 20_000.0))
            criteria, facts = rel.node_stop_judge(found, 0, 200, 30.0)
            return all(criteria.values()), facts[within]

        limit = 30.0 + rel.INGRESS_LAG
        for status in (502, 504):
            self.assertEqual(judge(30.1, status), (True, 1))
            self.assertEqual(judge(limit, status), (True, 1))
            self.assertEqual(judge(limit + 0.1, status), (False, 0))
        for status in (500, 503):  # not the ingress failing to reach the node
            self.assertEqual(judge(30.1, status), (False, 0))

    def test_the_window_lasts_until_the_hung_connections_are_gone(self):
        """#825: with the pods replaced after 88 s, requests hung on the stopped node ended
        in the normal phase after. An answered error in the longer window still fails."""
        end = rel.node_stop_end(0, 88)
        self.assertEqual(end, rel.HUNG_CONNECTIONS)
        self.assertEqual(rel.node_stop_end(0, 395), 395)
        hung = requests((187, "read", 0, 60_000.0))
        self.assertTrue(all(rel.node_stop_judge(hung, 0, end, 64)[0].values()))
        refused = requests((187, "read", 503, 5.0))
        self.assertFalse(all(rel.node_stop_judge(refused, 0, end, 64)[0].values()))

    def test_the_lab_s_single_replica_services_are_moved_first(self):
        found = rel.singletons_on(self.pods(), "agent-0")
        self.assertEqual(found, [("traefik-x", "app.kubernetes.io/name=traefik")])
        self.assertEqual(rel.singletons_on(self.pods(), "agent-2"), [])

    def move_traefik(self, old, new):
        """move_singletons on agent-0, whose Traefik `old` is replaced by `new`: the calls of
        kubectl, and how often the pods were listed until the move was done."""
        traefik = {"app.kubernetes.io/name": "traefik"}

        def listed(name, node, **state):
            return {**self.cluster_pod(name, node, "kube-system", **traefik), **state}

        going = listed(old, "agent-0", ready=True, deleting=True)
        states = [
            [listed(old, "agent-0", ready=True)],
            [going],  # still Ready while it ends: not the replacement
            [going, listed(new, "agent-1", ready=False)],
            [going, listed(new, "agent-1", ready=True)],
            [listed(new, "agent-1", ready=True)],
        ]
        with (
            mock.patch.object(rel, "all_pods", side_effect=states) as pods,
            mock.patch.object(rel.ex, "kubectl") as kubectl,
            mock.patch.object(rel.ex.time, "sleep"),
        ):
            rel.move_singletons(mock.Mock(), "agent-0")
        return [c.args for c in kubectl.call_args_list], pods.call_count

    def test_the_move_waits_for_the_replacement_and_never_for_the_deleted_pod(self):
        """#929: kubectl wait -l also waited for the deleted pod, and failed when its name
        came after the replacement's."""
        for old, new in (("traefik-z", "traefik-a"), ("traefik-a", "traefik-z")):
            with self.subTest(old=old):
                calls, lists = self.move_traefik(old, new)
                self.assertEqual(lists, 5)
                self.assertEqual(
                    calls,
                    [
                        ("cordon", "agent-0"),
                        ("-n", "kube-system", "delete", "pod", old, "--wait=false"),
                        ("uncordon", "agent-0"),
                    ],
                )

    def test_a_move_that_never_ends_stops_the_experiment_and_uncordons_the_node(self):
        with (
            mock.patch.object(rel, "all_pods", return_value=self.pods()),
            mock.patch.object(rel, "MOVE_LIMIT", 0),
            mock.patch.object(rel.ex, "kubectl") as kubectl,
            self.assertRaisesRegex(rel.lab.LabError, "traefik-x moved off agent-0"),
        ):
            rel.move_singletons(mock.Mock(), "agent-0")
        self.assertEqual(kubectl.call_args.args, ("uncordon", "agent-0"))


class DatabaseTests(unittest.TestCase):
    def test_the_cut_removes_only_the_rule_that_admits_the_workloads(self):
        spec = db_policy()
        cut = rel.cut_spec(spec)
        self.assertEqual(len(cut["ingress"]), len(spec["ingress"]) - 1)
        self.assertFalse(any(rel.app_rule(rule) for rule in cut["ingress"]))
        self.assertEqual(cut["egress"], spec["egress"])  # replication and the API stay
        with self.assertRaisesRegex(lab.LabError, "no rule"):
            rel.cut_spec(cut)

    def test_the_api_back_after_its_last_unready_sample(self):
        api = [(0, (2, 2)), (5, (1, 2)), (8, (0, 2)), (12, (2, 2)), (14, (1, 2)), (20, (2, 2))]
        samples = [(t, {"api": a}) for t, a in api]
        self.assertEqual(rel.api_back_after(samples, 0), (True, 20))
        self.assertEqual(rel.api_back_after(samples[:1], 0), (False, None))
        self.assertEqual(rel.api_back_after(samples[:5], 0), (True, None))

    def outage(self, sessions, ready=0, restarts_after=0):
        """db_outage with the cluster replaced: the calls in order, and the outcome."""
        calls = []
        policy = db_policy()
        reachable = iter([True, False])

        def psql(sql):
            calls.append(("psql", sql))
            if sql == rel.TERMINATE_SQL:
                return [["7"]]
            return [[str(sessions)]]

        pods = [
            [pod("api-a"), pod("worker-a", "worker")],  # before
        ]

        def bss_pods():
            if any(c[0] == "set_policy" and c[1] is policy for c in calls):
                return [pod("api-a"), pod("worker-a", "worker", restarts=restarts_after)]
            if any(c[0] == "psql" and c[1] == rel.TERMINATE_SQL for c in calls):
                return [pod("api-a", ready=ready > 0), pod("worker-a", "worker")]
            return pods[0]

        run = fake_run()
        run.policy = policy
        with (
            mock.patch.object(
                rel, "set_policy", side_effect=lambda s: calls.append(("set_policy", s))
            ),
            mock.patch.object(rel, "database_reachable", side_effect=lambda: next(reachable)),
            mock.patch.object(rel.ex, "psql", side_effect=psql),
            mock.patch.object(rel, "bss_pods", side_effect=bss_pods),
            mock.patch.object(rel, "all_api_ready", return_value=True),
            mock.patch.object(rel.ex, "lock_address", return_value="10.42.0.9"),
            mock.patch.object(rel.ex, "wait_for", side_effect=lambda f, *a, **k: f() or f()),
        ):
            outcome = rel.db_outage(run, seconds=0.2)
        return calls, outcome, policy

    def test_the_outage_cuts_the_port_then_terminates_every_app_session(self):
        calls, outcome, policy = self.outage(sessions=0)
        steps = [c[0] if c[0] == "set_policy" else c[1] for c in calls]
        cut = steps.index("set_policy")
        terminate = steps.index(rel.TERMINATE_SQL)
        self.assertLess(cut, terminate)  # the policy first, so no session comes back
        self.assertEqual(calls[cut][1], rel.cut_spec(policy))
        restored = [c for c in calls if c[0] == "set_policy"][-1][1]
        self.assertIs(restored, policy)
        # pg_stat_activity is sampled during the cut, after the termination
        self.assertIn(rel.APP_SESSIONS_SQL, steps[terminate:])
        self.assertEqual(outcome.facts["app sessions terminated"], 7)
        self.assertTrue(outcome.window["no app session in pg_stat_activity during the cut"])
        self.assertTrue(outcome.window["every api pod unready during the cut"])
        self.assertTrue(all(outcome.criteria.values()), outcome.criteria)

    def test_an_app_session_during_the_cut_fails_it(self):
        _, outcome, _ = self.outage(sessions=1)
        self.assertFalse(outcome.window["no app session in pg_stat_activity during the cut"])

    def test_a_ready_api_pod_during_the_cut_fails_it(self):
        _, outcome, _ = self.outage(sessions=0, ready=1)
        self.assertFalse(outcome.window["every api pod unready during the cut"])

    def test_a_worker_restart_fails_it(self):
        _, outcome, _ = self.outage(sessions=0, restarts_after=1)
        self.assertFalse(
            outcome.criteria["no liveness restart, the workers retried without crashing"]
        )

    def test_the_undo_restores_a_policy_left_cut(self):
        run = fake_run()
        run.policy, run.cut = db_policy(), True
        with mock.patch.object(rel, "set_policy") as set_policy:
            rel.db_outage_undo(run)
            rel.db_outage_undo(run)  # once only
        set_policy.assert_called_once_with(run.policy)

    def test_restarted_counts_only_pods_still_there(self):
        self.assertEqual(rel.restarted({"a": 1, "b": 0}, {"a": 2, "c": 5}), {"a": 1})


class ProbeTests(unittest.TestCase):
    def test_the_watch_samples_until_the_block_ends_and_survives_a_failed_probe(self):
        values = iter([1, None, 3])

        def probe():
            value = next(values, 4)
            if value is None:
                raise lab.LabError("kubectl failed")
            return value

        with rel.Watch(probe, every=0.01) as watch:
            time.sleep(0.1)
        self.assertEqual(watch.values()[:2], [1, 3])
        self.assertIn(None, [v for _, v in watch.samples])

    def test_digests_from_references_and_image_ids(self):
        self.assertEqual(rel.digest_of(BSS), "sha256:" + "a" * 64)
        self.assertEqual(rel.digest_of("docker.io/library/x@sha256:12"), "sha256:12")
        self.assertEqual(rel.digest_of("bss"), "")


if __name__ == "__main__":
    unittest.main()

"""make lab-experiment NAME=billing-autoscale (#784): how the samples, probes and logs it
collects are judged. No cluster."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import lab  # noqa: E402

sys.modules.setdefault("lab", lab)

import lab_billing_autoscale as auto  # noqa: E402
import lab_experiment as ex  # noqa: E402

DAY = "2026-11-05"


def sample(t, replicas=0, ready=None, fallback="False", billing=0, review=0):
    return {
        "t": t,
        "replicas": replicas,
        "ready": replicas if ready is None else ready,
        "hpa_desired": None,
        "active": "False",
        "fallback": fallback,
        "paused": None,
        "max": 4,
        "billing_due": billing,
        "review_due": review,
    }


class IdleTests(unittest.TestCase):
    def test_normal_operation_is_nothing_due_and_no_billing_worker(self):
        good = [sample(t) for t in range(0, 120, 5)]
        self.assertTrue(all(auto.idle_criteria(good).values()))
        busy = [*good, sample(125, replicas=1)]
        self.assertFalse(auto.idle_criteria(busy)["0 billing workers"])
        due = [*good, sample(125, review=3)]
        self.assertFalse(auto.idle_criteria(due)["no accounts due"])
        self.assertFalse(any(auto.idle_criteria([]).values()))

    def test_an_error_sample_is_skipped_not_judged(self):
        samples = [sample(0), {"t": 5, "error": "x"}, sample(10)]
        self.assertEqual([s["t"] for s in auto.window(samples, 0, 10)], [0, 10])
        self.assertEqual(auto.first_at(samples, lambda s: True, 1), 10)
        self.assertIsNone(auto.first_at(samples, lambda s: s["replicas"] > 0))

    def test_the_review_cooldown_is_measured_when_the_review_scaled_out(self):
        samples = [
            sample(0, review=100),
            sample(15, replicas=1, review=80),
            sample(30, replicas=2, review=0),
            sample(330, replicas=2),
            sample(345, replicas=0),
        ]
        facts = auto.review_cooldown(samples, 400)
        self.assertEqual(facts["the review scaled the pool out to"], 2)
        self.assertEqual(facts["pool at 0 after the review's queue emptied (s)"], 315)
        self.assertIn(
            "no", auto.review_cooldown([sample(0)], 400)["the review scaled the pool out"]
        )


class FakeLab:
    """A lab in simulated time: every read takes READ seconds. The Deployment asks for 4
    billing workers at 30 s, all Ready at `ready_at`; the standby takes the lock 10 s after
    the coordinator is deleted."""

    READ = 0.3

    def __init__(self, ready_at):
        self.now, self.ready_at, self.killed_at, self.events = 0.0, ready_at, None, []

    def read(self):
        self.now += self.READ

    def ready(self):
        return self.now >= self.ready_at

    def sleep(self, seconds):
        self.now += seconds

    def event(self, text):
        self.events.append(text)
        return self.now

    def lock_address(self):
        self.read()
        if self.killed_at is None:
            return "10.0.0.1"
        return "10.0.0.2" if self.now >= self.killed_at + 10 else None

    def pods(self):
        self.read()
        workers = [("worker-a", "10.0.0.1", "worker"), ("worker-b", "10.0.0.2", "worker")]
        pool = [(f"bw-{n}", f"10.0.1.{n}", auto.POOL) for n in range(4 if self.now >= 30 else 0)]
        return [
            {
                "name": name,
                "ip": ip,
                "component": component,
                "ready": component == "worker" or self.ready(),
                "deleting": False,
            }
            for name, ip, component in workers + pool
        ]

    def kube_json(self, *args):
        self.read()
        ready = {"readyReplicas": 4} if self.ready() else {}
        return {"spec": {"replicas": 4 if self.now >= 30 else 0}, "status": ready}

    def kubectl(self, *args, **kwargs):
        self.read()
        assert "delete" in args and "worker-a" in args, args
        self.killed_at = self.now

    def run(self):
        with (
            mock.patch.multiple(
                ex,
                lock_address=self.lock_address,
                pods=self.pods,
                kube_json=self.kube_json,
                kubectl=self.kubectl,
                billing_run=lambda day: {"done": 1000},
            ),
            mock.patch.object(
                auto.keda, "scaled_object", return_value={"spec": {"maxReplicaCount": 4}}
            ),
            mock.patch.object(ex.time, "sleep", self.sleep),
            mock.patch.object(ex.time, "monotonic", lambda: self.now),
        ):
            return auto.scale_out_and_kill(self, DAY, 100000)


class CoordinatorKillTests(unittest.TestCase):
    def test_scaling_out_is_more_workers_asked_for_than_ready(self):
        for replicas, ready, expected in ((0, None, False), (1, None, True), (4, 3, True)):
            deployment = {"spec": {"replicas": replicas}, "status": {"readyReplicas": ready}}
            self.assertEqual(auto.scaling_out(deployment), expected)
        self.assertFalse(
            auto.scaling_out({"spec": {"replicas": 4}, "status": {"readyReplicas": 4}})
        )

    def test_the_kill_lands_in_the_scale_out_when_all_turn_ready_at_once(self):
        fake = FakeLab(ready_at=40)  # #894: 0 Ready in one poll, 4 of 4 in the next
        out, killed = fake.run()
        self.assertTrue(all(killed["criteria"].values()), killed)
        self.assertEqual(killed["facts"]["billing workers Ready when killed"], "0 of 4")
        self.assertEqual(killed["facts"]["new lock holder"], "worker-b")
        self.assertLess(fake.killed_at, 33)
        first = out["facts"]["first billing worker Ready after the catch-up (s)"]
        self.assertAlmostEqual(first, 40, delta=3)

    def test_a_pool_complete_by_the_kill_fails_the_criterion(self):
        # Ready while the delete is under way: the reading after the kill tells
        fake = FakeLab(ready_at=1000)
        delete = fake.kubectl

        def slow_delete(*args, **kwargs):
            delete(*args, **kwargs)
            fake.ready_at = fake.now

        fake.kubectl = slow_delete
        _, killed = fake.run()
        self.assertFalse(killed["criteria"]["killed while the pool was scaling out"])


class ScaleInTests(unittest.TestCase):
    def test_open_transactions_are_mapped_to_their_pods(self):
        rows = [["10.0.0.1", "1"], ["10.0.0.2", "0"], ["10.0.0.9", "1"]]
        pods = {"10.0.0.1": "bw-a", "10.0.0.2": "bw-b"}
        self.assertEqual(auto.open_by_pod(rows, pods), {"bw-a": 1, "bw-b": 0})

    def test_a_clean_stop_is_the_signal_then_the_share_of_the_run(self):
        share = (
            f"this billing worker billed 812 accounts of the run of {DAY} (attempt 2),"
            " the slowest in 0.412 s"
        )
        signal = "signal 15: finishing the account in hand, then stopping"
        self.assertTrue(auto.stopped_cleanly(f"x\n{signal}\n{share}\n", DAY))
        self.assertFalse(auto.stopped_cleanly(f"{share}\n{signal}\n", DAY))  # share before it
        self.assertFalse(auto.stopped_cleanly(f"{share}\n", DAY))  # no signal: killed
        self.assertFalse(auto.stopped_cleanly(f"{signal}\n{share}\n", "2026-11-06"))

    def test_shares_give_each_drainer_and_its_slowest_account(self):
        log = (
            f"the coordinator billed 40000 accounts of the run of {DAY} (attempt 2), the slowest"
            " in 1.250 s\nthis billing worker billed 3 accounts of the run of 2026-11-04"
            " (attempt 1), the slowest in 9.000 s\n"
        )
        self.assertEqual(auto.shares(log, DAY), [("the coordinator", 40000, 2, 1.25)])


class MetricLossTests(unittest.TestCase):
    PROBES = (
        {"t": 60, "age": 60.0, "guarded": True},  # younger than the guard: a value
        {"t": 100, "age": 100.0, "guarded": False},  # stale from here
        {"t": 300, "age": 290.0, "guarded": False},
        {"t": 420, "age": None, "guarded": False},  # removed
    )

    def samples(self, fallback_from=130, gap=(50, 100), replicas=4, shrink_at=None):
        """4 billing workers; the fallback active while Prometheus is down (until 50),
        off while the restarted Prometheus still has a fresh-enough sample, then on."""
        rows = []
        for t in range(0, 500, 5):
            on = 20 <= t < gap[0] or t >= fallback_from
            count = 1 if shrink_at is not None and t >= shrink_at else replicas
            rows.append(sample(t, replicas=count, fallback="True" if on else "False"))
        return rows

    def test_a_fallback_that_follows_the_stale_metric_and_holds_passes(self):
        facts, criteria = auto.loss_findings(self.samples(), list(self.PROBES), 2, 0, 480)
        self.assertTrue(all(criteria.values()), criteria)
        self.assertEqual(facts["fallback active after Prometheus stopped (s)"], 20)
        self.assertEqual(facts["fallback active after the metric went stale (s)"], 30)
        self.assertEqual(
            facts["stale probes (plain query older than 90 s, guarded query empty)"], 2
        )

    def test_a_late_or_dropped_fallback_fails(self):
        late = self.samples(fallback_from=200)  # 100 s after the metric went stale
        _, criteria = auto.loss_findings(late, list(self.PROBES), 2, 0, 480)
        self.assertFalse(criteria["the fallback followed the stale metric within 60 s and held"])
        dropped = [s | {"fallback": "False"} if 280 <= s["t"] <= 300 else s for s in self.samples()]
        _, criteria = auto.loss_findings(dropped, list(self.PROBES), 2, 0, 480)
        self.assertFalse(criteria["the fallback followed the stale metric within 60 s and held"])

    def test_a_pool_scaled_in_or_a_stale_value_accepted_fails(self):
        probes = [dict(p) for p in self.PROBES]
        probes[2]["guarded"] = True  # the guard let a stale value through
        _, criteria = auto.loss_findings(self.samples(shrink_at=300), probes, 2, 0, 480)
        self.assertFalse(criteria["the fallback held at least 2 billing workers"])
        self.assertFalse(criteria["the pool was never scaled in during the metric loss"])
        self.assertFalse(criteria["the stale metric was seen and refused by the guard"])

    def test_no_fallback_or_no_stale_window_fails(self):
        samples = [sample(t, replicas=4) for t in range(0, 500, 5)]
        probes = [{"t": 420, "age": None, "guarded": False}]
        _, criteria = auto.loss_findings(samples, probes, 2, 0, 480)
        self.assertFalse(criteria["the fallback became active"])
        self.assertFalse(criteria["the stale metric was seen and refused by the guard"])
        self.assertFalse(criteria["the fallback held while the metric was removed"])


class ReportTests(unittest.TestCase):
    def test_the_timeline_keeps_one_sample_per_period(self):
        samples = [sample(t) for t in range(0, 100, 5)] + [{"t": 101, "error": "x"}]
        self.assertEqual([s["t"] for s in auto.timeline(samples, 30)], [0, 30, 60, 90])

    def test_the_grafana_link_names_the_billing_dashboard_and_the_window(self):
        link = auto.grafana_link(1000.0, 2000.5)
        self.assertTrue(link.startswith("https://grafana.lab.localhost:8443/d/bss-lab-billing?"))
        self.assertIn("from=1000000", link)
        self.assertIn("to=2000500", link)

    def test_the_reference_digest_is_the_newest_one_worker_run_of_the_date(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            for name, day in (
                ("lab-billing-scale-20261219T010000", DAY),
                ("lab-billing-scale-20261220T010000", DAY),
                ("lab-billing-scale-20261221T010000", "2026-11-06"),
            ):
                (out / name).mkdir()
                (out / name / "reconcile-workers-1.json").write_text(
                    f'{{"digest": {{"date": "{day}"}}}}'
                )
            found = auto.expected_digest(DAY, out)
            self.assertEqual(found.parent.name, "lab-billing-scale-20261220T010000")
            self.assertIsNone(auto.expected_digest("2026-11-07", out))

    def test_the_experiment_is_dispatched_by_name(self):
        self.assertEqual(ex.AUTOSCALE, auto.NAME)
        with self.assertRaisesRegex(lab.LabError, "billing-autoscale"):
            ex.cmd_experiment("nope")


if __name__ == "__main__":
    unittest.main()

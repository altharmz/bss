"""make lab-netcheck's result handling (#778): how an attempt's exit code and output become an
outcome, how outcomes become verdicts (a denial needs an allowed path to the same port), the
ServiceAccount token findings, the admission result, the probe pods and the table.

No cluster: the cluster side is proven by running make lab-netcheck on the lab.
"""

import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import lab_netcheck as netcheck  # noqa: E402
from lab_netcheck import Path as NetPath  # noqa: E402
from lab_netcheck import Row  # noqa: E402


class OutcomeTests(unittest.TestCase):
    def test_the_python_probe_prints_one_word(self):
        for word in ("connected", "timeout", "refused", "unreachable", "unresolved"):
            self.assertEqual(netcheck.outcome("python", 0, f"{word}\n"), word)
        self.assertEqual(netcheck.outcome("python", 0, "error [Errno 99] x\n"), "error")
        self.assertEqual(netcheck.outcome("python", 1, ""), "error")

    def test_bash_dev_tcp(self):
        self.assertEqual(netcheck.outcome("bash", 0, ""), "connected")
        self.assertEqual(netcheck.outcome("bash", 124, ""), "timeout")
        refused = "bash: line 1: connect: Connection refused\nbash: /dev/tcp/1.1.1.1/443"
        self.assertEqual(netcheck.outcome("bash", 1, refused), "refused")
        self.assertEqual(netcheck.outcome("bash", 1, "connect: No route to host"), "unreachable")
        unknown = "bash: x: Name or service not known"
        self.assertEqual(netcheck.outcome("bash", 1, unknown), "unresolved")
        self.assertEqual(netcheck.outcome("bash", 1, "something else"), "error")

    def test_busybox_nc_is_silent_when_refused(self):
        self.assertEqual(netcheck.outcome("busybox", 0, ""), "connected")
        self.assertEqual(netcheck.outcome("busybox", 143, "Terminated"), "timeout")
        self.assertEqual(netcheck.outcome("busybox", 1, ""), "refused")
        self.assertEqual(netcheck.outcome("busybox", 1, "nc: bad address 'x'"), "unresolved")
        self.assertEqual(netcheck.outcome("busybox", 2, "usage"), "error")

    def test_a_lookup_resolves_or_not(self):
        self.assertEqual(netcheck.outcome("busybox", 0, "Name: x", dns=True), "connected")
        self.assertEqual(netcheck.outcome("bash", 2, "", dns=True), "unresolved")
        self.assertEqual(netcheck.outcome("busybox", 1, "can't find", dns=True), "unresolved")

    def test_the_ingress_answer(self):
        self.assertEqual(netcheck.http_outcome(200), "connected")
        self.assertEqual(netcheck.http_outcome(404), "connected")  # the backend answered
        for status in (502, 503, 504):
            self.assertEqual(netcheck.http_outcome(status), "timeout")
        self.assertEqual(netcheck.http_outcome(None), "error")

    def test_the_operator_status(self):
        healthy = {
            "status": {"phase": "Cluster in healthy state", "instances": 1, "readyInstances": 1}
        }
        self.assertEqual(netcheck.operator_status(healthy)[0], "connected")
        broken = {
            "status": {
                "phase": "Instance Status Extraction Error: HTTP communication issue",
                "instances": 1,
                "readyInstances": 1,
            }
        }
        self.assertEqual(netcheck.operator_status(broken)[0], "unreachable")
        self.assertIn("HTTP communication issue", netcheck.operator_status(broken)[1])
        self.assertEqual(netcheck.operator_status({})[0], "unreachable")

    def test_probe_commands(self):
        self.assertEqual(netcheck.probe_command("python", "h.", 5432)[:2], ["python", "-c"])
        self.assertEqual(netcheck.probe_command("python", "h.", 5432)[3:], ["h.", "5432", "3"])
        bash = netcheck.probe_command("bash", "h.", 443)
        self.assertEqual(bash[0], "bash")
        self.assertIn("/dev/tcp/", bash[2])
        self.assertIn("nslookup", netcheck.probe_command("busybox", "h.", 53)[2])
        self.assertIn("nc ", netcheck.probe_command("busybox", "h.", 8080)[2])


class VerdictTests(unittest.TestCase):
    def rows(self, *items):
        return netcheck.judge([Row(path, result) for path, result in items])

    def test_an_allowed_path_must_connect(self):
        allowed = NetPath("api", "db", 5432, True)
        self.assertEqual(self.rows((allowed, "connected"))[0].verdict, "pass")
        for result in ("refused", "timeout", "unresolved", "error"):
            self.assertEqual(self.rows((allowed, result))[0].verdict, "FAIL")

    def test_a_denial_counts_only_when_the_port_answered_an_allowed_path(self):
        allowed = NetPath("api", "db", 5432, True)
        denied = NetPath("web", "db", 5432, False)
        for result in ("refused", "timeout", "unreachable"):
            with self.subTest(result):
                rows = self.rows((allowed, "connected"), (denied, result))
                self.assertEqual(rows[1].verdict, "pass")
                rows = self.rows((allowed, "refused"), (denied, result))
                self.assertEqual(rows[1].verdict, "no control")
                self.assertEqual(self.rows((denied, result))[0].verdict, "no control")

    def test_a_denied_path_that_connects_or_breaks_fails(self):
        allowed = NetPath("api", "db", 5432, True)
        denied = NetPath("web", "db", 5432, False)
        for result in ("connected", "unresolved", "error"):
            rows = self.rows((allowed, "connected"), (denied, result))
            self.assertEqual(rows[1].verdict, "FAIL")

    def test_the_internet_needs_the_control(self):
        control = NetPath("outside", "internet", 443, True, control=True)
        denied = NetPath("api", "internet", 443, False)
        self.assertEqual(self.rows((control, "connected"), (denied, "refused"))[1].verdict, "pass")
        rows = self.rows((control, "timeout"), (denied, "timeout"))
        self.assertEqual([r.verdict for r in rows], ["FAIL", "no control"])

    def test_every_denied_path_has_an_allowed_path_to_the_same_port(self):
        allowed = {(p.target, p.port) for p in netcheck.PATHS if p.allowed}
        for path in netcheck.PATHS:
            if not path.allowed:
                with self.subTest(f"{path.source} -> {path.target}"):
                    self.assertIn((path.target, path.port), allowed)

    def test_the_issue_s_denied_paths_are_in_the_table(self):
        denied = {(p.source, p.target) for p in netcheck.PATHS if not p.allowed}
        self.assertLessEqual({("web", "db"), ("mcp", "db")}, denied)
        sources = {s for s, t in denied if t == "internet"}
        self.assertLessEqual({"api", "worker", "mcp", "web", "migrate", "db"}, sources)

    def test_every_peer_in_the_table_exists_and_can_run(self):
        for path in netcheck.PATHS:
            with self.subTest(f"{path.source} -> {path.target}"):
                self.assertTrue(netcheck.PEERS[path.source].run)
                target = netcheck.PEERS[path.target]
                self.assertTrue(target.address or path.source == "ingress" or target.title)
                if path.source == "ingress":
                    self.assertTrue(target.url_path.startswith("/"))
        for name, peer in netcheck.PEERS.items():
            if peer.run[:1] == ("probe",):
                self.assertIn(peer.run[1], netcheck.PROBES, name)

    def test_the_table_lists_every_row(self):
        rows = self.rows((NetPath("api", "db", 5432, True), "connected"))
        text = netcheck.paths_table(rows)
        self.assertIn("From", text.splitlines()[0])
        self.assertRegex(
            text.splitlines()[2], r"^api\s+database\s+5432/TCP\s+allowed\s+connected\s+pass$"
        )


def pod(name, labels, account=None, volumes=(), mounts=()):
    return {
        "metadata": {"name": name, "labels": labels},
        "spec": {
            "serviceAccountName": account,
            "volumes": list(volumes),
            "containers": [{"name": "c", "volumeMounts": list(mounts)}],
        },
    }


TOKEN_VOLUME = {
    "name": "kube-api-access-x",
    "projected": {"sources": [{"serviceAccountToken": {"path": "token"}}]},
}


class PodTests(unittest.TestCase):
    def test_a_workload_on_its_own_account_without_a_token_passes(self):
        rows = netcheck.token_rows([pod("api-1", netcheck.bss("api"), "api")])
        self.assertEqual(rows, [("pod api-1", "ServiceAccount api, no token", "pass")])
        rows = netcheck.token_rows([pod("m", netcheck.bss("migrate"), "bss-migrate")])
        self.assertEqual(rows[0][2], "pass")

    def test_a_mounted_token_fails(self):
        mounted = pod(
            "api-1",
            netcheck.bss("api"),
            "api",
            volumes=[TOKEN_VOLUME],
            mounts=[{"name": "kube-api-access-x", "mountPath": netcheck.TOKEN_PATH}],
        )
        self.assertEqual(
            netcheck.token_rows([mounted])[0][1:], ("mounts a ServiceAccount token", "FAIL")
        )

    def test_a_shared_or_default_account_fails(self):
        rows = netcheck.token_rows([pod("w-1", netcheck.bss("worker"), "default")])
        self.assertEqual(rows[0][1:], ("runs as default, not worker", "FAIL"))

    def test_an_unknown_pod_in_bss_fails_and_probes_are_left_out(self):
        rows = netcheck.token_rows([pod("x", {"app": "x"}, "default")])
        self.assertEqual(rows[0][2], "FAIL")
        probe = pod("netcheck-migrate", {**netcheck.bss("migrate"), "bss-netcheck/probe": "m"})
        self.assertEqual(netcheck.token_rows([probe]), [])

    def test_the_database_pods_are_the_operator_s(self):
        database = pod("bss-db-1", {"cnpg.io/cluster": "bss-db"}, "bss-db", volumes=[TOKEN_VOLUME])
        self.assertEqual(netcheck.token_rows([database])[0][2], "exempt")
        self.assertNotIn("exempt", netcheck.FAILED)

    def test_the_privileged_pod_must_be_rejected_by_pod_security(self):
        stderr = (
            'Error from server (Forbidden): error when creating "STDIN": pods "netcheck-privileged"'
            ' is forbidden: violates PodSecurity "restricted:latest": privileged (container ...)'
        )
        self.assertEqual(
            netcheck.admission_row(1, stderr),
            ("privileged pod in bss", 'rejected: violates PodSecurity "restricted:latest"', "pass"),
        )
        self.assertEqual(netcheck.admission_row(0, "")[1:], ("admitted", "FAIL"))
        other = netcheck.admission_row(1, "error: the server is unreachable")
        self.assertEqual(other[2], "FAIL")
        spec = netcheck.PRIVILEGED_POD["spec"]["containers"][0]["securityContext"]
        self.assertTrue(spec["privileged"])

    def test_probe_pods_are_restricted_and_end_by_themselves(self):
        probe = netcheck.probe_pod("migrate", "bss", netcheck.bss("migrate"), "bss-migrate", "i")
        spec = probe["spec"]
        self.assertFalse(spec["automountServiceAccountToken"])
        self.assertTrue(spec["securityContext"]["runAsNonRoot"])
        self.assertEqual(spec["securityContext"]["seccompProfile"], {"type": "RuntimeDefault"})
        context = spec["containers"][0]["securityContext"]
        self.assertEqual(context["capabilities"], {"drop": ["ALL"]})
        self.assertFalse(context["allowPrivilegeEscalation"])
        self.assertLessEqual(spec["activeDeadlineSeconds"], 600)
        self.assertEqual(probe["metadata"]["labels"]["bss-netcheck/probe"], "migrate")

    def test_sources_are_ready_pods_not_ones_being_replaced(self):
        def running(name, component, deleting=False, is_ready=True):
            item = pod(name, netcheck.bss(component), component)
            item["status"] = {
                "phase": "Running",
                "conditions": [{"type": "Ready", "status": "True" if is_ready else "False"}],
            }
            if deleting:
                item["metadata"]["deletionTimestamp"] = "2026-12-19T00:00:00Z"
            return item

        pods = [
            running("worker-old", "worker", deleting=True),
            running("worker-new", "worker"),
            running("billing-worker-1", "billing-worker"),
            running("api-1", "api", is_ready=False),
            running("api-2", "api"),
            running("mcp-1", "mcp"),
            running("web-1", "web"),
        ]
        found = netcheck.sources(pods, "bss-db-1")
        self.assertEqual(
            found,
            {
                "db-pod": "bss-db-1",
                "worker": "worker-new",
                "billing-worker": "billing-worker-1",
                "api": "api-2",
                "mcp": "mcp-1",
                "web": "web-1",
            },
        )
        with self.assertRaises(netcheck.lab.LabError):
            netcheck.sources(pods[:2], "bss-db-1")


if __name__ == "__main__":
    unittest.main()

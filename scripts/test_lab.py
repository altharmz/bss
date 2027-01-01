"""lab.py: the pinned tool installer, the memory check and the cluster config (#774).

No test downloads anything or starts a cluster: the installer runs against file:// URLs
of archives built here.
"""

import contextlib
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import lab  # noqa: E402

ROOT = SCRIPTS.parent
CLUSTER_YAML = ROOT / "deploy" / "k3d" / "cluster.yaml"
LAB_MK = ROOT / "mk" / "lab.mk"
SHA256 = re.compile(r"[0-9a-f]{64}")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def tarball(member, content):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        info = tarfile.TarInfo(member)
        info.size = len(content)
        archive.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


class LocalhostTests(unittest.TestCase):
    def test_names_under_localhost_are_this_machine_without_the_dns_server(self):
        """#824: WSL's DNS server stopped answering bss.lab.localhost, and every request of
        the harness to the ingress failed with "Temporary failure in name resolution"."""
        asked = []
        with mock.patch.object(
            lab, "_SYSTEM_GETADDRINFO", side_effect=lambda h, *a, **k: asked.append(h)
        ):
            for host in ("bss.lab.localhost", "localhost", "github.com", "evil-localhost"):
                lab.socket.getaddrinfo(host, 443)
        self.assertEqual(asked, ["127.0.0.1", "127.0.0.1", "github.com", "evil-localhost"])
        self.assertIs(lab.socket.getaddrinfo, lab._getaddrinfo)


class InstallerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="bss-lab-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.bin = self.root / "bin"
        self.cache = self.root / "cache"

    def serve(self, name, data):
        path = self.root / "remote" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path.as_uri()

    def test_a_verified_binary_and_archive_member_are_installed_executable(self):
        plain = b"#!/bin/sh\necho plain\n"
        packed = b"#!/bin/sh\necho packed\n"
        archive = tarball("linux-amd64/packed", packed)
        tools = (
            lab.Tool("plain", "v1", self.serve("plain", plain), digest(plain)),
            lab.Tool(
                "packed", "v2", self.serve("p.tgz", archive), digest(archive), "linux-amd64/packed"
            ),
        )
        lab.install(tools, self.bin, self.cache)
        self.assertEqual((self.bin / "plain").read_bytes(), plain)
        self.assertEqual((self.bin / "packed").read_bytes(), packed)
        self.assertTrue(os.access(self.bin / "packed", os.X_OK))
        self.assertEqual(sorted(p.name for p in self.bin.iterdir()), ["packed", "plain"])

    def test_a_wrong_checksum_stops_the_install_and_installs_nothing(self):
        good = b"good"
        tools = (
            lab.Tool("good", "v1", self.serve("good", good), digest(good)),
            lab.Tool("bad", "v1", self.serve("bad", b"tampered"), digest(b"expected")),
        )
        with self.assertRaisesRegex(lab.LabError, "bad v1: checksum mismatch"):
            lab.install(tools, self.bin, self.cache)
        self.assertFalse(self.bin.exists())
        self.assertFalse(any(self.cache.glob("bad-*")))

    def test_a_tampered_cache_entry_is_downloaded_again(self):
        data = b"real"
        tool = lab.Tool("t", "v1", self.serve("t", data), digest(data))
        lab.install((tool,), self.bin, self.cache)
        (cached,) = self.cache.iterdir()
        cached.write_bytes(b"tampered")
        lab.install((tool,), self.bin, self.cache)
        self.assertEqual((self.bin / "t").read_bytes(), data)
        self.assertEqual(cached.read_bytes(), data)

    def test_a_missing_archive_member_fails(self):
        archive = tarball("other", b"x")
        tool = lab.Tool("t", "v1", self.serve("t.tgz", archive), digest(archive), "t")
        with self.assertRaisesRegex(lab.LabError, "t is not in the download"):
            lab.install((tool,), self.bin, self.cache)

    def test_plain_http_is_refused(self):
        tool = lab.Tool("t", "v1", "http://example.invalid/t", "0" * 64)
        with self.assertRaisesRegex(lab.LabError, "non-HTTPS"):
            lab.install((tool,), self.bin, self.cache)

    def test_every_pinned_tool_has_a_version_https_url_and_sha256(self):
        names = [tool.name for tool in lab.TOOLS]
        self.assertEqual(
            names, ["kubectl", "k3d", "kustomize", "helm", "kubeconform", "kube-linter"]
        )
        for tool in lab.TOOLS:
            with self.subTest(tool.name):
                self.assertRegex(tool.version, r"^v\d+\.\d+\.\d+$")
                self.assertTrue(tool.url.startswith("https://"))
                self.assertIn(tool.version.lstrip("v"), tool.url)
                self.assertRegex(tool.sha256, SHA256)

    def test_the_k3d_images_follow_the_pinned_k3d_version(self):
        (k3d,) = [tool for tool in lab.TOOLS if tool.name == "k3d"]
        for image in lab.K3D_IMAGES:
            self.assertTrue(image.endswith(":" + k3d.version.lstrip("v")), image)


class MemoryCheckTests(unittest.TestCase):
    def test_parsing_docker_mem_total(self):
        self.assertEqual(lab.parse_mem_total("16358457344\n"), 16358457344)
        for text in ("", "0", "n/a", "-5", "12.5"):
            with self.subTest(text=text):
                self.assertIsNone(lab.parse_mem_total(text))

    def test_below_the_target_warns_and_says_nothing_changed(self):
        warning = lab.memory_warning(16358457344)  # a 16 GB WSL allocation
        self.assertIn("15.2 GiB", warning)
        self.assertIn("20 GB target", warning)
        self.assertIn("Nothing was changed", warning)

    def test_a_20_gb_allocation_does_not_warn(self):
        # A 20 GB WSL allocation reports about 19 GiB; the threshold sits below that.
        self.assertIsNone(lab.memory_warning(int(19.1 * lab.GIB)))
        self.assertIsNone(lab.memory_warning(32 * lab.GIB))
        self.assertIsNotNone(lab.memory_warning(lab.MEMORY_WARN_BELOW - 1))
        self.assertIsNone(lab.memory_warning(lab.MEMORY_WARN_BELOW))

    def test_an_unreadable_allocation_warns(self):
        self.assertIn("could not read", lab.memory_warning(None))

    def test_the_kernel_s_default_inotify_limit_warns(self):
        """#825: at 128 the node node-stop had stopped did not start again."""
        warning = lab.inotify_warning(128)
        self.assertIn("max_user_instances is 128", warning)
        self.assertIn("Nothing was changed", warning)
        self.assertIsNone(lab.inotify_warning(lab.INOTIFY_WARN_BELOW))
        self.assertIsNone(lab.inotify_warning(None))

    def test_the_check_only_reads(self):
        """The memory check runs `docker info` and nothing else: no workstation setting."""
        calls = []

        def fake(args, check=True, capture=False, env=None):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, stdout="21000000000\n", stderr="")

        original = lab.run
        lab.run = fake
        try:
            self.assertEqual(lab.docker_memory(), 21000000000)
        finally:
            lab.run = original
        self.assertEqual(calls, [["docker", "info", "--format", "{{.MemTotal}}"]])


class NodesTests(unittest.TestCase):
    def test_ready_nodes(self):
        def node(name, status):
            return {"metadata": {"name": name}, "status": status}

        ready = {"conditions": [{"type": "Ready", "status": "True"}]}
        not_ready = {"conditions": [{"type": "Ready", "status": "False"}]}
        listing = json.dumps({"items": [node("a", ready), node("b", not_ready), node("c", {})]})
        self.assertEqual(lab.ready_nodes(listing), ["a"])


class ClusterConfigTests(unittest.TestCase):
    text = CLUSTER_YAML.read_text()

    def value(self, key):
        match = re.search(rf"^{key}:\s*(\S+)\s*$", self.text, re.M)
        self.assertIsNotNone(match, key)
        return match.group(1)

    def test_layout_matches_the_lifecycle_script(self):
        self.assertEqual(self.value("servers"), "1")
        self.assertEqual(self.value("agents"), str(lab.NODES - 1))
        self.assertRegex(self.text, rf"(?m)^  name: {lab.CLUSTER}$")
        self.assertRegex(self.text, rf"(?m)^    name: {lab.REGISTRY}$")

    def test_images_are_pinned_by_digest(self):
        images = lab.config_images(self.text)
        self.assertEqual(len(images), 2)
        for image in images:
            self.assertRegex(image, r"@sha256:[0-9a-f]{64}$")

    def test_pod_pid_limit_traefik_and_kubeconfig(self):
        self.assertIn("--kubelet-arg=pod-max-pids=256", self.text)
        self.assertNotIn("traefik", re.sub(r"(?m)#.*$", "", self.text).lower())
        self.assertIn("updateDefaultKubeconfig: false", self.text)
        self.assertIn("switchCurrentContext: false", self.text)

    def test_traefik_is_published_on_loopback_for_http_and_https(self):
        self.assertEqual(
            lab.config_ports(self.text),
            [("127.0.0.1", "8480", "80"), ("127.0.0.1", "8443", "443")],
        )


ANY_ADDRESS = "0.0.0.0"  # noqa: S104 - how Docker reports a port published on every address


class PortTests(unittest.TestCase):
    ports = [("127.0.0.1", "8480", "80"), ("127.0.0.1", "8443", "443")]

    def test_a_cluster_from_before_https_lacks_its_port(self):
        bindings = {
            "6443/tcp": [{"HostIp": ANY_ADDRESS, "HostPort": "45339"}],
            "80/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8480"}],
        }
        self.assertEqual(lab.missing_ports(self.ports, bindings), [self.ports[1]])

    def test_a_port_on_another_address_or_host_port_is_missing_too(self):
        bindings = {
            "80/tcp": [{"HostIp": ANY_ADDRESS, "HostPort": "8480"}],
            "443/tcp": [{"HostIp": "127.0.0.1", "HostPort": "443"}],
        }
        self.assertEqual(lab.missing_ports(self.ports, bindings), self.ports)

    def test_nothing_is_added_when_every_port_is_published(self):
        bindings = {
            "80/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8480"}],
            "443/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8443"}],
        }
        self.assertEqual(lab.missing_ports(self.ports, bindings), [])

    def test_lab_up_adds_a_missing_port_with_k3d(self):
        calls = []

        def run(args, check=True, capture=False, env=None):
            calls.append(args)
            out = json.dumps({"80/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8480"}]})
            return subprocess.CompletedProcess(args, 0, out if args[0] == "docker" else "", "")

        with (
            mock.patch.object(lab, "run", run),
            mock.patch.object(lab, "tool", lambda name: name),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            lab.add_missing_ports()
        self.assertEqual(
            calls[1],
            [
                "k3d", "cluster", "edit", lab.CLUSTER,
                "--port-add", "127.0.0.1:8443:443@loadbalancer",
            ],
        )  # fmt: skip
        self.assertEqual(len(calls), 2)


class K3dHintTests(unittest.TestCase):
    """lab-up prints one KUBECONFIG instruction, its own: k3d's hint is dropped (#832)."""

    # What k3d 5.9.0 prints at the end of `cluster create` with
    # updateDefaultKubeconfig: false (its log on stderr, the hint on stdout).
    K3D_OUTPUT = (
        "INFO[0029] Starting cluster 'bss-lab'\n"
        "INFO[0031] Cluster 'bss-lab' created successfully!\n"
        "INFO[0031] You can now use it like this:\n"
        "export KUBECONFIG=$(/home/u/.local/bin/k3d kubeconfig write bss-lab)\n"
        "kubectl cluster-info\n"
    )

    def fake_k3d(self, exit_code=0):
        log, hint = self.K3D_OUTPUT.split("export")
        code = (
            "import sys\n"
            f"sys.stderr.write({log!r}); sys.stderr.flush()\n"
            f"sys.stdout.write({'export' + hint!r}); sys.exit({exit_code})\n"
        )
        return [sys.executable, "-c", code]

    def test_create_cluster_drops_the_k3d_kubeconfig_hint(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            lab.create_cluster(self.fake_k3d())
        self.assertIn("Cluster 'bss-lab' created successfully!", out.getvalue())
        self.assertNotIn("KUBECONFIG", out.getvalue())
        self.assertNotIn("You can now use it", out.getvalue())
        self.assertNotIn("cluster-info", out.getvalue())

    def test_create_cluster_fails_when_k3d_fails(self):
        with (
            contextlib.redirect_stdout(io.StringIO()),
            self.assertRaises(subprocess.CalledProcessError),
        ):
            lab.create_cluster(self.fake_k3d(exit_code=1))

    def test_lab_up_prints_one_kubeconfig_instruction(self):
        created = []
        with (
            mock.patch.object(lab, "require_docker", lambda: None),
            mock.patch.object(lab, "docker_memory", lambda: 64 * lab.GIB),
            mock.patch.object(lab, "cluster_state", lambda: None),
            mock.patch.object(lab, "pull_images", lambda: None),
            mock.patch.object(lab, "tool", lambda name: name),
            mock.patch.object(lab, "create_cluster", created.append),
            mock.patch.object(lab, "add_missing_ports", lambda: None),
            mock.patch.object(lab, "write_kubeconfig", lambda: None),
            mock.patch.object(lab, "wait_ready", lambda started: None),
            mock.patch.dict(os.environ, {"LOGS": ""}),
            contextlib.redirect_stdout(io.StringIO()) as out,
        ):
            self.assertEqual(lab.cmd_up(), 0)
        self.assertEqual(created[0][:3], ["k3d", "cluster", "create"])
        self.assertEqual(
            out.getvalue().splitlines(), [f"lab-up: export KUBECONFIG={lab.KUBECONFIG}"]
        )


class MakefileTests(unittest.TestCase):
    def test_every_lab_target_runs_the_lab_script(self):
        recipes = re.findall(r"^(lab-[a-z0-9-]+):.*\n\t(.*)$", LAB_MK.read_text(), re.M)
        self.assertEqual(
            [target for target, _ in recipes],
            [
                *("lab-tools", "lab-up", "lab-stop", "lab-start", "lab-down", "lab-status"),
                *("lab-build", "lab-secrets", "lab-apply", "lab-restore", "lab-dump"),
                "lab-smoke",
                *("lab-e2e", "lab-check", "lab-netcheck"),
                *("lab-monitoring", "lab-monitoring-generate", "lab-monitoring-check"),
                "lab-autoscaling",
                *("lab-tls", "lab-ca"),
                "lab-gitops",
                *("lab-experiment", "lab-experiments"),
                *("lab-bench-prepare", "lab-bench-release", "lab-bench-api"),
                "lab-bench-scale",
                *("lab-logs-on", "lab-logs-off", "lab-logs-check"),
                *("lab-traces-on", "lab-traces-off", "lab-traces-check"),
            ],
        )
        for target, recipe in recipes:
            with self.subTest(target):
                command = target.removeprefix("lab-")
                self.assertIn(command, lab.COMMANDS)
                argument = ' "$(NAME)"' if command in lab.ARGUMENTS else ""
                self.assertTrue(recipe.endswith(f'scripts/lab.py" {command}{argument}'), recipe)

    def test_unknown_command_is_usage(self):
        result = subprocess.run(  # noqa: S603 - fixed interpreter and repository script
            [sys.executable, "-B", str(SCRIPTS / "lab.py"), "nope"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn(
            "usage: lab.py tools | up | stop | start | down | status | build | secrets | apply"
            " | restore NAME | dump NAME | smoke | e2e | check | netcheck | monitoring"
            " | monitoring-generate | monitoring-check | autoscaling | tls | ca | experiment NAME",
            result.stderr,
        )

    def test_restore_needs_its_name_and_the_others_take_none(self):
        for argv in (["restore"], ["apply", "x"], ["restore", "a", "b"], ["experiment"], ["dump"],
                     ["bench-scale"]):  # fmt: skip
            with self.subTest(argv):
                self.assertEqual(lab.main(["lab.py", *argv]), 2)

    def test_an_error_of_the_workload_commands_is_reported_not_raised(self):
        # lab_workloads imports `lab`; run as a script, both must share one LabError
        result = subprocess.run(  # noqa: S603 - fixed interpreter and repository script
            [sys.executable, "-B", str(SCRIPTS / "lab.py"), "restore", "../etc/passwd"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("lab-restore: NAME=<dump name> is required", result.stderr)


if __name__ == "__main__":
    unittest.main()

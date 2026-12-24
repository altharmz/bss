"""scripts/base_image_report.py: which accepted .trivyignore entries a newer base digest clears (#682).

Each case pipes a stubbed Trivy JSON report into the script with a test-owned Dockerfile
and .trivyignore, as the nightly `Security` workflow's `base-image` job does. Stdlib only.
"""

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts/base_image_report.py"
WORKFLOW = (ROOT / ".github/workflows/security.yml").read_text()
PIN = "sha256:" + "a" * 64
CANDIDATE = "sha256:" + "b" * 64

DOCKERFILE = f"""# syntax=docker/dockerfile:1
FROM python:3.12-slim@{PIN} AS base
FROM base AS runtime
"""
TRIVYIGNORE = """# header comment

# accepted, #1: libzstd1 fix not in the base image
CVE-2026-0001 exp:2027-02-09
# accepted, #2: openssl QUIC-only DoS
CVE-2026-0002 exp:2027-02-09
"""


def vuln(vuln_id, pkg="openssl", severity="HIGH"):
    return {
        "VulnerabilityID": vuln_id,
        "PkgName": pkg,
        "InstalledVersion": "3.5.9-1~deb13u1",
        "FixedVersion": "3.5.10-1~deb13u1",
        "Severity": severity,
    }


def trivy(*vulns):
    return {"SchemaVersion": 2, "Results": [{"Target": "bss-app:candidate", "Vulnerabilities": list(vulns)}]}


class BaseImageReport(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        (self.tmp / "Dockerfile").write_text(DOCKERFILE)
        (self.tmp / ".trivyignore").write_text(TRIVYIGNORE)

    def run_script(self, *args, stdin=""):
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPT), *args, "--dockerfile", str(self.tmp / "Dockerfile")],
            input=stdin,
            capture_output=True,
            text=True,
            check=False,
        )

    def report(self, data, candidate=CANDIDATE):
        return self.run_script(
            "report",
            "--candidate",
            candidate,
            "--trivyignore",
            str(self.tmp / ".trivyignore"),
            "--run-url",
            "https://example.invalid/run/1",
            stdin=data if isinstance(data, str) else json.dumps(data),
        )

    def test_pin_is_the_dockerfile_base_digest(self):
        result = self.run_script("pin")
        self.assertEqual((result.returncode, result.stdout), (0, PIN + "\n"), result.stderr)

    def test_the_repository_dockerfile_has_one_pin(self):
        result = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "pin"], capture_output=True, text=True, check=False
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout, r"^sha256:[0-9a-f]{64}\n$")

    def test_a_digest_that_clears_an_entry(self):
        # CVE-2026-0001 is gone on the candidate, CVE-2026-0002 is still there
        result = self.report(trivy(vuln("CVE-2026-0002")))
        self.assertEqual(result.returncode, 0, result.stderr)
        out = result.stdout
        self.assertTrue(out.startswith(f"<!-- base-image-report {CANDIDATE} -->\n"))
        self.assertIn(f"`{CANDIDATE}` (the Dockerfile pins `{PIN}`)", out)
        self.assertIn("https://example.invalid/run/1", out)
        self.assertIn("It clears 1 of the 2 accepted `.trivyignore` entries:", out)
        self.assertIn("- `CVE-2026-0001`: accepted, #1: libzstd1 fix not in the base image", out)
        self.assertIn("Still reported on it:\n- `CVE-2026-0002`: openssl", out)
        self.assertIn("Bump the base image", out)
        self.assertNotIn("would also block", out)

    def test_a_digest_that_clears_nothing(self):
        result = self.report(trivy(vuln("CVE-2026-0001", "libzstd1"), vuln("CVE-2026-0002")))
        self.assertEqual(result.returncode, 0, result.stderr)
        body = result.stdout.split("\n", 1)[1]
        self.assertIn("It clears none of the 2 accepted `.trivyignore` entries.", body)
        self.assertNotIn("CVE-2026-0001", body)
        self.assertNotIn("Bump the base image", body)

    def test_a_clean_scan_clears_every_entry(self):
        result = self.report({"SchemaVersion": 2, "Results": [{"Target": "x"}]})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("It clears 2 of the 2 accepted", result.stdout)
        self.assertNotIn("Still reported", result.stdout)

    def test_new_findings_a_bump_would_block_on_are_named(self):
        result = self.report(trivy(vuln("CVE-2026-0001"), vuln("CVE-2026-0002"), vuln("CVE-2026-0099", "libc6")))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("would also block on findings that are not accepted:\n- `CVE-2026-0099`: libc6", result.stdout)

    def test_input_it_does_not_understand_exits_2(self):
        for data in ("not json", "[]", json.dumps({"Results": [{"Vulnerabilities": [{"x": 1}]}]})):
            with self.subTest(data=data):
                result = self.report(data)
                self.assertEqual((result.returncode, result.stdout), (2, ""))
        result = self.report(trivy(), candidate="latest")
        self.assertEqual(result.returncode, 2)
        (self.tmp / "Dockerfile").write_text("FROM python:3.12-slim AS base\n")
        self.assertEqual(self.run_script("pin").returncode, 2)


class Workflow(unittest.TestCase):
    """The base-image job: nightly and manual only, the only job that may write issues."""

    def job(self, name):
        match = re.search(rf"^  {name}:\n((?:    .*\n|\s*\n)+)", WORKFLOW, re.MULTILINE)
        self.assertIsNotNone(match, name)
        return match.group(1)

    def test_runs_on_the_schedule_and_on_demand_only(self):
        self.assertIn("if: github.event_name != 'pull_request'", self.job("base-image"))

    def test_only_the_base_image_job_writes_issues(self):
        self.assertIn("issues: write", self.job("base-image"))
        self.assertEqual(WORKFLOW.count("issues: write"), 1)

    def test_skips_the_build_when_the_digest_is_the_pin_or_was_reported(self):
        job = self.job("base-image")
        self.assertIn("base_image_report.py pin", job)
        self.assertIn("base-image-report $candidate", job)
        steps = re.split(r"\n      - ", job)
        for name in ("build-push-action", "aquasec/trivy", "gh issue create"):
            with self.subTest(step=name):
                step = next(s for s in steps if name in s)
                self.assertIn("if: steps.digest.outputs.build == 'true'", step)

if __name__ == "__main__":
    unittest.main()

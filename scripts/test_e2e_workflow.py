#!/usr/bin/env python3
""".github/workflows/e2e.yml: the weekly Playwright e2e smoke (#711), stdlib only.

It runs `make web-e2e` on Sunday 03:00 UTC and on demand, and on a pull request only when
the workflow itself changes (the Free-plan budget, #366). A failed run uploads the
Playwright report that `make web-e2e E2E_REPORT=<dir>` writes; a failed scheduled run opens
an issue, the only write the workflow has.
"""

import os
import re
import subprocess
import unittest
from pathlib import Path

from test_ci_workflow import MAKE_ENV, block, entries, keys, value

ROOT = Path(__file__).resolve().parent.parent
LINES = (ROOT / ".github/workflows/e2e.yml").read_text().split("\n")
JOBS = block(LINES, "jobs")
E2E = block(JOBS, "e2e")
REPORT = block(JOBS, "weekly-report")


def dry_run(*args):
    """The command line `make -n web-e2e` would run Playwright with."""
    shown = subprocess.run(  # noqa: S603 - fixed program, fixed arguments
        ["make", "-s", "-n", "-C", str(ROOT), "web-e2e", *args],  # noqa: S607
        env={k: v for k, v in os.environ.items() if k not in MAKE_ENV},
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    line = next(line for line in shown.split("\n") if "with-test-lock" in line)
    return line.split("; rc=", 1)[0]


class E2eWorkflowTests(unittest.TestCase):
    def test_weekly_on_demand_and_on_a_pull_request_that_changes_it(self):
        on = block(LINES, "on")
        self.assertEqual(sorted(keys(on)), ["pull_request", "schedule", "workflow_dispatch"])
        self.assertEqual(
            entries(block(on, "pull_request")),
            ["branches: [master]", "paths: [.github/workflows/e2e.yml]"],
        )
        self.assertEqual(entries(block(on, "schedule")), ['- cron: "0 3 * * 0"'])

    def test_only_the_weekly_report_may_write_and_only_issues(self):
        self.assertEqual(entries(block(LINES, "permissions")), ["contents: read"])
        self.assertEqual(keys(JOBS), ["e2e", "weekly-report"])
        self.assertNotIn("permissions", keys(E2E))
        self.assertEqual(entries(block(REPORT, "permissions")), ["issues: write"])
        writes = [line.strip() for line in LINES if re.search(r":\s*write\b", line)]
        self.assertEqual(writes, ["issues: write"])
        self.assertNotIn("secrets.", "\n".join(LINES))

    def test_the_job_runs_the_smoke_and_uploads_the_report_only_on_failure(self):
        runs = [line.strip() for line in E2E if line.strip().startswith("- run: make ")]
        self.assertEqual(
            runs, ["- run: make web-install", '- run: make web-e2e E2E_REPORT="$RUNNER_TEMP/e2e-report"']
        )
        text = "\n".join(E2E)
        upload = text[text.index("- name: Upload the Playwright report") :]
        self.assertIn("if: failure()\n", upload)
        self.assertIn("uses: actions/upload-artifact@", upload)
        # upload-artifact refuses a path with `..`, such as the task worktree's
        self.assertIn("path: ${{ runner.temp }}/e2e-report\n", upload)
        # the containers (uid 1000) write the sign-in users and the report; make, as the
        # runner's user, can no longer create frontend/.e2e once frontend/ is uid 1000's
        self.assertIn('../bss-task/frontend/.e2e "$RUNNER_TEMP/e2e-report"\n', text)
        self.assertIn(
            'sudo chown -R 1000:1000 ../bss-task/frontend "$RUNNER_TEMP/e2e-report"', text
        )
        # the layer cache is master's, written by ci.yml's nightly run, never this one
        self.assertIn("cache-from: type=gha", text)
        self.assertNotIn("cache-to:", text)
        self.assertLessEqual(int(value(E2E, "timeout-minutes")), 30)

    def test_the_weekly_report_runs_only_after_a_failed_scheduled_run(self):
        self.assertEqual(value(REPORT, "if"), "github.event_name == 'schedule' && failure()")
        self.assertEqual(value(REPORT, "needs"), "[e2e]")
        text = "\n".join(REPORT)
        self.assertNotIn("uses:", text)
        self.assertEqual(value(block(REPORT, "env"), "GH_TOKEN"), "${{ github.token }}")
        script = REPORT[next(n for n, line in enumerate(REPORT) if line.strip() == "run: |") :]
        self.assertNotIn("${{", "\n".join(script))
        self.assertIn('--title "Weekly e2e failed: $(date -u +%F)" --label bug', text)
        self.assertIn('startswith("Weekly e2e failed:")', text)
        self.assertIn("gh issue comment", text)

    def test_web_e2e_keeps_the_html_report_only_when_asked(self):
        self.assertTrue(dry_run().endswith("task-compose run --rm e2e"), dry_run())
        line = dry_run("E2E_REPORT=e2e-report")
        self.assertIn(f"-v {ROOT}/e2e-report:/report", line)
        self.assertIn("-e PLAYWRIGHT_HTML_OUTPUT_DIR=/report", line)
        self.assertTrue(
            line.endswith(
                " e2e npx playwright test --reporter=list,html"
            ),
            line,
        )


if __name__ == "__main__":
    unittest.main()

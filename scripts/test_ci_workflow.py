#!/usr/bin/env python3
""".github/workflows/ci.yml: what starts a run, and what a run may write (stdlib only).

The workflow is read by indentation, which is all its plain block style needs: no run on a
push to `master` (`make merge-task` merges only a green pull request that is not behind
`master`, so that run tested the same code again, #366), and one job that may write
anything at all: the report of a failed nightly run, which opens an issue.
"""

import os
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# a make that runs this suite (make test SEED=...) passes its command-line variables on to a
# child make in the environment
MAKE_ENV = {"MAKEFLAGS", "MFLAGS", "MAKELEVEL", "MAKEOVERRIDES", "SEED", "MARKS"}
LINES = (ROOT / ".github/workflows/ci.yml").read_text().split("\n")


def indent(line):
    return len(line) - len(line.lstrip())


def block(lines, key):
    """The lines under `key:` in a block: everything indented deeper than the key."""
    level = min(
        indent(line) for line in lines if line.strip() and not line.lstrip().startswith("#")
    )
    for number, line in enumerate(lines):
        if indent(line) == level and re.match(rf"{re.escape(key)}:\s*(#.*)?$", line.strip()):
            body = []
            for following in lines[number + 1 :]:
                if following.strip() and indent(following) <= level:
                    break
                body.append(following)
            return body
    raise KeyError(key)


def keys(lines):
    """The keys of a block, comments left out."""
    level = min(
        indent(line) for line in lines if line.strip() and not line.lstrip().startswith("#")
    )
    return [
        line.split(":", 1)[0].strip()
        for line in lines
        if line.strip() and indent(line) == level and not line.lstrip().startswith("#")
    ]


def value(lines, key):
    """The scalar after `key:` in a block."""
    for line in lines:
        if line.strip().startswith(f"{key}:"):
            return line.split(":", 1)[1].strip()
    raise KeyError(key)


def entries(lines):
    """The lines of a block, comments left out."""
    return sorted(
        line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")
    )


JOBS = block(LINES, "jobs")
REPORT = block(JOBS, "nightly-report")


class CiWorkflowTests(unittest.TestCase):
    def test_no_run_on_a_push(self):
        self.assertEqual(
            sorted(keys(block(LINES, "on"))), ["pull_request", "schedule", "workflow_dispatch"]
        )
        self.assertEqual(entries(block(block(LINES, "on"), "pull_request")), ["branches: [master]"])

    def test_the_workflow_itself_only_reads(self):
        self.assertEqual(entries(block(LINES, "permissions")), ["contents: read"])

    def test_only_the_nightly_report_may_write_and_only_issues(self):
        self.assertEqual(keys(JOBS), ["check", "harness", "ui", "nightly-report"])
        for job in ("harness", "ui"):
            self.assertNotIn("permissions", keys(block(JOBS, job)))
        self.assertEqual(
            entries(block(block(JOBS, "check"), "permissions")), ["actions: read", "contents: read"]
        )
        self.assertEqual(
            entries(block(REPORT, "permissions")),
            ["actions: read", "contents: read", "issues: write"],
        )
        writes = [line.strip() for line in LINES if re.search(r":\s*write\b", line)]
        self.assertEqual(writes, ["issues: write"])

    def test_the_nightly_report_runs_only_after_a_failed_scheduled_run(self):
        self.assertEqual(value(REPORT, "if"), "github.event_name == 'schedule' && failure()")
        self.assertEqual(value(REPORT, "needs"), "[check, harness, ui]")
        # every job it needs is named in the issue when it did not succeed
        text = "\n".join(REPORT)
        for job in ("check", "harness", "ui"):
            self.assertIn(f"{job.upper()}: ${{{{ needs.{job}.result }}}}", text)
            self.assertIn(f'[[ "${job.upper()}" == success ]] || failed+="- \\`{job}\\`', text)

    def test_the_nightly_report_checks_out_nothing_and_reads_no_secret(self):
        text = "\n".join(REPORT)
        self.assertNotIn("uses:", text)
        self.assertNotIn("secrets.", "\n".join(LINES))
        self.assertEqual(value(block(REPORT, "env"), "GH_TOKEN"), "${{ github.token }}")
        # Workflow expressions reach the script through env only, never inside the script.
        script = REPORT[next(n for n, line in enumerate(REPORT) if line.strip() == "run: |") :]
        self.assertGreater(len(script), 10)
        self.assertNotIn("${{", "\n".join(script))

    def test_the_nightly_report_keeps_one_issue(self):
        text = "\n".join(REPORT)
        self.assertIn('--title "Nightly CI failed: $(date -u +%F)"', text)
        self.assertIn("--label bug \\\n", text)
        # Priority is a board field the run's token cannot write; no P0-P3 label (#468).
        self.assertNotRegex(text, r"--label P[0-3]")
        self.assertIn('startswith("Nightly CI failed:")', text)
        self.assertIn("gh issue comment", text)

    def test_the_harness_job_asks_the_hooks_rule_which_suites_to_run(self):
        """Every suite for a harness change, only its readers for a file outside it (#897)."""
        text = "\n".join(block(JOBS, "harness"))
        self.assertIn(
            'git diff --name-only "$BASE" "$HEAD"'
            ' | python3 -B scripts/hook_selection.py ci-suites >> "$GITHUB_OUTPUT"',
            text,
        )
        chosen = "steps.harness.outputs.suites"
        for target in ("runtime-check", "deploy-check", "hook-cases"):
            self.assertIn(f"- run: make {target}\n        if: {chosen} == 'all'\n", text)
        self.assertIn(
            '- run: make runtime-check RUNTIME_SUITES="$SUITES"\n'
            f"        if: {chosen} != '' && {chosen} != 'all'\n"
            f"        env:\n          SUITES: ${{{{ {chosen} }}}}\n",
            text + "\n",
        )

    def test_every_step_of_the_docker_job_waits_for_the_scope_decision(self):
        """A pull request that cannot affect the checks runs none of them (#369)."""
        steps = "\n".join(block(block(JOBS, "check"), "steps")).split("\n      - ")
        steps = [step for step in steps if step.strip() and not step.lstrip().startswith("#")]
        self.assertIn("actions/checkout@", steps[0])
        self.assertIn("id: scope", steps[1])
        self.assertIn('hook_selection.py ci-check >> "$GITHUB_OUTPUT"', steps[1])
        self.assertIn('"$GITHUB_EVENT_NAME" != pull_request', steps[1])
        self.assertEqual(len(steps), 10)
        for step in steps[2:-1]:
            self.assertIn("if: steps.scope.outputs.run == 'true'", step, step)

    def test_a_red_nightly_run_looks_for_the_commit_that_broke_it(self):
        """#882: only after a failed full suite of a scheduled run; the line reaches the
        issue through the job's output and the report's environment."""
        check = "\n".join(block(JOBS, "check"))
        self.assertIn(
            "if: failure() && steps.full.outcome == 'failure' && github.event_name == 'schedule'",
            check,
        )
        self.assertIn('make test 2>&1 | tee "$RUNNER_TEMP/full-suite.log"', check)
        self.assertIn('scripts/nightly.py culprit "$RUNNER_TEMP/full-suite.log"', check)
        self.assertIn("culprit: ${{ steps.culprit.outputs.line }}", check)
        self.assertEqual(
            value(block(REPORT, "env"), "CULPRIT"), "${{ needs.check.outputs.culprit }}"
        )
        self.assertIn('"$CULPRIT"', "\n".join(REPORT))

    def test_the_nightly_and_manual_runs_run_every_test(self):
        """make test leaves the migration_history and slow marks out (#424); the job's FULL
        brings them back, so the nightly run still runs everything without its own target."""
        check = block(JOBS, "check")
        self.assertEqual(
            value(block(check, "env"), "FULL"),
            "${{ github.event_name == 'schedule' || github.event_name == 'workflow_dispatch' }}",
        )
        self.assertIn(
            "id: full\n        if: steps.scope.outputs.run == 'true' && env.FULL == 'true'",
            "\n".join(check),
        )
        for full, expected in (("true", ""), ("false", '-m "not (migration_history or slow)"')):
            with self.subTest(full=full):
                shown = subprocess.run(  # noqa: S603 - fixed program, fixed arguments
                    ["make", "-s", "-n", "-C", str(ROOT), "test", f"FULL={full}"],  # noqa: S607
                    # not the variables of a make that runs this suite (make test SEED=...)
                    env={k: v for k, v in os.environ.items() if k not in MAKE_ENV},
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout
                line = next(line for line in shown.split("\n") if "pytest -n auto" in line)
                self.assertEqual(line.split("pytest -n auto", 1)[1].strip(), expected)

    def test_the_ui_job_runs_the_web_checks_nightly_and_on_demand_only(self):
        """The UI checks run in the commit hook only when frontend/ or spec/ changes; the
        nightly run catches a UI that reached master red anyway, and the CI budget (#366)
        keeps it off pull requests (#696)."""
        ui = block(JOBS, "ui")
        self.assertEqual(value(ui, "if"), "github.event_name != 'pull_request'")
        runs = [line.strip() for line in ui if line.strip().startswith("- run: make ")]
        self.assertEqual(
            runs,
            [
                "- run: make web-install",
                "- run: make web-lint",
                "- run: make web-test",
                "- run: make web-build",
            ],
        )
        # the three checks each run after a good install, whatever the one before did
        guard = "if: ${{ !cancelled() && steps.install.outcome == 'success' }}"
        self.assertEqual(sum(line.strip() == guard for line in ui), 3)


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""No pipe into a reader that exits early under `pipefail` (#879; stdlib only).

`cmd | awk '{print; exit}'` closes the pipe while cmd still writes: cmd then fails on the
write, and `pipefail` makes that the pipeline's status although the reader got its answer.
The nightly `Security` workflow's digest step failed that way; it runs here with a stubbed
docker. Decision: docs/decisions/infra.md, "Supply-chain scanning".
"""

import os
import re
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SECURITY = ROOT / ".github/workflows/security.yml"
DIGEST_STEP = "Compare the tag's digest with the Dockerfile pin"
DIGEST = "sha256:" + "b" * 64
# More than a pipe holds (64 KiB), so a writer whose reader left always gets the error.
AFTER_DIGEST = 1_000_000

# A reader that may leave before its input ends. `head -n -N` reads to the end.
EARLY_EXIT = re.compile(
    r"""(?<!\|)\|&?\s*(?:
        head\b(?!\s+(?:-n\s*|--lines=)["']?-)
      | [ef]?grep\b(?:\s+-[-\w=]+)*?\s+(?:-[a-zA-Z]*[qm]|--quiet|--silent|--max-count)
      | g?awk\b[^|]*(?:'[^']*\bexit\b)
      | sed\b[^|]*'(?:[^']*[\s;{\d/$])?[qQ]\d*\s*[;}']
      | sed\s+(?:-\w+\s+)*[\d$]*[qQ]\b
    )""",
    re.VERBOSE,
)


def early_exits(text):
    """The commands of a shell text that pipe into an early-exit reader. One with `|| true`
    after the pipe discards the status on purpose."""
    text = re.sub(r"^[ \t]*#.*\n?", "", text, flags=re.MULTILINE)
    text = re.sub(r"\\\n\s*|(?<=\|)[ \t]*\n\s*|\n\s*(?=\|(?!\|))", " ", text)
    return [
        line.strip()
        for line in text.split("\n")
        if (found := EARLY_EXIT.search(line)) and "|| true" not in line[found.end() :]
    ]


def steps(workflow):
    """The steps of a workflow's jobs, as text."""
    return re.split(r"^ {6}- ", workflow, flags=re.MULTILINE)[1:]


def script(step):
    """The shell text of a step's `run: |`."""
    return textwrap.dedent(re.search(r"^ {8}run: \|\n((?: {10}.*\n|\s*\n)+)", step, re.M).group(1))


class EarlyExitReaders(unittest.TestCase):
    def test_what_counts_as_an_early_exit(self):
        for text in (
            "x | head -1",
            "x | head",
            "x | grep -q y",
            "x | grep -i -Eq y",
            "x | grep -m1 y",
            "x | awk '/a/ {print $2; exit}'",
            "x | sed 1q",
            "x | sed '1q'",
            "x | sed -n '/a/{p;q}'",
            "x |\n  head -1",
            "x \\\n  | head -1",
            "x\n  | grep -q y",
        ):
            with self.subTest(text=text):
                self.assertEqual(len(early_exits(text)), 1)
        for text in (
            "x | head -n -5",
            'x | head -n -"$KEEP"',
            "x | tail -n 1",
            "x | sed -n 1p",
            "x | sed 's/q/r/'",
            "x | grep -E y",
            "x | awk '!d {d=$2} END {print d}'",
            "x | head -1 || true",
            "x || head -1 file",
            'grep -q y <<<"$x"',
            "grep -m 1 y file | cut -d: -f2",
            "# x | head -1",
        ):
            with self.subTest(text=text):
                self.assertEqual(early_exits(text), [])

    def test_no_workflow_step_under_pipefail_has_one(self):
        workflows = sorted((ROOT / ".github/workflows").glob("*.y*ml"))
        checked = 0
        for path in workflows:
            text = path.read_text()
            # `shell: bash` turns pipefail on too; without it the default shell has none
            whole = re.search(r"^\s*shell:\s*bash\s*$", text, re.MULTILINE)
            for step in steps(text):
                if whole or "pipefail" in step:
                    checked += 1
                    self.assertEqual(early_exits(step), [], path.name)
        self.assertGreater(checked, 0)

    def test_no_shell_script_has_one(self):
        # every script, not only those that set pipefail: some are sourced by one that does
        listed = subprocess.run(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],  # noqa: S607
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split("\0")
        checked = 0
        for name in listed:
            path = ROOT / name
            if not name or name.startswith("design-ref/") or not path.is_file():
                continue
            if path.suffix != ".sh":
                if path.suffix:
                    continue
                with path.open("rb") as file:
                    if not re.match(rb"#!.*\b(ba)?sh\b", file.readline(200)):
                        continue
            checked += 1
            with self.subTest(script=name):
                self.assertEqual(early_exits(path.read_text()), [])
        self.assertGreater(checked, 0)


class DigestStep(unittest.TestCase):
    """The step as the workflow has it, with stubs for the commands that need the network."""

    def run_step(self, docker):
        step = next(s for s in steps(SECURITY.read_text()) if s.startswith(f"name: {DIGEST_STEP}"))
        with tempfile.TemporaryDirectory() as tmp:
            stubs = {"docker": docker, "gh": "echo '[]'", "jq": "cat >/dev/null"}
            for name, body in stubs.items():
                stub = Path(tmp) / name
                stub.write_text(f"#!/usr/bin/env bash\n{body}\n")
                stub.chmod(0o755)
            output = Path(tmp) / "output"
            output.touch()
            result = subprocess.run(  # noqa: S603 - the repository's own step
                ["bash", "-e", "-c", script(step)],  # noqa: S607
                cwd=ROOT,
                env={
                    **os.environ,
                    "PATH": f"{tmp}:{os.environ['PATH']}",
                    "GITHUB_OUTPUT": str(output),
                    "TITLE": "title",
                },
                capture_output=True,
                text=True,
                check=False,
            )
            return result, output.read_text()

    def test_reads_the_digest_of_a_docker_that_keeps_writing(self):
        result, output = self.run_step(
            f"printf 'Name: x\\nDigest:    {DIGEST}\\nManifests:\\n'\n"
            f"printf '%{AFTER_DIGEST}s\\nDigest: sha256:other\\n' x || exit 255"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"candidate={DIGEST}\n", output)
        self.assertIn("build=true\n", output)

    def test_a_docker_failure_fails_the_step_with_its_message(self):
        result, output = self.run_step("echo 'ERROR: registry unreachable' >&2\nexit 1")
        self.assertEqual((result.returncode, output), (1, ""))
        self.assertIn("ERROR: registry unreachable", result.stderr)

    def test_an_answer_without_a_digest_fails_the_step(self):
        result, output = self.run_step("echo 'Name: x'")
        self.assertEqual((result.returncode, output), (1, ""))
        self.assertIn("no digest for python:3.12-slim", result.stdout)


if __name__ == "__main__":
    unittest.main()

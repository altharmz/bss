"""docs_links.py: broken links, missing anchors and unknown commands in agent-facing docs."""

import tempfile
import unittest
from pathlib import Path

import docs_links as links

MAKEFILE = """.PHONY: build
test: ## run
\tpytest
a b: c
\ttrue
VAR := 1
"""


class DocsLinksTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="bss-docs-links-")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        (self.root / "scripts").mkdir()
        (self.root / "scripts/real.py").write_text("")
        (self.root / "docs/archive").mkdir(parents=True)
        (self.root / "Makefile").write_text(MAKEFILE)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def problems(self):
        return links.check(self.root)

    def test_valid_links_and_anchors_pass(self):
        self.write("docs/a.md", "# Title\n\n## Two words, `code`\n\n## Again\n\n## Again\n")
        self.write(
            "CLAUDE.md",
            "[a](docs/a.md) [t](docs/a.md#title) [w](docs/a.md#two-words-code)\n"
            "[d](docs/a.md#again-1) [self](#intro) [web](https://example.com/x)\n\n## Intro\n",
        )
        self.assertEqual(self.problems(), [])

    def test_broken_link_and_missing_anchor_are_reported_with_line_numbers(self):
        self.write("docs/a.md", "# Title\n")
        self.write(
            "CLAUDE.md", "ok\n[gone](docs/missing.md)\n[bad](docs/a.md#nope)\n[x](#nowhere)\n"
        )
        found = self.problems()
        self.assertEqual(len(found), 3)
        self.assertIn("CLAUDE.md:2: broken link docs/missing.md", found)
        self.assertIn("CLAUDE.md:3: no heading for anchor docs/a.md#nope", found)
        self.assertIn("CLAUDE.md:4: no heading for anchor #nowhere", found)

    def test_code_fences_hide_links_and_headings(self):
        self.write("docs/a.md", "# Real\n\n```\n# Fake heading\n[x](nothing.md)\n```\n")
        self.write("CLAUDE.md", "[ok](docs/a.md#real) [no](docs/a.md#fake-heading)\n")
        self.assertEqual(
            self.problems(), ["CLAUDE.md:1: no heading for anchor docs/a.md#fake-heading"]
        )

    def test_agent_docs_name_existing_scripts_and_make_targets(self):
        self.write(
            "CLAUDE.md",
            "`make test` `make build` `make a` `make b` `scripts/real.py` `scripts/real.py`\n"
            "`make nothing` and `scripts/gone.py` and `make -f x`\n",
        )
        self.assertEqual(
            self.problems(),
            [
                "CLAUDE.md:2: make nothing is not a Makefile target",
                "CLAUDE.md:2: scripts/gone.py does not exist",
            ],
        )

    def test_public_runbooks_name_existing_make_targets_in_shell_blocks_too(self):
        self.write("README.md", "`make gone`\n\n```sh\nmake test build   # ok\nmake nothing\n```\n")
        self.write(
            "docs/lab.md",
            "```sh\nmake a REVISION=<commit or branch> [RUNS=3] && make missing\n"
            "$ make b lost X=1 | tee out\n# make comment\n```\n",
        )
        self.write("docs/case-study/README.md", "```\nmake removed\n```\n`scripts/gone.py`\n")
        self.write("docs/other.md", "```sh\nmake removed\n```\n")
        self.assertEqual(
            sorted(self.problems()),
            [
                "README.md:1: make gone is not a Makefile target",
                "README.md:5: make nothing is not a Makefile target",
                "docs/case-study/README.md:2: make removed is not a Makefile target",
                "docs/case-study/README.md:4: scripts/gone.py does not exist",
                "docs/lab.md:3: make lost is not a Makefile target",
            ],
        )

    def test_other_docs_and_archive_may_mention_removed_commands(self):
        self.write("docs/other.md", "`make removed` `scripts/removed.py`\n")
        self.write("docs/archive/old.md", "[x](gone.md) `make removed`\n")
        self.assertEqual(self.problems(), [])

    def test_closed_issue_named_as_planned_work_is_reported(self):
        self.write(
            "CLAUDE.md",
            "Planned code work is listed in run order in epic #43.\n"
            "The next slice is #60; #61 waits on it.\n",
        )
        states = {43: "CLOSED", 60: "OPEN", 61: "CLOSED"}
        asked = []

        def state(number):
            asked.append(number)
            return states[number]

        self.assertEqual(
            links.check_issues(self.root, state),
            [
                "CLAUDE.md:1: #43 is closed but named as planned work",
                "CLAUDE.md:2: #61 is closed but named as planned work",
            ],
        )
        self.assertEqual(asked, [43, 60, 61])

    def test_history_citations_and_other_docs_are_not_looked_up(self):
        self.write(
            "CLAUDE.md",
            "The epic #43 closed 2026-11-05; the next step was done in #44.\n"
            "Planned work is on the board (#340).\n"
            "In #456 one agent edited the column.\n"
            "See [notes](docs/a.md#next-steps) and `make board`.\n",
        )
        self.write("docs/a.md", "# Next steps\n")
        self.write("docs/other.md", "The next slice is #43.\n")

        def state(number):
            self.fail(f"looked up #{number}")

        self.assertEqual(links.check_issues(self.root, state), [])

    def test_a_decision_headings_provenance_is_not_planned_work(self):
        self.write(
            "docs/decisions/harness.md",
            "## Agent docs name the board as planned work (2026-12-09, #664)\n"
            "## Next steps are tracked (issue #665, epic #666)\n"
            "This is planned in #667.\n",
        )
        asked = []

        def state(number):
            asked.append(number)
            return "CLOSED"

        self.assertEqual(
            links.check_issues(self.root, state),
            ["docs/decisions/harness.md:3: #667 is closed but named as planned work"],
        )
        self.assertEqual(asked, [667])

    def test_the_repository_itself_is_consistent(self):
        self.assertEqual(links.check(links.ROOT), [])


if __name__ == "__main__":
    unittest.main()

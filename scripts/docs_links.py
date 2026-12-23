"""Check Markdown links and the commands the agent-facing docs name. Standard library only.

Everywhere: every relative link must point to an existing file, and a #anchor must match a
heading of that file (GitHub's slug rules). In the agent-facing files (CLAUDE.md, AGENTS.md,
.claude/commands/, docs/worktrees.md, docs/board.md, docs/telemetry-usage.md,
docs/decisions/harness.md): a `scripts/<file>` named in code must exist, and a
`make <target>` named in code must be a target of the Makefile. The public runbooks
(README.md, docs/lab.md, docs/case-study/) are held to the same rule, and their fenced shell
blocks too: every target of a `make` command line there must exist, so a reader following
them never meets a missing target. docs/archive/ is history and is skipped; generated
docs/api and docs/db are not read.

With --issues (`make docs-links ISSUES=1`, online, needs `gh`): an issue reference `#N` in
an agent-facing file must not name a closed issue as current or planned work. The rule is
per line: a reference is checked when its line has a planning word (planned, next, open,
pending, upcoming, follow-up, waits on, blocked by, todo, to do, current, run order, will)
and none of the history words (closed, done, merged, fixed, delivered); a reference in
parentheses, such as "(#340)", is a citation and never checked, and so is a heading's
trailing group, such as a decision's "(2026-12-09, #664)", which records where it came from.
Everything else is history and allowed. Only checked references are looked up, so the run
makes few requests.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIPPED = ("docs/archive/", "docs/api/", "docs/db/")
COMMAND_DOCS = (
    "CLAUDE.md",
    "AGENTS.md",
    ".claude/commands/",
    "docs/worktrees.md",
    "docs/board.md",
    "docs/telemetry-usage.md",
    "docs/decisions/harness.md",
)
# Public runbooks a reader follows command by command (#792): their commands are checked
# as the agent docs' are, fenced blocks included, but they are not agent docs for --issues.
RUNBOOK_DOCS = ("README.md", "docs/lab.md", "docs/case-study/")
MAKE_LINE = re.compile(r"^\s*(?:\$\s+)?make\s+(.*)$")
SHELL_SEPARATORS = {"&&", "||", "|", ";", "&"}
FENCE = re.compile(r"^\s*(```|~~~)")
LINK = re.compile(r"(?<!\!)\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
CODE = re.compile(r"`([^`\n]+)`")
ISSUE = re.compile(r"(?<![\w/&#(])#(\d+)\b")
PLANNING = re.compile(
    r"\b(planned|next|open|pending|upcoming|follow-?ups?|waits? on|blocked by|todo|to do"
    r"|current(?:ly)?|run order|will)\b",
    re.IGNORECASE,
)
HISTORY = re.compile(r"\b(closed|done|merged|fixed|delivered)\b", re.IGNORECASE)
PROVENANCE = re.compile(r"^(#{1,6}\s.*?)\s*\([^()]*\)\s*$")


def markdown_files(root):
    names = ["CLAUDE.md", "AGENTS.md", "README.md"]
    files = [root / n for n in names if (root / n).is_file()]
    for pattern in ("docs/**/*.md", ".claude/commands/*.md"):
        files += sorted(root.glob(pattern))
    return [f for f in files if not str(f.relative_to(root)).startswith(SKIPPED)]


def prose_lines(path):
    """(line number, text) outside fenced code blocks."""
    fenced = False
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if FENCE.match(line):
            fenced = not fenced
        elif not fenced:
            yield number, line


def fenced_make_targets(path):
    """(line number, target) of each target a `make` command line in a fenced block names."""
    fenced = False
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if FENCE.match(line):
            fenced = not fenced
            continue
        match = MAKE_LINE.match(line) if fenced else None
        if not match:
            continue
        # placeholders (<commit or branch>) and optional parts ([RUNS=3]) are no targets
        words = re.sub(r"<[^>]*>|\[[^\]]*\]", " ", match.group(1).split("#", 1)[0])
        for word in words.split():
            if word in SHELL_SEPARATORS:
                break
            if re.fullmatch(r"[a-z][a-z0-9-]*", word):
                yield number, word


def slug(heading):
    text = re.sub(r"`([^`]*)`", r"\1", heading)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[*_]{1,2}([^*_]+)[*_]{1,2}", r"\1", text).strip().lower()
    return re.sub(r"[^\w\- ]", "", text).replace(" ", "-")


def anchors(path, cache={}):  # noqa: B006 - a per-process cache
    if path not in cache:
        seen, found = {}, set()
        for _number, line in prose_lines(path):
            match = re.match(r"^#{1,6}\s+(.*?)\s*#*\s*$", line)
            if match:
                base = slug(match.group(1))
                count = seen.get(base, 0)
                seen[base] = count + 1
                found.add(base if count == 0 else f"{base}-{count}")
        cache[path] = found
    return cache[path]


def make_targets(root):
    targets = set()
    makefiles = [root / "Makefile", *sorted((root / "mk").glob("*.mk"))]
    for line in "\n".join(f.read_text(encoding="utf-8") for f in makefiles).splitlines():
        if line.startswith(".PHONY:"):
            targets.update(line.split(":", 1)[1].split())
            continue
        match = re.match(r"^([A-Za-z0-9_.% -]+?)\s*:(?!=)", line)
        if match and not line.startswith(("\t", " ", "#")):
            targets.update(t for t in match.group(1).split() if not t.startswith((".", "%")))
    return targets


def github_state(number):
    """OPEN or CLOSED, as gh reports the issue (or pull request) of this repository."""
    result = subprocess.run(  # noqa: S603 - fixed read-only gh command
        ["gh", "api", f"repos/{{owner}}/{{repo}}/issues/{number}"],  # noqa: S607
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(result.stdout)["state"].upper()


def planned_issues(root=ROOT):
    """(file, line, number) of each issue reference the agent docs name as planned work."""
    root = Path(root)
    found = []
    for path in markdown_files(root):
        rel = str(path.relative_to(root))
        if not rel.startswith(COMMAND_DOCS):
            continue
        for number, line in prose_lines(path):
            line = PROVENANCE.sub(r"\1", line)
            if PLANNING.search(line) and not HISTORY.search(line):
                found += [(rel, number, int(n)) for n in ISSUE.findall(line)]
    return found


def check_issues(root=ROOT, state=github_state):
    states = {}
    problems = []
    for rel, number, issue in planned_issues(root):
        if issue not in states:
            states[issue] = state(issue)
        if states[issue] == "CLOSED":
            problems.append(f"{rel}:{number}: #{issue} is closed but named as planned work")
    return problems


def check(root=ROOT):
    root = Path(root)
    problems = []
    targets = make_targets(root)
    for path in markdown_files(root):
        rel = str(path.relative_to(root))
        runbook = rel.startswith(RUNBOOK_DOCS)
        commands = runbook or rel.startswith(COMMAND_DOCS)
        if runbook:
            for number, target in fenced_make_targets(path):
                if target not in targets:
                    problems.append(f"{rel}:{number}: make {target} is not a Makefile target")
        for number, line in prose_lines(path):
            for target in LINK.findall(line):
                if re.match(r"[a-z][a-z0-9+.-]*:", target):
                    continue
                name, _, fragment = target.partition("#")
                destination = (path.parent / name).resolve() if name else path
                if not destination.exists():
                    problems.append(f"{rel}:{number}: broken link {target}")
                elif fragment and destination.suffix == ".md":
                    if fragment not in anchors(destination):
                        problems.append(f"{rel}:{number}: no heading for anchor {target}")
            if not commands:
                continue
            for code in CODE.findall(line):
                for script in re.findall(r"(?<![\w/.-])scripts/([\w./-]+\.(?:py|sh))", code):
                    if not (root / "scripts" / script).exists():
                        problems.append(f"{rel}:{number}: scripts/{script} does not exist")
                for target in re.findall(r"\bmake\s+([a-z][a-z0-9-]*)\b", code):
                    if target not in targets:
                        problems.append(f"{rel}:{number}: make {target} is not a Makefile target")
    return problems


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    problems = check()
    if "--issues" in argv:
        problems += check_issues()
    for problem in problems:
        print(problem)
    if problems:
        print(f"docs-links: {len(problems)} problem(s)", file=sys.stderr)
        return 1
    print("docs-links: links and named commands are consistent")
    return 0


if __name__ == "__main__":
    sys.exit(main())

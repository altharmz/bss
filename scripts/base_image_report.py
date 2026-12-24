#!/usr/bin/env python3
"""Which accepted `.trivyignore` entries a newer python:3.12-slim digest clears (#682).

The nightly `Security` workflow (job `base-image`) resolves the tag's current digest. When it
differs from the Dockerfile pin, it builds the runtime image on it, scans it with Trivy
without `.trivyignore` (the gate's flags otherwise: HIGH and CRITICAL, fixable only) and
pipes the JSON into `report`, which prints the Markdown comment for the standing issue:

    base_image_report.py pin                  the Dockerfile's base digest (sha256:...)
    base_image_report.py report --candidate sha256:... [--run-url URL] < trivy.json

An accepted entry is cleared when the candidate's scan no longer reports its id. The report
also names the findings the gate would block after a bump (reported and not accepted).
The first line is a marker with the candidate digest, so the workflow reports a digest once.
Exit 0: report printed; 2: the Dockerfile or the Trivy JSON is not what the script
understands (never report silently). Stdlib only.
Decision: docs/decisions/infra.md, "Supply-chain scanning".
"""

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCKERFILE = ROOT / "Dockerfile"
TRIVYIGNORE = ROOT / ".trivyignore"
TAG = "python:3.12-slim"
FROM = re.compile(rf"^FROM {re.escape(TAG)}@(sha256:[0-9a-f]{{64}})\b", re.MULTILINE)
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
MARKER = "<!-- base-image-report {} -->"


class ShapeError(Exception):
    """The input is not what the script understands."""


@dataclass
class Entry:
    vuln_id: str
    reason: str


def pin(dockerfile: Path) -> str:
    """The digest the Dockerfile's base stage pins."""
    found = FROM.findall(dockerfile.read_text())
    if len(found) != 1:
        raise ShapeError(f"{dockerfile.name}: expected one `FROM {TAG}@sha256:...`, found {len(found)}")
    return found[0]


def accepted(trivyignore: Path) -> list[Entry]:
    """The accepted entries in file order, each with the `# reason` comment above it."""
    entries: list[Entry] = []
    reason = ""
    for raw in trivyignore.read_text().splitlines():
        line = raw.strip()
        if not line:
            reason = ""
        elif line.startswith("#"):
            reason = line.lstrip("#").strip()
        else:
            entries.append(Entry(line.split()[0], reason))
            reason = ""
    return entries


def reported(trivy: object) -> dict[str, str]:
    """Vulnerability id -> `package installed -> fixed severity` from Trivy's JSON report."""
    if not isinstance(trivy, dict) or not isinstance(trivy.get("Results", []), list):
        raise ShapeError("not a Trivy JSON report (no Results list)")
    found: dict[str, str] = {}
    for result in trivy.get("Results") or []:
        if not isinstance(result, dict):
            raise ShapeError("a Trivy result is not an object")
        for vuln in result.get("Vulnerabilities") or []:
            if not isinstance(vuln, dict) or not isinstance(vuln.get("VulnerabilityID"), str):
                raise ShapeError("a Trivy vulnerability has no VulnerabilityID")
            found.setdefault(
                vuln["VulnerabilityID"],
                "{} {} -> {} {}".format(
                    vuln.get("PkgName", "?"),
                    vuln.get("InstalledVersion", "?"),
                    vuln.get("FixedVersion") or "?",
                    vuln.get("Severity", "?"),
                ),
            )
    return found


def report(candidate: str, current: str, entries: list[Entry], found: dict[str, str], run_url: str = "") -> str:
    """The Markdown comment for the standing issue."""
    cleared = [e for e in entries if e.vuln_id not in found]
    remaining = [e for e in entries if e.vuln_id in found]
    known = {e.vuln_id for e in entries}
    new = sorted(v for v in found if v not in known)
    run = f" ([scan]({run_url}))" if run_url else ""
    lines = [
        MARKER.format(candidate),
        f"A newer `{TAG}` digest exists: `{candidate}` (the Dockerfile pins `{current}`){run}.",
        "",
    ]
    if not cleared:
        lines.append(f"It clears none of the {len(entries)} accepted `.trivyignore` entries.")
    else:
        lines.append(f"It clears {len(cleared)} of the {len(entries)} accepted `.trivyignore` entries:")
        lines += [f"- `{e.vuln_id}`: {e.reason or '(no reason line)'}" for e in cleared]
        if remaining:
            lines += ["", "Still reported on it:"]
            lines += [f"- `{e.vuln_id}`: {found[e.vuln_id]}" for e in remaining]
    if new:
        lines += ["", "A bump to it would also block on findings that are not accepted:"]
        lines += [f"- `{v}`: {found[v]}" for v in new]
    if cleared:
        lines += [
            "",
            "Bump the base image (docs/decisions/infra.md, \"Base image\") and remove the cleared entries.",
        ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    pin_cmd = sub.add_parser("pin", help="print the Dockerfile's base digest")
    pin_cmd.add_argument("--dockerfile", type=Path, default=DOCKERFILE)
    rep = sub.add_parser("report", help="read Trivy JSON on stdin, print the issue comment")
    rep.add_argument("--candidate", required=True)
    rep.add_argument("--run-url", default="")
    rep.add_argument("--dockerfile", type=Path, default=DOCKERFILE)
    rep.add_argument("--trivyignore", type=Path, default=TRIVYIGNORE)
    args = parser.parse_args(argv)
    try:
        current = pin(args.dockerfile)
        if args.command == "pin":
            print(current)
            return 0
        if not DIGEST.fullmatch(args.candidate):
            raise ShapeError(f"--candidate is not a sha256 digest: {args.candidate!r}")
        try:
            trivy = json.load(sys.stdin)
        except json.JSONDecodeError as exc:
            raise ShapeError(f"stdin is not JSON: {exc}") from exc
        found = reported(trivy)
    except ShapeError as exc:
        print(f"base_image_report: {exc}", file=sys.stderr)
        return 2
    sys.stdout.write(report(args.candidate, current, accepted(args.trivyignore), found, args.run_url))
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Dependencies are pinned (docs/decisions/infra.md): every Python requirement and
constraint is `name==version`, every UI dependency an exact version."""

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# name, optional extras, ==, a version with no wildcard; nothing after it but a comment.
PINNED = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(\[[A-Za-z0-9,._-]+\])?==[0-9][^\s*;,]*$")
EXACT = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?$")


def loose_requirements(text):
    lines = (line.split("#", 1)[0].strip() for line in text.splitlines())
    return [line for line in lines if line and not PINNED.match(line)]


def loose_packages(manifest):
    return [
        f"{name}@{version}"
        for section in ("dependencies", "devDependencies", "optionalDependencies")
        for name, version in manifest.get(section, {}).items()
        if not EXACT.match(version)
    ]


class PinTests(unittest.TestCase):
    def test_python_requirements_and_constraints_are_pinned(self):
        files = sorted(ROOT.glob("requirements*.txt")) + sorted(ROOT.glob("constraints*.txt"))
        self.assertGreaterEqual(len(files), 4, "the scan found suspiciously few files")
        for path in files:
            with self.subTest(path.name):
                self.assertEqual(loose_requirements(path.read_text()), [])

    def test_ui_dependencies_are_exact_versions(self):
        manifest = json.loads((ROOT / "frontend/package.json").read_text())
        self.assertGreater(len(manifest["dependencies"]), 0)
        self.assertEqual(loose_packages(manifest), [])

    def test_the_patterns_refuse_floating_versions(self):
        self.assertEqual(
            loose_requirements(
                "ok==1.2.3\nuvicorn[standard]==0.54.0  # note\n"
                "fastapi>=0.1\nhttpx\nruff~=0.1\npytest==9.*\n"
            ),
            ["fastapi>=0.1", "httpx", "ruff~=0.1", "pytest==9.*"],
        )
        self.assertEqual(
            loose_packages(
                {
                    "dependencies": {"a": "1.2.3", "b": "^1.2.3", "c": "~1.0.0"},
                    "devDependencies": {"d": "latest", "e": "1.0.0-rc.1"},
                }
            ),
            ["b@^1.2.3", "c@~1.0.0", "d@latest"],
        )


if __name__ == "__main__":
    unittest.main()

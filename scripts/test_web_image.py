"""docker/web (#776): the admin UI image's server sends exactly the security headers of
frontend/security-headers.json, on every location, as the shared Caddy does in production.

The served headers themselves are compared with the file by scripts/web-smoke.sh, which
`make lab-smoke` runs through the lab's ingress. Stdlib only; no Docker.
"""

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "docker" / "web"
HEADERS = json.loads((ROOT / "frontend" / "security-headers.json").read_text())
INCLUDE = "include /etc/nginx/security-headers.conf;"


def add_headers(text):
    """{name: value} of the `add_header <name> "<value>" always;` lines of an nginx file."""
    found = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = re.fullmatch(r'add_header ([A-Za-z-]+) "([^"]*)" always;', line)
        if not match:
            raise ValueError(f"not an add_header line: {line}")
        if match.group(1) in found:
            raise ValueError(f"{match.group(1)} twice")
        found[match.group(1)] = match.group(2)
    return found


def locations(text):
    """{location: its body} of nginx.conf (no nested blocks inside a location)."""
    return dict(re.findall(r"location ([^{]+?) \{\n(.*?)\n\s*\}", text, re.S))


class SecurityHeaders(unittest.TestCase):
    def test_the_server_sends_exactly_the_file_headers(self):
        self.assertEqual(add_headers((WEB / "security-headers.conf").read_text()), HEADERS)

    def test_a_missing_or_weaker_header_is_found(self):
        text = (WEB / "security-headers.conf").read_text()
        weaker = text.replace("object-src 'none'", "object-src *")
        self.assertNotEqual(add_headers(weaker), HEADERS)
        missing = "\n".join(line for line in text.splitlines() if "nosniff" not in line)
        self.assertNotEqual(add_headers(missing), HEADERS)
        with self.assertRaises(ValueError):
            add_headers(text + 'add_header X-Content-Type-Options "nosniff";\n')

    def test_every_location_includes_them(self):
        # nginx drops the server's add_header lines in a location that has its own
        text = (WEB / "nginx.conf").read_text()
        found = locations(text)
        self.assertEqual(set(found), {"/", "= /index.html", "/assets/"})
        for location, body in found.items():
            with self.subTest(location):
                self.assertIn(INCLUDE, body)
        self.assertNotRegex(text.split("server {", 1)[1].split("location", 1)[0], "add_header")

    def test_the_ui_routes_and_caching_of_production(self):
        found = locations((WEB / "nginx.conf").read_text())
        self.assertIn("try_files $uri /index.html;", found["/"])
        self.assertIn('Cache-Control "no-cache"', found["= /index.html"])
        self.assertIn("immutable", found["/assets/"])


class Image(unittest.TestCase):
    def setUp(self):
        self.dockerfile = (WEB / "Dockerfile").read_text()

    def test_public_base_images_pinned_by_digest(self):
        images = re.findall(r"(?m)^FROM (\S+)", self.dockerfile)
        self.assertEqual(len(images), 2)
        for image in images:
            with self.subTest(image):
                self.assertRegex(image, r"@sha256:[0-9a-f]{64}$")
        self.assertTrue(images[1].startswith("nginxinc/nginx-unprivileged:"))

    def test_non_root_and_nothing_written_outside_tmp(self):
        self.assertEqual(re.findall(r"(?m)^USER (\S+)$", self.dockerfile)[-1], "101")
        self.assertIn('ENTRYPOINT ["nginx", "-g", "daemon off;"]', self.dockerfile)
        conf = (WEB / "nginx.conf").read_text()
        self.assertIn("pid /tmp/nginx.pid;", conf)
        for path in re.findall(r"(?m)^\s*\w+_temp_path (\S+);", conf):
            self.assertTrue(path.startswith("/tmp/"), path)
        self.assertIn("server_tokens off;", conf)

    def test_the_build_context_is_the_ui_and_the_specs_only(self):
        text = (WEB / "Dockerfile.dockerignore").read_text()
        rules = [line for line in text.splitlines() if line and not line.startswith("#")]
        self.assertEqual(rules[0], "*")
        self.assertIn("!frontend/", rules)
        self.assertIn("!spec/", rules)
        self.assertIn("frontend/node_modules/", rules)
        self.assertNotIn("!.env", " ".join(rules))


if __name__ == "__main__":
    unittest.main()

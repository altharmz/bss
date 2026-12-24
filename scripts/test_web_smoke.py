"""scripts/web-smoke.sh: the security header checks (#587) and the build marker (#830).
Stdlib only.

The real smoke runs against a local fake of the public site (Caddy + app as a browser sees
them), which sends the headers of frontend/security-headers.json or leaves some out. The
Caddy directives in infra.md are checked against the same file.
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SMOKE = ROOT / "scripts/web-smoke.sh"
HEADERS = json.loads((ROOT / "frontend/security-headers.json").read_text())
CADDY_BLOCK_DOC = ROOT / "docs/decisions/infra.md"
BUILD = "abc1234"
SECRET = "test-smoke-secret"  # noqa: S105 - a fake for the local fake site
INDEX = (
    f'<html><head><meta name="bss-build" content="{BUILD}" />'
    '<script type="module" src="/assets/index-x1.js"></script></head></html>'
)


def fake_site(security):
    """A handler class; security(path) -> the security headers that path sends."""

    class Site(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def answer(self, status, content_type, body):
            data = body.encode()
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            for name, value in security(self.path.split("?")[0]).items():
                self.send_header(name, value)
            if self.path.startswith("/tmf-api/"):
                self.send_header("X-Result-Count", "0")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            path = self.path.split("?")[0]
            authed = self.headers.get("X-Bss-Service") == SECRET
            if path in ("/", "/subscribers"):
                self.answer(200, "text/html; charset=utf-8", INDEX)
            elif path == "/assets/index-x1.js":
                self.answer(200, "text/javascript", "export {};")
            elif path == "/internal/v1/context":
                if authed:
                    self.answer(200, "application/json", '{"operator": "smoke"}')
                else:
                    self.answer(401, "application/json", '{"detail": "sign in"}')
            elif path == "/tmf-api/accountManagement/v5/billingAccount" and authed:
                self.answer(200, "application/json", "[]")
            elif path == "/healthz":
                self.answer(200, "application/json", '{"status": "ok"}')
            else:
                self.answer(404, "application/json", "{}")

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            self.answer(403, "application/json", '{"detail": "read-only"}')

    return Site


class WebSmokeSecurityHeaders(unittest.TestCase):
    def smoke(self, security, build=BUILD):
        server = ThreadingHTTPServer(("127.0.0.1", 0), fake_site(security))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        tmp = tempfile.mkdtemp(prefix="bss-web-smoke-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "TMPDIR": tmp,
            "BSS_SMOKE_SECRET": SECRET,
            "SMOKE_RETRY_DELAY": "0",
            "NO_PROXY": "127.0.0.1",
            "no_proxy": "127.0.0.1",
        }
        base = f"http://127.0.0.1:{server.server_address[1]}"
        return subprocess.run(  # noqa: S603 - bash running the repository's own smoke
            [shutil.which("bash"), str(SMOKE), base, build],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    def test_the_smoke_passes_when_every_route_sends_the_headers(self):
        result = self.smoke(lambda path: HEADERS)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("GET / sends the security headers", result.stdout)
        self.assertIn("GET /internal/v1/context sends the security headers", result.stdout)

    def test_the_smoke_fails_when_an_old_index_html_is_live(self):
        # make lab-smoke passes the build the lab deploys (#830); another marker fails
        result = self.smoke(lambda path: HEADERS, build="e2c46b5314ca")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("GET / does not carry build e2c46b5314ca", result.stderr)

    def test_the_smoke_fails_without_the_headers(self):
        result = self.smoke(lambda path: {})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("GET / has Strict-Transport-Security: ''", result.stderr)

    def test_the_smoke_fails_when_the_api_lacks_them(self):
        result = self.smoke(lambda path: {} if path.startswith("/internal/") else HEADERS)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("GET /internal/v1/context has Strict-Transport-Security", result.stderr)

    def test_the_smoke_fails_on_a_weaker_value(self):
        weaker = {**HEADERS, "Content-Security-Policy": "default-src *"}
        result = self.smoke(lambda path: weaker)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Content-Security-Policy: 'default-src *'", result.stderr)


class CaddyBlockMatchesTheFile(unittest.TestCase):
    def test_the_caddy_directives_send_exactly_the_file_headers(self):
        text = CADDY_BLOCK_DOC.read_text()
        block = re.search(r"security-headers:begin.*?```caddy\n(.*?)```", text, re.S)
        self.assertIsNotNone(block, "no security-headers block in infra.md")
        lines = [line.strip() for line in block.group(1).splitlines()]
        self.assertEqual((lines[0], lines[-1]), ("header {", "}"))
        directives = {}
        for line in lines[1:]:
            match = re.fullmatch(r'([A-Za-z-]+) "([^"]*)"', line)
            if match:
                directives[match.group(1)] = match.group(2)
        self.assertEqual(directives, HEADERS)


if __name__ == "__main__":
    unittest.main()

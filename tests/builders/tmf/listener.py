"""A local event subscriber, from tests/worker/test_event_delivery.py: an HTTP server on a
thread, reachable because tests run with APP_ENV dev."""

import http.server
import threading


class Listener:
    """Records what it receives; answers `status` (a list: one per request, last repeats)."""

    def __init__(self, statuses=(204,)):
        self.received: list[tuple[dict, bytes]] = []
        self.statuses = list(statuses)
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers["Content-Length"])
                body = self.rfile.read(length)
                outer.received.append((dict(self.headers), body))
                status = outer.statuses.pop(0) if len(outer.statuses) > 1 else outer.statuses[0]
                self.send_response(status)
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/events?source=bss"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

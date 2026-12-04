"""HTTP access to the GoGoVan read-only dashboard."""

import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from power_screen import render
from network_screen import render_network

ASSETS = {route: Path(__file__).with_name(route[1:]) for route in ("/logo.png", "/app-icon.png")}
POLICY = ("default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; "
          "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, status, content_type, body, *, head=False):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", POLICY)
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def route(self, *, head=False):
        route = self.path.partition("?")[0]
        if route in ("/", "/internet"):
            page = render() if route == "/" else render_network()
            self.reply(200, "text/html; charset=utf-8", page.encode(), head=head)
        elif route == "/healthz":
            self.reply(200, "text/plain; charset=utf-8", b"GoGoVan read-only server\n", head=head)
        elif route in ASSETS and ASSETS[route].is_file():
            self.reply(200, "image/png", ASSETS[route].read_bytes(), head=head)
        else:
            self.reply(404, "text/plain; charset=utf-8", b"Not found\n", head=head)

    def do_GET(self):
        self.route()

    def do_HEAD(self):
        self.route(head=True)

    def do_POST(self):
        self.reply(405, "text/plain; charset=utf-8", b"Read-only\n")


if __name__ == "__main__":
    bind = os.environ.get("GOGOVAN_BIND", "127.0.0.1")
    port = int(os.environ.get("GOGOVAN_PORT", "8766"))
    ThreadingHTTPServer((bind, port), Handler).serve_forever()

"""Forward dashboard reads from Tailscale Serve to the Pi."""

import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

PATHS = {"/", "/internet", "/logo.png", "/app-icon.png", "/healthz"}
HEADERS = ("Content-Type", "Content-Security-Policy", "X-Content-Type-Options", "Referrer-Policy")
MAX_BODY = 4 * 1024 * 1024
OPENER = build_opener(ProxyHandler({}))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, status, data, headers=(), *, head=False):
        self.send_response(status)
        for key, value in headers:
            if value:
                self.send_header(key, value)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if not head:
            self.wfile.write(data)

    def handle_get(self, *, head=False):
        route = self.path.partition("?")[0]
        if route not in PATHS:
            self.reply(404, b"Not found\n", head=head)
            return
        try:
            with OPENER.open(Request(self.server.upstream + route), timeout=5) as response:
                data = response.read(MAX_BODY + 1)
                if len(data) > MAX_BODY:
                    self.reply(502, b"Upstream response too large\n", head=head)
                    return
                self.reply(response.status, data, [(key, response.headers.get(key)) for key in HEADERS], head=head)
        except HTTPError as exc:
            self.reply(exc.code, b"Upstream page unavailable\n", head=head)
        except (URLError, OSError):
            self.reply(503, b"GoGoVan Pi unavailable\n", head=head)

    def do_GET(self):
        self.handle_get()

    def do_HEAD(self):
        self.handle_get(head=True)

    def do_POST(self):
        self.reply(405, b"Read-only\n")


if __name__ == "__main__":
    upstream = os.environ["GOGOVAN_UPSTREAM"].rstrip("/")
    parsed = urlsplit(upstream)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.path or parsed.query or parsed.fragment or parsed.username or parsed.password:
        raise SystemExit("GOGOVAN_UPSTREAM must be an HTTP or HTTPS origin")
    port = int(os.environ.get("GOGOVAN_PROXY_PORT", "18769"))
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.upstream = upstream
    server.serve_forever()

"""Forward dashboard requests from the loopback Tailscale Serve listener."""

import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

CAMERA_PAGES = {"/camera", "/camera.css", "/camera.js"}
CONTROL_PANELS = {"/controls/panel/lights", "/controls/panel/rope"}
PAGES = CAMERA_PAGES | CONTROL_PANELS | {"/", "/internet", "/controls", "/logo.png", "/app-icon.png", "/controls.css", "/lights.css", "/lights.js", "/healthz"}
ACTIONS = {"/controls/light", "/controls/network", "/controls/rope"}
HEADERS = ("Content-Type", "Content-Security-Policy", "X-Content-Type-Options", "Referrer-Policy")
MAX_BODY = 4 * 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPENER = build_opener(ProxyHandler({}), NoRedirect())


def read_controls():
    try:
        config = json.loads((Path.home() / ".config/gogovan/controls.json").read_text())
        key, owner, origin = (config[name] for name in ("key", "owner", "origin"))
        parsed = urlsplit(origin)
        if (isinstance(key, str) and re.fullmatch("[0-9a-f]{64}", key)
                and isinstance(owner, str) and owner.strip() and parsed.scheme == "https"
                and parsed.hostname and origin == "https://" + parsed.netloc
                and not parsed.username and not parsed.password):
            return config
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return {}


class Handler(BaseHTTPRequestHandler):
    timeout = 10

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

    def owner(self):
        config = getattr(self.server, "controls", {})
        return bool(config and self.headers.get_all("Tailscale-User-Login") == [config["owner"]])

    def forward(self, route, *, data=None, head=False):
        headers = {}
        if route in ACTIONS | CAMERA_PAGES | CONTROL_PANELS | {"/controls", "/internet"} and self.owner():
            headers["X-GoGoVan-Proxy-Key"] = self.server.controls["key"]
        if data is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            if self.headers.get_all("Accept") == ["application/json"]:
                headers["Accept"] = "application/json"
        request = Request(self.server.upstream + route, data=data, headers=headers)
        timeout = 55 if route in ACTIONS else 20
        try:
            try:
                response = OPENER.open(request, timeout=timeout)
            except HTTPError as exc:
                response = exc
            with response:
                body = response.read(MAX_BODY + 1)
                if len(body) > MAX_BODY:
                    self.reply(502, b"Upstream response too large\n", head=head)
                    return
                self.reply(response.status, body, [(k, response.headers.get(k)) for k in HEADERS], head=head)
        except (URLError, OSError):
            self.reply(503, b"GoGoVan Pi unavailable\n", head=head)

    def handle_get(self, *, head=False):
        route = self.path.partition("?")[0]
        if route in CAMERA_PAGES and not self.owner():
            self.reply(403, b"Open Camera through the private owner dashboard.\n", head=head)
            return
        if route in PAGES:
            self.forward(route, head=head)
        else:
            self.reply(404, b"Not found\n", head=head)

    def do_GET(self):
        self.handle_get()

    def do_HEAD(self):
        self.handle_get(head=True)

    def do_POST(self):
        if self.path not in ACTIONS:
            self.reply(405, b"Unsupported action\n")
            return
        if not self.owner() or self.headers.get_all("Origin") != [self.server.controls["origin"]]:
            self.reply(403, b"Open the private owner dashboard to use controls.\n")
            return
        lengths = self.headers.get_all("Content-Length", [])
        if (self.headers.get_all("Content-Type") != ["application/x-www-form-urlencoded"]
                or self.headers.get("Transfer-Encoding") or len(lengths) != 1
                or not re.fullmatch(r"[0-9]{1,3}", lengths[0]) or not 0 < int(lengths[0]) <= 256):
            self.reply(400, b"Invalid control request\n")
            return
        data = self.rfile.read(int(lengths[0]))
        if len(data) != int(lengths[0]):
            self.reply(400, b"Incomplete control request\n")
            return
        self.forward(self.path, data=data)


if __name__ == "__main__":
    upstream = os.environ["GOGOVAN_UPSTREAM"].rstrip("/")
    parsed = urlsplit(upstream)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.path or parsed.query or parsed.fragment or parsed.username or parsed.password:
        raise SystemExit("GOGOVAN_UPSTREAM must be an HTTP or HTTPS origin")
    port = int(os.environ.get("GOGOVAN_PROXY_PORT", "18769"))
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.upstream = upstream
    httpd.controls = read_controls()
    httpd.serve_forever()

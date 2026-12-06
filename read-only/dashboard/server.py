"""Serve the private dashboard and its owner-authorized controls."""

import hmac
import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl

from controls_page import receipt, render_controls
from lights_screen import lights_html, preview_light, set_light
from network_control import switch_source
from network_screen import render_network
from power_screen import render
from rope_screen import rope_html, set_rope

STATIC = {path: (Path(__file__).with_name(path[1:]), mime) for path, mime in (
    ("/logo.png", "image/png"), ("/app-icon.png", "image/png"), ("/controls.css", "text/css; charset=utf-8"),
    ("/lights.css", "text/css; charset=utf-8"), ("/lights.js", "text/javascript; charset=utf-8"))}
CAMERA_FILES = {
    "/camera": ("camera.html", "text/html; charset=utf-8"),
    "/camera.css": ("camera.css", "text/css; charset=utf-8"),
    "/camera.js": ("camera.js", "text/javascript; charset=utf-8"),
}
CAMERA_POLICY = ("default-src 'none'; style-src 'self'; img-src 'self'; script-src 'self'; "
                 "connect-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
PANELS = {"/controls/panel/lights": lights_html, "/controls/panel/rope": rope_html}
ACTIONS = {"/controls/light", "/controls/network", "/controls/rope"}
POLICY = ("default-src 'none'; style-src 'self' 'unsafe-inline'; img-src 'self'; "
          "script-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


def read_proxy_key():
    try:
        config = json.loads((Path.home() / ".config/gogovan/controls.json").read_text())
        key = config["key"]
        return key if isinstance(key, str) and re.fullmatch("[0-9a-f]{64}", key) else ""
    except (OSError, ValueError, KeyError, TypeError):
        return ""


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, *_):
        pass

    def owner(self):
        expected = getattr(self.server, "proxy_key", "")
        supplied = self.headers.get_all("X-GoGoVan-Proxy-Key", [])
        return bool(expected and len(supplied) == 1 and supplied[0].isascii()
                    and hmac.compare_digest(expected, supplied[0]))

    def reply(self, status, content_type, body, *, head=False, policy=POLICY):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", policy)
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def route(self, *, head=False):
        route = self.path.partition("?")[0]
        if route in ("/", "/internet", "/controls"):
            if route == "/":
                page = render()
            elif route == "/internet":
                page = render_network(can_control=self.owner())
            else:
                page = render_controls(can_control=self.owner())
            self.reply(200, "text/html; charset=utf-8", page.encode(), head=head)
        elif route in PANELS:
            panel = PANELS[route](can_control=self.owner())
            self.reply(200, "text/html; charset=utf-8", panel.encode(), head=head)
        elif route in CAMERA_FILES:
            if not self.owner():
                self.reply(403, "text/plain; charset=utf-8",
                           b"Open Camera through the private owner dashboard.\n", head=head)
                return
            filename, mime = CAMERA_FILES[route]
            self.reply(200, mime, Path(__file__).with_name(filename).read_bytes(),
                       head=head, policy=CAMERA_POLICY)
        elif route == "/healthz":
            self.reply(200, "text/plain; charset=utf-8", b"GoGoVan dashboard available\n", head=head)
        elif route in STATIC and STATIC[route][0].is_file():
            path, mime = STATIC[route]
            self.reply(200, mime, path.read_bytes(), head=head)
        else:
            self.reply(404, "text/plain; charset=utf-8", b"Not found\n", head=head)

    def do_GET(self):
        self.route()

    def do_HEAD(self):
        self.route(head=True)

    def form(self):
        if self.headers.get_all("Content-Type") != ["application/x-www-form-urlencoded"]:
            raise ValueError
        lengths = self.headers.get_all("Content-Length", [])
        if self.headers.get("Transfer-Encoding") or len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,3}", lengths[0]):
            raise ValueError
        length = int(lengths[0])
        if not 0 < length <= 256:
            raise ValueError
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise ValueError
        pairs = parse_qsl(raw.decode("ascii"), strict_parsing=True, max_num_fields=3,
                          keep_blank_values=True, errors="strict")
        fields = dict(pairs)
        if len(fields) != len(pairs):
            raise ValueError
        return fields

    def do_POST(self):
        if self.path not in ACTIONS:
            self.reply(405, "text/plain; charset=utf-8", b"Unsupported action\n")
            return
        if not self.owner():
            self.reply(403, "text/plain; charset=utf-8", b"Open the private owner dashboard to use controls.\n")
            return
        try:
            data = self.form()
            if self.path == "/controls/light":
                phase = data.pop("phase", None)
                if (set(data) != {"zone", "level"} or phase not in (None, "preview")
                        or not re.fullmatch(r"[0-9]{1,3}", data["level"])):
                    raise ValueError
                change = preview_light if phase == "preview" else set_light
                status, info = change(data["zone"], int(data["level"]))
            elif self.path == "/controls/rope":
                if set(data) != {"action", "value"}:
                    raise ValueError
                status, info = set_rope(data["action"], data["value"])
            else:
                if set(data) != {"source"} or data["source"] not in {"tmobile", "starlink"}:
                    raise ValueError
                status, info = switch_source(data["source"])
        except ValueError:
            status, info = 400, {"message": "Choose a valid control and value."}
        if self.headers.get_all("Accept") == ["application/json"]:
            self.reply(status, "application/json; charset=utf-8", json.dumps(info).encode())
            return
        page = receipt(info["message"], self.path)
        self.reply(status, "text/html; charset=utf-8", page.encode())


if __name__ == "__main__":
    bind = os.environ.get("GOGOVAN_BIND", "127.0.0.1")
    port = int(os.environ.get("GOGOVAN_PORT", "8766"))
    server = ThreadingHTTPServer((bind, port), Handler)
    server.proxy_key = read_proxy_key()
    server.serve_forever()

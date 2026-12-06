"""Exercise the authenticated controls through the two HTTP servers, without hardware."""

import json
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from test_readonly import ROOT, load_module, server


class ControlAccessTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pi = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.pi.proxy_key = "a" * 64
        cls.direct = "http://127.0.0.1:" + str(cls.pi.server_port)
        proxy = load_module("controls_proxy", ROOT / "mini" / "private-dashboard-proxy.py")
        cls.mac = ThreadingHTTPServer(("127.0.0.1", 0), proxy.Handler)
        cls.mac.upstream = cls.direct
        cls.origin = "https://van.example.invalid"
        cls.owner = "owner@example.invalid"
        cls.mac.controls = {"key": cls.pi.proxy_key, "origin": cls.origin, "owner": cls.owner}
        cls.url = "http://127.0.0.1:" + str(cls.mac.server_port)
        cls.client = build_opener(ProxyHandler({}))
        for httpd in (cls.pi, cls.mac):
            threading.Thread(target=httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        for httpd in (cls.mac, cls.pi):
            httpd.shutdown()
            httpd.server_close()

    def fetch(self, url, body=None, **headers):
        req = Request(url, data=body, headers=headers)
        try:
            response = self.client.open(req, timeout=3)
        except HTTPError as exc:
            response = exc
        with response:
            return response.status, response.read()

    def test_only_named_owner_enables_forms(self):
        marker = b'aria-label="Kitchen brightness"'
        with patch("lights_screen.lights_state", return_value=({"kitchen": 32}, "")):
            for url, headers, enabled in (
                (self.url, {"Tailscale-User-Login": self.owner}, True),
                (self.url, {"Tailscale-User-Login": "guest@example.invalid"}, False),
                (self.url, {"X-GoGoVan-Proxy-Key": self.pi.proxy_key}, False),
                (self.direct, {"Tailscale-User-Login": self.owner}, False),
            ):
                with self.subTest(url=url, enabled=enabled):
                    status, page = self.fetch(url + "/controls?check=1", **headers)
                    self.assertEqual(status, 200)
                    self.assertEqual(marker in page, enabled)
                    self.assertIn(b"Kitchen", page)
                    self.assertNotIn(self.pi.proxy_key.encode(), page)

    def test_camera_page_and_assets_require_the_owner(self):
        for route in ("/camera", "/camera.css", "/camera.js"):
            for base, headers, expected in (
                    (self.url, {"Tailscale-User-Login": self.owner}, 200),
                    (self.url, {}, 403),
                    (self.url, {"Tailscale-User-Login": "guest@example.invalid"}, 403),
                    (self.url, {"X-GoGoVan-Proxy-Key": self.pi.proxy_key}, 403),
                    (self.direct, {"Tailscale-User-Login": self.owner}, 403)):
                with self.subTest(route=route, base=base, expected=expected):
                    code, _ = self.fetch(base + route + "?view=1", **headers)
                    self.assertEqual(code, expected)
        req = Request(self.url + "/camera", headers={"Tailscale-User-Login": self.owner})
        with self.client.open(req, timeout=3) as response:
            self.assertIn("connect-src 'none'", response.headers["Content-Security-Policy"])
            self.assertEqual("no-store", response.headers["Cache-Control"])
            self.assertIn(b"Simulated feed", response.read())

    def test_owner_and_browser_origin_required_before_action(self):
        owner_headers = {"Tailscale-User-Login": self.owner, "Origin": self.origin}
        cases = (
            (self.url, "light", {}, b"zone=bed&level=30", 403),
            (self.url, "light", {"Tailscale-User-Login": self.owner}, b"zone=bed&level=30", 403),
            (self.url, "light", {**owner_headers, "Origin": "https://other.example.invalid"}, b"zone=bed&level=30", 403),
            (self.direct, "light", owner_headers, b"zone=bed&level=30", 403),
            (self.url, "light", owner_headers, b"zone=bed&zone=bed", 400),
            (self.url, "light", owner_headers, b"zone=bed&level=3&other=a", 400),
            (self.url, "network", owner_headers, b"source=anything", 400),
            (self.url, "awning", owner_headers, b"direction=extend", 405),
            (self.url, "rope", {}, b"action=power&value=on", 403),
            (self.direct, "rope", owner_headers, b"action=power&value=off", 403),
            (self.url, "rope", owner_headers, b"action=power&source=other", 400),
        )
        with patch.object(server, "set_light") as light, patch.object(server, "switch_source") as network, patch.object(server, "set_rope") as rope:
            for url, action, headers, data, expected in cases:
                with self.subTest(action=action, status=expected):
                    status, _ = self.fetch(url + "/controls/" + action, data, **headers)
                    self.assertEqual(status, expected)
            light.assert_not_called()
            network.assert_not_called()
            rope.assert_not_called()

    def test_preview_uses_owner_origin_and_distinct_confirmation(self):
        endpoint = self.url + "/controls/light"
        headers = {"Tailscale-User-Login": self.owner, "Origin": self.origin,
                   "Accept": "application/json"}
        with patch.object(server, "preview_light", return_value=(202, {"message": "Sent"})) as preview, \
             patch.object(server, "set_light", return_value=(200, {"message": "Confirmed"})) as final:
            data = b"zone=kitchen&level=33&phase=preview"
            self.assertEqual(self.fetch(endpoint, data)[0], 403)
            self.assertEqual(self.fetch(endpoint, data, **{**headers, "Origin": "https://invalid.test"})[0], 403)
            status, body = self.fetch(endpoint, data, **headers)
            self.assertEqual((status, json.loads(body)), (202, {"message": "Sent"}))
            status, body = self.fetch(endpoint, b"zone=kitchen&level=33", **headers)
            self.assertEqual((status, json.loads(body)), (200, {"message": "Confirmed"}))
            self.assertEqual(self.fetch(endpoint, b"zone=kitchen&level=33&phase=no", **headers)[0], 400)
            preview.assert_called_once_with("kitchen", 33)
            final.assert_called_once_with("kitchen", 33)

    def test_panel_refresh_is_independent_and_retains_owner_scope(self):
        marker = b'aria-label="Kitchen brightness"'
        with patch("lights_screen.lights_state", return_value=({"kitchen": 33}, "")) as levels:
            _, lighting = self.fetch(self.url + "/controls/panel/lights", **{"Tailscale-User-Login": self.owner})
            self.assertIn(marker, lighting)
            self.assertNotIn(b'id="rope-lights"', lighting)
            _, viewer = self.fetch(self.url + "/controls/panel/lights")
            self.assertNotIn(marker, viewer)
            levels.reset_mock()
            status, rope = self.fetch(self.url + "/controls/panel/rope")
            self.assertEqual(status, 200)
            self.assertIn(b'id="rope-lights"', rope)
            levels.assert_not_called()

    def test_owner_forms_dispatch_and_show_backend_outcome(self):
        headers = {"Tailscale-User-Login": self.owner, "Origin": self.origin}
        with patch.object(server, "set_light", return_value=(200, {"message": "Kitchen confirmed at 32%."})) as light:
            status, body = self.fetch(self.url + "/controls/light", b"zone=kitchen&level=32", **headers)
            self.assertEqual(status, 200)
            self.assertIn(b"Kitchen confirmed at 32%.", body)
            light.assert_called_once_with("kitchen", 32)
        with patch.object(server, "set_rope", return_value=(200, {"message": "Controller accepted amber."})) as rope:
            status, body = self.fetch(self.url + "/controls/rope", b"action=color&value=amber", **headers)
            self.assertEqual(status, 200)
            self.assertIn(b"Controller accepted amber.", body)
            rope.assert_called_once_with("color", "amber")
        with patch.object(server, "switch_source", return_value=(409, {"message": "The router manages the uplink."})) as network:
            status, body = self.fetch(self.url + "/controls/network", b"source=tmobile", **headers)
            self.assertEqual(status, 409)
            self.assertIn(b"The router manages the uplink.", body)
            network.assert_called_once_with("tmobile")

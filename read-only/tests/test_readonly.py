"""Regression tests for the public read-only sources. No van hardware required."""

import importlib.util
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import power_screen
import server


def load_module(name, source):
    spec = importlib.util.spec_from_file_location(name, source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PowerTest(unittest.TestCase):
    def test_stale_measurement_while_other_fields_are_live(self):
        now = 1000
        values = {"battery_soc_percent": {"value": 0, "received_at": 880},
                  "battery_power_w": {"value": 540, "received_at": 999}}
        page = power_screen.render_power({"updated_at": now, "connected": True, "values": values}, now)
        self.assertIn('id="battPct">0%', page)
        self.assertIn("Last reported 2m ago", page)
        self.assertIn("+540 W", page)
        self.assertIn("Charging", page)

    def test_missing_values_stay_unknown(self):
        page = power_screen.render_power({}, 123)
        self.assertIn("No reading", page)
        self.assertIn("Telemetry delayed or offline", page)


class RoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.backend = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        origin = "http://127.0.0.1:" + str(cls.backend.server_port)
        proxy = load_module("gogovan_proxy", ROOT / "mini" / "private-dashboard-proxy.py")
        cls.frontend = ThreadingHTTPServer(("127.0.0.1", 0), proxy.Handler)
        cls.frontend.upstream = origin
        for listener in (cls.backend, cls.frontend):
            threading.Thread(target=listener.serve_forever, daemon=True).start()
        cls.url = "http://127.0.0.1:" + str(cls.frontend.server_port)
        cls.client = build_opener(ProxyHandler({}))

    @classmethod
    def tearDownClass(cls):
        for listener in (cls.frontend, cls.backend):
            listener.shutdown()
            listener.server_close()

    def test_chat_link_and_navigation(self):
        for route, marker in (("/?utm_source=chatgpt.com", b'id="powerStrip"'),
                              ("/internet?utm_source=chatgpt.com", b"Outbound route")):
            with self.subTest(route=route), self.client.open(self.url + route) as response:
                self.assertIn(marker, response.read())
                self.assertIn("no-store", response.headers["Cache-Control"])

    def test_icon_served_in_full(self):
        for filename in ("app-icon.png", "logo.png"):
            with self.subTest(filename=filename), self.client.open(self.url + "/" + filename + "?v=1") as response:
                self.assertEqual(response.read(), (ROOT / "dashboard" / filename).read_bytes())

    def test_only_display_routes_are_available(self):
        for route, method, status in (("/telemetry.json", "GET", 404), ("/", "POST", 405)):
            with self.subTest(route=route), self.assertRaises(HTTPError) as failure:
                self.client.open(Request(self.url + route, method=method))
            self.assertEqual(failure.exception.code, status)
            failure.exception.close()


class CollectorTest(unittest.TestCase):
    def test_read_requests_and_real_replies(self):
        import tempfile
        module = load_module("gogovan_collector", ROOT / "collector" / "read-only-telemetry.py")
        with tempfile.TemporaryDirectory() as tmp:
            collector = module.Collector({"portal_id": "test", "output_path": str(Path(tmp) / "data.json")})
            reads = []
            client = SimpleNamespace(publish=lambda topic, *args, **kwargs: reads.append(topic))
            collector.request_snapshot(client)
            self.assertTrue(reads)
            self.assertTrue(all(topic.startswith("R/test/") for topic in reads))
            topic = "N/test/system/0/Dc/Battery/Soc"
            message = SimpleNamespace(topic=topic, retain=True, payload=b'{"value":17}')
            collector.on_message(None, None, message)
            self.assertNotIn("battery_soc_percent", collector.values)
            message.retain = False
            with patch.object(module.time, "time", return_value=456):
                collector.on_message(None, None, message)
            self.assertEqual(collector.values["battery_soc_percent"], {"value": 17, "received_at": 456})

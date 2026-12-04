"""Optional phone gesture regression. Run with Python and Playwright Chromium installed."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs

from playwright.sync_api import sync_playwright

DASHBOARD = Path(__file__).resolve().parents[1] / "dashboard"
sys.path.insert(0, str(DASHBOARD))
import lights_screen


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, status, mime, body):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/controls":
            view = lights_screen.lights_html(can_control=True)
            page = ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
                    '<meta name="viewport" content="width=device-width, initial-scale=1">'
                    '<link rel="stylesheet" href="/controls.css"><link rel="stylesheet" href="/lights.css">'
                    '<script src="/lights.js" defer></script></head><body><main>' + view + '</main></body></html>')
            self.reply(200, "text/html; charset=utf-8", page.encode())
        elif self.path in ("/controls.css", "/lights.css", "/lights.js"):
            mime = "text/javascript" if self.path.endswith(".js") else "text/css"
            self.reply(200, mime, (DASHBOARD / self.path[1:]).read_bytes())
        else:
            self.reply(404, "text/plain", b"Missing fixture")

    def do_POST(self):
        self.server.requests.append(None)
        if self.path != "/controls/light" or self.headers.get("Content-Type") != "application/x-www-form-urlencoded":
            self.reply(400, "text/plain", b"Invalid request")
            return
        data = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
        if set(data) != {"zone", "level"} or any(len(values) != 1 for values in data.values()):
            self.reply(400, "text/plain", b"Invalid controls")
            return
        zone = data["zone"][0]
        level = int(data["level"][0])
        keys = lights_screen.GROUP_TARGETS.get(zone, [zone])
        if not 0 <= level <= 100 or any(key not in self.server.levels for key in keys):
            self.reply(400, "text/plain", b"Invalid zone or level")
            return
        # Emulate switch and subsequent independent GET state. No actuator is used here.
        self.server.requests[-1] = (zone, level)
        for key in keys:
            if self.server.levels[key]:
                lights_screen.LAST_ON[key] = self.server.levels[key]
            self.server.levels[key] = level
        self.reply(200, "text/html", b'<p role="status">Fixture confirmed.</p>')


class PhoneGesturesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
        cls.httpd.levels = {}
        cls.httpd.requests = []
        cls.url = "http://127.0.0.1:" + str(cls.httpd.server_port) + "/controls"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def wait_for_update(self, page):
        page.wait_for_function("""
          document.querySelector(".zone-live-status").textContent === "Fixture confirmed." &&
          !document.querySelector(".zone-view").inert
        """)

    def one_action(self, page, gesture, zone, level):
        count = len(self.httpd.requests)
        gesture()
        self.wait_for_update(page)
        self.assertEqual(self.httpd.requests[count:], [(zone, level)])

    def check_viewport(self, page):
        self.httpd.levels = {key: 26 for key in lights_screen.ZONES}
        self.httpd.requests.clear()
        page.goto(self.url)
        self.assertEqual(self.httpd.requests, [])
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth === innerWidth"))
        for zone, label in lights_screen.ZONES.items():
            power = page.get_by_role("button", name=label + " power", exact=True)
            self.one_action(page, power.tap, zone, 0)
            self.one_action(page, power.tap, zone, 26)

        for name, level in [("minimum", 1), ("full", 100)]:
            button = page.get_by_role("button", name="Kitchen " + name + " brightness")
            self.one_action(page, button.tap, "kitchen", level)
        slider = page.get_by_role("slider", name="Kitchen brightness")
        self.one_action(page, lambda: slider.press("ArrowLeft"), "kitchen", 99)
        bounds = slider.bounding_box()
        y = bounds["y"] + bounds["height"] / 2
        count = len(self.httpd.requests)
        page.mouse.move(bounds["x"] + bounds["width"] - 8, y)
        page.mouse.down()
        page.mouse.move(bounds["x"] + bounds["width"] * 0.3, y, steps=12)
        self.assertEqual(len(self.httpd.requests), count)
        self.assertTrue(page.locator('[data-zone="kitchen"] .zone-preview').is_visible())
        self.assertTrue(slider.get_attribute("aria-valuetext").endswith(" percent"))
        page.mouse.up()
        self.wait_for_update(page)
        commands = self.httpd.requests[count:]
        self.assertEqual(len(commands), 1)
        self.assertEqual(commands[0][0], "kitchen")
        self.assertTrue(15 < commands[0][1] < 42)

        for group in lights_screen.GROUPS:
            toggle = page.get_by_role("switch", name=group + " lights")
            self.one_action(page, toggle.tap, group.lower(), 0)
            self.one_action(page, toggle.tap, group.lower(), 80)

        count = len(self.httpd.requests)
        self.httpd.levels.clear()
        page.reload()
        self.assertEqual(page.locator("#lights form").count(), 0)
        self.assertEqual(page.locator(".light-state").all_text_contents(), ["Unknown"] * 8)
        self.assertFalse(page.locator("#lights details").evaluate("(el) => el.open"))
        page.get_by_text("8 light zones", exact=True).tap()
        self.assertTrue(page.locator(".light-state").first.is_visible())
        page.get_by_role("link", name="Recheck connection").tap()
        page.wait_for_function('document.querySelector(".zone-live-status").textContent === "Connection checked."')
        self.assertEqual(len(self.httpd.requests), count)

    def test_mobile_control_gestures(self):
        def fake_state():
            levels = self.httpd.levels.copy()
            return levels, "" if levels else "Fixture interface is offline."

        with patch.object(lights_screen, "_bus", side_effect=AssertionError("Unexpected hardware access")), \
             patch.object(lights_screen, "lights_state", side_effect=fake_state), \
             patch.dict(lights_screen.LAST_ON, {}, clear=True):
            for width in (320, 430):
                with self.subTest(width=width):
                    page = self.browser.new_page(viewport={"width": width, "height": 845},
                                                 is_mobile=True, has_touch=True)
                    try:
                        self.check_viewport(page)
                    finally:
                        page.close()


if __name__ == "__main__":
    unittest.main()

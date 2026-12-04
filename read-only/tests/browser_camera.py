"""Exercise the private camera simulator through both dashboard servers on loopback."""

import os
import threading
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright
from test_readonly import ROOT, load_module, server


@contextmanager
def serve(handler, **options):
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as listener:
        for name, value in options.items():
            setattr(listener, name, value)
        thread = threading.Thread(target=listener.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{listener.server_port}"
        finally:
            listener.shutdown()
            thread.join()


def check():
    proxy = load_module("camera_proxy", ROOT / "mini" / "private-dashboard-proxy.py")
    config = {"key": "b" * 64, "origin": "https://van.example.invalid", "owner": "owner@example.invalid"}
    with serve(server.Handler, proxy_key=config["key"]) as pi, serve(proxy.Handler, upstream=pi, controls=config) as mac, sync_playwright() as playwright:
        engine = getattr(playwright, os.environ.get("GOGOVAN_TEST_BROWSER", "chromium"))
        browser = engine.launch()
        try:
            page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
                                    reduced_motion="reduce", extra_http_headers={"Tailscale-User-Login": config["owner"]})
            unexpected = []
            errors = []
            allowed = urlsplit(mac)
            def private_requests(route):
                request = route.request
                target = urlsplit(request.url)
                if (target.scheme, target.netloc) != (allowed.scheme, allowed.netloc) or request.method != "GET":
                    unexpected.append((request.method, request.url))
                    route.abort()
                else:
                    route.continue_()
            page.route("**/*", private_requests)
            page.on("pageerror", lambda error: errors.append(str(error)))
            response = page.goto(mac + "/camera?utm_source=chatgpt.com")
            assert response.status == 200
            expect(page.get_by_role("link", name="Camera")).to_have_attribute("aria-current", "page")
            expect(page.locator("#camera-status")).to_have_text("Simulator connected")
            expect(page.get_by_text("Simulated feed", exact=True)).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

            canvas = page.locator("#camera-frame")
            initial = canvas.evaluate("canvas => canvas.toDataURL()")
            pan, tilt = page.locator("#pan-value"), page.locator("#tilt-value")
            page.get_by_role("button", name="Pan right").tap()
            expect(pan).to_have_text("10°")
            assert canvas.evaluate("canvas => canvas.toDataURL()") != initial
            page.get_by_role("button", name="Tilt down").tap()
            expect(tilt).to_have_text("-5°")
            page.keyboard.press("Home")
            expect(pan).to_have_text("0°")
            expect(tilt).to_have_text("0°")
            assert canvas.evaluate("canvas => canvas.toDataURL()") == initial
            for key, moves, readout, limit, label in (
                ("ArrowLeft", 17, pan, "-150°", "Pan left"), ("ArrowRight", 33, pan, "150°", "Pan right"),
                ("ArrowUp", 8, tilt, "25°", "Tilt up"), ("ArrowDown", 12, tilt, "-25°", "Tilt down"),
            ):
                for _ in range(moves):
                    page.keyboard.press(key)
                expect(readout).to_have_text(limit)
                expect(page.get_by_role("button", name=label)).to_be_disabled()

            page.get_by_role("button", name="Disconnect").tap()
            expect(page.locator("#camera-status")).to_have_text("Simulator disconnected")
            expect(page.locator("#signal-message")).to_be_visible()
            expect(page.locator(".direction-pad button:disabled")).to_have_count(5)
            assert canvas.evaluate("""canvas => {
                const pixels = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data;
                return pixels.every((value, i) => i % 4 === 3 || value === 0);
            }""")
            page.keyboard.press("Home")
            expect(pan).to_have_text("150°")
            page.get_by_role("button", name="Reconnect").tap()
            expect(page.locator("#camera-status")).to_have_text("Simulator connected")
            expect(page.locator("#signal-message")).to_be_hidden()
            page.get_by_role("button", name="Center camera").tap()
            expect(pan).to_have_text("0°")
            expect(tilt).to_have_text("0°")
            assert canvas.evaluate("canvas => canvas.toDataURL()") == initial
            assert not unexpected, unexpected
            assert not errors, errors
            print(engine.name, "passed phone controls, movement limits, private requests and connection recovery.")
        finally:
            browser.close()


if __name__ == "__main__":
    check()

"""Optional end-to-end rope light checks using Playwright Chromium or WebKit and a fake radio."""

import os
import sys
import tempfile
import threading
from contextlib import ExitStack
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard"))
import rope_screen
import server


def check():
    with ExitStack() as stack:
        state_dir = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        for target, value in (("_configuration", ("02:00:00:00:00:01", "/fixture/python")),
                              ("_has_adapter", True), ("_state_path", state_dir / "settings.json")):
            stack.enter_context(patch.object(rope_screen, target, return_value=value))
        writer = stack.enter_context(patch.object(rope_screen, "_send", return_value=0))
        stack.enter_context(patch("lights_screen.lights_state", return_value=({}, "Fixture offline.")))
        listener = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        listener.proxy_key = "a" * 64
        stack.callback(listener.server_close)
        threading.Thread(target=listener.serve_forever, daemon=True).start()
        stack.callback(listener.shutdown)
        browsers = stack.enter_context(sync_playwright())
        engine = getattr(browsers, os.environ.get("GOGOVAN_TEST_BROWSER", "chromium"))
        browser = engine.launch()
        stack.callback(browser.close)
        page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
                                extra_http_headers={"X-GoGoVan-Proxy-Key": listener.proxy_key})
        origin = f"http://127.0.0.1:{listener.server_port}"
        page.goto(origin + "/controls?utm_source=chatgpt.com")
        panel = page.locator("#rope-lights")
        expect(panel).to_have_attribute("data-controls-ready", "")
        writer.assert_not_called()
        status = panel.get_by_role("status")
        for index, color in enumerate(rope_screen.COLORS, 1):
            panel.locator(f"button[value='{color}']").tap()
            expect(status).to_contain_text(f"Strip confirmed {color.title()}")
            assert writer.call_count == index
            assert writer.call_args.args[2] == color
        slider = panel.locator("input[type=range]")
        slider.focus()
        slider.press("Home")
        expect(status).to_contain_text("1%")
        assert writer.call_args.args == ("/fixture/python", "brightness", "white", 1)
        expect(panel).not_to_have_attribute("aria-busy", "true")
        count = writer.call_count
        bounds = slider.bounding_box()
        y = bounds["y"] + bounds["height"] / 2
        page.mouse.move(bounds["x"] + 8, y)
        page.mouse.down()
        page.mouse.move(bounds["x"] + bounds["width"] * 0.5, y, steps=8)
        page.wait_for_timeout(220)
        assert writer.call_count > count, "Brightness must reach the strip before release"
        assert writer.call_args.args[1:3] == ("brightness", "white")
        assert 35 <= writer.call_args.args[3] <= 65
        page.mouse.move(bounds["x"] + bounds["width"] * 0.72, y, steps=10)
        final_level = int(slider.input_value())
        page.wait_for_timeout(250)
        acknowledged = writer.call_count
        assert writer.call_args.args[3] == final_level
        page.mouse.up()
        expect(panel).not_to_have_attribute("aria-busy", "true")
        assert writer.call_count == acknowledged, "Release must not replay an acknowledged brightness"
        assert writer.call_count - count < 18
        for label, ack in (("Off", "Off"), ("On", f"White at {final_level}%")):
            panel.get_by_role("button", name=label, exact=True).tap()
            expect(status).to_contain_text("Strip confirmed " + ack)
        # Rapid selections can arrive before the first write has a receipt.
        panel.evaluate("""el => {
          for (const color of ["red", "yellow", "teal"]) el.querySelector('button[value="'+color+'"]').click();
        }""")
        expect(status).to_contain_text(f"Strip confirmed Teal at {final_level}%")
        expect(panel).not_to_have_attribute("aria-busy", "true")
        assert writer.call_args.args[2:4] == ("teal", final_level)
        assert panel.get_by_role("button", name="Teal").get_attribute("aria-pressed") == "true"
        writer.return_value = 2
        panel.locator("button[value='amber']").tap()
        expect(status).to_contain_text("did not appear nearby")
        assert page.url.startswith(origin + "/controls?")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        print(engine.name, "passed all 14 colors, brightness, power and loss of connection.")


if __name__ == "__main__":
    check()

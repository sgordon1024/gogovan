"""Test the Bluetooth rope controls with an in-memory strip. No radio traffic."""

import asyncio
import json
from html.parser import HTMLParser
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard"))
import rope_screen as rope


class Forms(HTMLParser):
    def __init__(self, page):
        super().__init__()
        self.buttons = []
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        if tag == "button":
            self.buttons.append(dict(attrs))


class RopeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enter_context(tempfile.TemporaryDirectory())
        self.state = Path(self.tmp) / "gogovan/rope.json"
        self.enter_context(patch.object(rope, "_state_path", return_value=self.state))
        self.address = "02:00:00:00:00:01"
        self.config = self.enter_context(patch.object(rope, "_configuration", return_value=(self.address, "/venv/python")))
        self.adapter = self.enter_context(patch.object(rope, "_has_adapter", return_value=True))
        self.send = self.enter_context(patch.object(rope, "_send", return_value=0))

    def enter_context(self, context):
        value = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        return value

    def test_original_packets_and_palette(self):
        expected = ("00ff00 00ff66 00ff33 00ffff 0055ff 0000ff 8800cc "
                    "ff00ff ff0055 ff0000 550000 ffff00 ffdd00 ffffff").split()
        self.assertEqual(len(rope.COLORS), 14)
        for name, triplet in zip(rope.COLORS, expected):
            self.assertEqual(rope._frames("on", name, 100),
                             (bytes.fromhex("cc2333"), bytes.fromhex("56" + triplet + "00f0aa")))
        self.assertEqual(rope._frames("off", "red", 1), (bytes.fromhex("cc2433"),))
        self.assertEqual(rope._frames("brightness", "blue", 50), (bytes.fromhex("567f000000f0aa"),))

    def test_selection_persistence_and_off_brightness(self):
        self.assertEqual(rope.set_rope("brightness", "25")[0], 200)
        self.assertEqual(rope._selection(self.address)["power"], "unknown")
        self.assertIn("Next color or On uses 25%", rope.rope_html(True))
        self.send.assert_not_called()
        self.assertEqual(rope.set_rope("color", "purple")[0], 200)
        self.send.assert_called_once_with("/venv/python", "on", "purple", 25)
        self.assertEqual(rope.set_rope("brightness", "40")[0], 200)
        self.send.assert_called_with("/venv/python", "brightness", "purple", 40)
        self.assertEqual(rope.set_rope("power", "off")[0], 200)
        self.send.reset_mock()
        self.assertEqual(rope.set_rope("brightness", "70")[0], 200)
        self.send.assert_not_called()
        self.assertEqual(rope.set_rope("power", "on")[0], 200)
        self.send.assert_called_once_with("/venv/python", "on", "purple", 70)
        self.assertIn("Last requested: Purple at 70%.", rope.rope_html(True))
        self.assertEqual(rope._selection("02:00:00:00:00:02")["power"], "unknown")
        self.assertEqual(self.state.stat().st_mode & 0o077, 0)

    def test_unreachable_and_partial_ack_preserve_prior_selection(self):
        rope.set_rope("color", "blue")
        for error in (2, 3, 4):
            self.send.return_value = error
            self.assertEqual(rope.set_rope("color", "red")[0], 503)
            self.assertEqual(rope._selection(self.address)["color"], "blue")
        self.send.return_value = 0
        with patch.object(rope, "_save", side_effect=OSError):
            status, result = rope.set_rope("color", "white")
            self.assertEqual(status, 200)
            self.assertIn("could not save", result["message"])

    def test_page_never_sends_and_only_owner_controls_are_enabled(self):
        owner = Forms(rope.rope_html(True))
        self.assertEqual(len(owner.buttons), 17)
        self.assertEqual(sum("disabled" not in b for b in owner.buttons), 17)
        guest = Forms(rope.rope_html(False))
        self.assertTrue(all("disabled" in b for b in guest.buttons))
        self.adapter.return_value = False
        self.assertTrue(all("disabled" in b for b in Forms(rope.rope_html(True)).buttons))
        self.assertEqual(rope.set_rope("color", "teal")[0], 503)
        self.send.assert_not_called()

    def test_invalid_values_and_busy_do_not_send(self):
        for pair in (("color", "cyan;"), ("power", "toggle"), ("brightness", "0"),
                     ("brightness", "101"), ("brightness", 10), ("effect", "sleep")):
            self.assertEqual(rope.set_rope(*pair)[0], 400)
        with rope.COMMAND_LOCK:
            self.assertEqual(rope.set_rope("color", "lime")[0], 409)
        self.send.assert_not_called()

    def test_corrupt_local_records_are_ignored(self):
        self.state.parent.mkdir()
        for state in ("invalid", "null", json.dumps(dict(address=self.address, color=["bad"],
                                                       power="on", brightness=20))):
            self.state.write_text(state)
            self.assertEqual(rope._selection(self.address)["power"], "unknown")

    def test_gatt_acknowledges_every_frame_and_rejects_wrong_characteristic(self):
        scanner = MagicMock()
        scanner.find_device_by_address = AsyncMock(return_value=object())
        client_class = MagicMock()
        client = client_class.return_value.__aenter__.return_value
        characteristic = MagicMock()
        client.services = MagicMock()
        client.services.get_characteristic.return_value = characteristic
        frames = rope._frames("on", "blue", 50)
        def send():
            return asyncio.run(rope._transmit(self.address, frames, scanner, client_class))
        characteristic.properties = ["write"]
        self.assertEqual(send(), 0)
        self.assertEqual([call.args[1] for call in client.write_gatt_char.await_args_list], list(frames))
        self.assertTrue(all(call.kwargs == {"response": True} for call in client.write_gatt_char.await_args_list))
        client.services.get_characteristic.assert_called_once_with(rope.CHARACTERISTIC)
        client.write_gatt_char.reset_mock()
        characteristic.properties = ["write-without-response"]
        self.assertEqual(send(), 3)
        client.write_gatt_char.assert_not_awaited()
        scanner.find_device_by_address.return_value = None
        self.assertEqual(send(), 2)
        client.write_gatt_char.assert_not_awaited()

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
        self.assertEqual(rope._selection(self.address)["power"], "on")
        self.assertIn("Last confirmed: White at 25%", rope.rope_html(True))
        self.send.assert_called_once_with("/venv/python", "on", "white", 25)
        self.send.reset_mock()
        code, result = rope.set_rope("color", "purple")
        self.assertEqual(code, 200)
        self.assertEqual((result["power"], result["color"], result["brightness"], result["verified"]),
                         ("on", "purple", 25, True))
        self.send.assert_called_once_with("/venv/python", "on", "purple", 25)
        self.assertEqual(rope.set_rope("brightness", "40")[0], 200)
        self.send.assert_called_with("/venv/python", "brightness", "purple", 40)
        self.assertEqual(rope.set_rope("power", "off")[0], 200)
        self.send.reset_mock()
        self.assertEqual(rope.set_rope("brightness", "70")[0], 200)
        self.send.assert_called_once_with("/venv/python", "on", "purple", 70)
        self.send.reset_mock()
        self.assertEqual(rope.set_rope("power", "on")[0], 200)
        self.send.assert_called_once_with("/venv/python", "on", "purple", 70)
        self.assertIn("Last confirmed: Purple at 70%.", rope.rope_html(True))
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

    def test_reuses_verified_strip_connection_and_confirms_actual_output_bytes(self):
        scanner, client_class = MagicMock(), MagicMock()
        scanner.find_device_by_address = AsyncMock(return_value=object())
        client = client_class.return_value
        client.connect, client.disconnect, client.start_notify = AsyncMock(), AsyncMock(), AsyncMock()
        client.is_connected = True
        control, notify = MagicMock(), MagicMock()
        control.properties = ["write", "write-without-response"]
        notify.properties = ["notify"]
        client.services.get_characteristic.side_effect = {rope.CHARACTERISTIC: control,
                                                          rope.STATUS_CHARACTERISTIC: notify}.get
        radio = rope.StripConnection(self.address, scanner, client_class)
        replies = iter(bytes.fromhex(s) for s in (
            "66102400320e000000000399", "66102300320e003f00000399",
            "66102300320e000c3f000399", "66102400320e000c3f000399",
            "66102300320e000101000399", "66102300320e000101000399",
        ))
        frames = []
        async def write(control, frame, *, response):
            self.assertTrue(response)
            if frame == rope.STATUS_QUERY:
                radio._notify(None, next(replies))
            else:
                frames.append(frame)
        client.write_gatt_char = AsyncMock(side_effect=write)
        async def exercise():
            self.assertEqual(await radio.apply(()), 0)
            self.assertEqual(frames, [])
            self.assertEqual(await radio.apply(rope._frames("on", "green", 25)), 0)
            self.assertEqual(await radio.apply(rope._frames("brightness", "amber", 25)), 0)
            self.assertEqual(await radio.apply(rope._frames("off", "amber", 25)), 0)
            self.assertEqual(await radio.apply(rope._frames("on", "red", 95)), 5)
            await radio.close()
        asyncio.run(exercise())
        self.assertEqual(frames, [rope.POWER_ON, bytes.fromhex("5600003f00f0aa"),
                                  bytes.fromhex("56003f0c00f0aa"), rope.POWER_OFF,
                                  rope.POWER_ON, bytes.fromhex("5600f20000f0aa")])
        scanner.find_device_by_address.assert_awaited_once()
        client.connect.assert_awaited_once()
        client.start_notify.assert_awaited_once()
        client.disconnect.assert_awaited_once()

    def test_missing_device_or_missing_status_gate_blocks_writes(self):
        scanner, client_class = MagicMock(), MagicMock()
        scanner.find_device_by_address = AsyncMock(return_value=None)
        client = client_class.return_value
        client.connect, client.disconnect, client.write_gatt_char = AsyncMock(), AsyncMock(), AsyncMock()
        client.services.get_characteristic.return_value.properties = ["write-without-response"]
        radio = rope.StripConnection(self.address, scanner, client_class)
        self.assertEqual(asyncio.run(radio.apply((rope.POWER_OFF,))), 2)
        scanner.find_device_by_address.return_value = object()
        self.assertEqual(asyncio.run(radio.apply((rope.POWER_OFF,))), 3)
        client.write_gatt_char.assert_not_awaited()
        client.disconnect.assert_awaited_once()

    def test_mismatch_and_missing_readback_do_not_persist(self):
        rope.set_rope("color", "teal")
        for code, status in ((5, 502), (6, 504)):
            self.send.return_value = code
            self.assertEqual(rope.set_rope("color", "red")[0], status)
            self.assertEqual(rope._selection(self.address)["color"], "teal")

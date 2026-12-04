"""Exercise Firefly control and readback using in-memory CAN frames only."""

import socket
import sys
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard"))
import lights_screen as lights


class FakeBus:
    def __init__(self, *frames):
        self.frames = iter(frames)
        self.sent = []

    def recv(self, size):
        frame = next(self.frames, None)
        if frame is None:
            raise socket.timeout
        return frame

    def send(self, frame):
        self.sent.append(frame)
        return len(frame)

    def settimeout(self, value):
        pass


def status(instance, raw_level, identifier=0x99FEDA9B, length=8):
    return lights.FRAME.pack(identifier, length, bytes([instance, 0xFF, raw_level, 0, 0, 0, 0, 0]))


class LightsTest(unittest.TestCase):
    def command(self, zone, level, *buses):
        with patch.object(Path, "exists", return_value=True), patch.object(
            lights, "_bus", side_effect=[nullcontext(bus) for bus in buses]
        ):
            return lights.set_light(zone, level)

    def test_valid_status_only(self):
        self.assertEqual(lights._decode(status(0x16, 84)), ("kitchen", 42))
        self.assertEqual(lights._decode(status(0x16, 1)), ("kitchen", 0.5))
        for frame in (b"", status(0x16, 84, length=1), status(0x16, 0xFF),
                      status(0x16, 84, identifier=0x19FEDA9B),
                      status(0x16, 84, identifier=0x99FEDA44), status(0x2C, 0), status(3, 0)):
            self.assertIsNone(lights._decode(frame))

    def test_unavailable_and_unobserved_do_not_write(self):
        with patch.object(Path, "exists", return_value=False), patch.object(lights, "_bus") as bus:
            self.assertEqual(lights.set_light("awning", 80)[0], 503)
            page = lights.lights_html(True)
            self.assertEqual(page.count(">Unknown<"), 8)
            self.assertEqual(page.count('required value="" disabled'), 8)
            self.assertIn("cannot see the house lighting interface", page)
            bus.assert_not_called()
        bus = FakeBus(status(0x16, 80))
        self.assertEqual(self.command("awning", 80, bus)[0], 503)
        self.assertEqual(bus.sent, [])

    def test_all_zone_commands_and_exact_acknowledgements(self):
        fixtures = {"ceiling": 0x20, "kitchen": 0x16, "bed": 0x18, "cargo": 0x19,
                    "bunk": 0x22, "bench": 0x23, "awning": 0x15, "step": 0x17}
        for zone, instance in fixtures.items():
            with self.subTest(zone=zone):
                sender = FakeBus(status(instance, 0))
                reader = FakeBus(status(instance, 8), status(instance, 84))
                self.assertEqual(self.command(zone, 42, sender, reader)[0], 200)
                packets = [lights.FRAME.unpack(frame) for frame in sender.sent]
                self.assertEqual(packets, [
                    (0x98EEFF44, 8, bytes.fromhex("0000000000008000")),
                    (0x99FEDB44, 8, bytes([instance]) + bytes.fromhex("FF5400FF00FFFF")),
                ])
                self.assertFalse(reader.sent)

    def test_off_uses_original_ramp_and_requires_real_confirmation(self):
        sender = FakeBus(status(0x20, 100))
        # Both another zone at zero and the same zone at its old level are insufficient.
        reader = FakeBus(status(0x16, 0), status(0x20, 100), status(0x20, 1))
        self.assertEqual(self.command("ceiling", 0, sender, reader)[0], 504)
        self.assertEqual(lights.FRAME.unpack(sender.sent[1])[2], bytes.fromhex("20FF0006FF00FFFF"))
        self.assertEqual(len(sender.sent), 2)

    def test_repeated_state_invalid_inputs_and_busy_lock(self):
        bus = FakeBus(status(0x16, 0))
        self.assertEqual(self.command("kitchen", 0, bus)[0], 200)
        self.assertEqual(bus.sent, [])
        for zone, value in (("pump", 99), ("awning-extend", 100), ("bed", 101),
                            ("bed", -1), ("bed", True), ("bed", "40"), ([], 25)):
            self.assertEqual(self.command(zone, value)[0], 400)
        with lights.WRITE_LOCK:
            self.assertEqual(self.command("bed", 20)[0], 409)

    def test_can_control_gates_only_live_zones(self):
        with patch.object(lights, "lights_state", return_value=({"kitchen": 20}, "")):
            viewer = lights.lights_html(False)
            controller = lights.lights_html(True)
        self.assertIn('required value="20" disabled', viewer)
        self.assertIn('required value="20">', controller)
        self.assertEqual(controller.count('required value="" disabled'), 7)
        self.assertIn("remaining lights", controller)


if __name__ == "__main__":
    unittest.main()

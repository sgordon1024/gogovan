"""Exercise Firefly control and readback using in-memory CAN frames only."""

import socket
import struct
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

    def test_socket_uses_the_extended_data_frame_receive_list(self):
        identifier, mask = struct.unpack("=II", lights.DIMMER_FILTER)
        self.assertEqual(identifier, 0x99FEDA9B)
        self.assertEqual(mask, 0xDFFFFFFF)
        self.assertEqual(mask & 0x20000000, 0)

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
            self.assertNotIn('<form', page)
            self.assertIn('<details class="zone-inventory"><summary>8 light zones</summary>', page)
            self.assertIn('Recheck connection', page)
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
        self.assertNotIn('type="range"', viewer)
        self.assertNotIn('<form', viewer)
        self.assertIn('value="20" aria-label="Kitchen brightness"', controller)
        self.assertIn('aria-label="Kitchen minimum brightness"', controller)
        self.assertIn('aria-label="Kitchen full brightness"', controller)
        self.assertNotIn('role="switch"', controller)
        self.assertEqual(controller.count('class="light-row zone-summary"'), 7)
        self.assertIn("remaining lights", controller)

    def test_listen_only_shows_levels_and_denies_all_light_commands(self):
        # Both exterior zones are known, so the normal owner page would offer
        # individual controls and its exterior group switch.
        with patch.object(lights, "LIGHT_INTERFACE", "ggvlisten0"), patch.object(
            lights, "lights_state", return_value=({"awning": 0, "step": 37.5}, "")
        ), patch.object(lights, "_bus") as bus:
            page = lights.lights_html(True)
            self.assertIn("Live readings only. 2 of 8 lights reporting.", page)
            self.assertIn(">37.5%<", page)
            self.assertIn(">Off<", page)
            self.assertEqual(page.count(">Unknown<"), 6)
            self.assertNotIn("<form", page)
            for target in ("step", "exterior"):
                self.assertEqual(lights.set_light(target, 0)[0], 403)
            bus.assert_not_called()

    def test_group_checks_all_zones_and_applies_original_80_percent(self):
        sender = FakeBus(status(0x15, 0), status(0x17, 0))
        observer = FakeBus(status(0x15, 160), status(0x17, 160))
        code, message = self.command("exterior", 80, sender, observer)
        self.assertEqual(code, 200)
        self.assertEqual(len(sender.sent), 3)
        self.assertEqual([lights.FRAME.unpack(f)[2][0] for f in sender.sent[1:]], [0x15, 0x17])
        self.assertIn("confirmed", message["message"])
        missing_step = FakeBus(status(0x15, 0))
        self.assertEqual(self.command("exterior", 80, missing_step)[0], 503)
        self.assertEqual(missing_step.sent, [])
        self.assertEqual(self.command("exterior", 100)[0], 400)

    def test_group_reports_unconfirmed_zone_and_remembers_previous_brightness(self):
        sender = FakeBus(status(0x15, 40), status(0x17, 68))
        observer = FakeBus(status(0x15, 0))
        code, response = self.command("exterior", 0, sender, observer)
        self.assertEqual(code, 504)
        self.assertIn("Step", response["message"])
        self.assertNotIn("Awning light", response["message"])
        with patch.object(lights, "lights_state", return_value=({"awning": 0, "step": 0}, "")):
            page = lights.lights_html(True)
        self.assertIn('value="34" class="zone-toggle" aria-label="Step power"', page)
        self.assertIn('aria-label="Exterior lights" aria-checked="false"', page)
        self.assertNotIn('aria-label="Interior lights"', page)

    def test_partial_group_write_does_not_claim_all_lights_changed(self):
        class InterruptingBus(FakeBus):
            def send(self, frame):
                if len(self.sent) == 2:
                    raise OSError("Bus went offline")
                return super().send(frame)
        sender = InterruptingBus(status(0x15, 0), status(0x17, 0))
        observer = FakeBus(status(0x15, 160))
        code, response = self.command("exterior", 80, sender, observer)
        self.assertEqual(code, 504)
        self.assertIn("Step", response["message"])
        self.assertEqual(len(sender.sent), 2)


if __name__ == "__main__":
    unittest.main()

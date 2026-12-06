"""Exercise Firefly control and readback using in-memory CAN frames only."""

import queue
import socket
import struct
import sys
import time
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

    def recvmsg(self, size, ancillary_size):
        frame = self.recv(size)
        stamp = time.time_ns()
        if isinstance(frame, tuple):
            frame, stamp = frame
        ancillary = [(socket.SOL_SOCKET, lights.SO_TIMESTAMPNS_NEW,
                      lights.TIMESPEC.pack(*divmod(stamp, 1_000_000_000)))]
        return frame, ancillary, 0, None

    def send(self, frame):
        self.sent.append(frame)
        return len(frame)

    def settimeout(self, value):
        pass


def status(instance, raw_level, identifier=0x99FEDA9B, length=8):
    return lights.FRAME.pack(identifier, length, bytes([instance, 0xFF, raw_level, 0, 0, 0, 0, 0]))


class LightsTest(unittest.TestCase):
    def setUp(self):
        self.claim = patch.object(lights, "LAST_CLAIM", (None, 0))
        self.claim.start()
        self.addCleanup(self.claim.stop)
        self.pending = patch.dict(lights.PREVIEWS, clear=True)
        self.pending.start()
        self.addCleanup(self.pending.stop)

    def command(self, zone, level, *buses, preview=False):
        actual = lights._read_levels(buses[0], lights.ZONES) if buses else {}
        with patch.object(lights, "_interface_index", return_value=1), patch.object(
            lights.REPORTS, "levels", return_value=actual
        ), patch.object(lights, "_can_request_levels", return_value=False), patch.object(
            lights, "_bus", side_effect=[nullcontext(bus) for bus in buses]
        ):
            return (lights.preview_light if preview else lights.set_light)(zone, level)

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
        with patch.object(lights, "_interface_index", return_value=None), patch.object(lights, "_bus") as bus:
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
                lights.LAST_CLAIM = None, 0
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
        with lights.ZONE_LOCKS["bed"]:
            self.assertEqual(self.command("bed", 20, preview=True)[0], 409)
            # Another zone can still move during a held/reconciling gesture.
            self.assertEqual(self.command("kitchen", 20, FakeBus(status(0x16, 20)), preview=True)[0], 202)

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

    def test_live_input_returns_before_confirmation_and_final_reconciles(self):
        preview = FakeBus(status(0x16, 8))
        status_code, result = self.command("kitchen", 82, preview, preview=True)
        self.assertEqual(status_code, 202)
        self.assertNotIn("confirmed", result["message"])
        self.assertEqual(len(preview.sent), 2)
        # The cache now matches the requested value but the final write must
        # still obtain independent confirmation after the most recent dispatch.
        final = FakeBus(status(0x16, 164))
        reader = FakeBus((status(0x16, 164), 1), status(0x16, 164))
        code, result = self.command("kitchen", 82, final, reader)
        self.assertEqual(code, 200)
        self.assertEqual(result["levels"], {"kitchen": 82})
        self.assertEqual(len(final.sent), 1)  # address already claimed
        self.assertNotIn("kitchen", lights.PREVIEWS)

    def test_precommand_frame_never_confirms_a_new_write(self):
        sender = FakeBus(status(0x16, 84))
        code, result = self.command("kitchen", 71, sender, FakeBus((status(0x16, 142), 1)))
        self.assertEqual(code, 504)
        self.assertNotIn("levels", result)
        self.assertIn("kitchen", lights.PREVIEWS)

    def test_only_known_individual_brightness_can_preview(self):
        for zone, level in (("interior", 80), ("step", 0), ("extend", 20)):
            self.assertEqual(self.command(zone, level, preview=True)[0], 400)
        empty = FakeBus()
        self.assertEqual(self.command("step", 44, empty, preview=True)[0], 503)
        self.assertFalse(empty.sent)
        with patch.object(lights, "LIGHT_INTERFACE", "ggvlisten0"):
            self.assertEqual(lights.preview_light("step", 44)[0], 403)

    def test_listener_initial_poll_populates_all_zones_then_get_uses_cache(self):
        frames = queue.Queue()
        class Receiver(FakeBus):
            def send(self, packet):
                self.assert_query(packet)
                for instance in lights.INSTANCES:
                    frames.put(status(instance, 0))
                return super().send(packet)

            def recv(self, size):
                try:
                    return frames.get(timeout=0.05)
                except queue.Empty as exc:
                    raise socket.timeout from exc

        receiver = Receiver()
        receiver.assert_query = lambda frame: self.assertEqual(frame, lights.REQUEST_LEVELS)
        cache = lights.ReportMonitor()
        with patch.object(lights, "_bus", return_value=nullcontext(receiver)), patch.object(
            lights, "_interface_index", return_value=19
        ), patch.object(lights, "_can_request_levels", return_value=True):
            try:
                initial = cache.levels(19, warm=True)
                self.assertEqual(initial, {key: 0 for key in lights.ZONES})
                self.assertEqual(cache.levels(19), initial)
                self.assertEqual(receiver.sent, [lights.REQUEST_LEVELS])
            finally:
                cache.levels(None)
                frames.put(b"")

    def test_cache_ages_per_zone_and_never_trusts_a_lost_interface(self):
        cache = lights.ReportMonitor()
        cache.index = 1
        cache.entries.update(kitchen=(0, 60), ceiling=(40, 96), bed=(3, 80), step=(0, 20))
        cache.last_report = 98
        with patch.object(time, "monotonic", return_value=100):
            self.assertEqual(cache.levels(1), {"kitchen": 0, "ceiling": 40})
            cache.last_report = 80
            self.assertFalse(cache.levels(1))
            self.assertFalse(cache.levels(None))
            self.assertFalse(cache.entries)

    def test_confirmations_are_visible_immediately_and_cannot_rewind_newer_reports(self):
        cache = lights.ReportMonitor()
        cache.index = 18
        stamp = time.time_ns()
        cache.confirmed(18, "kitchen", 49, stamp)
        cache.confirmed(18, "kitchen", 4, stamp - 1000000)
        cache.confirmed(12, "kitchen", 3, stamp + 500)
        self.assertEqual(cache.levels(18), {"kitchen": 49})

    def test_status_poll_never_targets_a_listen_only_or_unverified_bus(self):
        for interface in ("ggvlisten0", "can1", "vcan0"):
            with patch.object(lights, "LIGHT_INTERFACE", interface):
                self.assertFalse(lights._can_request_levels(1))
        ident, length, data = lights.FRAME.unpack(lights.REQUEST_LEVELS)
        self.assertEqual((ident, length, data), (0x98EA9B44, 8, bytes.fromhex("dafe01ffffffffff")))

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

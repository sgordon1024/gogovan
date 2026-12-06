"""Exercise the Firefly interface manager with temporary sysfs and mock netlink."""

import importlib.machinery
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


path = Path(__file__).resolve().parents[1] / "services/configure-coach-can"
loader = importlib.machinery.SourceFileLoader("coach_can", str(path))
spec = importlib.util.spec_from_loader(loader.name, loader)
coach = importlib.util.module_from_spec(spec)
loader.exec_module(coach)


class CoachCanTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.port = self.root / "spi1.1"
        (self.port / "net").mkdir(parents=True)
        (self.root / "class").mkdir()
        (self.port / "driver").symlink_to(self.root / "mcp251x")
        self.name = "can7"
        self.idx = 11
        (self.port / "net" / self.name).mkdir()
        self.link = self.root / "class" / self.name
        self.link.mkdir()
        (self.link / "device").symlink_to(self.port)
        (self.link / "type").write_text("280")
        (self.link / "ifindex").write_text(str(self.idx))
        self.owner = self.root / "ifindex"
        self.active = False
        self.modes = []
        self.rate = 250000
        self.changes = []
        for obj in (patch.object(coach, "PORT", self.port),
                    patch.object(coach, "INTERFACES", self.root / "class"),
                    patch.object(coach, "OWNER", self.owner),
                    patch.object(coach, "link_info", side_effect=self.info),
                    patch.object(coach, "ip", side_effect=self.change)):
            obj.start()
            self.addCleanup(obj.stop)

    def info(self, name):
        self.assertEqual(self.name, name)
        return {"flags": ["UP"] if self.active else [],
                "linkinfo": {"info_kind": "can", "info_data": {
                    "bittiming": {"bitrate": self.rate}, "ctrlmode": self.modes,
                    "state": "ERROR-ACTIVE" if self.active else "STOPPED"}}}

    def change(self, *args):
        self.changes.append(args)
        self.assertEqual(args[:4], ("link", "set", "dev", self.name))
        if args[4] == "name":
            new = args[5]
            (self.port / "net" / self.name).rename(self.port / "net" / new)
            self.link = self.link.rename(self.link.with_name(new))
            self.name = new
        elif args[4] in ("down", "up"):
            self.active = args[4] == "up"
        else:
            self.assertEqual(args[4:], ("type", "can", "bitrate", "250000",
                                       "loopback", "off", "listen-only", "off"))

    def test_resolves_by_spi_identity_and_idempotent_restart(self):
        coach.start()
        self.assertEqual(self.name, "ggvcoach0")
        self.assertTrue(self.active)
        self.assertEqual(coach.owner_index(), self.idx)
        count = len(self.changes)
        coach.start()
        self.assertEqual(len(self.changes), count)
        coach.stop()
        self.assertFalse(self.active)
        self.assertIsNone(coach.owner_index())
        coach.stop()

    def test_active_borrowed_interface_and_name_collision_untouched(self):
        self.active = True
        with self.assertRaises(RuntimeError):
            coach.start()
        self.active = False
        (self.root / "class" / coach.NAME).mkdir()
        with self.assertRaises(RuntimeError):
            coach.start()
        self.assertFalse(self.changes)

    def test_unexpected_mode_or_rate_never_brings_up_interface(self):
        for modes, rate in ((["LOOPBACK"], 250000), (["LISTEN-ONLY"], 250000), ([], 500000)):
            with self.subTest(modes=modes, rate=rate):
                self.modes, self.rate = modes, rate
                with self.assertRaises(RuntimeError):
                    coach.start()
                self.assertNotIn("up", [c[-1] for c in self.changes])
                self.assertIsNone(coach.owner_index())
                self.assertEqual(self.name, "can7")

    def test_stop_does_not_touch_replacement_interface(self):
        self.owner.write_text("73")
        with self.assertRaises(RuntimeError):
            coach.stop()
        self.assertFalse(self.changes)


if __name__ == "__main__":
    unittest.main()

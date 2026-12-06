import importlib.machinery
import importlib.util
from pathlib import Path
import unittest

path = Path(__file__).resolve().parents[1] / "services/observe-awning-switch"
loader = importlib.machinery.SourceFileLoader("awning_observer", str(path))
spec = importlib.util.spec_from_loader(loader.name, loader)
observer = importlib.util.module_from_spec(spec)
loader.exec_module(observer)


def frame(ident, instance, level=0, command=3, length=8):
    return observer.FRAME.pack(ident, length, bytes((instance, 255, level, command, 255, 0, 255, 255)))


class AwningObserverTest(unittest.TestCase):
    def test_electrical_reports_and_observed_commands(self):
        self.assertEqual(observer.observation(frame(0x99FEDA9B, 3, 200)), "G12 extend output report: 100%")
        self.assertEqual(observer.observation(frame(0x99FEDA9B, 4)), "G12 retract output report: 0%")
        self.assertIn("unavailable", observer.observation(frame(0x99FEDA9B, 4, 255)))
        self.assertIn("retract command observed: source=0x9f", observer.observation(frame(0x99FEDB9F, 4)))

    def test_excludes_pi_commands_and_unrelated_frames(self):
        for incoming in (frame(0x99FEDB44, 3), frame(0x99FEDA9F, 4), frame(0x99FEDA9B, 0x15),
                         frame(0x19FEDA9B, 3), frame(0xD9FEDA9B, 3), frame(0xB9FEDA9B, 4),
                         frame(0x99FEDC9B, 3), frame(0x99FEDA9B, 4, length=3), b""):
            self.assertIsNone(observer.observation(incoming))

    def test_kernel_filters_only_two_extended_data_groups(self):
        filters = list(observer.FILTER.iter_unpack(observer.FILTERS))
        for ident, expected in [(0x99FEDA9B, True), (0x8DFEDB9F, True), (0x99FEDA01, False),
                                (0x99FE0001, False), (0x19FEDB9F, False), (0xD9FEDB9F, False)]:
            self.assertEqual(any(ident & mask == match for match, mask in filters), expected)
        self.assertTrue(all(mask & observer.ERROR == 0 for _, mask in filters))

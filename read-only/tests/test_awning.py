"""Owner and viewer see the status and cannot issue an unverified motor command."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard"))
from awning_screen import awning_html


class AwningTest(unittest.TestCase):
    def test_unavailable_motor_has_status_instead_of_inert_buttons(self):
        for owner in (False, True):
            with self.subTest(owner=owner):
                page = awning_html(can_control=owner)
                self.assertIn("Use the coach’s awning switch", page)
                self.assertIn("Why are Extend and Retract unavailable?", page)
                self.assertIn("Park unverified", page)
                self.assertIn("Motor stopped", page)
                for element in ("<button", "<form", "action=", "onclick="):
                    self.assertNotIn(element, page)

"""Manual awning eligibility and the status of this installation."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard"))
from awning_screen import awning_html, manual_blocker


class AwningTest(unittest.TestCase):
    def test_manual_control_uses_owner_and_factory_capabilities_independent_of_obd(self):
        for owner in (False, True):
            for factory in (False, True):
                for stopped in (False, True):
                    with self.subTest(owner=owner, factory=factory, stopped=stopped):
                        blocker = manual_blocker(owner, factory_control_verified=factory,
                                                 stop_feedback_verified=stopped)
                        self.assertEqual(blocker is None, owner and factory and stopped)

    def test_installed_dashboard_reports_manual_and_automatic_availability(self):
        for owner in (False, True):
            with self.subTest(owner=owner):
                page = awning_html(can_control=owner)
                self.assertIn("Use the coach’s awning switch", page)
                self.assertIn("Why are Extend and Retract unavailable?", page)
                self.assertIn("no verified connection to the factory motor controls", page)
                self.assertIn("Motor stop feedback", page)
                self.assertIn("gear and awning position", page)
                self.assertIn("retract an open awning when you shift into Drive", page)
                self.assertNotIn("Park", page)
                for element in ("<button", "<form", "action=", "onclick="):
                    self.assertNotIn(element, page)

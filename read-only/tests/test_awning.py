"""The dashboard must keep awning motion unavailable without a verified interlock."""

import sys
import unittest
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard"))
from awning_screen import awning_html


class ControlsParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.buttons = []
        self.forms = []

    def handle_starttag(self, tag, attrs):
        if tag == "button":
            self.buttons.append(dict(attrs))
        elif tag == "form":
            self.forms.append(dict(attrs))


class AwningTest(unittest.TestCase):
    def test_motion_unavailable_even_for_owner(self):
        for owner in (False, True):
            with self.subTest(owner=owner):
                page = awning_html(can_control=owner)
                controls = ControlsParser()
                controls.feed(page)
                self.assertEqual(len(controls.buttons), 2)
                self.assertTrue(all("disabled" in b and b["type"] == "button"
                                    for b in controls.buttons))
                self.assertFalse(controls.forms)
                self.assertIn("Park unverified", page)
                self.assertIn("Awning position</dt><dd>Unknown", page)

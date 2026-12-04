import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard"))
import network_control as control
import network_screen as screen

T = "00000000-0000-4000-8000-000000000001"
S = "00000000-0000-4000-8000-000000000002"
PROFILES = {"tmobile": T, "starlink": S}
ROUTE = {"dev": "wlan0", "gateway": "10.2.0.1"}
GATEWAY = "10.3.0.1"


class NetworkTest(unittest.TestCase):
    def setUp(self):
        self.env = self.enter_patch(patch.dict(os.environ, {
            "GOGOVAN_WAN_TMOBILE_UUID": T, "GOGOVAN_WAN_STARLINK_UUID": S,
            "GOGOVAN_ROUTER_ADMIN_IP": GATEWAY}, clear=True))
        self.enter_patch(patch.object(control, "outbound_route", return_value=ROUTE))
        self.enter_patch(patch.object(control, "dbus", Mock()))
        self.hotspot = self.enter_patch(patch.object(control, "_pi_gateway", return_value=True))
        self.checkpoint = self.enter_patch(patch.object(control, "_checkpoint"))
        self.nm = Mock()
        self.nm.CheckpointRollback.return_value = {"wlan0": 0}
        self.checkpoint.return_value = (self.nm, "checkpoint")
        self.active = T
        self.ssid = {T: "Mobile", S: "Satellite"}
        self.seen = {"Mobile", "Satellite"}
        self.switch_ok = True
        self.online = "full"
        self.permission = "yes"
        self.read = self.enter_patch(patch.object(control, "_run", side_effect=self.run_fake))

    def enter_patch(self, handle):
        value = handle.start()
        self.addCleanup(handle.stop)
        return value

    def run_fake(self, args, timeout=1):
        if args[0] == "systemctl":
            return "inactive"
        if "connection.type,connection.interface-name,802-11-wireless.ssid" in args:
            return "802-11-wireless\nwlan0\n" + self.ssid[args[-1]]
        if "GENERAL.CON-UUID" in args:
            return self.active
        if "permissions" in args:
            return "\n".join("org.freedesktop.NetworkManager." + p + ":" + self.permission
                             for p in ("network-control", "checkpoint-rollback"))
        if "--rescan" in args:
            self.assertEqual(args[-1], "no")
            return "\n".join(self.seen)
        if "up" in args:
            if self.switch_ok:
                self.active = args[args.index("uuid") + 1]
                return "activated"
            return None
        if "check" in args:
            return self.online
        if "GENERAL.CON-UUID,GENERAL.IP4-CONNECTIVITY" in args:
            return self.active + "\n4 (full)"
        self.fail("Unexpected command " + repr(args))

    def test_active_glinet_handoff_requires_matching_private_gateway_and_control_session(self):
        for candidate in ("8.8.8.8", "169.254.1.2", "127.0.0.1", "10.0.0.1/evil"):
            os.environ["GOGOVAN_ROUTER_ADMIN_IP"] = candidate
            self.assertIsNone(control._router_url({"dev": "eth0", "gateway": candidate}))
        os.environ["GOGOVAN_ROUTER_ADMIN_IP"] = GATEWAY
        self.assertIsNone(control._router_url(ROUTE))
        control.outbound_route.return_value = {"dev": "eth0", "gateway": GATEWAY}
        state = control.status()
        self.assertEqual(state.router_url, f"http://{GATEWAY}/")
        self.assertNotIn("href=", screen._source_picker(state, False))
        self.assertIn("read-only", screen._source_picker(state, False))
        self.assertIn("Open router controls", screen._source_picker(state, True))
        self.assertIn(f"<code>http://{GATEWAY}</code>", screen._source_picker(state, True))
        self.assertNotIn(GATEWAY, screen._source_picker(state, False))
        self.assertIn("Switch Network", state.message)
        self.assertEqual(control.switch_source("starlink")[0], 409)
        self.checkpoint.assert_not_called()
        self.read.assert_not_called()

    def test_page_render_never_sends_command_and_only_private_session_offers_switch(self):
        state = control.status()
        self.assertEqual(state.active, "tmobile")
        for private, marker in [(False, 'value="starlink" disabled'), (True, 'value="starlink">')]:
            html = screen._source_picker(state, private)
            self.assertIn(marker, html)
            self.assertIn('value="tmobile" disabled', html)
        self.checkpoint.assert_not_called()
        self.assertFalse(any("up" in args[0] for args, kwargs in self.read.call_args_list))

    def test_distinct_mapped_profiles_wifi_forwarding_and_headless_permissions_required(self):
        self.permission = "auth"
        self.assertFalse(control.status().profiles)
        self.permission = "yes"
        self.hotspot.return_value = False
        self.assertFalse(control.status().profiles)
        self.hotspot.return_value = True
        self.assertFalse(control.status({"dev": "eth0"}).profiles)
        with patch.dict(os.environ, {"GOGOVAN_WAN_STARLINK_UUID": T}):
            self.assertFalse(control.status().profiles)
        self.ssid[S] = self.ssid[T]
        self.assertFalse(control.status().profiles)
        self.ssid[S] = "Satellite"
        self.active = "other"
        self.assertFalse(control.status().profiles)
        self.checkpoint.assert_not_called()

    def test_busy_unknown_same_source_and_invisible_alternative_never_activate(self):
        with control._SWITCH_LOCK:
            self.assertEqual(control.switch_source("starlink")[0], 409)
        self.assertEqual(control.switch_source("foo")[0], 400)
        self.assertEqual(control.switch_source("tmobile")[0], 200)
        self.seen = {"Mobile"}
        self.assertEqual(control.switch_source("starlink")[0], 409)
        self.checkpoint.assert_not_called()

    def test_only_confirm_a_verified_requested_source(self):
        code, data = control.switch_source("starlink")
        self.assertEqual(code, 200)
        self.assertIn("Starlink", data["message"])
        self.assertEqual(self.active, S)
        self.nm.CheckpointDestroy.assert_called_once()
        self.nm.CheckpointRollback.assert_not_called()

    def test_no_activation_if_checkpoint_creation_fails(self):
        self.checkpoint.side_effect = RuntimeError()
        self.assertEqual(control.switch_source("starlink")[0], 503)
        self.assertEqual(self.active, T)

    def test_activation_failure_restores_old_profile(self):
        self.switch_ok = False
        code, data = control.switch_source("starlink")
        self.nm.CheckpointRollback.assert_called_once()
        self.nm.CheckpointDestroy.assert_not_called()
        self.assertEqual(code, 503)
        self.assertIn("Restored T-Mobile", data["message"])

    def test_failed_verification_never_claims_restore_without_readback(self):
        self.online = "limited"
        code, data = control.switch_source("starlink")
        self.nm.CheckpointRollback.assert_called_once()
        self.nm.CheckpointDestroy.assert_not_called()
        self.assertEqual(code, 503)
        self.assertIn("could not be confirmed", data["message"])

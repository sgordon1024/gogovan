"""Select the van WAN only when the Pi owns it and both carrier profiles are known."""

import ipaddress
import json
import os
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID

try:
    import dbus
except ImportError:
    dbus = None


PROVIDERS = {"tmobile": "T-Mobile", "starlink": "Starlink"}
_SWITCH_LOCK = threading.Lock()
_PRIVATE_NETS = tuple(ipaddress.IPv4Network(cidr) for cidr in
                      ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def _run(args, timeout=1):
    """Use headless, noninteractive commands, with fixed strings in the C locale."""
    try:
        result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, timeout=timeout, check=True,
                                env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None
    return result.stdout.strip()


def outbound_route():
    try:
        route, = json.loads(_run(["ip", "-j", "-4", "route", "get", "1.1.1.1"]) or "[]")
        return route if isinstance(route, dict) else {}
    except (ValueError, TypeError):
        return {}


def _router_url(route):
    # Never send the owner to an arbitrary DHCP gateway or user-supplied URL.
    address = os.environ.get("GOGOVAN_ROUTER_ADMIN_IP")
    if not address or address != route.get("gateway") or route.get("dev") not in ("eth0", "wlan0"):
        return None
    try:
        ip = ipaddress.IPv4Address(address)
    except ValueError:
        return None
    return f"http://{ip}/" if any(ip in network for network in _PRIVATE_NETS) else None


@dataclass
class SourceState:
    message: str
    router_url: str = None
    active: str = None
    profiles: dict = field(default_factory=dict)
    available: tuple = ()


def _profiles():
    profiles = {}
    for provider in PROVIDERS:
        value = os.environ.get(f"GOGOVAN_WAN_{provider.upper()}_UUID", "")
        try:
            profiles[provider] = str(UUID(value))
        except ValueError:
            return {}
    return profiles if len(set(profiles.values())) == len(PROVIDERS) else {}


def _pi_gateway():
    try:
        forwarding = Path("/proc/sys/net/ipv4/ip_forward").read_text().strip() == "1"
        hotspot_up = int(Path("/sys/class/net/uap0/flags").read_text(), 16) & 1
    except (ValueError, OSError):
        return False
    return (forwarding and hotspot_up and
            _run(["systemctl", "is-active", "hostapd.service"]) == "active")


def _active_uuid():
    return _run(["nmcli", "-g", "GENERAL.CON-UUID", "device", "show", "wlan0"])


def status(route=None):
    route = outbound_route() if route is None else route
    router_url = _router_url(route)
    if router_url:
        return SourceState("To switch between T-Mobile and Starlink, join the van Wi-Fi and sign in to the router. Under Internet, "
                           "choose Repeater, then Switch Network or Connect.", router_url=router_url)
    unavailable = SourceState("Direct switching is unavailable. The app cannot verify which device "
                              "controls the van’s internet source.")
    profiles = _profiles()
    if not profiles or route.get("dev") != "wlan0" or not _pi_gateway():
        return unavailable
    # A resident failover daemon can immediately undo an explicit choice. Require
    # the service manager to positively identify its inactive state.
    bridge = _run(["systemctl", "show", "--property=ActiveState", "--value", "starlink-bridge.service"])
    if bridge != "inactive":
        return SourceState("The legacy failover service must be inactive for manual switching.")
    ssids = {}
    for provider, uuid in profiles.items():
        identity = _run(["nmcli", "-g", "connection.type,connection.interface-name,802-11-wireless.ssid",
                         "connection", "show", "uuid", uuid])
        fields = (identity or "").splitlines()
        if (len(fields) != 3 or fields[0] != "802-11-wireless" or
                fields[1] not in ("", "wlan0") or not fields[2] or fields[2] in ssids.values()):
            return SourceState("Both sources need distinct Wi-Fi profiles for the Pi’s uplink.")
        ssids[provider] = fields[2]
    active_uuid = _active_uuid()
    active = next((p for p, uuid in profiles.items() if uuid == active_uuid), None)
    if not active:
        return SourceState("The Pi’s active Wi-Fi profile is outside the configured carrier pair.")
    permissions = set((_run(["nmcli", "-t", "-f", "PERMISSION,VALUE", "general", "permissions"]) or "").splitlines())
    required = {"org.freedesktop.NetworkManager." + p + ":yes" for p in ("network-control", "checkpoint-rollback")}
    if dbus is None or not required.issubset(permissions):
        return SourceState("The dashboard needs local permission to switch and restore the Wi-Fi profile.", active=active)
    nearby = set((_run(["nmcli", "-t", "-f", "SSID", "device", "wifi", "list", "ifname", "wlan0",
                        "--rescan", "no"]) or "").splitlines())
    available = tuple(p for p, ssid in ssids.items() if ssid in nearby and p != active)
    message = ("Selecting a source briefly reconnects the van." if available else
               "The other carrier’s Wi-Fi is not visible. Check that its gateway is powered.")
    return SourceState(message, active=active, profiles=profiles, available=available)


def _checkpoint():
    """NetworkManager restores wlan0 after 25 seconds even if this HTTP worker exits."""
    name = "org.freedesktop.NetworkManager"
    bus = dbus.SystemBus()
    nm = dbus.Interface(bus.get_object(name, "/org/freedesktop/NetworkManager",
                                       introspect=False), name)
    device = nm.GetDeviceByIpIface("wlan0", timeout=1)
    path = nm.CheckpointCreate(dbus.Array([device], signature="o"), dbus.UInt32(25),
                               dbus.UInt32(0), timeout=2)
    return nm, path


def _switch_checked(source, state):
    try:
        nm, checkpoint = _checkpoint()
    except Exception:
        return 503, {"message": "Could not create a recovery checkpoint. The current source was kept."}
    target = state.profiles[source]
    previous = state.profiles[state.active]
    try:
        # A late-disconnecting browser cannot cancel the checkpoint or leave the
        # interface half-switched. Only a verified new connection is committed.
        activated = _run(["nmcli", "--wait", "8", "connection", "up", "uuid", target,
                          "ifname", "wlan0"], timeout=9)
        if activated is not None:
            online = _run(["nmcli", "-t", "networking", "connectivity", "check"], timeout=4)
            dev = _run(["nmcli", "-g", "GENERAL.CON-UUID,GENERAL.IP4-CONNECTIVITY",
                        "device", "show", "wlan0"])
            if (online == "full" and (dev or "").splitlines() == [target, "4 (full)"] and
                    outbound_route().get("dev") == "wlan0" and _pi_gateway()):
                nm.CheckpointDestroy(checkpoint, timeout=2)
                return 200, {"message": f"Connected using {PROVIDERS[source]}."}
    except Exception:
        pass
    try:
        results = nm.CheckpointRollback(checkpoint, timeout=4)
        if (results and all(int(code) == 0 for code in results.values()) and
                _active_uuid() == previous and outbound_route().get("dev") == "wlan0"):
            return 503, {"message": f"Could not verify {PROVIDERS[source]}. Restored {PROVIDERS[state.active]}."}
    except Exception:
        pass
    return 503, {"message": "Switch failed. The previous route could not be confirmed. Check the Internet screen."}


def switch_source(source):
    if source not in PROVIDERS:
        return 400, {"message": "Choose T-Mobile or Starlink."}
    if not _SWITCH_LOCK.acquire(blocking=False):
        return 409, {"message": "An internet source change is already in progress."}
    try:
        state = status()
        if not state.profiles:
            return 409, {"message": state.message}
        if source == state.active:
            return 200, {"message": f"{PROVIDERS[source]} is already selected."}
        if source not in state.available:
            return 409, {"message": state.message}
        return _switch_checked(source, state)
    finally:
        _SWITCH_LOCK.release()

"""Eight Firefly light zones from the original GoGoVan house controller."""

import socket
import struct
import threading
import time
from contextlib import contextmanager
from html import escape
from pathlib import Path


GROUPS = {
    "Interior": (
        ("ceiling", "Main ceiling", 0x20),
        ("kitchen", "Kitchen", 0x16),
        ("bed", "Bed", 0x18),
        ("cargo", "Cargo", 0x19),
        ("bunk", "Bunk accent", 0x22),
        ("bench", "Bench", 0x23),
    ),
    "Exterior": (("awning", "Awning light", 0x15), ("step", "Step", 0x17)),
}
ZONES = {key: label for group in GROUPS.values() for key, label, _ in group}
INSTANCES = {instance: key for group in GROUPS.values() for key, _, instance in group}
# Extended CAN frame flag + exact G12 DC_DIMMER_STATUS identifier from can-bridge.py.
DIMMER_STATUS = 0x80000000 | 0x19FEDA9B
FRAME = struct.Struct("=IB3x8s")
DIMMER_COMMAND = 0x80000000 | 0x19FEDB44
ADDRESS_CLAIM = FRAME.pack(0x80000000 | 0x18EEFF44, 8, bytes.fromhex("0000000000008000"))
ZONE_INSTANCES = {key: instance for instance, key in INSTANCES.items()}
WRITE_LOCK = threading.Lock()


def _decode(frame):
    if len(frame) == FRAME.size:
        identifier, length, data = FRAME.unpack(frame)
        zone = INSTANCES.get(data[0])
        if identifier == DIMMER_STATUS and length == 8 and zone and data[2] <= 200:
            return zone, data[2] / 2
    return None


@contextmanager
def _bus():
    with socket.socket(socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW) as bus:
        bus.setsockopt(socket.SOL_CAN_RAW, socket.CAN_RAW_FILTER,
                       struct.pack("=II", DIMMER_STATUS, 0xFFFFFFFF))
        bus.bind(("can1",))
        yield bus


def _read_levels(bus, zone=None, expected=None, seconds=2):
    levels = {}
    deadline = time.monotonic() + seconds
    while (remaining := deadline - time.monotonic()) > 0:
        bus.settimeout(remaining)
        try:
            reading = _decode(bus.recv(FRAME.size))
        except socket.timeout:
            break
        if reading is None:
            continue
        key, value = reading
        levels[key] = value
        if key == zone and (expected is None or value == expected):
            break
        if zone is None and len(levels) == len(ZONES):
            break
    return levels


def lights_state():
    """Sample actual hardware on each request. Retained browser/MQTT states are unreliable."""
    if not Path("/sys/class/net/can1").exists():
        return {}, "The Pi cannot see the house lighting interface."
    try:
        with _bus() as bus:
            levels = _read_levels(bus)
    except (OSError, AttributeError):
        return {}, "The house lighting interface is unavailable."
    issue = "" if levels else "Waiting for a live reading from the house lighting controller."
    return levels, issue


def _row(key, label, value, enabled):
    if value is None:
        state = "Unknown"
    elif value == 0:
        state = "Off"
    else:
        state = f"{value:g}%"
    disable = "" if enabled and value is not None else " disabled"
    number = str(int(value)) if value is not None and value % 1 == 0 else ""
    shortcut, target = ("Full", 100) if value == 0 else ("Off", 0)
    zone_field = f'<input type="hidden" name="zone" value="{key}">'
    return f"""<div class="light-row"><div class="light-label"><strong>{label}</strong>
<span class="light-state">{state}</span></div><div class="light-actions">
<form class="light-form" action="/controls/light" method="post">{zone_field}
<label class="light-input"><input type="number" inputmode="numeric" aria-label="{label} brightness, percent"
 name="level" min="0" max="100" step="1" required value="{number}"{disable}><span aria-hidden="true">%</span></label>
<button type="submit" aria-label="Apply {label.lower()} brightness"{disable}>Apply</button></form>
<form class="light-form" action="/controls/light" method="post">{zone_field}
<button type="submit" name="level" value="{target}" aria-label="{label} {shortcut.lower()}"{disable}>{shortcut}</button>
</form></div></div>"""


def lights_html(can_control=False):
    levels, issue = lights_state()
    sections = []
    for group, zones in GROUPS.items():
        rows = "".join(_row(key, label, levels.get(key), can_control and not issue)
                       for key, label, _ in zones)
        sections.append(f'<div class="lights-group"><h3>{group}</h3>{rows}</div>')
    if not issue and len(levels) < len(ZONES):
        issue = "Waiting for readings from the remaining lights."
    if not issue and not can_control:
        issue = "Open the private owner dashboard to change brightness."
    detail = f'<p class="detail">{escape(issue)}</p>' if issue else ""
    return '<section class="card lights-card"><h2>Lights</h2>' + detail + "".join(sections) + "</section>"


def set_light(zone, level):
    if not isinstance(zone, str) or zone not in ZONES or type(level) is not int or not 0 <= level <= 100:
        return 400, {"message": "Choose a listed light and a whole-number brightness from 0 to 100."}
    if not WRITE_LOCK.acquire(blocking=False):
        return 409, {"message": "Another light change is in progress."}
    try:
        if not Path("/sys/class/net/can1").exists():
            return 503, {"message": "The Pi cannot see the house lighting interface."}
        label = ZONES[zone]
        try:
            with _bus() as bus:
                levels = _read_levels(bus, zone)
                if zone not in levels:
                    return 503, {"message": "Waiting for a live reading from this light."}
                if levels[zone] == level:
                    return 200, {"message": f"{label} is already at {level}%."}
                # Reuse only the original bridge's address claim and verified dimmer command.
                # Zero ramps down (06); brightness explicitly sets level at 0.5% per unit.
                command = bytes((ZONE_INSTANCES[zone], 0xFF, level * 2, 6 if level == 0 else 0,
                                 0xFF, 0, 0xFF, 0xFF))
                bus.settimeout(0.5)
                if bus.send(ADDRESS_CLAIM) != FRAME.size:
                    raise OSError("Incomplete address claim")
                if bus.send(FRAME.pack(DIMMER_COMMAND, 8, command)) != FRAME.size:
                    raise OSError("Incomplete dimmer command")
        except (AttributeError, OSError):
            return 503, {"message": "The house lighting interface is unavailable. Check the current level."}
        # A new socket excludes status frames queued before the command.
        try:
            with _bus() as bus:
                observed = _read_levels(bus, zone, expected=level, seconds=3)
        except (AttributeError, OSError):
            observed = {}
        if observed.get(zone) != level:
            return 504, {"message": f"Command sent. {label} did not confirm {level}%."}
        return 200, {"message": f"{label} confirmed at {level}%."}
    finally:
        WRITE_LOCK.release()

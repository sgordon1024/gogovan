"""Eight Firefly light zones from the original GoGoVan house controller."""

import os
import socket
import struct
import threading
import time
from contextlib import contextmanager
from html import escape
from pathlib import Path


GROUPS = {
    "Interior": (
        ("ceiling", "Main Ceiling", 0x20),
        ("kitchen", "Kitchen", 0x16),
        ("bed", "Bed", 0x18),
        ("cargo", "Cargo", 0x19),
        ("bunk", "Bunk Accent", 0x22),
        ("bench", "Bench", 0x23),
    ),
    "Exterior": (("awning", "Awning light", 0x15), ("step", "Step", 0x17)),
}
ZONES = {key: label for group in GROUPS.values() for key, label, _ in group}
INSTANCES = {instance: key for group in GROUPS.values() for key, _, instance in group}
# Extended CAN frame flag + exact G12 DC_DIMMER_STATUS identifier from can-bridge.py.
DIMMER_STATUS = 0x80000000 | 0x19FEDA9B
# Filter the identifier plus extended/remote flags. Bit 29 selects the kernel
# error-frame receive list and must stay clear for normal dimmer reports.
DIMMER_FILTER = struct.pack("=II", DIMMER_STATUS, 0x80000000 | 0x40000000 | 0x1FFFFFFF)
LIGHT_INTERFACE = os.environ.get("GOGOVAN_LIGHT_INTERFACE", "can1")
LISTEN_ONLY_INTERFACE = "ggvlisten0"
FRAME = struct.Struct("=IB3x8s")
DIMMER_COMMAND = 0x80000000 | 0x19FEDB44
ADDRESS_CLAIM = FRAME.pack(0x80000000 | 0x18EEFF44, 8, bytes.fromhex("0000000000008000"))
ZONE_INSTANCES = {key: instance for instance, key in INSTANCES.items()}
WRITE_LOCK = threading.Lock()
GROUP_TARGETS = {name.lower(): [key for key, _, _ in zones] for name, zones in GROUPS.items()}
DEFAULT_ON = {"kitchen": 60, "bed": 45}
LAST_ON = {}
MEMORY_LOCK = threading.Lock()
_ICON = '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{}</svg>'
SUN = _ICON.format('<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M5 5l1.4 1.4M17.6 17.6L19 19M2 12h2M20 12h2M5 19l1.4-1.4M17.6 6.4L19 5"/>')
MOON = _ICON.format('<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>')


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
                       DIMMER_FILTER)
        bus.bind((LIGHT_INTERFACE,))
        yield bus


def _read_levels(bus, targets, expected=None, seconds=3.5):
    levels = {}
    deadline = time.monotonic() + seconds
    while (remaining := deadline - time.monotonic()) > 0:
        bus.settimeout(remaining)
        try:
            frame = _decode(bus.recv(FRAME.size))
        except socket.timeout:
            break
        if frame is None or frame[0] not in targets:
            continue
        key, value = frame
        levels[key] = value
        if value > 0:
            with MEMORY_LOCK:
                LAST_ON[key] = max(1, int(value + 0.5))
        if all(key in levels and (expected is None or levels[key] == expected) for key in targets):
            break
    return levels


def lights_state():
    if not (Path("/sys/class/net") / LIGHT_INTERFACE).exists():
        return {}, "The Pi cannot see the house lighting interface."
    try:
        with _bus() as bus:
            levels = _read_levels(bus, ZONES)
    except (OSError, AttributeError):
        return {}, "The house lighting interface is unavailable."
    return levels, "" if levels else "Waiting for a live reading from the house lighting controller."


def _form(zone, body, kind=""):
    return (f'<form class="zone-form {kind}" method="post" action="/controls/light">'
            f'<input type="hidden" name="zone" value="{zone}">{body}</form>')


def _row(key, label, value, owner):
    state = "Unknown" if value is None else ("Off" if value == 0 else f"{value:g}%")
    name = f'<span class="zone-name">{label}</span><span class="light-state">{state}</span>'
    if value is None or not owner:
        return f'<div class="light-row zone-summary" data-zone="{key}">{name}</div>'
    active = value > 0
    with MEMORY_LOCK:
        last = LAST_ON.get(key, DEFAULT_ON.get(key, 80))
    level = max(1, int(value + 0.5)) if active else last
    row_class = " zone-on" if active else ""
    toggle = _form(key, f'<button type="submit" name="level" value="{0 if active else last}" '
                   f'class="zone-toggle" aria-label="{label} power" aria-pressed="{str(active).lower()}">'
                   f'<span class="zone-glyph" aria-hidden="true">{SUN}</span>'
                   f'<span class="zone-label">{name}</span></button>', "zone-power")
    def endpoint(target, text, icon):
        return _form(key, f'<button class="zone-end" type="submit" name="level" value="{target}" '
                     f'aria-label="{label} {text} brightness">{icon}</button>')
    slider = _form(key, f'<input type="range" class="zone-range" name="level" min="1" max="100" '
                   f'step="1" value="{level}" aria-label="{label} brightness">'
                   '<output aria-hidden="true" class="zone-preview" hidden></output>'
                   '<noscript><button type="submit">Set</button></noscript>', "zone-dimmer")
    return (f'<div class="light-row zone-control{row_class}" data-zone="{key}">{toggle}'
            f'<div class="zone-actions">{endpoint(1, "minimum", MOON)}{slider}'
            f'{endpoint(100, "full", SUN)}</div></div>')


def lights_html(can_control=False):
    levels, issue = lights_state()
    if LIGHT_INTERFACE == LISTEN_ONLY_INTERFACE:
        can_control = False
        if levels:
            issue = f"Live readings only. {len(levels)} of {len(ZONES)} lights reporting."
    if not issue and len(levels) < len(ZONES):
        issue = "Waiting for readings from the remaining lights."
    if not issue and not can_control:
        issue = "Open the private owner dashboard to change brightness."
    sections = []
    for group, zones in GROUPS.items():
        known = all(key in levels for key, _, _ in zones)
        group_switch = ""
        if can_control and known:
            on = any(levels[key] > 0 for key, _, _ in zones)
            group_switch = _form(group.lower(), f'<button type="submit" role="switch" '
                                 f'aria-label="{group} lights" aria-checked="{str(on).lower()}" '
                                 f'class="zone-group-switch" name="level" value="{0 if on else 80}">'
                                 '<span aria-hidden="true"></span></button>')
        rows = "".join(_row(key, label, levels.get(key), can_control) for key, label, _ in zones)
        sections.append(f'<div class="lights-group"><div class="zone-group-header"><h3>{group}</h3>'
                        f'{group_switch}</div>{rows}</div>')
    detail = ""
    if issue:
        detail = (f'<p class="detail">{escape(issue)}</p>'
                  '<a class="zone-recheck" href="/controls#lights">Recheck connection</a>')
    rows = "".join(sections)
    if not levels:
        rows = '<details class="zone-inventory"><summary>8 light zones</summary>' + rows + '</details>'
    return ('<section class="card lights-card" id="lights" data-controls-panel aria-labelledby="coach-lights-title">'
            '<h2 id="coach-lights-title">Lights</h2><div class="zone-live-status" role="status" '
            'aria-live="polite"></div><div class="zone-view">' + detail + rows +
            '</div></section>')


def _send(bus, frame):
    if bus.send(frame) != len(frame):
        raise OSError("Incomplete light controller write")


def _change(targets, label, level):
    if not (Path("/sys/class/net") / LIGHT_INTERFACE).exists():
        return 503, {"message": "The Pi cannot see the house lighting interface."}
    sent = []
    confirmed = {}
    try:
        with _bus() as sender:
            actual = _read_levels(sender, targets)
            if any(key not in actual for key in targets):
                return 503, {"message": f"Waiting for a live reading from {label}."}
            changes = [key for key in targets if actual[key] != level]
            if not changes:
                return 200, {"message": f"{label} already at {level}%."}
            # Open the receiving socket first to capture one-shot replies from fast dimmers.
            with _bus() as observer:
                sender.settimeout(0.5)
                _send(sender, ADDRESS_CLAIM)
                try:
                    for key in changes:
                        data = bytes((ZONE_INSTANCES[key], 0xFF, level * 2,
                                      6 if level == 0 else 0, 0xFF, 0, 0xFF, 0xFF))
                        _send(sender, FRAME.pack(DIMMER_COMMAND, 8, data))
                        sent.append(key)
                finally:
                    if sent:
                        confirmed = _read_levels(observer, sent, expected=level, seconds=3)
    except (AttributeError, OSError):
        if not sent:
            return 503, {"message": "The lighting controller is unavailable. Recheck its connection."}
    missing = [ZONES[key] for key in changes if key not in sent or confirmed.get(key) != level]
    if missing:
        return 504, {"message": f"Could not confirm {level}% for {', '.join(missing)}. Recheck the lights."}
    return 200, {"message": f"{label} confirmed at {level}%."}


def set_light(zone, level):
    if LIGHT_INTERFACE == LISTEN_ONLY_INTERFACE:
        return 403, {"message": "The lighting connection is in listen-only mode."}
    if not isinstance(zone, str) or type(level) is not int or not 0 <= level <= 100:
        return 400, {"message": "Choose a listed light and a whole-number brightness from 0 to 100."}
    if zone in ZONES:
        label, targets = ZONES[zone], [zone]
    elif zone in GROUP_TARGETS and level in (0, 80):
        label, targets = zone.title() + " lights", GROUP_TARGETS[zone]
    else:
        return 400, {"message": "Choose a listed light or group."}
    if not WRITE_LOCK.acquire(blocking=False):
        return 409, {"message": "Another light change is in progress."}
    try:
        return _change(targets, label, level)
    finally:
        WRITE_LOCK.release()

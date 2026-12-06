"""Eight Firefly light zones from the original GoGoVan house controller."""

import json
import os
import socket
import struct
import subprocess
import threading
import time
from contextlib import ExitStack, contextmanager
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
# Directed RV-C REQUEST_DGN for all DC_DIMMER_STATUS instances on the G12.
REQUEST_LEVELS = FRAME.pack(0x98EA9B44, 8, bytes.fromhex("dafe01ffffffffff"))
QUERY_INTERVAL = 5.0
ZONE_INSTANCES = {key: instance for instance, key in INSTANCES.items()}
# Confirmed active dimmers report about every two seconds. A real Off report
# may be one-shot; keep it briefly while other G12 traffic is still fresh.
FRESH_SECONDS = 8.0
OFF_SECONDS = 60.0
# Linux SO_TIMESTAMPNS_NEW uses two signed 64-bit integers on 32/64-bit Pi OS.
SO_TIMESTAMPNS_NEW = 64
TIMESPEC = struct.Struct("=qq")
CLAIM_LOCK = threading.Lock()
ZONE_LOCKS = {key: threading.Lock() for key in ZONES}
PREVIEWS = {}
LAST_CLAIM = (None, 0.0)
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
def _bus(timestamps=False):
    with socket.socket(socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW) as bus:
        bus.setsockopt(socket.SOL_CAN_RAW, socket.CAN_RAW_FILTER,
                       DIMMER_FILTER)
        if timestamps:
            bus.setsockopt(socket.SOL_SOCKET, SO_TIMESTAMPNS_NEW, 1)
        bus.bind((LIGHT_INTERFACE,))
        yield bus


def _received(bus):
    frame, ancillary, _, _ = bus.recvmsg(FRAME.size, socket.CMSG_SPACE(TIMESPEC.size))
    for level, kind, data in ancillary:
        if level == socket.SOL_SOCKET and kind == SO_TIMESTAMPNS_NEW and len(data) == TIMESPEC.size:
            sec, ns = TIMESPEC.unpack(data)
            return frame, sec * 1_000_000_000 + ns
    return frame, 0


def _remember(key, value):
    if value > 0:
        with MEMORY_LOCK:
            LAST_ON[key] = max(1, int(value + 0.5))


def _read_levels(bus, targets, expected=None, seconds=3.5, after=None, report=None):
    """Sample a diagnostic socket or collect independent post-command reports."""
    levels = {}
    deadline = time.monotonic() + seconds
    while (remaining := deadline - time.monotonic()) > 0:
        bus.settimeout(remaining)
        try:
            if after is None:
                frame, stamp = bus.recv(FRAME.size), 0
            else:
                frame, stamp = _received(bus)
        except socket.timeout:
            break
        result = _decode(frame)
        if result is None or result[0] not in targets:
            continue
        key, value = result
        if after is not None and stamp < after[key]:
            continue
        levels[key] = value
        if report is None:
            _remember(key, value)
        else:
            report(key, value, stamp)
        if all(key in levels and (expected is None or levels[key] == expected) for key in targets):
            break
    return levels


def _interface_index():
    port = Path("/sys/class/net") / LIGHT_INTERFACE
    try:
        if int((port / "flags").read_text(), 16) & 1:
            return int((port / "ifindex").read_text())
    except (OSError, ValueError):
        pass
    return None


def _can_request_levels(index):
    if LIGHT_INTERFACE != "ggvcoach0" or not index or index != _interface_index():
        return False
    port = Path("/sys/bus/spi/devices/spi1.1")
    try:
        link = Path("/sys/class/net") / LIGHT_INTERFACE / "device"
        if (link.resolve(strict=True) != port.resolve(strict=True) or
                (port / "driver").resolve(strict=True).name != "mcp251x"):
            return False
        result = subprocess.run(["/usr/bin/ip", "-json", "-details", "link", "show",
                                 "dev", LIGHT_INTERFACE], check=True, capture_output=True,
                                timeout=0.5)
        device, = json.loads(result.stdout)
        info = device["linkinfo"]["info_data"]
        return (device["ifindex"] == index and device["linkinfo"]["info_kind"] == "can" and
                "UP" in device["flags"] and info["state"] == "ERROR-ACTIVE" and
                info["bittiming"]["bitrate"] == 250000 and not info.get("ctrlmode"))
    except (KeyError, OSError, ValueError, subprocess.SubprocessError):
        return False


class ReportMonitor:
    """Keep only hardware reports from the currently bound interface."""
    def __init__(self):
        self.lock = threading.Condition()
        self.epoch = 0
        self.index = None
        self.entries = {}
        self.stamps = {}
        self.last_report = 0.0
        self.warm_until = 0.0

    def _reset(self, index):
        self.epoch += 1
        self.index = index
        self.entries.clear()
        self.stamps.clear()
        self.last_report = 0.0
        self.lock.notify_all()

    def _record(self, result, stamp):
        age = max(0.0, (time.time_ns() - stamp) / 1e9)
        received = time.monotonic() - age
        self.last_report = max(self.last_report, received)
        if result:
            key, value = result
            if stamp <= self.stamps.get(key, 0):
                return
            self.stamps[key] = stamp
            self.entries[key] = value, received
            _remember(key, value)
        self.lock.notify_all()

    def confirmed(self, index, key, value, stamp):
        # The confirmation socket can receive first. An immediate panel GET must
        # see that reply, and a slower socket must never rewind a newer report.
        with self.lock:
            if index == self.index:
                self._record((key, value), stamp)

    def _receive(self, index, epoch):
        try:
            with _bus(timestamps=True) as bus:
                bus.settimeout(1.0)
                next_query = 0.0
                while True:
                    with self.lock:
                        if self.epoch != epoch:
                            break
                    if time.monotonic() >= next_query:
                        next_query = time.monotonic() + QUERY_INTERVAL
                        if _can_request_levels(index):
                            # Off zones may go quiet. This requests their measured
                            # levels without switching or setting any output.
                            _send(bus, REQUEST_LEVELS)
                    try:
                        frame, stamp = _received(bus)
                    except socket.timeout:
                        if _interface_index() != index:
                            break
                        continue
                    if not stamp or len(frame) != FRAME.size:
                        continue
                    ident, size, _ = FRAME.unpack(frame)
                    if ident != DIMMER_STATUS or size != 8:
                        continue
                    with self.lock:
                        if self.epoch != epoch:
                            break
                        self._record(_decode(frame), stamp)
        except (AttributeError, OSError):
            pass
        finally:
            with self.lock:
                if self.epoch == epoch:
                    self._reset(None)

    def levels(self, index, warm=False):
        with self.lock:
            if index != self.index:
                self._reset(index)
                if index is not None:
                    self.warm_until = time.monotonic() + 2.3
                    threading.Thread(target=self._receive, args=(index, self.epoch),
                                     daemon=True, name="firefly-light-reports").start()
            if index is None:
                return {}
            if warm:
                self.lock.wait_for(lambda: self.index != index or len(self.entries) == len(ZONES),
                                   timeout=max(0.0, self.warm_until - time.monotonic()))
            now = time.monotonic()
            if self.index != index or now - self.last_report > FRESH_SECONDS:
                return {}
            return {key: value for key, (value, seen) in self.entries.items()
                    if now - seen <= (OFF_SECONDS if value == 0 else FRESH_SECONDS)}


REPORTS = ReportMonitor()


def lights_state():
    index = _interface_index()
    levels = REPORTS.levels(index, warm=True)
    if index is None:
        return {}, "The Pi cannot see the house lighting interface."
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


def _claim(bus, index):
    global LAST_CLAIM
    with CLAIM_LOCK:
        previous_index, when = LAST_CLAIM
        if index != previous_index or time.monotonic() - when > 10:
            _send(bus, ADDRESS_CLAIM)
            LAST_CLAIM = index, time.monotonic()


def _write_level(sender, key, level):
    data = bytes((ZONE_INSTANCES[key], 0xFF, level * 2,
                  6 if level == 0 else 0, 0xFF, 0, 0xFF, 0xFF))
    _send(sender, FRAME.pack(DIMMER_COMMAND, 8, data))


def _change(targets, label, level, preview):
    index = _interface_index()
    actual = REPORTS.levels(index, warm=True)
    if index is None:
        return 503, {"message": "The Pi cannot see the house lighting interface."}
    if any(key not in actual for key in targets):
        return 503, {"message": f"Waiting for a live reading from {label}."}
    # A preview can be in flight on the coach even when the last report still
    # matches a new target. Always send and independently verify its final value.
    changes = [key for key in targets if preview or actual[key] != level or key in PREVIEWS]
    if not changes:
        return 200, {"message": f"{label} already at {level}%.",
                     "levels": {key: actual[key] for key in targets}}
    sent_at = {}
    confirmed = {}
    try:
        with _bus() as sender:
            sender.settimeout(0.25)
            if _interface_index() != index:
                return 503, {"message": "The house lighting interface changed. Recheck its connection."}
            _claim(sender, index)
            if preview:
                key, = changes
                _write_level(sender, key, level)
                PREVIEWS[key] = level
                return 202, {"message": f"Sent {level}% to {label}."}
            with _bus(timestamps=True) as observer:
                try:
                    for key in changes:
                        stamp = time.time_ns()
                        _write_level(sender, key, level)
                        sent_at[key] = stamp
                    if _can_request_levels(index):
                        _send(sender, REQUEST_LEVELS)
                finally:
                    if sent_at:
                        def report(key, value, stamp):
                            REPORTS.confirmed(index, key, value, stamp)
                        confirmed = _read_levels(observer, sent_at, expected=level,
                                                 seconds=3, after=sent_at, report=report)
    except (AttributeError, OSError):
        if not sent_at:
            return 503, {"message": "The lighting controller is unavailable. Recheck its connection."}
    missing = []
    for key in changes:
        if confirmed.get(key) == level:
            PREVIEWS.pop(key, None)
        else:
            # Force a real send on the next attempt even if the cache still
            # shows an earlier value for this zone.
            PREVIEWS[key] = level
            missing.append(ZONES[key])
    if missing:
        return 504, {"message": f"Could not confirm {level}% for {', '.join(missing)}. Recheck the lights."}
    return 200, {"message": f"{label} confirmed at {level}%.",
                 "levels": {key: level for key in targets}}


def _request(zone, level, *, preview):
    if LIGHT_INTERFACE == LISTEN_ONLY_INTERFACE:
        return 403, {"message": "The lighting connection is in listen-only mode."}
    if not isinstance(zone, str) or type(level) is not int or not 0 <= level <= 100:
        return 400, {"message": "Choose a listed light and a whole-number brightness from 0 to 100."}
    if zone in ZONES and (not preview or level > 0):
        label, targets = ZONES[zone], [zone]
    elif not preview and zone in GROUP_TARGETS and level in (0, 80):
        label, targets = zone.title() + " lights", GROUP_TARGETS[zone]
    else:
        return 400, {"message": "Choose a listed light or group."}
    # Different zones can move concurrently. For an overlapping request, let
    # a final value follow the previous readback instead of losing the release.
    deadline = time.monotonic() + (0.15 if preview else 3.5)
    with ExitStack() as held:
        for key in sorted(targets):
            lock = ZONE_LOCKS[key]
            if not lock.acquire(timeout=max(0.0, deadline - time.monotonic())):
                return 409, {"message": "Another change to this light is in progress."}
            held.callback(lock.release)
        return _change(targets, label, level, preview)


def set_light(zone, level):
    return _request(zone, level, preview=False)


def preview_light(zone, level):
    return _request(zone, level, preview=True)

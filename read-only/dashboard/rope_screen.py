"""Control the original Bluetooth rope strip and retain the owner's solid-color selection."""

import asyncio
import importlib.util
import json
import os
from pathlib import Path
import re
import select
import subprocess
import sys
import tempfile
import threading
import time


# Original controller palette from rope-light.py. Hardware stores colors in blue/red/green order.
# Each entry contains the UI swatch, followed by the three unscaled controller bytes.
COLORS = {
    "red": ("#ff2222", (0, 255, 0)),
    "orange": ("#ff7700", (0, 255, 102)),
    "amber": ("#ffaa00", (0, 255, 51)),
    "yellow": ("#ffee00", (0, 255, 255)),
    "lime": ("#88ff22", (0, 85, 255)),
    "green": ("#22cc44", (0, 0, 255)),
    "teal": ("#00bbaa", (136, 0, 204)),
    "cyan": ("#00eeff", (255, 0, 255)),
    "sky": ("#44aaff", (255, 0, 85)),
    "blue": ("#2244ff", (255, 0, 0)),
    "navy": ("#112288", (85, 0, 0)),
    "purple": ("#8822ff", (255, 255, 0)),
    "pink": ("#ff44aa", (255, 221, 0)),
    "white": ("#ffffff", (255, 255, 255)),
}
CHARACTERISTIC = "0000ffd9-0000-1000-8000-00805f9b34fb"
STATUS_CHARACTERISTIC = "0000ffd4-0000-1000-8000-00805f9b34fb"
STATUS_QUERY = bytes.fromhex("ef0177")
POWER_ON = bytes.fromhex("cc2333")
POWER_OFF = bytes.fromhex("cc2433")
COMMAND_LOCK = threading.Lock()
PIPE_LOCK = threading.Lock()
WORKER = None
LAST_WARM = float("-inf")
LINK_IDLE_SECONDS = 30


def _configuration():
    address = os.environ.get("GOGOVAN_ROPE_ADDRESS", "").upper()
    if not re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", address):
        return None
    runtime = os.environ.get("GOGOVAN_BLE_PYTHON")
    if not runtime:
        if importlib.util.find_spec("bleak") is None:
            return None
        runtime = sys.executable
    interpreter = Path(runtime)
    if not interpreter.is_absolute() or not interpreter.is_file() or not os.access(interpreter, os.X_OK):
        return None
    return address, runtime


def _has_adapter():
    return any(Path("/sys/class/bluetooth").glob("hci[0-9]*"))


def _state_path():
    base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    return base / "gogovan" / "rope-selection.json"


def _selection(address):
    default = {"power": "unknown", "color": "white", "brightness": 100, "verified": False}
    try:
        record = json.loads(_state_path().read_text())
        if (record["address"] == address and record["power"] in ("unknown", "on", "off")
                and record["color"] in COLORS and type(record["brightness"]) is int
                and 1 <= record["brightness"] <= 100):
            return {"power": record["power"], "color": record["color"],
                    "brightness": record["brightness"], "verified": record.get("verified") is True}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return default


def _save(address, state):
    target = _state_path()
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=target.parent, delete=False) as tmp:
        name = Path(tmp.name)
        try:
            json.dump(dict(state, address=address), tmp)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(name, target)
        finally:
            name.unlink(missing_ok=True)


def _frames(operation, color, brightness):
    if color not in COLORS or not 1 <= brightness <= 100:
        raise ValueError("Invalid light selection")
    if operation == "off":
        return (POWER_OFF,)
    channels = [value * brightness // 100 for value in COLORS[color][1]]
    frame = bytes([0x56, *channels, 0, 0xf0, 0xaa])
    if operation == "on":
        return POWER_ON, frame
    if operation == "brightness":
        return (frame,)
    raise ValueError("Invalid light operation")


class StripConnection:
    """Reuse the BLE connection and discovered characteristic for a burst of gestures."""

    def __init__(self, address, scanner, client_class):
        self.address = address
        self.scanner = scanner
        self.client_class = client_class
        self.client = None
        self.control = None
        self.pending_status = None
        self.last_status = None
        self.status_time = 0

    def _notify(self, _, data):
        if (self.pending_status is not None and not self.pending_status.done()
                and len(data) == 12 and data[0] == 0x66 and data[11] == 0x99
                and data[2] in (0x23, 0x24)):
            self.pending_status.set_result(bytes(data))

    async def _query(self):
        self.pending_status = asyncio.get_running_loop().create_future()
        try:
            await self.client.write_gatt_char(self.control, STATUS_QUERY, response=True)
            reply = await asyncio.wait_for(self.pending_status, 0.75)
            self.last_status, self.status_time = reply, time.monotonic()
            return reply
        except asyncio.TimeoutError:
            return None
        finally:
            self.pending_status = None

    async def close(self):
        client, self.client, self.control = self.client, None, None
        self.last_status = None
        if client is not None:
            try:
                await asyncio.wait_for(client.disconnect(), 2)
            except Exception:
                pass

    async def connect(self):
        if self.client and self.client.is_connected and self.control is not None:
            return 0
        await self.close()
        device = await self.scanner.find_device_by_address(self.address, timeout=3)
        if device is None:
            return 2
        self.client = self.client_class(device, timeout=5)
        await self.client.connect()
        self.control = self.client.services.get_characteristic(CHARACTERISTIC)
        status = self.client.services.get_characteristic(STATUS_CHARACTERISTIC)
        if (self.control is None or "write" not in self.control.properties
                or status is None or "notify" not in status.properties):
            await self.close()
            return 3
        await self.client.start_notify(status, self._notify)
        return 0

    async def apply(self, frames):
        code = await self.connect()
        if code:
            return code
        if not frames:
            return 0
        target = frames[-1]
        if target == POWER_OFF:
            expected_power, expected_channels = 0x24, None
        else:
            # The strip sends its channel bytes back in a different order
            # from its command. Verified against two distinct solid colors.
            expected_power = 0x23
            expected_channels = bytes((target[1], target[3], target[2], target[4]))
            if self.last_status is None or time.monotonic() - self.status_time > 3:
                if await self._query() is None:
                    return 6
            frames = (target,) if self.last_status[2] == 0x23 else (POWER_ON, target)
        for frame in frames:
            await self.client.write_gatt_char(self.control, frame, response=True)
            if frame == POWER_ON:
                # The original strip's power-on sequence settles before color.
                await asyncio.sleep(0.15)
        for attempt in range(2):
            if attempt:
                await asyncio.sleep(0.08)
            reply = await self._query()
            if (reply is not None and reply[2] == expected_power
                    and (expected_channels is None or reply[6:10] == expected_channels)):
                return 0
        return 5 if reply is not None else 6


async def _worker():
    from bleak import BleakClient, BleakScanner

    config = _configuration()
    if not config:
        return
    radio = StripConnection(config[0], BleakScanner, BleakClient)
    reader = asyncio.StreamReader()
    transport, _ = await asyncio.get_running_loop().connect_read_pipe(
        lambda: asyncio.StreamReaderProtocol(reader), sys.stdin.buffer)
    try:
        while True:
            try:
                timeout = LINK_IDLE_SECONDS if radio.client is not None else None
                line = await asyncio.wait_for(reader.readline(), timeout)
            except asyncio.TimeoutError:
                await radio.close()
                continue
            if not line:
                return
            request = json.loads(line)
            # A warmup only establishes the link. It has no reply on the pipe.
            frames = () if request is None else _frames(*request)
            try:
                code = await asyncio.wait_for(radio.apply(frames), 9)
            except Exception:
                # A partial write may already be visible. Never replay an uncertain command.
                await radio.close()
                code = 4
            if request is not None:
                print(code, flush=True)
    finally:
        transport.close()
        await radio.close()


def _get_worker(runtime):
    global WORKER
    if WORKER is None or WORKER.poll() is not None:
        if WORKER:
            _discard_worker()
        WORKER = subprocess.Popen(
            [runtime, str(Path(__file__).resolve()), "--worker"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            bufsize=0)
    return WORKER


def _discard_worker():
    global WORKER
    if WORKER is None:
        return
    worker, WORKER = WORKER, None
    worker.stdin.close()
    worker.stdout.close()
    if worker.poll() is None:
        worker.terminate()
        try:
            worker.wait(timeout=1)
        except subprocess.TimeoutExpired:
            worker.kill()
            worker.wait()


def _warm(runtime):
    """Start a Bluetooth session on owner page load without delaying rendering."""
    global LAST_WARM
    if not Path(runtime).is_file() or not PIPE_LOCK.acquire(blocking=False):
        return
    try:
        now = time.monotonic()
        if now - LAST_WARM >= 15:
            _get_worker(runtime).stdin.write(b"null\n")
            LAST_WARM = now
    except (ValueError, OSError):
        _discard_worker()
    finally:
        PIPE_LOCK.release()


def _send(runtime, operation, color, brightness):
    with PIPE_LOCK:
        try:
            worker = _get_worker(runtime)
            worker.stdin.write((json.dumps([operation, color, brightness]) + "\n").encode())
            # A first tap may arrive during a bounded warmup. Later taps reuse
            # the same characteristic and await only the actual write response.
            ready, _, _ = select.select([worker.stdout], [], [], 22)
            if ready:
                reply = worker.stdout.readline(8)
                if reply in (b"0\n", b"2\n", b"3\n", b"4\n", b"5\n", b"6\n"):
                    return int(reply)
        except (ValueError, OSError):
            pass
        _discard_worker()
        return 4


def set_rope(action, value):
    """Apply an owner selection and verify the controller reports the requested output."""
    if not isinstance(value, str) or not (
        (action == "power" and value in ("on", "off")) or
        (action == "color" and value in COLORS) or
        (action == "brightness" and re.fullmatch(r"[1-9][0-9]?|100", value))
    ):
        return 400, {"message": "Choose a rope light control and a supported value."}
    config = _configuration()
    if not config or not _has_adapter():
        return 503, {"message": "The Bluetooth rope light connection is unavailable."}
    if not COMMAND_LOCK.acquire(blocking=False):
        return 409, {"message": "A rope light change is already in progress."}
    try:
        address, runtime = config
        state = _selection(address)
        if action == "power":
            state["power"] = value
            operation = value
        elif action == "color":
            state.update(color=value, power="on")
            operation = "on"
        else:
            state["brightness"] = int(value)
            operation = "brightness" if state["power"] == "on" else "on"
            state["power"] = "on"
        code = _send(runtime, operation, state["color"], state["brightness"])
        if code == 2:
            return 503, {"message": "The Bluetooth strip did not appear nearby. Check its power and try again."}
        if code == 3:
            return 503, {"message": "The Bluetooth strip did not offer its expected lighting control."}
        if code == 5:
            return 502, {"message": "The strip reported a different setting. Check the light and try again."}
        if code == 6:
            return 504, {"message": "The strip did not report its setting. Check the light before trying again."}
        if code:
            return 503, {"message": "The strip did not acknowledge the complete request. Check the light before trying again."}
        setting = "Off" if state["power"] == "off" else f'{state["color"].title()} at {state["brightness"]}%'
        state["verified"] = True
        try:
            _save(address, state)
        except OSError:
            return 200, {**state, "verified": True, "message": f"Strip confirmed {setting}. The app could not save this selection."}
        return 200, {**state, "verified": True, "message": f"Strip confirmed {setting}."}
    finally:
        COMMAND_LOCK.release()


def rope_html(can_control=False):
    config = _configuration()
    ready = config is not None and _has_adapter()
    state = _selection(config[0]) if config else {"power": "unknown", "color": "white", "brightness": 100}
    if ready and can_control:
        _warm(config[1])
    disabled = "" if ready and can_control else " disabled"
    if not ready:
        message = "The Bluetooth connection is unavailable."
    elif not can_control:
        message = "Open the private owner dashboard to change the rope light."
    elif state["power"] == "unknown":
        message = "Choose a color or brightness to turn on the strip."
    else:
        label = "Last confirmed" if state["verified"] else "Last requested"
        setting = f'{state["color"].title()} at {state["brightness"]}%'
        if state["power"] == "off":
            message = f"{label}: Off. Next On uses {setting}."
        else:
            message = f"{label}: {setting}."
    action = '<form method="post" action="/controls/rope"'
    hidden = '<input type="hidden" name="action" value="{}">'
    buttons = []
    for name, (swatch, _) in COLORS.items():
        label = "Sky blue" if name == "sky" else name.title()
        pressed = "true" if state["power"] == "on" and state["color"] == name else "false"
        buttons.append(f'<button class="rope-color" name="value" value="{name}" aria-label="{label}" '
                       f'aria-pressed="{pressed}" title="{label}"{disabled}><span class="rope-swatch" '
                       f'style="background:{swatch}"></span></button>')
    return f"""<section id="rope-lights" data-controls-panel class="control-card rope-controls" aria-labelledby="rope-title">
<h2 id="rope-title">Interior rope light</h2><p class="zone-live-status" role="status" aria-live="polite"></p>
<div class="zone-view"><p class="detail">{message}</p>
{action} class="rope-power zone-form">{hidden.format("power")}
<button name="value" value="on"{disabled}>On</button> <button name="value" value="off"{disabled}>Off</button></form>
{action} class="rope-palette zone-form" aria-label="Rope light colors">{hidden.format("color")}{''.join(buttons)}</form>
{action} class="rope-level zone-form">{hidden.format("brightness")}
<label for="rope-brightness">Brightness</label>
<input id="rope-brightness" type="range" class="zone-range" min="1" max="100" name="value" value="{state["brightness"]}"{disabled}>
<button type="submit" class="zone-apply"{disabled}>Apply</button></form></div></section>"""


if __name__ == "__main__":
    if sys.argv[1:] != ["--worker"]:
        raise SystemExit(4)
    asyncio.run(_worker())

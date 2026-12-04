"""Control the original Bluetooth rope strip and retain the owner's solid-color selection."""

import asyncio
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading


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
POWER_ON = bytes.fromhex("cc2333")
POWER_OFF = bytes.fromhex("cc2433")
COMMAND_LOCK = threading.Lock()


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
    default = {"power": "unknown", "color": "white", "brightness": 100}
    try:
        record = json.loads(_state_path().read_text())
        if (record["address"] == address and record["power"] in ("unknown", "on", "off")
                and record["color"] in COLORS and type(record["brightness"]) is int
                and 1 <= record["brightness"] <= 100):
            return {key: record[key] for key in default}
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


async def _transmit(address, frames, scanner, client_class):
    device = await scanner.find_device_by_address(address, timeout=5)
    if device is None:
        return 2
    async with client_class(device, timeout=6) as client:
        characteristic = client.services.get_characteristic(CHARACTERISTIC)
        if characteristic is None or "write" not in characteristic.properties:
            return 3
        for frame in frames:
            await client.write_gatt_char(characteristic, frame, response=True)
    return 0


def _worker(operation, color, brightness):
    from bleak import BleakClient, BleakScanner

    config = _configuration()
    if not config:
        return 4
    frames = _frames(operation, color, brightness)
    return asyncio.run(asyncio.wait_for(_transmit(config[0], frames, BleakScanner, BleakClient), timeout=15))


def _send(runtime, operation, color, brightness):
    try:
        result = subprocess.run([runtime, str(Path(__file__).resolve()), "--apply",
                                 operation, color, str(brightness)],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=18, check=False)
        return result.returncode
    except (OSError, subprocess.SubprocessError):
        return 4


def set_rope(action, value):
    """Handle one explicit owner selection. The strip has no confirmed state readback."""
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
            if state["power"] in ("unknown", "off"):
                try:
                    _save(address, state)
                except OSError:
                    return 503, {"message": "The new brightness could not be saved."}
                return 200, {"message": f"Saved {value}% for your next color or On."}
            operation = "brightness"
        code = _send(runtime, operation, state["color"], state["brightness"])
        if code == 2:
            return 503, {"message": "The Bluetooth strip did not appear nearby. Check its power and try again."}
        if code == 3:
            return 503, {"message": "The Bluetooth strip did not offer its expected lighting control."}
        if code:
            return 503, {"message": "The strip did not acknowledge the complete request. Check the light before trying again."}
        setting = "Off" if state["power"] == "off" else f'{state["color"].title()} at {state["brightness"]}%'
        try:
            _save(address, state)
        except OSError:
            return 200, {"message": f"Strip accepted {setting}. The app could not save this selection."}
        return 200, {"message": f"Strip accepted {setting}."}
    finally:
        COMMAND_LOCK.release()


def rope_html(can_control=False):
    config = _configuration()
    ready = config is not None and _has_adapter()
    state = _selection(config[0]) if config else {"power": "unknown", "color": "white", "brightness": 100}
    disabled = "" if ready and can_control else " disabled"
    if not ready:
        message = "The Bluetooth connection is unavailable."
    elif not can_control:
        message = "Open the private owner dashboard to change the rope light."
    elif state["power"] == "unknown":
        message = f'The strip does not report its light level. Next color or On uses {state["brightness"]}%.'
    elif state["power"] == "off":
        message = f'Last power request: Off. Next On uses {state["color"].title()} at {state["brightness"]}%.'
    else:
        message = f'Last requested: {state["color"].title()} at {state["brightness"]}%.'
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
    if len(sys.argv) != 5 or sys.argv[1] != "--apply":
        raise SystemExit(4)
    try:
        code = _worker(sys.argv[2], sys.argv[3], int(sys.argv[4]))
    except Exception:
        code = 4
    raise SystemExit(code)

import json
import math
import os
import time
from dataclasses import dataclass
from html import escape
from pathlib import Path
from string import Template

TEMPLATE = Template(Path(__file__).with_name("power.html").read_text())
SOURCE = Path(os.environ.get("GOGOVAN_SNAPSHOT", Path.home() / ".local/state/gogovan/telemetry.json")).expanduser()


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def age_text(seconds):
    if seconds < 60:
        return f"{int(seconds)}s ago"
    if seconds < 3600:
        return f"{int(seconds // 60)}m ago"
    if seconds < 86400:
        return f"{int(seconds // 3600)}h ago"
    return f"{int(seconds // 86400)}d ago"


@dataclass(frozen=True)
class Reading:
    value: float | None
    age: float = 0
    live: bool = False

    @property
    def stamp(self):
        if self.value is None:
            return "No reading"
        if self.live:
            return "Live"
        return "Last reported " + age_text(self.age)

    def display(self, unit, precision=0):
        if self.value is None:
            return "—"
        return f"{self.value:,.{precision}f}{unit}"


AC_SOURCES = {1: "Grid", 2: "Generator", 3: "Shore", 240: "Inverter"}
INVERTER_MODES = {1: "Charger only", 2: "Inverter only", 3: "On", 4: "Off"}
INVERTER_STATES = {
    0: "Off", 1: "Low power", 2: "Fault", 3: "Bulk", 4: "Absorption",
    5: "Float", 6: "Storage", 7: "Equalizing", 8: "Pass-through",
    9: "Inverting", 10: "Power assist", 11: "Power supply", 252: "External control",
}
SOLAR_STATES = {
    0: "Off", 2: "Fault", 3: "Bulk", 4: "Absorption", 5: "Float",
    7: "Equalizing", 252: "External control",
}


def enum_value(reading, labels):
    return labels.get(reading.value, f"Code {reading.value:g}" if reading.value is not None else "")


def detail_item(label, reading, value):
    if reading.value is None:
        return ""
    age = "" if reading.live else f'<small class="past">{reading.stamp}</small>'
    return f'<div><dt>{escape(label)}</dt><dd>{escape(value)}{age}</dd></div>'


def detail_section(identifier, title, rows, summary=""):
    if not (rows or summary):
        return ""
    return (
        f'<section id="{identifier}" aria-labelledby="{identifier}-title">'
        f'<div class="section-label-row"><h2 class="section-label" id="{identifier}-title">{title}</h2></div>'
        f'<div class="card inverter-card">{summary}<dl class="detail-grid">{rows}</dl></div></section>'
    )


def battery_details(read, power):
    current = read("battery_current_a")
    temp = read("battery_temperature_c")
    rows = detail_item("Battery current", current, current.display(" A", 1))
    if temp.value is not None:
        rows += detail_item("Battery temp", temp, f"{temp.value * 9 / 5 + 32:.0f} °F")
    ttg = read("battery_time_to_go_s")
    if power.live and power.value < 0 and ttg.live and ttg.value > 0:
        minutes = round(ttg.value / 60)
        hours, minutes = divmod(minutes, 60)
        duration = f"{hours}h {minutes}m" if hours else f"{minutes}m"
        rows += detail_item("Time to go", ttg, duration)
    return f'<dl class="detail-grid battery-details">{rows}</dl>' if rows else ""


def solar_details(read):
    voltage = read("solar_array_voltage_v")
    yield_today = read("solar_yield_today_kwh")
    state = read("solar_charger_state")
    rows = (
        detail_item("Yield today", yield_today, yield_today.display(" kWh", 2))
        + detail_item("Panel voltage", voltage, voltage.display(" V", 1))
        + detail_item("Charger state", state, enum_value(state, SOLAR_STATES))
    )
    return detail_section("solar-section", "Solar charger", rows)


def inverter_details(read):
    ac = read("ac_input_connected")
    summary = ""
    if ac.value in (0, 1):
        label = "AC input connected" if ac.value else "AC input disconnected"
        dot = " connected" if ac.value and ac.live else ""
        age = "" if ac.live else f'<small class="past">{ac.stamp}</small>'
        summary = (
            f'<div class="inv-shore-row"><span class="inv-shore-dot{dot}" aria-hidden="true"></span>'
            f'<span class="inv-shore-label">{label}</span>{age}</div>'
        )
    mode = read("inverter_mode")
    state = read("inverter_state")
    source = read("ac_input_source")
    rows = (
        detail_item("Mode", mode, enum_value(mode, INVERTER_MODES))
        + detail_item("Operating state", state, enum_value(state, INVERTER_STATES))
        + detail_item("AC source", source, enum_value(source, AC_SOURCES))
    )
    for key, label, unit, precision in (
        ("ac_input_power_w", "Input power", " W", 0),
        ("ac_input_voltage_v", "Input voltage", " V", 1),
        ("ac_input_current_limit_a", "Input limit", " A", 1),
        ("ac_output_voltage_v", "Output voltage", " V", 1),
    ):
        item = read(key)
        rows += detail_item(label, item, item.display(unit, precision))
    return detail_section("inverter-section", "Inverter", rows, summary)



def render_power(snapshot, now):
    updated = snapshot.get("updated_at")
    connected = (snapshot.get("connected") is True and finite(updated)
                 and 0 <= now - updated <= 60)
    values = snapshot.get("values")
    values = values if isinstance(values, dict) else {}

    def reading(key):
        record = values.get(key)
        if not isinstance(record, dict):
            return Reading(None)
        value = record.get("value")
        stamp = record.get("received_at")
        if not finite(value) or not finite(stamp) or not 0 < stamp <= now:
            return Reading(None)
        if key == "battery_soc_percent" and not 0 <= value <= 100:
            return Reading(None)
        age = now - stamp
        return Reading(value, age, connected and age <= 60)

    soc = reading("battery_soc_percent")
    voltage = reading("battery_voltage_v")
    power = reading("battery_power_w")
    solar = reading("solar_power_w")
    load = reading("ac_consumption_w")
    direction = ""
    if power.value is not None:
        direction = "Idle"
        if power.value > 0:
            direction = "Charging"
        elif power.value < 0:
            direction = "Discharging"
    if direction and not power.live:
        direction = "Last state: " + direction.lower()
    power_text = power.display(" W")
    if power.value is not None and power.value > 0:
        power_text = "+" + power_text
    return TEMPLATE.substitute(
        battery_details=battery_details(reading, power),
        solar_details=solar_details(reading),
        inverter_details=inverter_details(reading),
        status="Telemetry connected" if connected else "Telemetry delayed or offline",
        status_class="connected" if connected else "delayed",
        soc=soc.display("%"), soc_stamp=soc.stamp, soc_class="live" if soc.live else "past",
        bar_width=soc.value if soc.value is not None else 0,
        voltage=voltage.display(" V", 1), voltage_stamp=voltage.stamp,
        voltage_class="live" if voltage.live else "past",
        bolt="" if power.live and power.value > 0 else "hidden",
        solar=solar.display(" W"), solar_stamp=solar.stamp, solar_class="live" if solar.live else "past",
        power=power_text, direction=direction, power_stamp=power.stamp, power_class="live" if power.live else "past",
        load=load.display(" W"), load_stamp=load.stamp, load_class="live" if load.live else "past",
    )


def render():
    try:
        snapshot = json.loads(SOURCE.read_text())
    except (OSError, ValueError):
        snapshot = {}
    return render_power(snapshot if isinstance(snapshot, dict) else {}, time.time())


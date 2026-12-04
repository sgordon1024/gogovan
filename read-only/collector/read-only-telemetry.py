#!/usr/bin/env python3
"""Collect selected Victron GX readings. This service uses MQTT read requests only."""
import json
import math
import os
import re
import signal
import threading
import time
from pathlib import Path

import paho.mqtt.client as mqtt


DEFAULT_CONFIG = Path.home() / ".config" / "gogovan" / "telemetry.json"
POLL_SECONDS = 30
FIELDS = {
    "system": {
        "Dc/Battery/Soc": "battery_soc_percent",
        "Dc/Battery/Power": "battery_power_w",
        "Dc/Battery/Voltage": "battery_voltage_v",
        "Dc/Battery/Current": "battery_current_a",
        "Dc/Battery/Temperature": "battery_temperature_c",
        "Dc/Battery/TimeToGo": "battery_time_to_go_s",
        "Dc/Pv/Power": "solar_power_w",
        "Ac/Consumption/L1/Power": "ac_consumption_w",
        "Ac/ActiveIn/Source": "ac_input_source",
    },
    "vebus": {
        "Mode": "inverter_mode",
        "State": "inverter_state",
        "Ac/ActiveIn/Connected": "ac_input_connected",
        "Ac/ActiveIn/L1/V": "ac_input_voltage_v",
        "Ac/ActiveIn/L1/P": "ac_input_power_w",
        "Ac/ActiveIn/CurrentLimit": "ac_input_current_limit_a",
        "Ac/Out/L1/V": "ac_output_voltage_v",
    },
    "solarcharger": {
        "Pv/V": "solar_array_voltage_v",
        "History/Daily/0/Yield": "solar_yield_today_kwh",
        "State": "solar_charger_state",
    },
}


def finite_number(value):
    return type(value) in (int, float) and math.isfinite(value)


class Collector:
    def __init__(self, settings):
        self.portal = settings["portal_id"]
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", self.portal):
            raise ValueError("Invalid portal ID")
        self.notify_topics = {}
        for service, fields in FIELDS.items():
            instance = settings.get(service + "_instance", 0 if service == "system" else None)
            if instance is None:
                continue
            if type(instance) is not int or instance < 0:
                raise ValueError("Invalid device instance for " + service)
            for path, name in fields.items():
                topic = f"N/{self.portal}/{service}/{instance}/{path}"
                self.notify_topics[topic] = name

        self.output = Path(settings["output_path"]).expanduser()
        if not self.output.is_absolute():
            raise ValueError("output_path must be absolute")
        self.lock = threading.Lock()
        self.ready = threading.Event()
        self.dirty = True
        self.connected = False
        self.received_at = time.time()
        self.values = {}
        if self.output.is_file():
            try:
                cached = json.loads(self.output.read_text()).get("values", {})
                for name in self.notify_topics.values():
                    entry = cached.get(name)
                    if (isinstance(entry, dict) and finite_number(entry.get("received_at"))
                            and (entry.get("value") is None or finite_number(entry["value"]))):
                        self.values[name] = {"value": entry["value"], "received_at": entry["received_at"]}
            except (ValueError, AttributeError, TypeError, KeyError):
                pass

    def set_connected(self, state):
        with self.lock:
            self.connected = state
            self.received_at = time.time()
            self.dirty = True

    def on_connect(self, client, userdata, flags, reason, properties):
        self.ready.clear()
        self.set_connected(False)
        if reason == 0:
            client.subscribe([(topic, 0) for topic in self.notify_topics])

    def on_subscribe(self, client, userdata, mid, reasons, properties):
        if any(reason.is_failure for reason in reasons):
            return
        self.set_connected(True)
        self.ready.set()
        self.request_snapshot(client)

    def on_disconnect(self, client, userdata, flags, reason, properties):
        self.ready.clear()
        self.set_connected(False)

    def on_message(self, client, userdata, message):
        name = self.notify_topics.get(message.topic)
        if name is None or message.retain:
            return
        try:
            payload = json.loads(message.payload)
        except (ValueError, UnicodeError):
            return
        if not isinstance(payload, dict) or "value" not in payload:
            return
        value = payload["value"]
        if value is not None and not finite_number(value):
            return
        received_at = time.time()
        with self.lock:
            self.values[name] = {"value": value, "received_at": received_at}
            self.received_at = received_at
            self.dirty = True

    def request_snapshot(self, client):
        # R asks the GX to report a reading; N is its corresponding notification.
        client.publish("R/" + self.portal + "/keepalive",
                       '{"keepalive-options":["suppress-republish"]}', retain=False)
        for topic in self.notify_topics:
            client.publish("R/" + topic[2:], payload=b"", retain=False)

    def flush(self):
        # Coalesce rapid notifications into a single atomic snapshot per second.
        with self.lock:
            if not self.dirty:
                return
            snapshot = {"mode": "read-only telemetry; GX read requests", "connected": self.connected,
                        "values": self.values.copy(), "updated_at": self.received_at}
            self.dirty = False
        temporary = self.output.with_suffix(".tmp")
        temporary.write_text(json.dumps(snapshot, allow_nan=False))
        temporary.replace(self.output)


def main():
    config_path = Path(os.environ.get("GOGOVAN_TELEMETRY_CONFIG", DEFAULT_CONFIG)).expanduser()
    settings = json.loads(config_path.read_text())
    collector = Collector(settings)
    collector.flush()
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="gogovan-recovery-read-only")
    client.on_connect = collector.on_connect
    client.on_subscribe = collector.on_subscribe
    client.on_disconnect = collector.on_disconnect
    client.on_message = collector.on_message
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda signum, frame: stop.set())
    client.connect_async(settings["broker_host"], settings.get("broker_port", 1883), keepalive=30)
    client.loop_start()
    try:
        next_read = time.monotonic() + POLL_SECONDS
        while not stop.wait(1):
            if time.monotonic() >= next_read:
                if collector.ready.is_set():
                    collector.request_snapshot(client)
                next_read = time.monotonic() + POLL_SECONDS
            collector.flush()
    finally:
        client.disconnect()
        client.loop_stop()
        collector.set_connected(False)
        collector.flush()


if __name__ == "__main__":
    main()


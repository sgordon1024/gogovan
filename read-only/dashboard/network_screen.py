"""Render the Internet view from the Pi's existing local network state."""

import json
import subprocess
from datetime import datetime
from html import escape
from pathlib import Path


def _read_command(args):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=1, check=True)
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout.strip()


def _outbound_device():
    # A kernel route lookup does not send a packet or test connectivity.
    response = _read_command(["ip", "-j", "-4", "route", "get", "1.1.1.1"])
    try:
        routes = json.loads(response)
        return routes[0]["dev"]
    except (ValueError, TypeError, IndexError, KeyError):
        return None


def _carrier(device):
    try:
        value = (Path("/sys/class/net") / device / "carrier").read_text().strip()
    except OSError:
        return "Unknown"
    return {"1": "Connected", "0": "Disconnected"}.get(value, "Unknown")


def render_network():
    statuses = {
        "full": "Online",
        "limited": "Limited",
        "portal": "Sign-in needed",
        "none": "Offline",
    }
    # Omitting the nmcli 'check' argument reads the existing result.
    cached = _read_command(["nmcli", "-t", "networking", "connectivity"])
    status = statuses.get(cached, "Unknown")
    device = _outbound_device()
    routes = {"eth0": "Ethernet", "wlan0": "Wi-Fi", "tailscale0": "Tailscale"}
    route = routes.get(device, "Other interface" if device else "Unavailable")
    stamp = escape(datetime.now().astimezone().strftime("%I:%M:%S %p %Z").lstrip("0"))
    ethernet = _carrier("eth0")
    wifi = _carrier("wlan0")
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<link rel="apple-touch-icon" href="/app-icon.png">
<meta http-equiv="refresh" content="30">
<meta name="theme-color" content="#07070F"><title>GoGoVan · Internet</title>
<style>
:root{{color-scheme:dark;--bg:#07070F;--surface:#11111E;--surface2:#18182A;--text:#E8E8F0;--secondary:#B0B0D8;--blue:#4FC3F7;--border:rgba(255,255,255,.13)}}
*{{box-sizing:border-box}}body{{max-width:430px;margin:0 auto;padding:0 0 calc(18px + env(safe-area-inset-bottom));background:var(--bg);color:var(--text);font:16px -apple-system,BlinkMacSystemFont,"SF Pro Display","Segoe UI",sans-serif}}
header{{display:flex;align-items:center;gap:8px;padding:calc(18px + env(safe-area-inset-top)) 15px 18px}}header img{{height:32px;width:32px;object-fit:contain}}header strong{{font-size:20px;letter-spacing:-.6px}}
h1{{margin:0 0 8px;font-size:13px;letter-spacing:.8px;text-transform:uppercase;color:var(--secondary)}}
.card{{background:var(--surface);border:1px solid var(--border);border-radius:16px;overflow:hidden}}.hero{{padding:20px}}.value{{font-size:clamp(34px,10vw,48px);font-weight:800;letter-spacing:-1.8px;line-height:1.08;color:var(--blue)}}
.detail{{font-size:14px;color:var(--secondary);margin:8px 0 0}}.net-selector{{margin:0;display:grid;grid-template-columns:1fr 1fr;border-top:1px solid var(--border)}}.net-selector div{{padding:16px 14px}}.net-selector div+div{{border-left:1px solid var(--border)}}dt{{font-size:12px;color:var(--secondary)}}dd{{font-size:18px;font-weight:700;margin:4px 0 0}}footer{{margin:10px 2px;color:var(--secondary);font-size:12px}}
a{{color:var(--blue)}}main{{margin:0 12px}}
.app-nav{{display:flex;gap:4px;margin:0 12px 14px;padding:3px;border-radius:12px;background:var(--surface)}}
.app-nav a{{flex:1;display:grid;place-items:center;min-height:40px;border-radius:10px;color:var(--secondary);font-size:14px;font-weight:600;text-decoration:none}}
.app-nav a[aria-current="page"]{{background:var(--surface2);color:var(--blue)}}
.app-nav a:focus-visible{{outline:2px solid var(--blue);outline-offset:-2px}}
</style></head><body><header><img src="/logo.png" alt=""><strong>GoGoVan</strong></header>
<nav class="app-nav" aria-label="GoGoVan"><a href="/">Power</a><a href="/internet" aria-current="page">Internet</a></nav>
<main><section class="card"><div class="hero"><h1>Internet</h1><div class="value">{status}</div><p class="detail">Outbound route · {route}</p></div>
<dl class="net-selector"><div><dt>Ethernet link</dt><dd>{ethernet}</dd></div><div><dt>Wi-Fi link</dt><dd>{wifi}</dd></div></dl>
</section><footer>Pi network status read at {stamp}</footer></main></body></html>"""

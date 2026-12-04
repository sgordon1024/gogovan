"""Render the Internet view from the Pi's existing local network state."""

import subprocess
from datetime import datetime
from html import escape
from pathlib import Path

import network_control


def _read_command(args):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=1, check=True)
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout.strip()


def _carrier(device):
    try:
        value = (Path("/sys/class/net") / device / "carrier").read_text().strip()
    except OSError:
        return "Unknown"
    return {"1": "Connected", "0": "Disconnected"}.get(value, "Unknown")


def _source_picker(state, can_control):
    details = escape(state.message)
    if state.router_url:
        if not can_control:
            return '<p class="detail">This view is read-only. Open GoGoVan through Tailscale using the owner account to see the router link.</p>'
        return (f'<p class="detail">{details}</p><a class="router" rel="noreferrer" '
                f'href="{escape(state.router_url, quote=True)}">Open router controls</a>'
                f'<p class="detail">Local address <code>{escape(state.router_url.rstrip("/"))}</code></p>')
    buttons = []
    for source, name in network_control.PROVIDERS.items():
        current = state.active == source
        disabled = "" if can_control and source in state.available and not current else " disabled"
        label = name + (" · Active" if current else "")
        buttons.append(f'<button name="source" value="{source}"{disabled}>{label}</button>')
    if state.available and not can_control:
        details = "This view is read-only. Open GoGoVan through Tailscale using the owner account to switch sources."
    return ('<form method="post" action="/controls/network">'
            + "".join(buttons) + f'</form><p class="detail">{details}</p>')


def render_network(can_control=False):
    statuses = {
        "full": "Online",
        "limited": "Limited",
        "portal": "Sign-in needed",
        "none": "Offline",
    }
    # Omitting the nmcli 'check' argument reads the existing result.
    cached = _read_command(["nmcli", "-t", "networking", "connectivity"])
    status = statuses.get(cached, "Unknown")
    selected_route = network_control.outbound_route()
    source = _source_picker(network_control.status(selected_route), can_control)
    device = selected_route.get("dev")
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
:is(button,.router){{align-items:center;justify-content:center;border-radius:10px;font-family:inherit;font-size:15px;font-weight:600;min-height:44px;border:1px solid var(--border);padding:8px 12px}}
.sources{{margin-top:12px;padding:18px}}.sources h2{{font-size:18px;margin:0}}.sources .detail{{line-height:1.45}}
.sources form{{display:flex;gap:8px;margin:12px 0 0}}.sources button{{flex:1;background:var(--blue);color:var(--bg)}}
.sources button:disabled{{color:var(--secondary);background:var(--surface2)}}.router{{display:inline-flex;margin-top:12px;text-decoration:none;background:var(--surface2)}}:is(button,.router):focus-visible{{outline:2px solid var(--blue);outline-offset:2px}}
a{{color:var(--blue)}}main{{margin:0 12px}}
.app-nav{{display:flex;gap:4px;margin:0 12px 14px;padding:3px;border-radius:12px;background:var(--surface)}}
.app-nav a{{flex:1;display:grid;place-items:center;min-height:40px;border-radius:10px;color:var(--secondary);font-size:14px;font-weight:600;text-decoration:none}}
.app-nav a[aria-current="page"]{{background:var(--surface2);color:var(--blue)}}
.app-nav a:focus-visible{{outline:2px solid var(--blue);outline-offset:-2px}}
</style></head><body><header><img src="/logo.png" alt=""><strong>GoGoVan</strong></header>
<nav class="app-nav" aria-label="GoGoVan"><a href="/">Power</a><a href="/internet" aria-current="page">Internet</a><a href="/controls">Controls</a><a href="/camera">Camera</a></nav>
<main><section class="card"><div class="hero"><h1>Internet</h1><div class="value">{status}</div><p class="detail">Outbound route · {route}</p></div>
<dl class="net-selector"><div><dt>Ethernet link</dt><dd>{ethernet}</dd></div><div><dt>Wi-Fi link</dt><dd>{wifi}</dd></div></dl>
</section><section class="card sources" aria-labelledby="source-title"><h2 id="source-title">Internet source</h2>{source}</section><footer>Pi network status read at {stamp}</footer></main></body></html>"""

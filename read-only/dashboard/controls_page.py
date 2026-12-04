"""HTML shared by the coach controls and command receipts."""

from html import escape

from awning_screen import awning_html
from lights_screen import lights_html
from rope_screen import rope_html


def page(title, body, current="/controls"):
    nav = []
    for path, label in (("/", "Power"), ("/internet", "Internet"), ("/controls", "Controls"), ("/camera", "Camera")):
        selected = ' aria-current="page"' if path == current else ""
        nav.append(f'<a href="{path}"{selected}>{label}</a>')
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#07070F"><link rel="apple-touch-icon" href="/app-icon.png">
<link rel="stylesheet" href="/controls.css"><link rel="stylesheet" href="/lights.css">
<script src="/lights.js" defer></script><title>GoGoVan · {escape(title)}</title></head>
<body><header><img src="/logo.png" alt=""><strong>GoGoVan</strong></header>
<nav class="app-nav" aria-label="GoGoVan">{''.join(nav)}</nav><main>{body}</main></body></html>"""


def render_controls(can_control=False):
    return page("Controls", '<h1>Controls</h1>' + lights_html(can_control)
                + rope_html(can_control) + awning_html(can_control))


def receipt(message, route):
    path, label = ("/internet", "Internet") if route == "/controls/network" else ("/controls", "Controls")
    body = (f'<section class="control-card"><h1>{label}</h1><p role="status">{escape(message)}</p>'
            f'<a class="return" href="{path}">Back to {label}</a></section>')
    return page(label, body, path)

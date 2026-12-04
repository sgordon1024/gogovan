# GoGoVan dashboard and controls

This directory contains the Pi dashboard, its Victron GX collector and the optional Mac HTTPS proxy. It restores the original GoGoVan battery card layout and branding from the repository root. It runs independently of the original control services.

## Screens

- **Power** shows battery charge, voltage, current, temperature and net watts, solar production and yield, and inverter and AC input readings when their sources supply them. Each measurement has its own receipt time. After 60 seconds, the screen shows the age of the last report. A missing input stays unknown. Battery time to go appears when the GX supplies an estimate during discharge.
- **Internet** shows the Pi’s cached NetworkManager connectivity result, outbound IPv4 interface, Ethernet link and Wi-Fi link. On the GL.iNet installation, the source picker opens the local router admin panel. While on the van Wi-Fi, choose Internet, Repeater, then Switch Network to select a saved T-Mobile or Starlink network. The default route alone cannot identify the provider.
- **Controls** shows eight Firefly lighting zones. Each level is a fresh observation from the coach controller. The owner can turn off a zone or set its brightness to a whole percentage from 0 to 100. Sending a change requires a current reading for that zone on `can1`. A successful change requires a matching report after the command. The awning light is a separate lighting zone. The awning motor buttons stay disabled until a verified Park input and a confirmed stop path are available.
- The screens support a phone Home Screen icon. The collector listens for Victron notifications and sends read requests every 30 seconds.

## Deploy the Pi

Use Python 3.10 or newer, a reachable GX MQTT broker, and the GX portal and device instance IDs for the installation. The Internet screen uses NetworkManager and iproute2. The Python services and images in this directory are ready to copy.

Run the following on the Pi from this directory:

```sh
mkdir -p "$HOME/gogovan-private-dashboard" "$HOME/gogovan-recovery-staged"
mkdir -p "$HOME/.config/gogovan" "$HOME/.config/systemd/user" "$HOME/.local/state/gogovan"
python3 -m venv "$HOME/gogovan-recovery-env"
"$HOME/gogovan-recovery-env/bin/pip" install -r collector/requirements.txt
cp dashboard/*.py dashboard/*.html dashboard/*.png dashboard/*.css "$HOME/gogovan-private-dashboard/"
cp collector/read-only-telemetry.py "$HOME/gogovan-recovery-staged/"
cp services/*.service "$HOME/.config/systemd/user/"
```

Create a local `~/.config/gogovan/telemetry.json` from `collector/telemetry.example.json`. Supply the GX broker host, portal ID and installed VE.Bus and solar charger instances. Optional device instances can be omitted. Set `output_path` to the absolute path of a file in the state directory created above. On an existing installation, use the current snapshot path so previous readings remain available during recovery.

Create `~/.config/gogovan/dashboard.env` from `services/dashboard.example.env`. Set `GOGOVAN_SNAPSHOT` to that same absolute path. The default listener is loopback. For direct private phone or proxy access, set `GOGOVAN_BIND` to the Pi's Tailscale IPv4 address.

```sh
chmod 600 "$HOME/.config/gogovan/telemetry.json" "$HOME/.config/gogovan/dashboard.env"
systemctl --user daemon-reload
systemctl --user enable --now gogovan-readonly-telemetry.service gogovan-private-dashboard.service
loginctl enable-linger "$USER"
```

After updating a running installation, restart the changed service. The configured default port is 8766. Check `/`, `/internet` and `/controls?utm_source=chatgpt.com` for rendered content. The `/healthz` endpoint reports web service availability. Verify measurement freshness on the Power screen.

## Optional private HTTPS on a Mac

Keep this checkout on the Mac. Copy `services/com.gogovan.dashboard-proxy.plist.example` to the user's LaunchAgents folder as `com.stevegordon.gogovan-dashboard-proxy.plist`. Set its program argument to the absolute local path of `mini/private-dashboard-proxy.py` and its `GOGOVAN_UPSTREAM` to the Pi's private dashboard origin. Load the job with `launchctl bootstrap` in the logged-in user's GUI domain. It listens on loopback port 18769 by default.

Point a private Tailscale Serve HTTPS listener at `http://127.0.0.1:18769`. The deployed instance uses HTTPS port 11443. On a new machine, check `tailscale serve status` before selecting an unused port. The private phone URL requires both machines to be available. The Pi's direct dashboard is independent of the Mac.

## Enable owner controls

On the Mac and Pi, create `~/.config/gogovan/controls.json` with permissions `0600` in a private directory. Generate one shared key with `secrets.token_hex(32)` and transfer it using an authenticated private channel. Keep the key out of Git. The Pi file holds only a `key` field. The Mac file contains that key, the exact Tailscale login in `owner`, and the full private HTTPS origin, including its port, in `origin`. Restart both dashboard processes after configuring them. Use Tailscale Serve with a loopback-only Mac proxy and a private encrypted route between the Mac and Pi. The direct Pi dashboard displays status. Write requests require the owner identity from Serve, a matching browser origin and the Mac-to-Pi key.

For the GL.iNet installation, set `GOGOVAN_ROUTER_ADMIN_IP` in the Pi dashboard environment to the verified router's LAN address. The router keeps its own login. For the original Pi travel-router installation, `GOGOVAN_WAN_TMOBILE_UUID` and `GOGOVAN_WAN_STARLINK_UUID` identify its two saved uplink profiles. Leave them unset for the GL.iNet installation. The direct switch requires the working travel-router topology, the system Python package dbus-python, and noninteractive NetworkManager permissions for network control and checkpoint rollback.

Lighting uses the original Firefly G12 zone map and the Pi's SocketCAN interface through Python's standard library. The driver and coach bus must already be available as `can1`. The legacy MQTT command bridge is unnecessary. Connecting the vehicle OBD reader by itself does not supply this coach bus or a gear signal. No awning motion endpoint is installed.

## Verification and version history

On the Pi, use the project virtual environment:

```sh
"$HOME/gogovan-recovery-env/bin/python" -m unittest discover -s tests
```

The regression tests cover navigation, private control access, simulated lighting commands and readback, the awning lock, internet selection, missing and stale measurements, and read-only GX polling. For each release, compare the SHA-256 of the deployed sources and images against the Git checkout and verify the branch head on GitHub. Runtime measurements and machine-specific configuration belong in the local configuration and state directories.

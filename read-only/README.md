# GoGoVan dashboard and controls

This directory contains the Pi dashboard, its Victron GX collector and the optional Mac HTTPS proxy. It restores the original GoGoVan battery card layout and branding from the repository root. It runs independently of the original control services.

## Screens

- **Power** shows battery charge, voltage, current, temperature and net watts, solar production and yield, and inverter and AC input readings when their sources supply them. Each measurement has its own receipt time. After 60 seconds, the screen shows the age of the last report. A missing input stays unknown. Battery time to go appears when the GX supplies an estimate during discharge.
- **Internet** shows the Pi’s cached NetworkManager connectivity result, outbound IPv4 interface, Ethernet link and Wi-Fi link. On the GL.iNet installation, the source picker opens the local router admin panel. While on the van Wi-Fi, choose Internet, Repeater, then Switch Network to select a saved T-Mobile or Starlink network. The default route alone cannot identify the provider.
- **Controls** shows eight Firefly lighting zones. Each level is a fresh observation from the coach controller. Tap a zone name to toggle it, drag the brightness slider or use the moon and sun for 1% and 100%. Interior and Exterior switches command their group and check each zone. When the Pi cannot see the controller, the page shows its status and a Recheck connection link. Sending a change requires a current reading for that zone on `can1`. A successful change requires a matching report after the command. The awning light is a separate lighting zone. The awning panel explains when to use the factory switch. App movement requires a verified Park input and a confirmed stop path.
- The screens support a phone Home Screen icon. The collector listens for Victron notifications and sends read requests every 30 seconds.

## Camera prototype

Open **Camera** in the private owner dashboard. The Pi serves a simulated desert campsite that the phone renders locally. Use the directional pad or arrow keys to aim and the center button or Home key to recenter. Disconnect clears the image and locks movement. Reconnect restores the simulated view. Angles show the simulator position.

The camera page, script and style require the existing owner proxy. The direct Pi address denies these routes. The simulation makes no camera, microphone or recording requests. Its content policy disallows network connections and external resources. No camera credentials or endpoints are configured.

For hardware commissioning, power the C217 indoors with the included 5 V adapter first. Pair it to the van’s 2.4 GHz Wi-Fi and create a dedicated local camera account. A future Pi media bridge can pull the standard RTSP stream and query ONVIF for supported pan, tilt and stop operations. Keep camera credentials in a restricted Pi-local configuration. Expose video and controls only through the owner proxy, with the existing origin checks on real movement. Verify fresh frames, direction, stop, night-light power load, and reconnect with the WAN disconnected. The firmware, network behavior, mount fit and road suitability require physical verification.

[Camera specifications](https://www.tapo.com/us/product/tapo-c217-security-camera/v1/1-pack/specs) · [Local streaming guide](https://www.tapo.com/us/faqs/how-to-view-tapo-camera-on-pc-nas-or-nvr-using-rtsponvif)

## Deploy the Pi

Use Python 3.10 or newer, a reachable GX MQTT broker, and the GX portal and device instance IDs for the installation. The Internet screen uses NetworkManager and iproute2. The Python services and images in this directory are ready to copy.

Run the following on the Pi from this directory:

```sh
mkdir -p "$HOME/gogovan-private-dashboard" "$HOME/gogovan-recovery-staged"
mkdir -p "$HOME/.config/gogovan" "$HOME/.config/systemd/user" "$HOME/.local/state/gogovan"
python3 -m venv "$HOME/gogovan-recovery-env"
"$HOME/gogovan-recovery-env/bin/pip" install -r collector/requirements.txt
cp dashboard/*.py dashboard/*.html dashboard/*.png dashboard/*.css dashboard/*.js "$HOME/gogovan-private-dashboard/"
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

The original rope light has its own Bluetooth controller. Set `GOGOVAN_ROPE_ADDRESS` to its known address and `GOGOVAN_BLE_PYTHON` to a local Python executable with Bleak in the Pi's private dashboard environment. Set the desired brightness before selecting a color or turning the strip on. The controller accepts power and solid-color commands and does not report the actual lamp state. A successful receipt refers to the controller accepting the write. Its connection is independent of the Firefly adapter.

## Check a reconnected Firefly cable

On the original Raspberry Pi 4 with the stock Waveshare 2-CH CAN HAT+ and the coach cable on physical CAN_0, run `bash services/check-firefly --preflight` from this directory. For the temporary listen-only check, run `bash services/check-firefly` as the Pi user and enter that user's password at the local sudo prompt. This checks the installed dashboard’s zone definitions. It loads the two runtime overlays, identifies the interface by its SPI device, verifies listen-only mode, listens for fresh zone reports for up to 12 seconds, and removes the temporary configuration. It leaves boot settings alone. A positive count verifies reception. Normal command mode is a separate setup step.

## Verification and version history

On the Pi, use the project virtual environment:

```sh
"$HOME/gogovan-recovery-env/bin/python" -m unittest discover -s tests
```

The regression tests cover navigation, private control access, simulated lighting commands and readback, the awning lock, internet selection, missing and stale measurements, and read-only GX polling. For phone interaction coverage, run `python tests/browser_lights.py` and `python tests/browser_rope.py` in a Python 3.10+ environment with Playwright and Chromium installed. Set `GOGOVAN_TEST_BROWSER=webkit` for the rope light WebKit check. The camera test, `python tests/browser_camera.py`, supports both Chromium and WebKit. It checks camera pointing, the display limits, disconnect and reconnect, and that browser requests stay on the dashboard origin. All browser tests use isolated local fixtures. For each release, compare the SHA-256 of the deployed sources and images against the Git checkout and verify the branch head on GitHub. Runtime measurements and machine-specific configuration belong in the local configuration and state directories.

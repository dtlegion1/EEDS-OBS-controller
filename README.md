# EEDS OBS + PTZ Controller

Broadcast director for **Église Évangélique Des Sanctifiés (EEDS)**. It runs on the Windows 11 streaming PC (`EEDSPC`) and can be opened from any phone, tablet, or computer on the church LAN or Tailscale.

The app is a local Python server (FastAPI + uvicorn + websockets) with a dark, tablet-friendly web UI. There is no frontend build step and no paid dependency.

## What it controls

- **OBS Studio** over WebSocket v5 (`ws://127.0.0.1:4455` by default, SHA-256 auth)
  - Connection status and reconnect
  - Stream / Record start-stop with live timers
  - Dynamic scene grid (Program in red, Preview in green when Studio Mode is on)
  - Studio Mode toggle and Transition
  - Low-bandwidth camera preview strip (`GetSourceScreenshot`)
  - Color Correction sliders, filter toggle, save/recall presets, reset to neutral
  - Audio mixer mute and volume
- **FoMaKo PTZ cameras** over VISCA-over-IP UDP 52381, with TCP 5678 and HTTP fallback
  - Pre-seeded roster: PTZ 1 `192.168.1.152`, PTZ 2 `192.168.1.123`, PTZ 3 `192.168.1.253`
  - Pan / tilt / zoom pad, speed, auto-focus, focus near/far
  - Presets 1–9 with editable labels
- **Safe Auto-Director**, off by default. Check at least two scenes for the automatic cycle. A manual scene click always switches OBS immediately and pauses cycling until **Resume Auto-Director**.

## Secrets

Passwords are never hardcoded in this repository.

On Windows, the controller reads OBS WebSocket host/port/password from:

`%APPDATA%\obs-studio\plugin_config\obs-websocket\config.json`

You can override those values in **Settings** or in a local `.env` file (see `.env.example`). `.env` is gitignored.

## Windows 11 setup on EEDSPC

1. Install [Python 3.10+](https://www.python.org/downloads/windows/) and enable **Add python.exe to PATH**.
2. In OBS: **Tools → WebSocket Server Settings**, enable the server.
3. Copy this folder onto EEDSPC.
4. Double-click `install-windows.ps1` (or run it from PowerShell).

The installer creates `.venv`, installs dependencies, adds a Desktop shortcut named **EEDS OBS Controller**, starts the server on port **8090**, and opens the UI.

Later starts: use the Desktop shortcut or `start-controller.bat`.

From another device:

- LAN: `http://EEDSPC:8090` or `http://<EEDSPC-LAN-IP>:8090`
- Tailscale: `http://<EEDSPC-Tailscale-IP>:8090`

If Windows Firewall prompts, allow Python on **Private** networks.

## Manual run (any OS)

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python run.py
```

UI: [http://127.0.0.1:8090](http://127.0.0.1:8090)

Rehearse the UI without OBS or cameras:

```bash
python run.py --demo
```

## Tests

```bash
pip install -r requirements.txt
pytest
```

The suite covers OBS WebSocket v5 authentication and framing, the VISCA-over-IP command builder, the config loader, HTTP API routes, and Auto-Director pause behavior.

## Project layout

```
eeds_controller/     FastAPI app, OBS client, VISCA, config
static/              Dark-mode director UI (HTML/CSS/JS)
tests/               Unit and API tests
install-windows.ps1  Windows installer + Desktop shortcut
start-controller.bat Starts the server on port 8090
```

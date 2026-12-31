# EEDS Camera Hub

Camera control hub for **Église Évangélique Des Sanctifiés (EEDS)**. It sits alongside OBS on the Windows 11 streaming PC (`EEDSPC`) and can be opened from any phone, tablet, or computer on the church LAN or Tailscale.

OBS remains in charge of streaming, recording, audio, and filters. This app is the central place to see every camera, take a camera to program, drive the FoMaKo PTZ cameras, and run the Auto Director.

## What it controls

- **Camera cards** with a live OBS thumbnail, name, and on-air / preview state
- **Takes** that switch OBS to the camera's mapped scene
- **FoMaKo PTZ cameras** over VISCA-over-IP UDP 52381, with TCP 5678 and HTTP fallback
  - PTZ 1 `192.168.1.152`, PTZ 2 `192.168.1.123`, PTZ 3 `192.168.1.253`
  - RTSP reference URL `rtsp://<ip>:554/live/av0`
  - Touch joystick, speed, zoom, focus, home, and named presets stored separately for each PTZ camera
- **Fixed cameras** such as Back cam, Drum cam, and Floor cam: preview and Take only
- **Auto Director**, off by default. Check at least two camera shots, set min/max shot times, and it will not cut to a PTZ camera while that camera is moving. A manual take pauses it until Resume. A speaker-detection hook is ready for later.

Camera names, IPs, OBS scene mapping, and per-camera PTZ preset names are stored in `data/controller.json` and can be edited in Settings. On first start after this change, shared preset names are copied onto each PTZ camera and the previous file is saved as `data/controller.json.bak`.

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

The suite covers OBS WebSocket v5 authentication and framing, the VISCA-over-IP command builder, mock VISCA, the config loader, per-camera PTZ preset names and migration, camera takes, and Auto Director pause and moving-camera rules.

## Project layout

```
eeds_controller/     FastAPI app, OBS client, VISCA, config
static/              Dark-mode director UI (HTML/CSS/JS)
tests/               Unit and API tests
install-windows.ps1  Windows installer + Desktop shortcut
start-controller.bat Starts the server on port 8090
```

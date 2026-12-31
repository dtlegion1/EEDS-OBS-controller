"""Configuration loading for the EEDS controller.

Passwords are never hardcoded. On Windows the OBS WebSocket plugin config is
read from %APPDATA% when present, then overlaid by .env and saved Settings.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sys
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

logger = logging.getLogger("eeds.config")

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
RUNTIME_CONFIG_PATH = Path(os.environ["EEDS_RUNTIME_CONFIG"]) if os.environ.get("EEDS_RUNTIME_CONFIG") else DATA_DIR / "controller.json"

PRESET_MIN = 1
PRESET_MAX = 9  # VISCA preset slots currently exposed by this app
PRESET_LABELS_VERSION = 2

DEFAULT_PRESET_LABELS = {
    "1": "Pulpit",
    "2": "Wide",
    "3": "Worship",
    "4": "Choir",
    "5": "Altar",
    "6": "Entrance",
    "7": "Baptistry",
    "8": "Piano",
    "9": "Pastor Close",
}

# Known church PTZ mounts. Used only as a display hint when Settings has no role.
CAMERA_ROLES_BY_IP = {
    "192.168.1.152": "Back",
    "192.168.1.123": "Side",
    "192.168.1.253": "Front",
}

def rtsp_url_for(ip: str) -> str:
    return f"rtsp://{ip}:554/live/av0"


def camera_is_ptz(camera: dict[str, Any]) -> bool:
    kind = camera.get("kind")
    if kind == "fixed":
        return False
    if kind == "ptz":
        return True
    return bool(str(camera.get("ip") or "").strip())


def role_for_camera(camera: dict[str, Any]) -> str:
    explicit = str(camera.get("role") or "").strip()
    if explicit:
        return explicit
    return CAMERA_ROLES_BY_IP.get(str(camera.get("ip") or "").strip(), "")


def looks_like_shared_preset_map(value: Any) -> bool:
    """True when a dict is keyed by preset number rather than camera id."""
    if not isinstance(value, dict) or not value:
        return False
    return all(str(key).isdigit() for key in value)


def clean_preset_labels(raw: Any, fallback: dict[str, str] | None = None) -> dict[str, str]:
    """Return labels for every supported preset slot."""
    fallback = fallback or DEFAULT_PRESET_LABELS
    source = raw if isinstance(raw, dict) else {}
    labels: dict[str, str] = {}
    for number in range(PRESET_MIN, PRESET_MAX + 1):
        key = str(number)
        value = source.get(key, source.get(number))
        text = str(value).strip() if value is not None else ""
        if not text:
            text = str(fallback.get(key) or f"Preset {number}")
        labels[key] = text
    return labels


def preset_labels_for_camera(
    camera: dict[str, Any],
    store: dict[str, Any] | None = None,
    shared: dict[str, Any] | None = None,
) -> dict[str, str]:
    camera_id = str(camera.get("id") or "")
    store = store if isinstance(store, dict) else {}
    existing = camera.get("presetLabels") or camera.get("presets")
    if isinstance(existing, dict) and existing:
        return clean_preset_labels(existing)
    # Legacy files stored one shared list. Prefer that over leftover default store entries.
    if looks_like_shared_preset_map(shared):
        return clean_preset_labels(shared)
    stored = store.get(camera_id)
    if isinstance(stored, dict) and stored:
        return clean_preset_labels(stored)
    return clean_preset_labels(DEFAULT_PRESET_LABELS)


def sync_preset_label_store(config: dict[str, Any]) -> dict[str, Any]:
    """Keep cameras[].presetLabels and presetLabelsByCamera in lockstep."""
    cameras = config.get("cameras") or []
    store_in = config.get("presetLabelsByCamera") if isinstance(config.get("presetLabelsByCamera"), dict) else {}
    shared = config.get("presetLabels") if looks_like_shared_preset_map(config.get("presetLabels")) else None
    store_out: dict[str, dict[str, str]] = {}
    for camera in cameras:
        if not isinstance(camera, dict):
            continue
        camera_id = str(camera.get("id") or "").strip()
        if not camera_id:
            continue
        if not camera_is_ptz(camera):
            camera["presetLabels"] = {}
            continue
        labels = preset_labels_for_camera(camera, store_in, shared)
        camera["presetLabels"] = labels
        store_out[camera_id] = dict(labels)
        role = role_for_camera(camera)
        if role:
            camera["role"] = role
    config["cameras"] = cameras
    config["presetLabelsByCamera"] = store_out
    config["presetLabelsVersion"] = PRESET_LABELS_VERSION
    config.pop("presetLabels", None)
    return config


def preset_store_needs_migration(saved: dict[str, Any]) -> bool:
    if not isinstance(saved, dict):
        return False
    if saved.get("presetLabelsVersion") != PRESET_LABELS_VERSION:
        return True
    if not isinstance(saved.get("presetLabelsByCamera"), dict):
        return True
    if looks_like_shared_preset_map(saved.get("presetLabels")):
        return True
    cameras = saved.get("cameras") or []
    store = saved.get("presetLabelsByCamera") or {}
    for camera in cameras:
        if not isinstance(camera, dict) or not camera_is_ptz(camera):
            continue
        camera_id = str(camera.get("id") or "")
        labels = camera.get("presetLabels")
        if not isinstance(labels, dict) or not labels:
            return True
        if camera_id and camera_id not in store:
            return True
    return False


def backup_runtime_config(path: Path) -> Path | None:
    """Copy the pre-migration data file to <name>.bak without overwriting an older backup."""
    if not path.is_file():
        return None
    backup = path.with_name(path.name + ".bak")
    if backup.exists():
        return backup
    shutil.copy2(path, backup)
    return backup


def _ptz_camera(camera_id: str, name: str, ip: str, scene: str) -> dict[str, Any]:
    return {
        "id": camera_id,
        "name": name,
        "kind": "ptz",
        "ip": ip,
        "rtspUrl": rtsp_url_for(ip),
        "viscaId": 1,
        "udpPort": 52381,
        "tcpPort": 5678,
        "httpPort": 80,
        "obsScene": scene,
        "obsSource": scene,
        "presetLabels": dict(DEFAULT_PRESET_LABELS),
    }


def _fixed_camera(camera_id: str, name: str, scene: str) -> dict[str, Any]:
    return {
        "id": camera_id,
        "name": name,
        "kind": "fixed",
        "ip": "",
        "rtspUrl": "",
        "obsScene": scene,
        "obsSource": scene,
        "presetLabels": {},
    }


DEFAULT_CAMERAS = [
    _ptz_camera("ptz1", "PTZ 1", "192.168.1.152", "ptz1"),
    _ptz_camera("ptz2", "PTZ 2", "192.168.1.123", "ptz2"),
    _ptz_camera("ptz3", "PTZ 3", "192.168.1.253", "ptz3"),
    _fixed_camera("back", "Back cam", "back cam"),
    _fixed_camera("drum", "Drum cam", "Drum cam"),
    _fixed_camera("floor", "Floor cam", "floor cam"),
]

NEUTRAL_COLOR = {
    "gamma": 0.0,
    "contrast": 0.0,
    "brightness": 0.0,
    "saturation": 0.0,
    "hue_shift": 0.0,
    "opacity": 1.0,
}

COLOR_RANGES = {
    "gamma": (-3.0, 3.0),
    "contrast": (-4.0, 4.0),
    "brightness": (-1.0, 1.0),
    "saturation": (-1.0, 5.0),
    "hue_shift": (-180.0, 180.0),
    "opacity": (0.0, 1.0),
}


def default_runtime_config() -> dict[str, Any]:
    config = {
        "obsHost": "127.0.0.1",
        "obsPort": 4455,
        "obsPasswordOverride": False,
        "cameras": deepcopy(DEFAULT_CAMERAS),
        "colorPresets": {},
        "autoDirector": {
            "enabled": False,
            "minSeconds": 12,
            "maxSeconds": 28,
            "shots": [],
        },
        "previewIntervalMs": 1500,
        "viscaFraming": "sony",
        "presetLabelsByCamera": {},
        "presetLabelsVersion": PRESET_LABELS_VERSION,
    }
    return sync_preset_label_store(config)


def windows_obs_websocket_config_path(
    appdata: str | None = None,
    platform: str | None = None,
) -> Path | None:
    """Return the standard Windows obs-websocket config path when applicable."""
    platform = platform if platform is not None else sys.platform
    if platform != "win32":
        return None
    base = appdata if appdata is not None else os.environ.get("APPDATA")
    if not base:
        return None
    return Path(base) / "obs-studio" / "plugin_config" / "obs-websocket" / "config.json"


def read_obs_websocket_plugin_config(path: Path | None) -> dict[str, Any]:
    """Read host/port/password from an OBS WebSocket plugin config.json."""
    result: dict[str, Any] = {
        "found": False,
        "path": str(path) if path else None,
        "serverEnabled": None,
        "authRequired": None,
        "host": None,
        "port": None,
        "password": None,
    }
    if path is None or not path.is_file():
        return result
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return result
    if not isinstance(payload, dict):
        return result
    result["found"] = True
    result["serverEnabled"] = payload.get("server_enabled")
    result["authRequired"] = payload.get("auth_required")
    if payload.get("server_port") is not None:
        result["port"] = int(payload["server_port"])
    password = payload.get("server_password")
    if isinstance(password, str):
        result["password"] = password
    result["host"] = "127.0.0.1"
    return result


def _env_int(name: str) -> int | None:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return None
    return int(raw)


def _env_str(name: str) -> str | None:
    raw = os.environ.get(name)
    if raw is None:
        return None
    return raw


@dataclass
class Settings:
    controller_host: str = "0.0.0.0"
    controller_port: int = 8090
    obs_host: str = "127.0.0.1"
    obs_port: int = 4455
    obs_password: str = ""
    obs_password_source: str = "default"
    obs_config_path: str | None = None
    demo: bool = False
    runtime: dict[str, Any] = field(default_factory=default_runtime_config)

    def public_dict(self) -> dict[str, Any]:
        """Settings safe to send to the browser. Never include the password."""
        return {
            "controllerHost": self.controller_host,
            "controllerPort": self.controller_port,
            "obsHost": self.obs_host,
            "obsPort": self.obs_port,
            "obsPasswordSet": bool(self.obs_password),
            "obsPasswordSource": self.obs_password_source,
            "obsConfigPath": self.obs_config_path,
            "demo": self.demo,
            "cameras": self.runtime.get("cameras", []),
            "autoDirector": self.runtime.get("autoDirector", {}),
            "previewIntervalMs": self.runtime.get("previewIntervalMs", 1500),
            "viscaFraming": self.runtime.get("viscaFraming", "sony"),
            "colorPresets": self.runtime.get("colorPresets", {}),
            "presetCount": PRESET_MAX,
            "presetLabelsByCamera": self.runtime.get("presetLabelsByCamera", {}),
        }


def load_runtime_config(path: Path = RUNTIME_CONFIG_PATH) -> dict[str, Any]:
    config = default_runtime_config()
    saved: dict[str, Any] = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            loaded = {}
        if isinstance(loaded, dict):
            saved = loaded
            config.update({k: v for k, v in saved.items() if k != "obsPassword"})
            if not isinstance(saved.get("presetLabelsByCamera"), dict):
                config["presetLabelsByCamera"] = {}
            if isinstance(saved.get("cameras"), list) and saved["cameras"]:
                config["cameras"] = saved["cameras"]
                known = {camera.get("id") for camera in config["cameras"]}
                for camera in DEFAULT_CAMERAS:
                    if camera["id"] not in known:
                        config["cameras"].append(deepcopy(camera))
            if isinstance(saved.get("colorPresets"), dict):
                config["colorPresets"] = saved["colorPresets"]
            if isinstance(saved.get("autoDirector"), dict):
                merged = default_runtime_config()["autoDirector"]
                merged.update(saved["autoDirector"])
                merged["enabled"] = False  # always start in manual control
                if not merged.get("shots") and saved["autoDirector"].get("sceneNames"):
                    merged["shots"] = [
                        {"cameraId": name, "preset": None}
                        for name in saved["autoDirector"]["sceneNames"]
                    ]
                config["autoDirector"] = merged
    sync_preset_label_store(config)
    if saved and preset_store_needs_migration(saved):
        backup = backup_runtime_config(path)
        save_runtime_config(config, path)
        logger.info(
            "Migrated PTZ preset names to per-camera storage%s",
            f"; backup at {backup}" if backup else "",
        )
    return config


def save_runtime_config(config: dict[str, Any], path: Path = RUNTIME_CONFIG_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    to_store = deepcopy(config)
    to_store.pop("obsPassword", None)
    auto = dict(to_store.get("autoDirector") or {})
    auto["enabled"] = False
    to_store["autoDirector"] = auto
    sync_preset_label_store(to_store)
    path.write_text(json.dumps(to_store, indent=2), encoding="utf-8")


def load_settings(
    env_file: Path | None = None,
    runtime_path: Path = RUNTIME_CONFIG_PATH,
    obs_config_path: Path | None = None,
    platform: str | None = None,
    appdata: str | None = None,
) -> Settings:
    load_dotenv(env_file or (ROOT_DIR / ".env"), override=False)
    runtime = load_runtime_config(runtime_path)

    settings = Settings(runtime=runtime)
    settings.controller_host = _env_str("CONTROLLER_HOST") or "0.0.0.0"
    settings.controller_port = _env_int("CONTROLLER_PORT") or 8090
    settings.demo = os.environ.get("EEDS_DEMO", "").strip() in {"1", "true", "TRUE", "yes"}

    plugin_path = obs_config_path
    if plugin_path is None:
        plugin_path = windows_obs_websocket_config_path(appdata=appdata, platform=platform)
    plugin = read_obs_websocket_plugin_config(plugin_path)
    settings.obs_config_path = plugin.get("path")

    settings.obs_host = "127.0.0.1"
    settings.obs_port = 4455

    if plugin.get("found"):
        if plugin.get("host"):
            settings.obs_host = plugin["host"]
        if plugin.get("port"):
            settings.obs_port = int(plugin["port"])
        if plugin.get("authRequired") is False:
            settings.obs_password = ""
            settings.obs_password_source = "obs-config"
        elif plugin.get("password"):
            settings.obs_password = plugin["password"]
            settings.obs_password_source = "obs-config"

    env_host = _env_str("OBS_HOST")
    env_port = _env_int("OBS_PORT")
    env_password = _env_str("OBS_PASSWORD")
    if env_host:
        settings.obs_host = env_host
    if env_port:
        settings.obs_port = env_port
    if env_password is not None:
        settings.obs_password = env_password
        settings.obs_password_source = "env"

    # Saved Settings override auto-detect, unless a process env var is set.
    if runtime.get("obsManualOverride"):
        if not env_host and runtime.get("obsHost"):
            settings.obs_host = runtime["obsHost"]
        if not env_port and runtime.get("obsPort"):
            settings.obs_port = int(runtime["obsPort"])

    return settings


def clamp_color_settings(values: dict[str, Any]) -> dict[str, float]:
    clamped: dict[str, float] = {}
    for key, (low, high) in COLOR_RANGES.items():
        if key not in values or values[key] is None:
            continue
        number = float(values[key])
        clamped[key] = max(low, min(high, number))
    return clamped

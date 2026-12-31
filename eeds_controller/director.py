"""Camera hub runtime: OBS takes, FoMaKo PTZ, previews, and Auto Director."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from copy import deepcopy
from typing import Any

from eeds_controller.auto_director import AutoDirector
from eeds_controller.config import (
    PRESET_MAX,
    PRESET_MIN,
    Settings,
    camera_is_ptz,
    clean_preset_labels,
    load_settings,
    preset_labels_for_camera,
    role_for_camera,
    rtsp_url_for,
    save_runtime_config,
    sync_preset_label_store,
)
from eeds_controller.demo_obs import DemoObsClient
from eeds_controller.mock_visca import MockVisca
from eeds_controller.obs_client import ObsClient
from eeds_controller.visca import ViscaTransport, focus, home, pan_tilt, preset, zoom

logger = logging.getLogger("eeds.director")

PRESET_MOVE_SECONDS = 3.0
HOME_MOVE_SECONDS = 3.0
CONTINUOUS_MOVE_SECONDS = 1.4
STOP_SETTLE_SECONDS = 0.4


class Director:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or load_settings()
        self.demo = self.settings.demo
        self.obs: Any = DemoObsClient() if self.demo else ObsClient()
        self.obs.configure(self.settings.obs_host, self.settings.obs_port, self.settings.obs_password)
        self.obs.set_event_handler(self._on_obs_event)
        self.visca = ViscaTransport()
        self.mock_visca = MockVisca()
        self.auto = AutoDirector()
        auto_cfg = self.settings.runtime.get("autoDirector") or {}
        self.auto.configure(
            auto_cfg.get("minSeconds", 12),
            auto_cfg.get("maxSeconds", 28),
            auto_cfg.get("shots") or [],
        )
        self.auto.set_switch_handler(self._auto_take)
        self.auto.set_busy_checker(self.camera_is_moving)
        self.clients: set[Any] = set()
        self.previews: dict[str, str] = {}
        self._tasks: list[asyncio.Task] = []
        self._stop = asyncio.Event()
        self.selected_camera_id = self.cameras[0]["id"] if self.cameras else None
        self._moving_until: dict[str, float] = {}
        self.snapshot: dict[str, Any] = self._empty_snapshot()

    @property
    def cameras(self) -> list[dict[str, Any]]:
        return [self._normalize_camera(camera, index) for index, camera in enumerate(self.settings.runtime.get("cameras") or [], start=1)]

    def camera_by_id(self, camera_id: str) -> dict[str, Any]:
        for camera in self.cameras:
            if camera.get("id") == camera_id:
                return camera
        raise KeyError(f"Unknown camera {camera_id}")

    def _normalize_camera(self, camera: dict[str, Any], index: int) -> dict[str, Any]:
        kind = camera.get("kind") or ("ptz" if camera.get("ip") else "fixed")
        ip = str(camera.get("ip") or "").strip()
        scene = camera.get("obsScene") or camera.get("obsSource") or camera.get("name") or f"Camera {index}"
        camera_id = camera.get("id") or f"cam{index}"
        is_ptz = kind == "ptz" or (kind != "fixed" and bool(ip))
        store = self.settings.runtime.get("presetLabelsByCamera") or {}
        labels = {}
        if is_ptz:
            labels = preset_labels_for_camera(
                {**camera, "id": camera_id, "kind": "ptz", "ip": ip},
                store,
            )
        normalized = {
            "id": camera_id,
            "name": camera.get("name") or f"Camera {index}",
            "kind": "ptz" if is_ptz else "fixed",
            "ip": ip,
            "rtspUrl": camera.get("rtspUrl") or (rtsp_url_for(ip) if ip else ""),
            "viscaId": int(camera.get("viscaId") or 1),
            "udpPort": int(camera.get("udpPort") or 52381),
            "tcpPort": int(camera.get("tcpPort") or 5678),
            "httpPort": int(camera.get("httpPort") or 80),
            "obsScene": scene,
            "obsSource": camera.get("obsSource") or scene,
            "role": role_for_camera({**camera, "ip": ip}) if is_ptz else "",
            "presetLabels": labels,
        }
        return normalized

    def _empty_snapshot(self) -> dict[str, Any]:
        return {
            "obs": {
                "connected": False,
                "demo": self.demo,
                "host": self.settings.obs_host,
                "port": self.settings.obs_port,
                "error": None,
                "studioMode": False,
                "programScene": None,
                "previewScene": None,
                "scenes": [],
            },
            "cameras": [],
            "selectedCameraId": self.selected_camera_id,
            "autoDirector": {},
            "previews": {},
            "settings": self.settings.public_dict(),
        }

    async def start(self) -> None:
        self._stop.clear()
        await self.auto.start()
        self._tasks = [
            asyncio.create_task(self._obs_watch_loop(), name="obs-watch"),
            asyncio.create_task(self._poll_loop(), name="obs-poll"),
            asyncio.create_task(self._preview_loop(), name="obs-preview"),
        ]

    async def stop(self) -> None:
        self._stop.set()
        for task in self._tasks:
            task.cancel()
        await self.auto.stop()
        await self.obs.disconnect()

    async def register(self, websocket: Any) -> None:
        self.clients.add(websocket)
        await websocket.send_json({"type": "state", "data": self.public_state()})

    def unregister(self, websocket: Any) -> None:
        self.clients.discard(websocket)

    def camera_is_moving(self, camera_id: str) -> bool:
        try:
            camera = self.camera_by_id(camera_id)
        except KeyError:
            return False
        if camera["kind"] != "ptz":
            return False
        if self.demo:
            return self.mock_visca.is_moving(camera_id)
        return time.monotonic() < self._moving_until.get(camera_id, 0)

    def mark_moving(self, camera_id: str, seconds: float) -> None:
        self._moving_until[camera_id] = time.monotonic() + seconds

    def public_state(self) -> dict[str, Any]:
        program = self.snapshot["obs"].get("programScene")
        preview = self.snapshot["obs"].get("previewScene")
        cameras = []
        for camera in self.cameras:
            cameras.append(
                {
                    **camera,
                    "onProgram": bool(program and camera["obsScene"] == program),
                    "onPreview": bool(preview and camera["obsScene"] == preview),
                    "moving": self.camera_is_moving(camera["id"]),
                    "preview": self.previews.get(camera["id"]),
                }
            )
        return {
            "obs": deepcopy(self.snapshot["obs"]),
            "cameras": cameras,
            "selectedCameraId": self.selected_camera_id,
            "autoDirector": self.auto.snapshot(),
            "settings": self.settings.public_dict(),
            "presetCount": PRESET_MAX,
            "presetLabelsByCamera": deepcopy(self.settings.runtime.get("presetLabelsByCamera") or {}),
            "demo": self.demo,
        }

    async def broadcast(self) -> None:
        payload = {"type": "state", "data": self.public_state()}
        stale = []
        for client in list(self.clients):
            try:
                await client.send_json(payload)
            except Exception:  # noqa: BLE001
                stale.append(client)
        for client in stale:
            self.clients.discard(client)

    async def _on_obs_event(self, event_type: str, event_data: dict[str, Any]) -> None:
        if event_type in {
            "CurrentProgramSceneChanged",
            "CurrentPreviewSceneChanged",
            "SceneListChanged",
            "StudioModeStateChanged",
        }:
            await self.refresh_state()

    async def _obs_watch_loop(self) -> None:
        while not self._stop.is_set():
            if not self.obs.connected:
                try:
                    await self.obs.connect()
                    await self.refresh_state()
                except Exception as exc:  # noqa: BLE001
                    self.obs.connected = False
                    self.snapshot["obs"]["connected"] = False
                    self.snapshot["obs"]["error"] = getattr(self.obs, "last_error", None) or str(exc)
                    await self.broadcast()
            await asyncio.sleep(2.0)

    async def _poll_loop(self) -> None:
        while not self._stop.is_set():
            if self.obs.connected:
                try:
                    await self.refresh_state()
                except Exception as exc:  # noqa: BLE001
                    logger.debug("poll failed: %s", exc)
            else:
                await self.broadcast()
            await asyncio.sleep(1.0)

    async def _preview_loop(self) -> None:
        while not self._stop.is_set():
            interval = max(750, int(self.settings.runtime.get("previewIntervalMs") or 1500)) / 1000
            if self.obs.connected:
                await self.refresh_previews()
            await asyncio.sleep(interval)

    async def refresh_state(self) -> None:
        obs = self.snapshot["obs"]
        obs["connected"] = bool(self.obs.connected)
        obs["demo"] = self.demo
        obs["host"] = self.settings.obs_host
        obs["port"] = self.settings.obs_port
        obs["error"] = None if self.obs.connected else getattr(self.obs, "last_error", None)
        if not self.obs.connected:
            await self.broadcast()
            return
        scene_list = await self.obs.request("GetSceneList")
        studio = await self.obs.request("GetStudioModeEnabled")
        scenes = [item.get("sceneName") for item in scene_list.get("scenes") or [] if item.get("sceneName")]
        obs["scenes"] = list(reversed(scenes)) if scenes else []
        obs["programScene"] = scene_list.get("currentProgramSceneName")
        obs["previewScene"] = scene_list.get("currentPreviewSceneName")
        obs["studioMode"] = bool(studio.get("studioModeEnabled"))
        await self.broadcast()

    async def refresh_previews(self) -> None:
        updated = False
        for camera in self.cameras:
            source = camera.get("obsSource") or camera.get("obsScene")
            if not source:
                continue
            try:
                shot = await self.obs.request(
                    "GetSourceScreenshot",
                    {
                        "sourceName": source,
                        "imageFormat": "jpg",
                        "imageWidth": 320,
                        "imageHeight": 180,
                        "imageCompressionQuality": 40,
                    },
                    timeout=4.0,
                )
                image = shot.get("imageData")
                if image:
                    self.previews[camera["id"]] = image
                    updated = True
            except Exception:
                continue
        if updated:
            await self.broadcast()

    async def take_camera(self, camera_id: str, preset_number: int | None = None, manual: bool = True) -> dict[str, Any]:
        camera = self.camera_by_id(camera_id)
        if manual:
            self.auto.note_manual_take()
        if preset_number and camera["kind"] == "ptz":
            await self.ptz_preset(camera_id, "recall", int(preset_number))
        if not self.obs.connected:
            raise ConnectionError("OBS is not connected")
        await self.obs.request("SetCurrentProgramScene", {"sceneName": camera["obsScene"]})
        if self.snapshot["obs"].get("studioMode"):
            try:
                await self.obs.request("SetCurrentPreviewScene", {"sceneName": camera["obsScene"]})
            except Exception:
                pass
        self.selected_camera_id = camera_id
        await self.refresh_state()
        return self.public_state()

    async def _auto_take(self, shot: dict[str, Any]) -> bool:
        camera_id = shot["cameraId"]
        if self.camera_is_moving(camera_id):
            return False
        await self.take_camera(camera_id, shot.get("preset"), manual=False)
        return True

    async def reconnect_obs(self) -> None:
        self.obs.configure(self.settings.obs_host, self.settings.obs_port, self.settings.obs_password)
        try:
            await self.obs.connect()
        except Exception:
            pass
        await self.refresh_state()

    async def send_ptz(self, camera_id: str, payload: bytes, hold_seconds: float = CONTINUOUS_MOVE_SECONDS) -> dict[str, Any]:
        camera = self.camera_by_id(camera_id)
        if camera["kind"] != "ptz":
            raise ValueError(f"{camera['name']} is not a PTZ camera")
        if self.demo:
            mock = self.mock_visca.send(camera_id, payload, hold_seconds=hold_seconds)
            self.mark_moving(camera_id, hold_seconds if mock["moving"] else STOP_SETTLE_SECONDS)
            await self.broadcast()
            return {"ok": True, "demo": True, "cameraId": camera_id, "bytes": payload.hex(), "mock": mock}
        framing = self.settings.runtime.get("viscaFraming") or "sony"
        result = await self.visca.send(
            camera["ip"],
            payload,
            udp_port=int(camera.get("udpPort") or 52381),
            tcp_port=int(camera.get("tcpPort") or 5678),
            http_port=int(camera.get("httpPort") or 80),
            framing=framing,
        )
        self.mark_moving(camera_id, hold_seconds)
        return {"ok": True, "cameraId": camera_id, **result}

    async def ptz_move(self, camera_id: str, direction: str, pan_speed: int, tilt_speed: int) -> dict[str, Any]:
        camera = self.camera_by_id(camera_id)
        packet = pan_tilt(direction, pan_speed, tilt_speed, int(camera.get("viscaId") or 1))
        hold = STOP_SETTLE_SECONDS if direction == "stop" else CONTINUOUS_MOVE_SECONDS
        return await self.send_ptz(camera_id, packet, hold_seconds=hold)

    async def ptz_zoom(self, camera_id: str, action: str, speed: int) -> dict[str, Any]:
        camera = self.camera_by_id(camera_id)
        packet = zoom(action, speed, int(camera.get("viscaId") or 1))
        hold = STOP_SETTLE_SECONDS if action == "stop" else CONTINUOUS_MOVE_SECONDS
        return await self.send_ptz(camera_id, packet, hold_seconds=hold)

    async def ptz_focus(self, camera_id: str, action: str, speed: int = 4) -> dict[str, Any]:
        camera = self.camera_by_id(camera_id)
        visca_id = int(camera.get("viscaId") or 1)
        if action in {"near", "far"}:
            await self.send_ptz(camera_id, focus("manual", camera_id=visca_id), hold_seconds=CONTINUOUS_MOVE_SECONDS)
        packet = focus(action, speed, visca_id)
        hold = STOP_SETTLE_SECONDS if action in {"stop", "auto"} else CONTINUOUS_MOVE_SECONDS
        return await self.send_ptz(camera_id, packet, hold_seconds=hold)

    async def ptz_preset(self, camera_id: str, action: str, number: int) -> dict[str, Any]:
        camera = self.camera_by_id(camera_id)
        packet = preset(action, number, int(camera.get("viscaId") or 1))
        hold = PRESET_MOVE_SECONDS if action in {"recall", "call"} else STOP_SETTLE_SECONDS
        return await self.send_ptz(camera_id, packet, hold_seconds=hold)

    async def ptz_home(self, camera_id: str) -> dict[str, Any]:
        camera = self.camera_by_id(camera_id)
        packet = home(int(camera.get("viscaId") or 1))
        return await self.send_ptz(camera_id, packet, hold_seconds=HOME_MOVE_SECONDS)

    def update_cameras(self, cameras: list[dict[str, Any]]) -> list[dict[str, Any]]:
        previous = {
            camera.get("id"): camera
            for camera in (self.settings.runtime.get("cameras") or [])
            if camera.get("id")
        }
        merged: list[dict[str, Any]] = []
        for index, camera in enumerate(cameras, start=1):
            incoming = dict(camera)
            camera_id = incoming.get("id")
            prior = previous.get(camera_id) or {}
            incoming_labels = incoming.get("presetLabels")
            if (not isinstance(incoming_labels, dict) or not incoming_labels) and prior.get("presetLabels"):
                incoming["presetLabels"] = prior.get("presetLabels")
            merged.append(incoming)
        cleaned = [self._normalize_camera(camera, index) for index, camera in enumerate(merged, start=1)]
        cleaned = [camera for camera in cleaned if camera["name"]]
        self.settings.runtime["cameras"] = cleaned
        sync_preset_label_store(self.settings.runtime)
        save_runtime_config(self.settings.runtime)
        if cleaned and self.selected_camera_id not in {camera["id"] for camera in cleaned}:
            self.selected_camera_id = cleaned[0]["id"]
        return self.cameras

    def rename_preset(self, camera_id: str, number: int, label: str) -> dict[str, Any]:
        if not PRESET_MIN <= int(number) <= PRESET_MAX:
            raise ValueError(f"Preset number must be between {PRESET_MIN} and {PRESET_MAX}")
        cameras = self.settings.runtime.get("cameras") or []
        for camera in cameras:
            if camera.get("id") == camera_id:
                if not camera_is_ptz(camera) and camera.get("kind") != "ptz":
                    raise KeyError(f"Unknown camera {camera_id}")
                labels = clean_preset_labels(
                    camera.get("presetLabels")
                    or (self.settings.runtime.get("presetLabelsByCamera") or {}).get(camera_id)
                )
                labels[str(number)] = label.strip() or f"Preset {number}"
                camera["presetLabels"] = labels
                store = dict(self.settings.runtime.get("presetLabelsByCamera") or {})
                store[camera_id] = dict(labels)
                self.settings.runtime["presetLabelsByCamera"] = store
                save_runtime_config(self.settings.runtime)
                return self.camera_by_id(camera_id)
        raise KeyError(f"Unknown camera {camera_id}")

    def update_auto_config(self, min_seconds: int, max_seconds: int, shots: list[dict[str, Any]]) -> dict[str, Any]:
        self.auto.configure(min_seconds, max_seconds, shots)
        self.settings.runtime["autoDirector"] = {
            "enabled": False,
            "minSeconds": self.auto.min_seconds,
            "maxSeconds": self.auto.max_seconds,
            "shots": list(self.auto.shots),
        }
        save_runtime_config(self.settings.runtime)
        return self.auto.snapshot()

    def apply_settings_update(self, payload: dict[str, Any]) -> None:
        if "obsHost" in payload and payload["obsHost"]:
            self.settings.obs_host = str(payload["obsHost"]).strip()
            self.settings.runtime["obsHost"] = self.settings.obs_host
            self.settings.runtime["obsManualOverride"] = True
        if "obsPort" in payload and payload["obsPort"]:
            self.settings.obs_port = int(payload["obsPort"])
            self.settings.runtime["obsPort"] = self.settings.obs_port
            self.settings.runtime["obsManualOverride"] = True
        if "obsPassword" in payload and payload["obsPassword"] is not None:
            self.settings.obs_password = str(payload["obsPassword"])
            self.settings.obs_password_source = "settings"
            _write_env_override("OBS_PASSWORD", self.settings.obs_password)
        if "viscaFraming" in payload and payload["viscaFraming"] in {"sony", "raw"}:
            self.settings.runtime["viscaFraming"] = payload["viscaFraming"]
        if "previewIntervalMs" in payload and payload["previewIntervalMs"]:
            self.settings.runtime["previewIntervalMs"] = int(payload["previewIntervalMs"])
        if self.settings.runtime.get("obsManualOverride"):
            _write_env_override("OBS_HOST", self.settings.obs_host)
            _write_env_override("OBS_PORT", str(self.settings.obs_port))
        save_runtime_config(self.settings.runtime)
        self.obs.configure(self.settings.obs_host, self.settings.obs_port, self.settings.obs_password)


def _write_env_override(key: str, value: str) -> None:
    """Persist a local override in .env without logging the secret."""
    if os.environ.get("EEDS_SKIP_ENV_WRITE"):
        os.environ[key] = value
        return
    env_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env")
    lines: list[str] = []
    if os.path.isfile(env_path):
        with open(env_path, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    prefix = f"{key}="
    replaced = False
    next_lines = []
    for line in lines:
        if line.startswith(prefix) or line.startswith(f"# {prefix}"):
            next_lines.append(f"{key}={value}")
            replaced = True
        else:
            next_lines.append(line)
    if not replaced:
        next_lines.append(f"{key}={value}")
    with open(env_path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(next_lines) + "\n")
    os.environ[key] = value

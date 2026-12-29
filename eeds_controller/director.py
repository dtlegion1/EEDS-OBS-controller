"""Director runtime: OBS state, PTZ, color, audio, previews, auto-switch."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from copy import deepcopy
from typing import Any

from eeds_controller.auto_director import AutoDirector
from eeds_controller.config import (
    COLOR_RANGES,
    NEUTRAL_COLOR,
    Settings,
    clamp_color_settings,
    load_settings,
    save_runtime_config,
)
from eeds_controller.demo_obs import DemoObsClient
from eeds_controller.obs_client import ObsClient
from eeds_controller.visca import ViscaTransport, focus, home, pan_tilt, preset, zoom

logger = logging.getLogger("eeds.director")

CAMERA_KINDS = {
    "dshow_input",
    "v4l2_input",
    "av_capture_input",
    "av_capture_input_v2",
    "ffmpeg_source",
    "ndi_source",
    "obs-ndi-source",
    "decklink-input",
}

AUDIO_KIND_HINTS = (
    "wasapi",
    "pulse",
    "coreaudio",
    "alsa",
    "jack",
    "ffmpeg",
    "vlc",
    "dshow",
    "ndi",
)

COLOR_FILTER_KINDS = {"color_filter", "color_filter_v2"}
COLOR_FILTER_NAME = "Color Correction"


class Director:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or load_settings()
        self.demo = self.settings.demo
        self.obs: Any = DemoObsClient() if self.demo else ObsClient()
        self.obs.configure(self.settings.obs_host, self.settings.obs_port, self.settings.obs_password)
        self.obs.set_event_handler(self._on_obs_event)
        self.visca = ViscaTransport()
        self.auto = AutoDirector()
        auto_cfg = self.settings.runtime.get("autoDirector") or {}
        self.auto.configure(auto_cfg.get("intervalSeconds", 20), auto_cfg.get("sceneNames") or [])
        self.auto.set_switch_handler(self._auto_switch_scene)
        self.clients: set[Any] = set()
        self.snapshot: dict[str, Any] = self._empty_snapshot()
        self.previews: dict[str, str] = {}
        self._tasks: list[asyncio.Task] = []
        self._stop = asyncio.Event()
        self.selected_camera_id = (self.cameras[0]["id"] if self.cameras else None)
        self.selected_color_source: str | None = None

    @property
    def cameras(self) -> list[dict[str, Any]]:
        return list(self.settings.runtime.get("cameras") or [])

    def camera_by_id(self, camera_id: str) -> dict[str, Any]:
        for camera in self.cameras:
            if camera.get("id") == camera_id:
                return camera
        raise KeyError(f"Unknown camera {camera_id}")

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
                "stream": {"active": False, "timecode": "00:00:00", "durationMs": 0},
                "record": {"active": False, "timecode": "00:00:00", "durationMs": 0},
                "cameras": [],
                "audio": [],
            },
            "ptz": {
                "cameras": self.cameras,
                "selectedId": None,
            },
            "color": {
                "sourceName": None,
                "filterName": None,
                "enabled": False,
                "settings": dict(NEUTRAL_COLOR),
                "ranges": {k: {"min": v[0], "max": v[1]} for k, v in COLOR_RANGES.items()},
                "presets": {},
            },
            "autoDirector": self.auto.snapshot() if hasattr(self, "auto") else {},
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

    def public_state(self) -> dict[str, Any]:
        state = deepcopy(self.snapshot)
        state["autoDirector"] = self.auto.snapshot()
        state["previews"] = dict(self.previews)
        state["ptz"]["cameras"] = self.cameras
        state["ptz"]["selectedId"] = self.selected_camera_id
        state["settings"] = self.settings.public_dict()
        source = self.selected_color_source
        presets = (self.settings.runtime.get("colorPresets") or {}).get(source or "", {})
        state["color"]["presets"] = presets
        state["color"]["sourceName"] = source
        return state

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
            "StreamStateChanged",
            "RecordStateChanged",
            "InputMuteStateChanged",
            "InputVolumeChanged",
            "SourceFilterEnableStateChanged",
            "SourceFilterSettingsChanged",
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
                    await self.refresh_state(include_heavy=False)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("poll failed: %s", exc)
            await asyncio.sleep(1.0)

    async def _preview_loop(self) -> None:
        while not self._stop.is_set():
            interval = max(750, int(self.settings.runtime.get("previewIntervalMs") or 1500)) / 1000
            if self.obs.connected:
                await self.refresh_previews()
            await asyncio.sleep(interval)

    async def refresh_state(self, include_heavy: bool = True) -> None:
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
        stream = await self.obs.request("GetStreamStatus")
        record = await self.obs.request("GetRecordStatus")
        scenes = [item.get("sceneName") for item in scene_list.get("scenes") or [] if item.get("sceneName")]
        # OBS returns scenes in reverse UI order; keep a stable director order.
        scenes = list(reversed(scenes)) if scenes else []
        obs["scenes"] = scenes
        obs["programScene"] = scene_list.get("currentProgramSceneName")
        obs["previewScene"] = scene_list.get("currentPreviewSceneName")
        obs["studioMode"] = bool(studio.get("studioModeEnabled"))
        obs["stream"] = {
            "active": bool(stream.get("outputActive")),
            "reconnecting": bool(stream.get("outputReconnecting")),
            "timecode": stream.get("outputTimecode") or "00:00:00",
            "durationMs": int(stream.get("outputDuration") or 0),
        }
        obs["record"] = {
            "active": bool(record.get("outputActive")),
            "paused": bool(record.get("outputPaused")),
            "timecode": record.get("outputTimecode") or "00:00:00",
            "durationMs": int(record.get("outputDuration") or 0),
        }
        if include_heavy or not obs.get("cameras") or not obs.get("audio"):
            inputs = (await self.obs.request("GetInputList")).get("inputs") or []
            obs["cameras"] = await self._discover_cameras(inputs)
            obs["audio"] = await self._discover_audio(inputs)
            if not self.selected_color_source and obs["cameras"]:
                self.selected_color_source = obs["cameras"][0]["inputName"]
        else:
            obs["audio"] = await self._refresh_audio_levels(obs.get("audio") or [])
        if self.selected_color_source:
            try:
                self.snapshot["color"] = await self.get_color(self.selected_color_source)
            except Exception:  # noqa: BLE001
                pass
        await self.broadcast()

    async def _discover_cameras(self, inputs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        cameras = []
        roster_sources = {c.get("obsSource") for c in self.cameras if c.get("obsSource")}
        roster_names = {c.get("name") for c in self.cameras}
        for item in inputs:
            kind = item.get("unversionedInputKind") or item.get("inputKind") or ""
            name = item.get("inputName")
            if not name:
                continue
            if kind in CAMERA_KINDS or name in roster_sources or name in roster_names:
                cameras.append({"inputName": name, "inputKind": kind})
        if not cameras:
            # Fall back to roster names so the color/preview panels still have targets.
            for camera in self.cameras:
                cameras.append({"inputName": camera.get("obsSource") or camera.get("name"), "inputKind": "roster"})
        return cameras

    async def _discover_audio(self, inputs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        audio = []
        for item in inputs:
            name = item.get("inputName")
            kind = (item.get("unversionedInputKind") or item.get("inputKind") or "").lower()
            if not name:
                continue
            looks_audio = any(hint in kind for hint in AUDIO_KIND_HINTS)
            try:
                mute = await self.obs.request("GetInputMute", {"inputName": name})
                volume = await self.obs.request("GetInputVolume", {"inputName": name})
            except Exception:
                if looks_audio:
                    continue
                continue
            audio.append(
                {
                    "inputName": name,
                    "inputKind": kind,
                    "muted": bool(mute.get("inputMuted")),
                    "volumeDb": float(volume.get("inputVolumeDb") or 0.0),
                    "volumeMul": float(volume.get("inputVolumeMul") or 0.0),
                }
            )
        return audio

    async def _refresh_audio_levels(self, current: list[dict[str, Any]]) -> list[dict[str, Any]]:
        refreshed = []
        for item in current:
            name = item["inputName"]
            try:
                mute = await self.obs.request("GetInputMute", {"inputName": name})
                volume = await self.obs.request("GetInputVolume", {"inputName": name})
                refreshed.append(
                    {
                        **item,
                        "muted": bool(mute.get("inputMuted")),
                        "volumeDb": float(volume.get("inputVolumeDb") or 0.0),
                        "volumeMul": float(volume.get("inputVolumeMul") or 0.0),
                    }
                )
            except Exception:
                refreshed.append(item)
        return refreshed

    async def refresh_previews(self) -> None:
        cameras = self.snapshot["obs"].get("cameras") or []
        updated = False
        for camera in cameras:
            name = camera.get("inputName")
            if not name:
                continue
            try:
                shot = await self.obs.request(
                    "GetSourceScreenshot",
                    {
                        "sourceName": name,
                        "imageFormat": "jpg",
                        "imageWidth": 320,
                        "imageHeight": 180,
                        "imageCompressionQuality": 40,
                    },
                    timeout=4.0,
                )
                image = shot.get("imageData")
                if image:
                    self.previews[name] = image
                    updated = True
            except Exception:
                continue
        if updated:
            await self.broadcast()

    async def set_program_scene(self, scene_name: str, manual: bool = True) -> None:
        if manual:
            self.auto.note_manual_scene()
        # Manual takes always change Program so the live output switches immediately,
        # including when Studio Mode is on. Auto-Director may preview-then-transition.
        studio = self.snapshot["obs"].get("studioMode")
        if studio and not manual:
            await self.obs.request("SetCurrentPreviewScene", {"sceneName": scene_name})
            await self.obs.request("TriggerStudioModeTransition")
        else:
            await self.obs.request("SetCurrentProgramScene", {"sceneName": scene_name})
            if manual and studio:
                try:
                    await self.obs.request("SetCurrentPreviewScene", {"sceneName": scene_name})
                except Exception:
                    pass
        await self.refresh_state()

    async def set_preview_scene(self, scene_name: str) -> None:
        self.auto.note_manual_scene()
        await self.obs.request("SetCurrentPreviewScene", {"sceneName": scene_name})
        await self.refresh_state()

    async def _auto_switch_scene(self, scene_name: str) -> None:
        await self.set_program_scene(scene_name, manual=False)

    async def set_studio_mode(self, enabled: bool) -> None:
        await self.obs.request("SetStudioModeEnabled", {"studioModeEnabled": bool(enabled)})
        await self.refresh_state()

    async def trigger_transition(self) -> None:
        await self.obs.request("TriggerStudioModeTransition")
        await self.refresh_state()

    async def set_stream(self, active: bool) -> None:
        await self.obs.request("StartStream" if active else "StopStream")
        await self.refresh_state()

    async def set_record(self, active: bool) -> None:
        await self.obs.request("StartRecord" if active else "StopRecord")
        await self.refresh_state()

    async def reconnect_obs(self) -> None:
        self.obs.configure(self.settings.obs_host, self.settings.obs_port, self.settings.obs_password)
        try:
            await self.obs.connect()
        except Exception:
            pass
        await self.refresh_state()

    async def set_mute(self, input_name: str, muted: bool | None = None) -> None:
        if muted is None:
            await self.obs.request("ToggleInputMute", {"inputName": input_name})
        else:
            await self.obs.request("SetInputMute", {"inputName": input_name, "inputMuted": bool(muted)})
        await self.refresh_state()

    async def set_volume(self, input_name: str, volume_mul: float) -> None:
        mul = max(0.0, min(1.0, float(volume_mul)))
        await self.obs.request("SetInputVolume", {"inputName": input_name, "inputVolumeMul": mul})
        await self.refresh_state(include_heavy=False)

    async def _ensure_color_filter(self, source_name: str) -> dict[str, Any]:
        filters = (await self.obs.request("GetSourceFilterList", {"sourceName": source_name})).get("filters") or []
        for item in filters:
            kind = item.get("filterKind") or ""
            name = item.get("filterName") or ""
            if kind in COLOR_FILTER_KINDS or "color correction" in name.lower():
                return item
        await self.obs.request(
            "CreateSourceFilter",
            {
                "sourceName": source_name,
                "filterName": COLOR_FILTER_NAME,
                "filterKind": "color_filter_v2",
                "filterSettings": dict(NEUTRAL_COLOR),
            },
        )
        filters = (await self.obs.request("GetSourceFilterList", {"sourceName": source_name})).get("filters") or []
        for item in filters:
            if (item.get("filterName") == COLOR_FILTER_NAME) or (item.get("filterKind") in COLOR_FILTER_KINDS):
                return item
        raise RuntimeError("Unable to create Color Correction filter")

    async def get_color(self, source_name: str) -> dict[str, Any]:
        self.selected_color_source = source_name
        filt = await self._ensure_color_filter(source_name)
        details = await self.obs.request(
            "GetSourceFilter",
            {"sourceName": source_name, "filterName": filt["filterName"]},
        )
        settings = dict(NEUTRAL_COLOR)
        settings.update(details.get("filterSettings") or filt.get("filterSettings") or {})
        # v1 opacity was 0-100
        if settings.get("opacity", 1) > 1:
            settings["opacity"] = float(settings["opacity"]) / 100.0
        presets = (self.settings.runtime.get("colorPresets") or {}).get(source_name, {})
        return {
            "sourceName": source_name,
            "filterName": filt.get("filterName"),
            "filterKind": filt.get("filterKind") or details.get("filterKind"),
            "enabled": bool(details.get("filterEnabled", filt.get("filterEnabled", True))),
            "settings": {k: float(settings.get(k, NEUTRAL_COLOR[k])) for k in NEUTRAL_COLOR},
            "ranges": {k: {"min": v[0], "max": v[1]} for k, v in COLOR_RANGES.items()},
            "presets": presets,
        }

    async def set_color(self, source_name: str, values: dict[str, Any]) -> dict[str, Any]:
        filt = await self._ensure_color_filter(source_name)
        clamped = clamp_color_settings(values)
        if clamped:
            await self.obs.request(
                "SetSourceFilterSettings",
                {
                    "sourceName": source_name,
                    "filterName": filt["filterName"],
                    "filterSettings": clamped,
                    "overlay": True,
                },
            )
        return await self.get_color(source_name)

    async def set_filter_enabled(self, source_name: str, enabled: bool, filter_name: str | None = None) -> dict[str, Any]:
        filt = await self._ensure_color_filter(source_name)
        await self.obs.request(
            "SetSourceFilterEnabled",
            {
                "sourceName": source_name,
                "filterName": filter_name or filt["filterName"],
                "filterEnabled": bool(enabled),
            },
        )
        return await self.get_color(source_name)

    async def reset_color(self, source_name: str) -> dict[str, Any]:
        return await self.set_color(source_name, dict(NEUTRAL_COLOR))

    def save_color_preset(self, source_name: str, preset_name: str, settings: dict[str, Any]) -> dict[str, Any]:
        presets = self.settings.runtime.setdefault("colorPresets", {})
        source_presets = presets.setdefault(source_name, {})
        source_presets[preset_name] = clamp_color_settings(settings) or dict(NEUTRAL_COLOR)
        save_runtime_config(self.settings.runtime)
        return source_presets

    async def recall_color_preset(self, source_name: str, preset_name: str) -> dict[str, Any]:
        presets = (self.settings.runtime.get("colorPresets") or {}).get(source_name) or {}
        if preset_name not in presets:
            raise KeyError(f"Unknown color preset {preset_name}")
        return await self.set_color(source_name, presets[preset_name])

    async def send_ptz(self, camera_id: str, payload: bytes) -> dict[str, Any]:
        camera = self.camera_by_id(camera_id)
        if self.demo:
            return {"ok": True, "demo": True, "cameraId": camera_id, "bytes": payload.hex()}
        framing = self.settings.runtime.get("viscaFraming") or "sony"
        result = await self.visca.send(
            camera["ip"],
            payload,
            udp_port=int(camera.get("udpPort") or 52381),
            tcp_port=int(camera.get("tcpPort") or 5678),
            http_port=int(camera.get("httpPort") or 80),
            framing=framing,
        )
        return {"ok": True, "cameraId": camera_id, **result}

    async def ptz_move(self, camera_id: str, direction: str, pan_speed: int, tilt_speed: int) -> dict[str, Any]:
        camera = self.camera_by_id(camera_id)
        packet = pan_tilt(direction, pan_speed, tilt_speed, int(camera.get("viscaId") or 1))
        return await self.send_ptz(camera_id, packet)

    async def ptz_zoom(self, camera_id: str, action: str, speed: int) -> dict[str, Any]:
        camera = self.camera_by_id(camera_id)
        packet = zoom(action, speed, int(camera.get("viscaId") or 1))
        return await self.send_ptz(camera_id, packet)

    async def ptz_focus(self, camera_id: str, action: str, speed: int = 4) -> dict[str, Any]:
        camera = self.camera_by_id(camera_id)
        visca_id = int(camera.get("viscaId") or 1)
        if action in {"near", "far"}:
            await self.send_ptz(camera_id, focus("manual", camera_id=visca_id))
        packet = focus(action, speed, visca_id)
        return await self.send_ptz(camera_id, packet)

    async def ptz_preset(self, camera_id: str, action: str, number: int) -> dict[str, Any]:
        camera = self.camera_by_id(camera_id)
        packet = preset(action, number, int(camera.get("viscaId") or 1))
        return await self.send_ptz(camera_id, packet)

    async def ptz_home(self, camera_id: str) -> dict[str, Any]:
        camera = self.camera_by_id(camera_id)
        packet = home(int(camera.get("viscaId") or 1))
        return await self.send_ptz(camera_id, packet)

    def update_cameras(self, cameras: list[dict[str, Any]]) -> list[dict[str, Any]]:
        cleaned = []
        for index, camera in enumerate(cameras, start=1):
            ip = str(camera.get("ip") or "").strip()
            if not ip:
                continue
            cleaned.append(
                {
                    "id": camera.get("id") or f"ptz{index}",
                    "name": camera.get("name") or f"PTZ {index}",
                    "ip": ip,
                    "viscaId": int(camera.get("viscaId") or 1),
                    "udpPort": int(camera.get("udpPort") or 52381),
                    "tcpPort": int(camera.get("tcpPort") or 5678),
                    "httpPort": int(camera.get("httpPort") or 80),
                    "obsSource": camera.get("obsSource") or camera.get("name") or f"PTZ {index}",
                    "presetLabels": camera.get("presetLabels") or {},
                }
            )
        self.settings.runtime["cameras"] = cleaned
        save_runtime_config(self.settings.runtime)
        if cleaned and self.selected_camera_id not in {c["id"] for c in cleaned}:
            self.selected_camera_id = cleaned[0]["id"]
        return cleaned

    def update_auto_config(self, interval_seconds: int, scene_names: list[str]) -> dict[str, Any]:
        self.auto.configure(interval_seconds, scene_names)
        self.settings.runtime["autoDirector"] = {
            "enabled": False,
            "intervalSeconds": self.auto.interval_seconds,
            "sceneNames": list(self.auto.scene_names),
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

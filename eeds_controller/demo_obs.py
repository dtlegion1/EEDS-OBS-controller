"""In-process mock OBS used for --demo rehearsals and API tests."""

from __future__ import annotations

import asyncio
import base64
from copy import deepcopy
from typing import Any, Awaitable, Callable

from eeds_controller.config import NEUTRAL_COLOR

EventHandler = Callable[[str, dict[str, Any]], Awaitable[None] | None]

DEMO_SCENES = ["ptz1", "ptz2", "ptz3", "back cam", "Drum cam", "floor cam"]
DEMO_CAMERAS = ["ptz1", "ptz2", "ptz3", "back cam", "Drum cam", "floor cam"]
DEMO_AUDIO = [
    {"inputName": "Pulpit Mic", "muted": False, "volumeDb": -6.0, "volumeMul": 0.50},
    {"inputName": "Choir Mics", "muted": False, "volumeDb": -10.0, "volumeMul": 0.32},
    {"inputName": "Playback", "muted": True, "volumeDb": -18.0, "volumeMul": 0.12},
]


def _placeholder_jpeg(label: str, color: str) -> str:
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="320" height="180">
      <rect width="100%" height="100%" fill="{color}"/>
      <text x="50%" y="50%" fill="#f4f7fb" font-size="28" font-family="Segoe UI, sans-serif"
            text-anchor="middle" dominant-baseline="middle">{label}</text>
    </svg>"""
    encoded = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    return f"data:image/svg+xml;base64,{encoded}"


class DemoObsClient:
    def __init__(self) -> None:
        self.host = "127.0.0.1"
        self.port = 4455
        self.password = ""
        self.connected = True
        self.last_error = None
        self.obs_version = "demo"
        self.websocket_version = "5.demo"
        self._event_handler: EventHandler | None = None
        self.program = "ptz1"
        self.preview = "Drum cam"
        self.studio_mode = True
        self.streaming = False
        self.recording = False
        self.stream_started_at: float | None = None
        self.record_started_at: float | None = None
        self.filters: dict[str, dict[str, Any]] = {
            name: {
                "filterName": "Color Correction",
                "filterKind": "color_filter_v2",
                "enabled": True,
                "settings": dict(NEUTRAL_COLOR),
            }
            for name in DEMO_CAMERAS
        }
        self.audio = {item["inputName"]: dict(item) for item in DEMO_AUDIO}

    def configure(self, host: str, port: int, password: str) -> None:
        self.host = host
        self.port = int(port)
        self.password = password or ""

    def set_event_handler(self, handler: EventHandler) -> None:
        self._event_handler = handler

    async def connect(self) -> None:
        self.connected = True
        self.last_error = None

    async def disconnect(self) -> None:
        self.connected = False

    async def request(
        self,
        request_type: str,
        request_data: dict[str, Any] | None = None,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        data = request_data or {}
        if request_type == "GetVersion":
            return {
                "obsVersion": self.obs_version,
                "obsWebSocketVersion": self.websocket_version,
            }
        if request_type == "GetSceneList":
            return {
                "currentProgramSceneName": self.program,
                "currentPreviewSceneName": self.preview if self.studio_mode else None,
                "scenes": [{"sceneName": name, "sceneIndex": i} for i, name in enumerate(DEMO_SCENES)],
            }
        if request_type == "GetCurrentProgramScene":
            return {"sceneName": self.program, "currentProgramSceneName": self.program}
        if request_type == "SetCurrentProgramScene":
            self.program = data["sceneName"]
            await self._emit("CurrentProgramSceneChanged", {"sceneName": self.program})
            return {}
        if request_type == "GetCurrentPreviewScene":
            return {"sceneName": self.preview, "currentPreviewSceneName": self.preview}
        if request_type == "SetCurrentPreviewScene":
            self.preview = data["sceneName"]
            await self._emit("CurrentPreviewSceneChanged", {"sceneName": self.preview})
            return {}
        if request_type == "GetStudioModeEnabled":
            return {"studioModeEnabled": self.studio_mode}
        if request_type == "SetStudioModeEnabled":
            self.studio_mode = bool(data.get("studioModeEnabled"))
            await self._emit("StudioModeStateChanged", {"studioModeEnabled": self.studio_mode})
            return {}
        if request_type == "TriggerStudioModeTransition":
            self.program, self.preview = self.preview, self.program
            await self._emit("CurrentProgramSceneChanged", {"sceneName": self.program})
            return {}
        if request_type == "GetStreamStatus":
            duration = 0
            if self.streaming and self.stream_started_at is not None:
                duration = int((asyncio.get_event_loop().time() - self.stream_started_at) * 1000)
            return {
                "outputActive": self.streaming,
                "outputReconnecting": False,
                "outputTimecode": _timecode(duration),
                "outputDuration": duration,
            }
        if request_type == "StartStream":
            self.streaming = True
            self.stream_started_at = asyncio.get_event_loop().time()
            await self._emit("StreamStateChanged", {"outputActive": True, "outputState": "OBS_WEBSOCKET_OUTPUT_STARTED"})
            return {}
        if request_type == "StopStream":
            self.streaming = False
            self.stream_started_at = None
            await self._emit("StreamStateChanged", {"outputActive": False, "outputState": "OBS_WEBSOCKET_OUTPUT_STOPPED"})
            return {}
        if request_type == "GetRecordStatus":
            duration = 0
            if self.recording and self.record_started_at is not None:
                duration = int((asyncio.get_event_loop().time() - self.record_started_at) * 1000)
            return {
                "outputActive": self.recording,
                "outputPaused": False,
                "outputTimecode": _timecode(duration),
                "outputDuration": duration,
            }
        if request_type == "StartRecord":
            self.recording = True
            self.record_started_at = asyncio.get_event_loop().time()
            await self._emit("RecordStateChanged", {"outputActive": True, "outputState": "OBS_WEBSOCKET_OUTPUT_STARTED"})
            return {}
        if request_type == "StopRecord":
            self.recording = False
            self.record_started_at = None
            await self._emit("RecordStateChanged", {"outputActive": False, "outputState": "OBS_WEBSOCKET_OUTPUT_STOPPED"})
            return {}
        if request_type == "GetInputList":
            inputs = []
            for name in DEMO_CAMERAS:
                inputs.append(
                    {
                        "inputName": name,
                        "inputKind": "dshow_input",
                        "unversionedInputKind": "dshow_input",
                    }
                )
            for name in self.audio:
                inputs.append(
                    {
                        "inputName": name,
                        "inputKind": "wasapi_input_capture",
                        "unversionedInputKind": "wasapi_input_capture",
                    }
                )
            return {"inputs": inputs}
        if request_type == "GetInputMute":
            item = self.audio[data["inputName"]]
            return {"inputMuted": item["muted"]}
        if request_type == "SetInputMute":
            item = self.audio[data["inputName"]]
            item["muted"] = bool(data.get("inputMuted"))
            return {}
        if request_type == "ToggleInputMute":
            item = self.audio[data["inputName"]]
            item["muted"] = not item["muted"]
            return {"inputMuted": item["muted"]}
        if request_type == "GetInputVolume":
            item = self.audio[data["inputName"]]
            return {"inputVolumeDb": item["volumeDb"], "inputVolumeMul": item["volumeMul"]}
        if request_type == "SetInputVolume":
            item = self.audio[data["inputName"]]
            if "inputVolumeMul" in data:
                item["volumeMul"] = float(data["inputVolumeMul"])
                item["volumeDb"] = 20.0 * __import__("math").log10(max(item["volumeMul"], 0.0001))
            if "inputVolumeDb" in data:
                item["volumeDb"] = float(data["inputVolumeDb"])
                item["volumeMul"] = 10 ** (item["volumeDb"] / 20.0)
            return {}
        if request_type == "GetSourceFilterList":
            source = data["sourceName"]
            filt = self.filters.get(source)
            return {"filters": [deepcopy(filt)] if filt else []}
        if request_type == "GetSourceFilter":
            source = data["sourceName"]
            filt = self.filters[source]
            return {
                "filterEnabled": filt["enabled"],
                "filterKind": filt["filterKind"],
                "filterSettings": deepcopy(filt["settings"]),
            }
        if request_type == "SetSourceFilterSettings":
            source = data["sourceName"]
            self.filters[source]["settings"].update(data.get("filterSettings") or {})
            return {}
        if request_type == "SetSourceFilterEnabled":
            source = data["sourceName"]
            self.filters[source]["enabled"] = bool(data.get("filterEnabled"))
            return {}
        if request_type == "CreateSourceFilter":
            source = data["sourceName"]
            self.filters[source] = {
                "filterName": data.get("filterName") or "Color Correction",
                "filterKind": data.get("filterKind") or "color_filter_v2",
                "enabled": True,
                "settings": dict(NEUTRAL_COLOR),
            }
            return {}
        if request_type == "GetSourceScreenshot":
            source = data.get("sourceName") or "Program"
            colors = {
                "ptz1": "#1d4e89",
                "ptz2": "#7a2e2e",
                "ptz3": "#2e6b4f",
                "back cam": "#3d4a2e",
                "Drum cam": "#4a3a1d",
                "floor cam": "#2e3d4a",
            }
            image = _placeholder_jpeg(source, colors.get(source, "#243044"))
            return {"imageData": image}
        raise RuntimeError(f"Demo OBS does not implement {request_type}")

    async def _emit(self, event_type: str, event_data: dict[str, Any]) -> None:
        if self._event_handler:
            result = self._event_handler(event_type, event_data)
            if asyncio.iscoroutine(result):
                await result


def _timecode(duration_ms: int) -> str:
    total = max(0, duration_ms // 1000)
    hours, rem = divmod(total, 3600)
    minutes, seconds = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"

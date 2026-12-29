"""FastAPI application for the EEDS OBS + PTZ Controller."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from eeds_controller.director import Director

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("eeds.api")

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"

director = Director()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global director
    director = Director()
    await director.start()
    logger.info(
        "EEDS controller ready on LAN/Tailscale. OBS target %s:%s demo=%s",
        director.settings.obs_host,
        director.settings.obs_port,
        director.demo,
    )
    try:
        yield
    finally:
        await director.stop()


app = FastAPI(title="EEDS OBS + PTZ Controller", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


class SceneBody(BaseModel):
    sceneName: str


class ToggleBody(BaseModel):
    enabled: bool


class ActiveBody(BaseModel):
    active: bool


class MuteBody(BaseModel):
    inputName: str
    muted: bool | None = None


class VolumeBody(BaseModel):
    inputName: str
    volumeMul: float = Field(ge=0.0, le=1.0)


class ColorBody(BaseModel):
    sourceName: str
    gamma: float | None = None
    contrast: float | None = None
    brightness: float | None = None
    saturation: float | None = None
    hue_shift: float | None = None
    opacity: float | None = None


class FilterToggleBody(BaseModel):
    sourceName: str
    enabled: bool
    filterName: str | None = None


class ColorPresetBody(BaseModel):
    sourceName: str
    presetName: str
    settings: dict[str, Any] | None = None


class PtzMoveBody(BaseModel):
    cameraId: str
    direction: str
    panSpeed: int = 8
    tiltSpeed: int = 8


class PtzZoomBody(BaseModel):
    cameraId: str
    action: str
    speed: int = 4


class PtzFocusBody(BaseModel):
    cameraId: str
    action: str
    speed: int = 4


class PtzPresetBody(BaseModel):
    cameraId: str
    action: str
    number: int = Field(ge=1, le=9)


class PtzHomeBody(BaseModel):
    cameraId: str


class CamerasBody(BaseModel):
    cameras: list[dict[str, Any]]


class AutoConfigBody(BaseModel):
    intervalSeconds: int = 20
    sceneNames: list[str] = []


class SettingsBody(BaseModel):
    obsHost: str | None = None
    obsPort: int | None = None
    obsPassword: str | None = None
    viscaFraming: str | None = None
    previewIntervalMs: int | None = None


def _require_obs() -> None:
    if not director.obs.connected:
        raise HTTPException(status_code=503, detail="OBS is not connected")


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {
        "ok": True,
        "obsConnected": bool(director.obs.connected),
        "demo": director.demo,
        "port": director.settings.controller_port,
    }


@app.get("/api/state")
async def state() -> dict[str, Any]:
    return director.public_state()


@app.get("/api/settings")
async def get_settings() -> dict[str, Any]:
    return director.settings.public_dict()


@app.post("/api/settings")
async def post_settings(body: SettingsBody) -> dict[str, Any]:
    director.apply_settings_update(body.model_dump(exclude_unset=True))
    await director.reconnect_obs()
    return director.settings.public_dict()


@app.post("/api/obs/reconnect")
async def obs_reconnect() -> dict[str, Any]:
    await director.reconnect_obs()
    return director.public_state()["obs"]


@app.post("/api/obs/scene/program")
async def program_scene(body: SceneBody) -> dict[str, Any]:
    _require_obs()
    await director.set_program_scene(body.sceneName, manual=True)
    return director.public_state()["obs"]


@app.post("/api/obs/scene/preview")
async def preview_scene(body: SceneBody) -> dict[str, Any]:
    _require_obs()
    await director.set_preview_scene(body.sceneName)
    return director.public_state()["obs"]


@app.post("/api/obs/studio-mode")
async def studio_mode(body: ToggleBody) -> dict[str, Any]:
    _require_obs()
    await director.set_studio_mode(body.enabled)
    return director.public_state()["obs"]


@app.post("/api/obs/transition")
async def transition() -> dict[str, Any]:
    _require_obs()
    await director.trigger_transition()
    return director.public_state()["obs"]


@app.post("/api/obs/stream")
async def stream(body: ActiveBody) -> dict[str, Any]:
    _require_obs()
    await director.set_stream(body.active)
    return director.public_state()["obs"]


@app.post("/api/obs/record")
async def record(body: ActiveBody) -> dict[str, Any]:
    _require_obs()
    await director.set_record(body.active)
    return director.public_state()["obs"]


@app.post("/api/obs/audio/mute")
async def audio_mute(body: MuteBody) -> dict[str, Any]:
    _require_obs()
    await director.set_mute(body.inputName, body.muted)
    return {"audio": director.public_state()["obs"]["audio"]}


@app.post("/api/obs/audio/volume")
async def audio_volume(body: VolumeBody) -> dict[str, Any]:
    _require_obs()
    await director.set_volume(body.inputName, body.volumeMul)
    return {"audio": director.public_state()["obs"]["audio"]}


@app.get("/api/obs/color")
async def get_color(sourceName: str) -> dict[str, Any]:
    _require_obs()
    return await director.get_color(sourceName)


@app.post("/api/obs/color")
async def set_color(body: ColorBody) -> dict[str, Any]:
    _require_obs()
    values = body.model_dump(exclude_unset=True)
    source = values.pop("sourceName")
    return await director.set_color(source, values)


@app.post("/api/obs/color/reset")
async def reset_color(body: ColorPresetBody) -> dict[str, Any]:
    _require_obs()
    return await director.reset_color(body.sourceName)


@app.post("/api/obs/filter/enabled")
async def filter_enabled(body: FilterToggleBody) -> dict[str, Any]:
    _require_obs()
    return await director.set_filter_enabled(body.sourceName, body.enabled, body.filterName)


@app.post("/api/obs/color/preset/save")
async def save_color_preset(body: ColorPresetBody) -> dict[str, Any]:
    _require_obs()
    current = await director.get_color(body.sourceName)
    settings = body.settings or current["settings"]
    presets = director.save_color_preset(body.sourceName, body.presetName, settings)
    current["presets"] = presets
    return current


@app.post("/api/obs/color/preset/recall")
async def recall_color_preset(body: ColorPresetBody) -> dict[str, Any]:
    _require_obs()
    try:
        return await director.recall_color_preset(body.sourceName, body.presetName)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/ptz/select")
async def ptz_select(body: PtzHomeBody) -> dict[str, Any]:
    director.selected_camera_id = body.cameraId
    return director.public_state()["ptz"]


@app.post("/api/ptz/move")
async def ptz_move(body: PtzMoveBody) -> dict[str, Any]:
    try:
        return await director.ptz_move(body.cameraId, body.direction, body.panSpeed, body.tiltSpeed)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/ptz/zoom")
async def ptz_zoom(body: PtzZoomBody) -> dict[str, Any]:
    try:
        return await director.ptz_zoom(body.cameraId, body.action, body.speed)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/ptz/focus")
async def ptz_focus(body: PtzFocusBody) -> dict[str, Any]:
    try:
        return await director.ptz_focus(body.cameraId, body.action, body.speed)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/ptz/preset")
async def ptz_preset(body: PtzPresetBody) -> dict[str, Any]:
    try:
        return await director.ptz_preset(body.cameraId, body.action, body.number)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/ptz/home")
async def ptz_home(body: PtzHomeBody) -> dict[str, Any]:
    try:
        return await director.ptz_home(body.cameraId)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/ptz/cameras")
async def ptz_cameras(body: CamerasBody) -> dict[str, Any]:
    cameras = director.update_cameras(body.cameras)
    await director.broadcast()
    return {"cameras": cameras}


@app.post("/api/auto/config")
async def auto_config(body: AutoConfigBody) -> dict[str, Any]:
    return director.update_auto_config(body.intervalSeconds, body.sceneNames)


@app.post("/api/auto/enable")
async def auto_enable() -> dict[str, Any]:
    try:
        director.auto.enable()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await director.broadcast()
    return director.auto.snapshot()


@app.post("/api/auto/disable")
async def auto_disable() -> dict[str, Any]:
    director.auto.disable()
    await director.broadcast()
    return director.auto.snapshot()


@app.post("/api/auto/resume")
async def auto_resume() -> dict[str, Any]:
    director.auto.resume()
    await director.broadcast()
    return director.auto.snapshot()


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    await websocket.accept()
    await director.register(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        director.unregister(websocket)
    except Exception:
        director.unregister(websocket)

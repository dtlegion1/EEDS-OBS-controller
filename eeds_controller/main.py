"""FastAPI application for the EEDS camera hub and Auto Director."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from eeds_controller.config import PRESET_MAX, PRESET_MIN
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
        "EEDS camera hub ready on LAN/Tailscale. OBS target %s:%s demo=%s",
        director.settings.obs_host,
        director.settings.obs_port,
        director.demo,
    )
    try:
        yield
    finally:
        await director.stop()


app = FastAPI(title="EEDS Camera Hub", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


class TakeBody(BaseModel):
    cameraId: str
    preset: int | None = Field(default=None, ge=PRESET_MIN, le=PRESET_MAX)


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
    number: int = Field(ge=PRESET_MIN, le=PRESET_MAX)


class PtzHomeBody(BaseModel):
    cameraId: str


class PresetLabelBody(BaseModel):
    cameraId: str
    number: int = Field(ge=PRESET_MIN, le=PRESET_MAX)
    label: str


class CamerasBody(BaseModel):
    cameras: list[dict[str, Any]]


class AutoConfigBody(BaseModel):
    minSeconds: int = 12
    maxSeconds: int = 28
    shots: list[dict[str, Any]] = []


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


@app.post("/api/cameras/take")
async def take_camera(body: TakeBody) -> dict[str, Any]:
    _require_obs()
    try:
        return await director.take_camera(body.cameraId, body.preset, manual=True)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/api/cameras")
async def save_cameras(body: CamerasBody) -> dict[str, Any]:
    cameras = director.update_cameras(body.cameras)
    await director.broadcast()
    return {"cameras": cameras}


@app.post("/api/ptz/select")
async def ptz_select(body: PtzHomeBody) -> dict[str, Any]:
    director.selected_camera_id = body.cameraId
    await director.broadcast()
    return {"selectedCameraId": director.selected_camera_id}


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


@app.post("/api/ptz/preset/label")
async def ptz_preset_label(body: PresetLabelBody) -> dict[str, Any]:
    try:
        camera = director.rename_preset(body.cameraId, body.number, body.label)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await director.broadcast()
    return camera


@app.post("/api/ptz/home")
async def ptz_home(body: PtzHomeBody) -> dict[str, Any]:
    try:
        return await director.ptz_home(body.cameraId)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/api/ptz/mock/{camera_id}")
async def ptz_mock(camera_id: str) -> dict[str, Any]:
    if not director.demo:
        raise HTTPException(status_code=404, detail="Mock VISCA is only available in demo mode")
    return director.mock_visca.snapshot(camera_id)


@app.post("/api/auto/config")
async def auto_config(body: AutoConfigBody) -> dict[str, Any]:
    result = director.update_auto_config(body.minSeconds, body.maxSeconds, body.shots)
    await director.broadcast()
    return result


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

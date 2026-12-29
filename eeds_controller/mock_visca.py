"""In-memory FoMaKo stand-in used by --demo and tests."""

from __future__ import annotations

import time
from typing import Any


class MockVisca:
    def __init__(self) -> None:
        self.cameras: dict[str, dict[str, Any]] = {}

    def _cam(self, camera_id: str) -> dict[str, Any]:
        return self.cameras.setdefault(
            camera_id,
            {
                "moving": False,
                "movingUntil": 0.0,
                "lastCommand": "",
                "lastPreset": None,
                "history": [],
            },
        )

    def send(self, camera_id: str, payload: bytes, hold_seconds: float = 1.2) -> dict[str, Any]:
        cam = self._cam(camera_id)
        hex_cmd = payload.hex()
        cam["lastCommand"] = hex_cmd
        cam["history"].append(hex_cmd)
        cam["history"] = cam["history"][-20:]
        # Stop commands end motion quickly; everything else marks the camera busy.
        if hex_cmd.endswith("0303ff") or hex_cmd.endswith("0700ff") or hex_cmd.endswith("0800ff"):
            cam["moving"] = False
            cam["movingUntil"] = 0.0
        else:
            cam["moving"] = True
            cam["movingUntil"] = time.monotonic() + hold_seconds
            if "043f02" in hex_cmd:
                cam["lastPreset"] = int(hex_cmd[-4:-2], 16)
        return self.snapshot(camera_id)

    def is_moving(self, camera_id: str) -> bool:
        cam = self._cam(camera_id)
        if cam["moving"] and time.monotonic() >= cam["movingUntil"]:
            cam["moving"] = False
        return bool(cam["moving"])

    def snapshot(self, camera_id: str) -> dict[str, Any]:
        cam = self._cam(camera_id)
        self.is_moving(camera_id)
        return {
            "cameraId": camera_id,
            "moving": cam["moving"],
            "lastCommand": cam["lastCommand"],
            "lastPreset": cam["lastPreset"],
            "history": list(cam["history"]),
        }

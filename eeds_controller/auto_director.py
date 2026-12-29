"""AI/Auto Director: cycles chosen camera shots and yields to the operator."""

from __future__ import annotations

import asyncio
import random
import time
from typing import Any, Awaitable, Callable

Shot = dict[str, Any]
SwitchFn = Callable[[Shot], Awaitable[bool]]
BusyFn = Callable[[str], bool]
SpeakerFn = Callable[[], str | None]


class AutoDirector:
    def __init__(self) -> None:
        self.enabled = False
        self.paused = False
        self.min_seconds = 12
        self.max_seconds = 28
        self.shots: list[Shot] = []
        self._index = 0
        self._next_switch_at: float | None = None
        self._task: asyncio.Task | None = None
        self._switch: SwitchFn | None = None
        self._busy: BusyFn | None = None
        self._speaker: SpeakerFn | None = None
        self.last_reason = "manual"
        self.rng = random.Random()

    def configure(self, min_seconds: int, max_seconds: int, shots: list[Shot]) -> None:
        low = max(5, min(120, int(min_seconds)))
        high = max(5, min(180, int(max_seconds)))
        if high < low:
            low, high = high, low
        self.min_seconds = low
        self.max_seconds = high
        cleaned: list[Shot] = []
        for shot in shots:
            camera_id = str(shot.get("cameraId") or "").strip()
            if not camera_id:
                continue
            preset = shot.get("preset")
            cleaned.append(
                {
                    "cameraId": camera_id,
                    "preset": int(preset) if preset not in (None, "", 0, "0") else None,
                }
            )
        self.shots = cleaned
        if self._index >= len(self.shots):
            self._index = 0

    def set_switch_handler(self, handler: SwitchFn) -> None:
        self._switch = handler

    def set_busy_checker(self, checker: BusyFn) -> None:
        self._busy = checker

    def set_speaker_hook(self, hook: SpeakerFn | None) -> None:
        """Future active-speaker detection can return a camera id to prefer."""
        self._speaker = hook

    def snapshot(self) -> dict[str, Any]:
        remaining = None
        if self.enabled and not self.paused and self._next_switch_at is not None:
            remaining = max(0, int(self._next_switch_at - time.monotonic()))
        status = "off"
        if self.enabled and self.paused:
            status = "paused"
        elif self.enabled:
            status = "on"
        return {
            "enabled": self.enabled,
            "paused": self.paused,
            "status": status,
            "minSeconds": self.min_seconds,
            "maxSeconds": self.max_seconds,
            "shots": list(self.shots),
            "remainingSeconds": remaining,
            "lastReason": self.last_reason,
        }

    async def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop(), name="auto-director")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    def enable(self) -> None:
        if len(self.shots) < 2:
            raise ValueError("Check at least two camera shots for the Auto Director cycle.")
        self.enabled = True
        self.paused = False
        self.last_reason = "enabled"
        self._arm()

    def disable(self) -> None:
        self.enabled = False
        self.paused = False
        self._next_switch_at = None
        self.last_reason = "disabled"

    def pause(self, reason: str = "manual-take") -> None:
        if self.enabled:
            self.paused = True
            self._next_switch_at = None
            self.last_reason = reason

    def resume(self) -> None:
        if self.enabled:
            self.paused = False
            self.last_reason = "resumed"
            self._arm()

    def note_manual_take(self) -> None:
        self.pause("manual-take")

    def _shot_seconds(self) -> float:
        if self.max_seconds <= self.min_seconds:
            return float(self.min_seconds)
        return float(self.rng.randint(self.min_seconds, self.max_seconds))

    def _arm(self) -> None:
        self._next_switch_at = time.monotonic() + self._shot_seconds()

    def _preferred_index(self) -> int | None:
        if not self._speaker:
            return None
        camera_id = self._speaker()
        if not camera_id:
            return None
        for index, shot in enumerate(self.shots):
            if shot["cameraId"] == camera_id:
                return index
        return None

    def next_shot(self) -> Shot | None:
        if len(self.shots) < 2:
            return None
        preferred = self._preferred_index()
        start = preferred if preferred is not None else (self._index + 1) % len(self.shots)
        for offset in range(len(self.shots)):
            index = (start + offset) % len(self.shots)
            shot = self.shots[index]
            if self._busy and self._busy(shot["cameraId"]):
                continue
            self._index = index
            return shot
        return None

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(0.25)
            if not self.enabled or self.paused or not self._switch:
                continue
            if len(self.shots) < 2:
                continue
            if self._next_switch_at is None:
                self._arm()
                continue
            if time.monotonic() < self._next_switch_at:
                continue
            shot = self.next_shot()
            if shot is None:
                self.last_reason = "waiting-for-camera"
                self._next_switch_at = time.monotonic() + 1.0
                continue
            try:
                taken = await self._switch(shot)
                self.last_reason = f"auto:{shot['cameraId']}" if taken else "skipped-moving"
            except Exception:
                self.last_reason = "auto-error"
            self._arm()

"""Safe auto-director: optional scene cycling that yields to the operator."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Awaitable, Callable

SwitchFn = Callable[[str], Awaitable[None]]


class AutoDirector:
    def __init__(self) -> None:
        self.enabled = False
        self.paused = False
        self.interval_seconds = 20
        self.scene_names: list[str] = []
        self._index = 0
        self._next_switch_at: float | None = None
        self._task: asyncio.Task | None = None
        self._switch: SwitchFn | None = None
        self.last_reason = "manual"

    def configure(self, interval_seconds: int, scene_names: list[str]) -> None:
        self.interval_seconds = max(5, min(120, int(interval_seconds)))
        self.scene_names = [name for name in scene_names if name]
        if self._index >= len(self.scene_names):
            self._index = 0

    def set_switch_handler(self, handler: SwitchFn) -> None:
        self._switch = handler

    def snapshot(self) -> dict[str, Any]:
        remaining = None
        if self.enabled and not self.paused and self._next_switch_at is not None:
            remaining = max(0, int(self._next_switch_at - time.monotonic()))
        return {
            "enabled": self.enabled,
            "paused": self.paused,
            "intervalSeconds": self.interval_seconds,
            "sceneNames": list(self.scene_names),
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
        if len(self.scene_names) < 2:
            raise ValueError(
                "Check at least two scenes in the Auto-Director list, then turn Auto-Switch on. Scene buttons still switch OBS."
            )
        self.enabled = True
        self.paused = False
        self.last_reason = "enabled"
        self._arm()

    def disable(self) -> None:
        self.enabled = False
        self.paused = False
        self._next_switch_at = None
        self.last_reason = "disabled"

    def pause(self, reason: str = "manual-scene") -> None:
        if self.enabled:
            self.paused = True
            self._next_switch_at = None
            self.last_reason = reason

    def resume(self) -> None:
        if self.enabled:
            self.paused = False
            self.last_reason = "resumed"
            self._arm()

    def note_manual_scene(self) -> None:
        """Operator took a scene: pause immediately, stay in Auto-Director."""
        self.pause("manual-scene")

    def _arm(self) -> None:
        self._next_switch_at = time.monotonic() + self.interval_seconds

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(0.25)
            if not self.enabled or self.paused or not self._switch:
                continue
            if len(self.scene_names) < 2:
                continue
            if self._next_switch_at is None:
                self._arm()
                continue
            if time.monotonic() < self._next_switch_at:
                continue
            self._index = (self._index + 1) % len(self.scene_names)
            scene = self.scene_names[self._index]
            try:
                await self._switch(scene)
                self.last_reason = f"auto:{scene}"
            except Exception:
                self.last_reason = "auto-error"
            self._arm()

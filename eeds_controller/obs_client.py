"""Async OBS WebSocket v5 client with reconnect."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable

import websockets
from websockets.exceptions import ConnectionClosed

from eeds_controller.obs_protocol import (
    OP_EVENT,
    OP_HELLO,
    OP_IDENTIFIED,
    OP_REQUEST_RESPONSE,
    build_identify,
    build_request,
    decode_message,
    encode_message,
)

logger = logging.getLogger("eeds.obs")

EventHandler = Callable[[str, dict[str, Any]], Awaitable[None] | None]


class ObsClient:
    def __init__(self) -> None:
        self.host = "127.0.0.1"
        self.port = 4455
        self.password = ""
        self.connected = False
        self.last_error: str | None = None
        self.obs_version: str | None = None
        self.websocket_version: str | None = None
        self._ws: Any = None
        self._pending: dict[str, asyncio.Future] = {}
        self._recv_task: asyncio.Task | None = None
        self._lock = asyncio.Lock()
        self._event_handler: EventHandler | None = None
        self._closing = False

    def configure(self, host: str, port: int, password: str) -> None:
        self.host = host
        self.port = int(port)
        self.password = password or ""

    def set_event_handler(self, handler: EventHandler) -> None:
        self._event_handler = handler

    @property
    def url(self) -> str:
        return f"ws://{self.host}:{self.port}"

    async def connect(self) -> None:
        async with self._lock:
            await self._disconnect_unlocked()
            self._closing = False
            self.last_error = None
            try:
                self._ws = await websockets.connect(
                    self.url,
                    open_timeout=4,
                    max_size=16 * 1024 * 1024,
                    ping_interval=20,
                    ping_timeout=20,
                )
                hello_raw = await asyncio.wait_for(self._ws.recv(), timeout=4)
                hello = decode_message(hello_raw)
                if hello["op"] != OP_HELLO:
                    raise ConnectionError("OBS did not send Hello")
                hello_data = hello["d"]
                self.obs_version = hello_data.get("obsStudioVersion")
                self.websocket_version = hello_data.get("obsWebSocketVersion")
                identify = build_identify(hello_data, self.password)
                await self._ws.send(encode_message(1, identify))
                identified_raw = await asyncio.wait_for(self._ws.recv(), timeout=4)
                identified = decode_message(identified_raw)
                if identified["op"] != OP_IDENTIFIED:
                    raise ConnectionError("OBS identification failed")
                self.connected = True
                self._recv_task = asyncio.create_task(self._recv_loop(), name="obs-recv")
                logger.info("Connected to OBS WebSocket at %s", self.url)
            except Exception as exc:  # noqa: BLE001
                self.connected = False
                self.last_error = _safe_error(exc)
                await self._disconnect_unlocked()
                raise

    async def disconnect(self) -> None:
        async with self._lock:
            self._closing = True
            await self._disconnect_unlocked()

    async def _disconnect_unlocked(self) -> None:
        self.connected = False
        if self._recv_task:
            self._recv_task.cancel()
            self._recv_task = None
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:  # noqa: BLE001
                pass
            self._ws = None
        for future in self._pending.values():
            if not future.done():
                future.set_exception(ConnectionError("OBS disconnected"))
        self._pending.clear()

    async def _recv_loop(self) -> None:
        try:
            assert self._ws is not None
            async for raw in self._ws:
                message = decode_message(raw)
                op = message["op"]
                data = message["d"]
                if op == OP_REQUEST_RESPONSE:
                    request_id = data.get("requestId")
                    future = self._pending.pop(request_id, None)
                    if future and not future.done():
                        future.set_result(data)
                elif op == OP_EVENT and self._event_handler:
                    result = self._event_handler(data.get("eventType", ""), data.get("eventData") or {})
                    if asyncio.iscoroutine(result):
                        await result
        except asyncio.CancelledError:
            raise
        except ConnectionClosed:
            self.connected = False
            self.last_error = "OBS connection closed"
        except Exception as exc:  # noqa: BLE001
            self.connected = False
            self.last_error = _safe_error(exc)
        finally:
            self.connected = False

    async def request(
        self,
        request_type: str,
        request_data: dict[str, Any] | None = None,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        if not self.connected or self._ws is None:
            raise ConnectionError("OBS is not connected")
        request_id, message = build_request(request_type, request_data)
        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()
        self._pending[request_id] = future
        await self._ws.send(encode_message(message["op"], message["d"]))
        try:
            response = await asyncio.wait_for(future, timeout=timeout)
        except Exception:
            self._pending.pop(request_id, None)
            raise
        status = response.get("requestStatus") or {}
        if not status.get("result", False):
            comment = status.get("comment") or f"OBS request {request_type} failed"
            raise RuntimeError(comment)
        return response.get("responseData") or {}


def _safe_error(exc: Exception) -> str:
    text = str(exc) or exc.__class__.__name__
    lowered = text.lower()
    if "password" in lowered or "auth" in lowered:
        return "OBS authentication failed"
    return text

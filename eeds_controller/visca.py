"""VISCA command builder and FoMaKo VISCA-over-IP transport."""

from __future__ import annotations

import asyncio
import socket
import struct
from typing import Iterable
from urllib.parse import quote

import httpx

VISCA_TERMINATOR = 0xFF
SONY_VISCA_PORT = 52381
IP_VISCA_TCP_PORT = 5678
IP_VISCA_UDP_PORT = 1259

PAYLOAD_COMMAND = 0x0100
PAYLOAD_INQUIRY = 0x0110

PAN_SPEED_MIN, PAN_SPEED_MAX = 1, 0x18
TILT_SPEED_MIN, TILT_SPEED_MAX = 1, 0x14
ZOOM_SPEED_MIN, ZOOM_SPEED_MAX = 0, 7

DIRECTIONS = {
    "up": (0x03, 0x01),
    "down": (0x03, 0x02),
    "left": (0x01, 0x03),
    "right": (0x02, 0x03),
    "upleft": (0x01, 0x01),
    "upright": (0x02, 0x01),
    "downleft": (0x01, 0x02),
    "downright": (0x02, 0x02),
    "stop": (0x03, 0x03),
}


def clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, int(value)))


def visca_address(camera_id: int = 1) -> int:
    camera_id = clamp(camera_id, 1, 7)
    return 0x80 | camera_id


def visca_packet(*payload: int, camera_id: int = 1) -> bytes:
    body = bytes([visca_address(camera_id), *payload, VISCA_TERMINATOR])
    return body


def pan_tilt(
    direction: str,
    pan_speed: int = 8,
    tilt_speed: int = 8,
    camera_id: int = 1,
) -> bytes:
    key = direction.lower().replace("-", "").replace("_", "")
    if key not in DIRECTIONS:
        raise ValueError(f"Unknown pan/tilt direction: {direction}")
    pan = clamp(pan_speed, PAN_SPEED_MIN, PAN_SPEED_MAX)
    tilt = clamp(tilt_speed, TILT_SPEED_MIN, TILT_SPEED_MAX)
    xx, yy = DIRECTIONS[key]
    return visca_packet(0x01, 0x06, 0x01, pan, tilt, xx, yy, camera_id=camera_id)


def zoom(action: str, speed: int = 4, camera_id: int = 1) -> bytes:
    action = action.lower()
    if action == "stop":
        code = 0x00
    elif action in {"in", "tele"}:
        code = 0x20 | clamp(speed, ZOOM_SPEED_MIN, ZOOM_SPEED_MAX)
    elif action in {"out", "wide"}:
        code = 0x30 | clamp(speed, ZOOM_SPEED_MIN, ZOOM_SPEED_MAX)
    else:
        raise ValueError(f"Unknown zoom action: {action}")
    return visca_packet(0x01, 0x04, 0x07, code, camera_id=camera_id)


def focus(action: str, speed: int = 4, camera_id: int = 1) -> bytes:
    action = action.lower()
    if action == "stop":
        return visca_packet(0x01, 0x04, 0x08, 0x00, camera_id=camera_id)
    if action == "auto":
        return visca_packet(0x01, 0x04, 0x38, 0x02, camera_id=camera_id)
    if action == "manual":
        return visca_packet(0x01, 0x04, 0x38, 0x03, camera_id=camera_id)
    nibble = clamp(speed, 0, 7)
    if action == "far":
        code = 0x20 | nibble
    elif action == "near":
        code = 0x30 | nibble
    else:
        raise ValueError(f"Unknown focus action: {action}")
    return visca_packet(0x01, 0x04, 0x08, code, camera_id=camera_id)


def preset(action: str, number: int, camera_id: int = 1) -> bytes:
    if not 1 <= int(number) <= 9:
        raise ValueError("Preset number must be between 1 and 9")
    action = action.lower()
    if action in {"save", "set"}:
        mode = 0x01
    elif action in {"recall", "call"}:
        mode = 0x02
    elif action in {"clear", "reset"}:
        mode = 0x00
    else:
        raise ValueError(f"Unknown preset action: {action}")
    return visca_packet(0x01, 0x04, 0x3F, mode, int(number), camera_id=camera_id)


def home(camera_id: int = 1) -> bytes:
    return visca_packet(0x01, 0x06, 0x04, camera_id=camera_id)


def wrap_sony_visca(payload: bytes, sequence: int = 1, inquiry: bool = False) -> bytes:
    """Sony VISCA-over-IP 8-byte header used on UDP 52381."""
    payload_type = PAYLOAD_INQUIRY if inquiry else PAYLOAD_COMMAND
    header = struct.pack("!HHI", payload_type, len(payload), sequence & 0xFFFFFFFF)
    return header + payload


def hex_payload(payload: bytes) -> str:
    return payload.hex()


class ViscaTransport:
    """Send VISCA to a FoMaKo camera: UDP 52381, then TCP 5678, then HTTP."""

    def __init__(self) -> None:
        self._sequence = 0
        self._lock = asyncio.Lock()

    def next_sequence(self) -> int:
        self._sequence = (self._sequence + 1) & 0xFFFFFFFF
        return self._sequence or 1

    async def send(
        self,
        host: str,
        payload: bytes,
        udp_port: int = SONY_VISCA_PORT,
        tcp_port: int = IP_VISCA_TCP_PORT,
        http_port: int = 80,
        framing: str = "sony",
    ) -> dict[str, str]:
        errors: list[str] = []
        framed = wrap_sony_visca(payload, self.next_sequence()) if framing != "raw" else payload

        try:
            await asyncio.to_thread(self._send_udp, host, udp_port, framed)
            return {"transport": "udp", "port": str(udp_port), "framing": framing}
        except OSError as exc:
            errors.append(f"udp:{exc}")

        try:
            await asyncio.to_thread(self._send_tcp, host, tcp_port, payload)
            return {"transport": "tcp", "port": str(tcp_port), "framing": "raw"}
        except OSError as exc:
            errors.append(f"tcp:{exc}")

        try:
            await self._send_http(host, http_port, payload)
            return {"transport": "http", "port": str(http_port), "framing": "hex"}
        except Exception as exc:  # noqa: BLE001 - fallback path reports the last error
            errors.append(f"http:{exc}")

        raise ConnectionError("; ".join(errors) or "VISCA send failed")

    @staticmethod
    def _send_udp(host: str, port: int, packet: bytes) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(1.5)
            sock.sendto(packet, (host, port))

    @staticmethod
    def _send_tcp(host: str, port: int, packet: bytes) -> None:
        with socket.create_connection((host, port), timeout=1.5) as sock:
            sock.sendall(packet)

    @staticmethod
    async def _send_http(host: str, port: int, payload: bytes) -> None:
        hex_cmd = quote(payload.hex())
        urls = [
            f"http://{host}:{port}/cgi-bin/ptzctrl.cgi?visca&{hex_cmd}",
            f"http://{host}:{port}/cgi-bin/param.cgi?visca&{hex_cmd}",
            f"http://{host}:{port}/visca?cmd={hex_cmd}",
        ]
        last_error: Exception | None = None
        async with httpx.AsyncClient(timeout=1.5) as client:
            for url in urls:
                try:
                    response = await client.get(url)
                    if response.status_code < 500:
                        return
                except Exception as exc:  # noqa: BLE001
                    last_error = exc
        raise ConnectionError(str(last_error) if last_error else "HTTP VISCA fallback failed")


def packet_hex(parts: Iterable[int]) -> str:
    return bytes(parts).hex()

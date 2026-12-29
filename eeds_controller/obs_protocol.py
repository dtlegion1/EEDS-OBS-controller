"""OBS WebSocket v5 framing and SHA-256 authentication helpers."""

from __future__ import annotations

import base64
import hashlib
import json
import uuid
from typing import Any

OP_HELLO = 0
OP_IDENTIFY = 1
OP_IDENTIFIED = 2
OP_REIDENTIFY = 3
OP_EVENT = 5
OP_REQUEST = 6
OP_REQUEST_RESPONSE = 7
OP_REQUEST_BATCH = 8
OP_REQUEST_BATCH_RESPONSE = 9

# Non-high-volume event categories used by the director UI.
EVENT_SUBSCRIPTION_ALL = 2047

RPC_VERSION = 1


def encode_message(op: int, data: dict[str, Any] | None = None) -> str:
    """Serialize an obs-websocket v5 message."""
    return json.dumps({"op": op, "d": data or {}}, separators=(",", ":"))


def decode_message(raw: str | bytes) -> dict[str, Any]:
    """Parse an obs-websocket v5 message and validate the envelope."""
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    payload = json.loads(raw)
    if not isinstance(payload, dict) or "op" not in payload or "d" not in payload:
        raise ValueError("Invalid obs-websocket message envelope")
    if not isinstance(payload["d"], dict):
        raise ValueError("obs-websocket message data must be an object")
    return payload


def build_auth_string(password: str, salt: str, challenge: str) -> str:
    """Create the Identify authentication string required by OBS WebSocket v5.

    secret = base64(sha256(password + salt))
    auth   = base64(sha256(secret + challenge))
    """
    secret = hashlib.sha256((password + salt).encode("utf-8")).digest()
    secret_b64 = base64.b64encode(secret).decode("ascii")
    auth = hashlib.sha256((secret_b64 + challenge).encode("utf-8")).digest()
    return base64.b64encode(auth).decode("ascii")


def build_identify(
    hello_data: dict[str, Any],
    password: str | None,
    event_subscriptions: int = EVENT_SUBSCRIPTION_ALL,
) -> dict[str, Any]:
    """Build the Identify payload from a Hello message."""
    identify: dict[str, Any] = {
        "rpcVersion": min(int(hello_data.get("rpcVersion") or RPC_VERSION), RPC_VERSION),
        "eventSubscriptions": event_subscriptions,
    }
    authentication = hello_data.get("authentication")
    if authentication:
        if not password:
            raise ValueError("OBS WebSocket requires a password")
        identify["authentication"] = build_auth_string(
            password,
            authentication["salt"],
            authentication["challenge"],
        )
    return identify


def build_request(
    request_type: str,
    request_data: dict[str, Any] | None = None,
    request_id: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Return (request_id, Request message dict)."""
    rid = request_id or str(uuid.uuid4())
    message = {
        "op": OP_REQUEST,
        "d": {
            "requestType": request_type,
            "requestId": rid,
        },
    }
    if request_data:
        message["d"]["requestData"] = request_data
    return rid, message

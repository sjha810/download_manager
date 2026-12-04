"""Official Chrome/Firefox Native Messaging framing and v1.0 protocol validation."""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass
from typing import Any, BinaryIO

from config.constants import MAX_NATIVE_MESSAGE_BYTES, PROTOCOL_VERSION
from domain.exceptions import NativeMessagingError

SUPPORTED_PROTOCOL_VERSIONS = frozenset({"1.0"})
ALLOWED_MESSAGE_TYPES = frozenset({
    "ping",
    "pair_request",
    "get_status",
    "add_download",
    "add_batch",
    "pause_download",
    "resume_download",
    "retry_transfer",
    "list_recent",
    "open_desktop",
    "probe_url",
    "set_speed_limit",
})


@dataclass(slots=True)
class NativeMessage:
    """Validated incoming native messaging request envelope."""

    version: str
    msg_type: str
    request_id: str
    browser_name: str
    auth_token: str | None
    payload: dict[str, Any]


def read_framed_message(stream: BinaryIO) -> dict[str, Any] | None:
    """Read a 4-byte length-prefixed JSON message from stdin. Returns None on EOF."""
    raw_len = stream.read(4)
    if not raw_len:
        return None
    if len(raw_len) < 4:
        raise NativeMessagingError("Truncated native message length header.")

    (msg_len,) = struct.unpack("=I", raw_len)
    if msg_len == 0:
        raise NativeMessagingError("Empty native message payload.")
    if msg_len > MAX_NATIVE_MESSAGE_BYTES:
        raise NativeMessagingError(
            f"Native message size {msg_len} exceeds max limit ({MAX_NATIVE_MESSAGE_BYTES})."
        )

    body = stream.read(msg_len)
    if len(body) < msg_len:
        raise NativeMessagingError("Truncated native message body.")

    try:
        decoded = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise NativeMessagingError(f"Invalid JSON in native message: {exc}") from exc

    if not isinstance(decoded, dict):
        raise NativeMessagingError("Native message root must be a JSON object.")
    return decoded


def write_framed_message(stream: BinaryIO, payload: dict[str, Any]) -> None:
    """Serialize and write a 4-byte length-prefixed JSON message to stdout."""
    encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    if len(encoded) > MAX_NATIVE_MESSAGE_BYTES:
        raise NativeMessagingError(
            f"Outgoing message ({len(encoded)} bytes) exceeds max native message limit."
        )
    stream.write(struct.pack("=I", len(encoded)))
    stream.write(encoded)
    stream.flush()


def validate_message_envelope(raw: dict[str, Any]) -> NativeMessage:
    """Strictly validate protocol version, message type, and envelope fields."""
    version = str(raw.get("version", PROTOCOL_VERSION))
    if version not in SUPPORTED_PROTOCOL_VERSIONS:
        raise NativeMessagingError(f"Unsupported protocol version '{version}'.")

    msg_type = raw.get("type")
    if not isinstance(msg_type, str) or msg_type not in ALLOWED_MESSAGE_TYPES:
        raise NativeMessagingError(f"Unsupported or disallowed message type '{msg_type}'.")

    request_id = str(raw.get("request_id") or "")[:64]
    browser_name = str(raw.get("browser_name") or "chrome").strip().lower()
    if browser_name not in {"chrome", "edge", "firefox", "brave", "chromium"}:
        raise NativeMessagingError(f"Unsupported browser identifier '{browser_name}'.")

    auth_token = raw.get("auth_token")
    if auth_token is not None and (not isinstance(auth_token, str) or len(auth_token) > 256):
        raise NativeMessagingError("Invalid auth_token format.")

    payload = raw.get("payload", {})
    if not isinstance(payload, dict):
        raise NativeMessagingError("Message payload must be a JSON object.")

    return NativeMessage(
        version=version,
        msg_type=msg_type,
        request_id=request_id,
        browser_name=browser_name,
        auth_token=auth_token,
        payload=payload,
    )


def build_response(
    *,
    request_id: str,
    ok: bool,
    msg_type: str,
    data: dict[str, Any] | None = None,
    error_code: str | None = None,
    error_message: str | None = None,
) -> dict[str, Any]:
    """Construct a standard versioned protocol response envelope."""
    resp: dict[str, Any] = {
        "version": PROTOCOL_VERSION,
        "request_id": request_id,
        "type": msg_type,
        "ok": ok,
        "data": data or {},
    }
    if not ok:
        resp["error"] = {
            "code": error_code or "error",
            "message": error_message or "Request failed.",
        }
    return resp

"""Secured 127.0.0.1 local IPC bridge for live Desktop <-> Native Host and optional fallback."""

from __future__ import annotations

import hmac
import json
import logging
import secrets
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from config.constants import DEFAULT_LOCAL_API_HOST, MAX_NATIVE_MESSAGE_BYTES
from domain.exceptions import NativeMessagingError
from modules.browser_integration.manager import BrowserIntegrationManager
from native_host.protocol import build_response, validate_message_envelope

logger = logging.getLogger(__name__)

_RATE_LIMIT_WINDOW_SEC = 10.0
_RATE_LIMIT_MAX_REQ = 60


class LocalBridgeServer:
    """Loopback-only HTTP JSON bridge protected by local secret and per-client rate limiting."""

    def __init__(
        self,
        browser_mgr: BrowserIntegrationManager,
        secret_file: Path,
        *,
        host: str = DEFAULT_LOCAL_API_HOST,
        port: int = 0,
        allow_extension_origins: bool = False,
    ) -> None:
        if host != "127.0.0.1":
            raise ValueError("LocalBridgeServer must bind strictly to 127.0.0.1.")
        self._browser_mgr = browser_mgr
        self._secret_file = secret_file
        self._secret_file.parent.mkdir(parents=True, exist_ok=True)
        self._bridge_secret = self._load_or_create_secret()
        self._allow_extension_origins = allow_extension_origins
        self._rate_lock = threading.Lock()
        self._req_timestamps: deque[float] = deque()

        outer = self

        class _BridgeHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def do_OPTIONS(self) -> None:
                origin = self.headers.get("Origin", "")
                if outer._is_allowed_origin(origin):
                    self.send_response(204)
                    self.send_header("Access-Control-Allow-Origin", origin)
                    self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
                    self.send_header(
                        "Access-Control-Allow-Headers", "Content-Type, X-FluxDM-Bridge"
                    )
                    self.end_headers()
                else:
                    self.send_response(403)
                    self.end_headers()

            def do_POST(self) -> None:
                if self.path != "/v1/message":
                    self.send_response(404)
                    self.end_headers()
                    return

                origin = self.headers.get("Origin")
                if origin is not None and not outer._is_allowed_origin(origin):
                    self._send_json(403, {"ok": False, "error": "Origin rejected"})
                    return

                if not outer._check_rate_limit():
                    self._send_json(429, {"ok": False, "error": "Rate limit exceeded"})
                    return

                try:
                    content_len = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    self._send_json(400, {"ok": False, "error": "Invalid Content-Length"})
                    return

                if content_len <= 0 or content_len > MAX_NATIVE_MESSAGE_BYTES:
                    self.close_connection = True
                    self._send_json(413, {"ok": False, "error": "Payload size out of bounds"})
                    return

                raw_body = self.rfile.read(content_len)
                try:
                    data = json.loads(raw_body.decode("utf-8"))
                    if not isinstance(data, dict):
                        raise NativeMessagingError("Body must be a JSON object.")
                except Exception as exc:
                    self._send_json(400, {"ok": False, "error": f"Malformed JSON: {exc}"})
                    return

                # Require either internal local bridge secret OR extension pairing auth
                provided_bridge = self.headers.get("X-FluxDM-Bridge", "")
                is_native_host = bool(
                    provided_bridge and hmac.compare_digest(provided_bridge, outer._bridge_secret)
                )
                if not is_native_host and not outer._allow_extension_origins:
                    self._send_json(403, {"ok": False, "error": "Local API fallback is disabled"})
                    return

                try:
                    msg = validate_message_envelope(data)
                    resp = outer._browser_mgr.handle_message(msg)
                    self._send_json(200, resp, origin=origin)
                except NativeMessagingError as exc:
                    self._send_json(
                        400,
                        build_response(
                            request_id=str(data.get("request_id", "")),
                            ok=False,
                            msg_type=str(data.get("type", "unknown")),
                            error_code="invalid_message",
                            error_message=str(exc),
                        ),
                        origin=origin,
                    )

            def _send_json(
                self, status: int, payload: dict[str, Any], *, origin: str | None = None
            ) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                if origin and outer._is_allowed_origin(origin):
                    self.send_header("Access-Control-Allow-Origin", origin)
                self.end_headers()
                self.wfile.write(body)

        self._server = ThreadingHTTPServer((host, port), _BridgeHandler)
        self._thread = threading.Thread(
            target=self._server.serve_forever, name="fluxdm-local-bridge", daemon=True
        )

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    def start(self) -> None:
        self._write_runtime_info()
        self._thread.start()
        logger.info("Local IPC bridge listening on 127.0.0.1:%s", self.port)

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2.0)
        self._secret_file.unlink(missing_ok=True)

    def _is_allowed_origin(self, origin: str) -> bool:
        if not origin:
            return True
        if not self._allow_extension_origins:
            return False
        return origin.startswith(("chrome-extension://", "moz-extension://"))

    def _check_rate_limit(self) -> bool:
        now = time.monotonic()
        with self._rate_lock:
            while self._req_timestamps and now - self._req_timestamps[0] > _RATE_LIMIT_WINDOW_SEC:
                self._req_timestamps.popleft()
            if len(self._req_timestamps) >= _RATE_LIMIT_MAX_REQ:
                return False
            self._req_timestamps.append(now)
            return True

    def _load_or_create_secret(self) -> str:
        return secrets.token_urlsafe(32)

    def _write_runtime_info(self) -> None:
        info = {"port": self.port, "secret": self._bridge_secret}
        self._secret_file.write_text(json.dumps(info), encoding="utf-8")

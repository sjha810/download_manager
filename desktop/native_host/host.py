"""Python Native Messaging Host entry point for browser extensions.

Strictly uses 4-byte length-prefixed JSON framing on stdin/stdout.
Never writes diagnostic logs to stdout (all diagnostics go to rotating log files).
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Any, BinaryIO

import httpx

from config.constants import get_default_base_dir
from domain.exceptions import NativeMessagingError
from infrastructure.logging_setup import configure_logging
from native_host.protocol import (
    build_response,
    read_framed_message,
    validate_message_envelope,
    write_framed_message,
)

logger = logging.getLogger("fluxdm.native_host")


def forward_to_desktop_bridge(
    raw_msg: dict[str, Any],
    *,
    bridge_info_file: Path,
    timeout: float = 5.0,
) -> dict[str, Any]:
    """Validate and forward a browser native message to the running Desktop IPC bridge."""
    msg = validate_message_envelope(raw_msg)
    if not bridge_info_file.exists():
        return build_response(
            request_id=msg.request_id,
            ok=(msg.msg_type == "ping"),
            msg_type=msg.msg_type,
            data={"app": "FluxDM", "app_running": False, "paired": False}
            if msg.msg_type == "ping"
            else {},
            error_code=None if msg.msg_type == "ping" else "app_not_running",
            error_message=None
            if msg.msg_type == "ping"
            else "FluxDM desktop application is not running.",
        )

    try:
        info = json.loads(bridge_info_file.read_text(encoding="utf-8"))
        port = int(info["port"])
        secret = str(info["secret"])
    except Exception as exc:
        logger.error("Corrupted desktop bridge info file: %s", exc)
        return build_response(
            request_id=msg.request_id,
            ok=False,
            msg_type=msg.msg_type,
            error_code="connection_error",
            error_message="Unable to read desktop IPC endpoint.",
        )

    url = f"http://127.0.0.1:{port}/v1/message"
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(
                url,
                json=raw_msg,
                headers={"X-FluxDM-Bridge": secret},
            )
            data = resp.json()
            if isinstance(data, dict):
                return data
    except httpx.ConnectError:
        return build_response(
            request_id=msg.request_id,
            ok=(msg.msg_type == "ping"),
            msg_type=msg.msg_type,
            data={"app": "FluxDM", "app_running": False, "paired": False}
            if msg.msg_type == "ping"
            else {},
            error_code=None if msg.msg_type == "ping" else "app_not_running",
            error_message=None
            if msg.msg_type == "ping"
            else "FluxDM desktop application is not running.",
        )
    except Exception as exc:
        logger.exception("Bridge forwarding failed: %s", exc)
        return build_response(
            request_id=msg.request_id,
            ok=False,
            msg_type=msg.msg_type,
            error_code="connection_error",
            error_message=f"Desktop communication error: {exc}",
        )

    return build_response(
        request_id=msg.request_id,
        ok=False,
        msg_type=msg.msg_type,
        error_code="connection_error",
        error_message="Unexpected response from desktop service.",
    )


def run_stdio_loop(
    stdin: BinaryIO | None = None,
    stdout: BinaryIO | None = None,
    *,
    bridge_info_file: Path | None = None,
) -> None:
    """Process framed Native Messaging requests sequentially until stdin closes."""
    in_stream = stdin or sys.stdin.buffer
    out_stream = stdout or sys.stdout.buffer
    info_path = bridge_info_file or (get_default_base_dir() / "ipc_bridge.json")

    while True:
        try:
            raw = read_framed_message(in_stream)
            if raw is None:
                break
            response = forward_to_desktop_bridge(raw, bridge_info_file=info_path)
            write_framed_message(out_stream, response)
        except NativeMessagingError as exc:
            logger.warning("Invalid native message: %s", exc)
            write_framed_message(
                out_stream,
                build_response(
                    request_id="",
                    ok=False,
                    msg_type="error",
                    error_code="invalid_message",
                    error_message=str(exc),
                ),
            )
        except Exception as exc:
            logger.exception("Unhandled native messaging host error: %s", exc)
            write_framed_message(
                out_stream,
                build_response(
                    request_id="",
                    ok=False,
                    msg_type="error",
                    error_code="host_error",
                    error_message="Internal native messaging host failure.",
                ),
            )


def main() -> None:
    base_dir = get_default_base_dir()
    configure_logging(base_dir / "logs", level="INFO", console=False)
    logger.info("FluxDM Native Messaging Host started.")
    run_stdio_loop(bridge_info_file=base_dir / "ipc_bridge.json")


if __name__ == "__main__":
    main()

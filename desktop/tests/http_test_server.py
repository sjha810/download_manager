"""Local HTTP test server for realistic download engine integration tests."""

from __future__ import annotations

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import unquote


class MockHttpState:
    """Mutable behavior knobs for the test HTTP server."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.etags: dict[str, str] = {}
        self.last_modified: dict[str, str] = {}
        self.no_range_paths: set[str] = set()
        self.unknown_size_paths: set[str] = set()
        self.bad_range_header_paths: set[str] = set()
        self.unicode_cd_paths: dict[str, str] = {}
        self.redirects: dict[str, str] = {}
        self.fail_first_n_gets: dict[str, int] = {}
        self.throttle_delay_per_chunk: float = 0.0
        self.drop_after_bytes: dict[str, int] = {}
        self.request_log: list[tuple[str, str, str | None]] = []
        self.lock = threading.Lock()


class _TestRequestHandler(BaseHTTPRequestHandler):
    state: MockHttpState  # attached dynamically per server subclass

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def do_HEAD(self) -> None:
        self._handle(send_body=False)

    def do_GET(self) -> None:
        self._handle(send_body=True)

    def _handle(self, *, send_body: bool) -> None:
        path = unquote(self.path.split("?", 1)[0])
        range_hdr = self.headers.get("Range")
        with self.state.lock:
            self.state.request_log.append((self.command, path, range_hdr))

            if path in self.state.redirects:
                target = self.state.redirects[path]
                self.send_response(302)
                self.send_header("Location", target)
                self.end_headers()
                return

            if send_body and self.state.fail_first_n_gets.get(path, 0) > 0:
                self.state.fail_first_n_gets[path] -= 1
                self.send_response(503)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            data = self.state.files.get(path)
            if data is None:
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            etag = self.state.etags.get(path)
            lm = self.state.last_modified.get(path)
            cd_name = self.state.unicode_cd_paths.get(path)
            no_range = path in self.state.no_range_paths
            unknown_size = path in self.state.unknown_size_paths
            bad_range = path in self.state.bad_range_header_paths
            drop_at = self.state.drop_after_bytes.pop(path, None) if send_body else None
            delay = self.state.throttle_delay_per_chunk

        total = len(data)
        if range_hdr and not no_range and not unknown_size and range_hdr.startswith("bytes="):
            spec = range_hdr[6:].strip()
            start_s, end_s = spec.split("-", 1)
            start = int(start_s) if start_s else 0
            end = int(end_s) if end_s else total - 1
            end = min(end, total - 1)
            chunk = data[start : end + 1]
            self.send_response(206)
            if bad_range:
                self.send_header("Content-Range", f"bytes {start + 99}-{end}/{total}")
            else:
                self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(len(chunk)))
            if etag:
                self.send_header("ETag", etag)
            if lm:
                self.send_header("Last-Modified", lm)
            if cd_name:
                self.send_header("Content-Disposition", cd_name)
            self.end_headers()
            if send_body:
                self._stream_bytes(chunk, delay=delay, drop_at=drop_at)
            return

        self.send_response(200)
        if not no_range and not unknown_size:
            self.send_header("Accept-Ranges", "bytes")
        if not unknown_size:
            self.send_header("Content-Length", str(total))
        if etag:
            self.send_header("ETag", etag)
        if lm:
            self.send_header("Last-Modified", lm)
        if cd_name:
            self.send_header("Content-Disposition", cd_name)
        self.send_header("Content-Type", "application/octet-stream")
        self.end_headers()
        if send_body:
            self._stream_bytes(data, delay=delay, drop_at=drop_at)

    def _stream_bytes(self, payload: bytes, *, delay: float, drop_at: int | None) -> None:
        step = 32 * 1024
        sent = 0
        for idx in range(0, len(payload), step):
            piece = payload[idx : idx + step]
            if drop_at is not None and sent + len(piece) > drop_at:
                remain = max(0, drop_at - sent)
                if remain > 0:
                    self.wfile.write(piece[:remain])
                    self.wfile.flush()
                self.connection.close()
                return
            self.wfile.write(piece)
            self.wfile.flush()
            sent += len(piece)
            if delay > 0:
                time.sleep(delay)


class LocalTestServer:
    """Context manager running ThreadingHTTPServer on 127.0.0.1 ephemeral port."""

    def __init__(self) -> None:
        self.state = MockHttpState()
        handler_cls = type(
            "BoundHandler",
            (_TestRequestHandler,),
            {"state": self.state},
        )
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host!r}".replace("'", "") + f":{port}"

    def __enter__(self) -> LocalTestServer:
        self._thread.start()
        return self

    def __exit__(self, *_args: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2.0)

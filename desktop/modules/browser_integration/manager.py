"""Browser extension pairing, credential hashing/verification, and transfer tracking."""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import threading
from datetime import UTC, datetime, timedelta
from typing import Any

from domain.entities import BrowserIntegrationEntity, BrowserTransferEntity
from domain.enums import ConnectionStatus, TransferStatus
from domain.exceptions import AuthenticationError, ValidationError
from infrastructure.database.repositories import BrowserIntegrationRepository
from infrastructure.security import filter_safe_headers, redact_url, validate_download_url
from native_host.protocol import NativeMessage, build_response
from services.download_service import DownloadService

logger = logging.getLogger(__name__)

_PBKDF2_ITERATIONS = 150_000
_PAIRING_TTL_MINUTES = 10


def _hash_token(token: str, salt_hex: str) -> str:
    salt = bytes.fromhex(salt_hex)
    digest = hashlib.pbkdf2_hmac("sha256", token.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    return digest.hex()


class BrowserIntegrationManager:
    """Manages browser extension pairing, token verification, revocation, and handoffs."""

    def __init__(
        self,
        repo: BrowserIntegrationRepository,
        download_service: DownloadService,
        *,
        on_open_desktop: object | None = None,
    ) -> None:
        self._repo = repo
        self._dl_service = download_service
        self._on_open_desktop = on_open_desktop
        self._lock = threading.Lock()
        self._active_pairing_code: str | None = None
        self._pairing_expires_at: datetime | None = None

    def generate_pairing_code(self) -> str:
        """Create a fresh time-limited pairing code for connecting a browser extension."""
        with self._lock:
            code = f"{secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}"
            self._active_pairing_code = code
            self._pairing_expires_at = datetime.now(UTC) + timedelta(minutes=_PAIRING_TTL_MINUTES)
            logger.info(
                "Generated new browser pairing code (expires in %s min).", _PAIRING_TTL_MINUTES
            )
            return code

    def get_active_pairing_code(self) -> str:
        with self._lock:
            now = datetime.now(UTC)
            if (
                self._active_pairing_code is None
                or self._pairing_expires_at is None
                or now >= self._pairing_expires_at
            ):
                self._active_pairing_code = (
                    f"{secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}"
                )
                self._pairing_expires_at = now + timedelta(minutes=_PAIRING_TTL_MINUTES)
            return self._active_pairing_code

    def pair_browser(
        self,
        *,
        browser_name: str,
        extension_id: str | None,
        pairing_code: str,
    ) -> tuple[BrowserIntegrationEntity, str]:
        """Validate pairing code and issue a fresh salted/hashed authentication token."""
        with self._lock:
            now = datetime.now(UTC)
            expected = self._active_pairing_code
            expires = self._pairing_expires_at
            if not expected or not expires or now >= expires:
                raise AuthenticationError("Pairing code expired. Generate a new code in FluxDM.")
            if not hmac.compare_digest(pairing_code.strip().upper(), expected):
                raise AuthenticationError("Invalid pairing code.")
            # Rotate pairing code after successful use
            self._active_pairing_code = None
            self._pairing_expires_at = None

        raw_token = secrets.token_urlsafe(32)
        salt_hex = secrets.token_hex(16)
        token_hash = _hash_token(raw_token, salt_hex)
        entity = self._repo.upsert_pairing(
            browser_name=browser_name,
            extension_id=extension_id,
            token_hash=token_hash,
            token_salt=salt_hex,
            status=ConnectionStatus.PAIRED,
        )
        logger.info("Paired browser '%s' (extension_id=%s)", browser_name, extension_id)
        return entity, raw_token

    def auto_pair_browser(
        self,
        *,
        browser_name: str,
        extension_id: str | None,
    ) -> tuple[BrowserIntegrationEntity, str]:
        """Automatically pair an authorized native-messaging extension unless revoked."""
        existing = self._repo.get_by_browser(browser_name)
        if existing is not None:
            ent, _, _ = existing
            if ent.connection_status == ConnectionStatus.REVOKED and not ent.enabled:
                raise AuthenticationError(
                    f"Browser '{browser_name}' access was revoked. Re-pair or regenerate."
                )

        raw_token = secrets.token_urlsafe(32)
        salt_hex = secrets.token_hex(16)
        token_hash = _hash_token(raw_token, salt_hex)
        entity = self._repo.upsert_pairing(
            browser_name=browser_name,
            extension_id=extension_id,
            token_hash=token_hash,
            token_salt=salt_hex,
            status=ConnectionStatus.PAIRED,
        )
        logger.info("Auto-paired browser '%s' (extension_id=%s)", browser_name, extension_id)
        return entity, raw_token

    def authenticate(self, browser_name: str, token: str | None) -> BrowserIntegrationEntity:
        """Verify extension auth token using constant-time PBKDF2 comparison."""
        if not token:
            raise AuthenticationError("Missing extension authentication token.")
        rec = self._repo.get_by_browser(browser_name)
        if rec is None:
            raise AuthenticationError(f"Browser '{browser_name}' is not paired.")
        entity, stored_hash, stored_salt = rec
        if not entity.enabled or entity.connection_status == ConnectionStatus.REVOKED:
            raise AuthenticationError(f"Browser '{browser_name}' access has been revoked.")
        if not stored_hash or not stored_salt:
            raise AuthenticationError(f"Browser '{browser_name}' has no active credentials.")

        candidate_hash = _hash_token(token, stored_salt)
        if not hmac.compare_digest(candidate_hash, stored_hash):
            raise AuthenticationError("Invalid browser extension credentials.")

        self._repo.update_connection(browser_name, status=ConnectionStatus.CONNECTED)
        entity.connection_status = ConnectionStatus.CONNECTED
        return entity

    def revoke_browser(self, browser_name: str) -> None:
        self._repo.update_connection(
            browser_name,
            status=ConnectionStatus.REVOKED,
            clear_token=True,
            enabled=False,
        )
        logger.info("Revoked browser integration credentials for '%s'", browser_name)

    def regenerate_credentials(self, browser_name: str) -> str:
        """Invalidate existing browser token and force re-pairing with a new code."""
        self.revoke_browser(browser_name)
        return self.generate_pairing_code()

    def list_integrations(self) -> list[BrowserIntegrationEntity]:
        return self._repo.list_all()

    def list_transfers(self, limit: int = 50) -> list[BrowserTransferEntity]:
        return self._repo.list_transfers(limit=limit)

    def handle_message(self, msg: NativeMessage) -> dict[str, Any]:
        """Process a validated NativeMessage against desktop services safely."""
        if msg.msg_type == "ping":
            paired = False
            if msg.auth_token:
                try:
                    self.authenticate(msg.browser_name, msg.auth_token)
                    paired = True
                except AuthenticationError:
                    paired = False
            return build_response(
                request_id=msg.request_id,
                ok=True,
                msg_type="ping",
                data={
                    "app": "FluxDM",
                    "app_running": True,
                    "paired": paired,
                    "auto_pair": bool(self._dl_service._settings.config.auto_pair_extensions),
                },
            )

        if msg.msg_type == "pair_request":
            ext_id = msg.payload.get("extension_id")
            if ext_id is not None:
                ext_id = str(ext_id)[:128]
            auto_req = bool(msg.payload.get("auto_pair"))
            if auto_req:
                if not self._dl_service._settings.config.auto_pair_extensions:
                    return build_response(
                        request_id=msg.request_id,
                        ok=False,
                        msg_type="pair_request",
                        error_code="pairing_failed",
                        error_message="Automatic extension pairing is disabled in FluxDM settings.",
                    )
                try:
                    entity, token = self.auto_pair_browser(
                        browser_name=msg.browser_name,
                        extension_id=ext_id,
                    )
                    return build_response(
                        request_id=msg.request_id,
                        ok=True,
                        msg_type="pair_request",
                        data={
                            "browser_name": entity.browser_name,
                            "auth_token": token,
                            "status": entity.connection_status.value,
                            "auto_paired": True,
                        },
                    )
                except AuthenticationError as exc:
                    return build_response(
                        request_id=msg.request_id,
                        ok=False,
                        msg_type="pair_request",
                        error_code="pairing_failed",
                        error_message=str(exc),
                    )
            code = str(msg.payload.get("pairing_code") or "")
            try:
                entity, token = self.pair_browser(
                    browser_name=msg.browser_name,
                    extension_id=ext_id,
                    pairing_code=code,
                )
                return build_response(
                    request_id=msg.request_id,
                    ok=True,
                    msg_type="pair_request",
                    data={
                        "browser_name": entity.browser_name,
                        "auth_token": token,
                        "status": entity.connection_status.value,
                    },
                )
            except AuthenticationError as exc:
                return build_response(
                    request_id=msg.request_id,
                    ok=False,
                    msg_type="pair_request",
                    error_code="pairing_failed",
                    error_message=str(exc),
                )

        # All other commands require an authenticated paired browser
        try:
            integration = self.authenticate(msg.browser_name, msg.auth_token)
        except AuthenticationError as exc:
            return build_response(
                request_id=msg.request_id,
                ok=False,
                msg_type=msg.msg_type,
                error_code="not_paired",
                error_message=str(exc),
            )

        assert integration.id is not None

        if msg.msg_type == "get_status":
            stats = self._dl_service.get_statistics()
            recent = self._dl_service.list_downloads()[:10]
            return build_response(
                request_id=msg.request_id,
                ok=True,
                msg_type="get_status",
                data={
                    "app_running": True,
                    "paired": True,
                    "global_bandwidth_limit_kbps": self._dl_service.global_bandwidth_limit_kbps,
                    "statistics": stats,
                    "recent": [
                        {
                            "id": d.id,
                            "filename": d.filename,
                            "status": d.status.value,
                            "progress": round(d.progress, 2),
                            "file_size": d.file_size,
                            "downloaded_size": d.downloaded_size,
                            "speed": d.speed,
                            "category": d.category_name,
                        }
                        for d in recent
                    ],
                },
            )

        if msg.msg_type == "add_download":
            return self._handle_add_download(msg, integration.id, msg.payload)

        if msg.msg_type == "add_batch":
            items = msg.payload.get("items")
            if not isinstance(items, list) or len(items) > 100:
                return build_response(
                    request_id=msg.request_id,
                    ok=False,
                    msg_type="add_batch",
                    error_code="invalid_payload",
                    error_message="add_batch requires a list of up to 100 items.",
                )
            results: list[dict[str, Any]] = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                res = self._handle_add_download(msg, integration.id, item)
                results.append(res)
            return build_response(
                request_id=msg.request_id,
                ok=True,
                msg_type="add_batch",
                data={
                    "accepted": sum(1 for r in results if r.get("ok")),
                    "rejected": sum(1 for r in results if not r.get("ok")),
                    "results": results,
                },
            )

        if msg.msg_type == "pause_download":
            dl_id = int(msg.payload.get("download_id", 0))
            ok = self._dl_service.pause(dl_id)
            return build_response(
                request_id=msg.request_id,
                ok=ok,
                msg_type="pause_download",
                data={"download_id": dl_id},
                error_code=None if ok else "not_pausable",
                error_message=None if ok else "Download cannot be paused in its current state.",
            )

        if msg.msg_type == "resume_download":
            dl_id = int(msg.payload.get("download_id", 0))
            ok = self._dl_service.resume(dl_id)
            return build_response(
                request_id=msg.request_id,
                ok=ok,
                msg_type="resume_download",
                data={"download_id": dl_id},
                error_code=None if ok else "not_resumable",
                error_message=None if ok else "Download cannot be resumed in its current state.",
            )

        if msg.msg_type == "retry_transfer":
            transfer_id = int(msg.payload.get("transfer_id", 0))
            tr = self._repo.get_transfer(transfer_id)
            if tr is None:
                return build_response(
                    request_id=msg.request_id,
                    ok=False,
                    msg_type="retry_transfer",
                    error_code="not_found",
                    error_message="Transfer record not found.",
                )
            return self._handle_add_download(
                msg,
                integration.id,
                {"url": tr.requested_url, "source_page": tr.source_page},
            )

        if msg.msg_type == "list_recent":
            limit = min(50, max(1, int(msg.payload.get("limit", 15))))
            transfers = self._repo.list_transfers(limit=limit)
            downloads = self._dl_service.list_downloads()[:limit]
            return build_response(
                request_id=msg.request_id,
                ok=True,
                msg_type="list_recent",
                data={
                    "downloads": [
                        {
                            "id": d.id,
                            "filename": d.filename,
                            "status": d.status.value,
                            "progress": round(d.progress, 2),
                            "file_size": d.file_size,
                            "downloaded_size": d.downloaded_size,
                            "speed": d.speed,
                            "category": d.category_name,
                        }
                        for d in downloads
                    ],
                    "transfers": [
                        {
                            "id": t.id,
                            "download_id": t.download_id,
                            "url": redact_url(t.requested_url),
                            "status": t.transfer_status.value,
                            "error_message": t.error_message,
                        }
                        for t in transfers
                    ],
                },
            )

        if msg.msg_type == "open_desktop":
            if callable(self._on_open_desktop):
                self._on_open_desktop()
            return build_response(
                request_id=msg.request_id,
                ok=True,
                msg_type="open_desktop",
                data={"opened": True},
            )

        if msg.msg_type == "probe_url":
            url = str(msg.payload.get("url") or "").strip()
            try:
                info = self._dl_service.probe_url(url)
                return build_response(
                    request_id=msg.request_id,
                    ok=True,
                    msg_type="probe_url",
                    data=info,
                )
            except Exception as exc:
                return build_response(
                    request_id=msg.request_id,
                    ok=False,
                    msg_type="probe_url",
                    error_code="probe_failed",
                    error_message=str(exc),
                )

        if msg.msg_type == "set_speed_limit":
            try:
                kbps = max(0, int(msg.payload.get("kbps", 0)))
                applied = self._dl_service.set_global_bandwidth_limit(kbps)
                return build_response(
                    request_id=msg.request_id,
                    ok=True,
                    msg_type="set_speed_limit",
                    data={"global_bandwidth_limit_kbps": applied},
                )
            except (TypeError, ValueError) as exc:
                return build_response(
                    request_id=msg.request_id,
                    ok=False,
                    msg_type="set_speed_limit",
                    error_code="invalid_payload",
                    error_message=str(exc),
                )

        return build_response(
            request_id=msg.request_id,
            ok=False,
            msg_type=msg.msg_type,
            error_code="unsupported",
            error_message=f"Unsupported action '{msg.msg_type}'.",
        )

    def _handle_add_download(
        self,
        msg: NativeMessage,
        integration_id: int,
        item: dict[str, Any],
    ) -> dict[str, Any]:
        raw_url = str(item.get("url") or "")
        source_page = item.get("source_page")
        source_page_str = str(source_page)[:2048] if source_page else None

        transfer = self._repo.record_transfer(
            browser_integration_id=integration_id,
            requested_url=raw_url[:4096],
            source_page=source_page_str,
            transfer_status=TransferStatus.PENDING,
        )
        assert transfer.id is not None

        try:
            allow_private = self._dl_service._settings.config.allow_private_network_urls
            validated_url = validate_download_url(raw_url, allow_private_network=allow_private)
            filename = item.get("filename")
            category = item.get("category")
            mime_type = item.get("mime_type")
            referer = item.get("referer") or source_page_str
            if referer:
                referer = validate_download_url(str(referer), allow_private_network=allow_private)
            safe_headers = filter_safe_headers(
                item.get("headers") if isinstance(item.get("headers"), dict) else None
            )

            dl = self._dl_service.add_download(
                validated_url,
                filename=str(filename) if filename else None,
                category_name=str(category) if category else None,
                mime_type=str(mime_type) if mime_type else None,
                referer=referer,
                extra_headers=safe_headers,
                start_immediately=True,
            )
            self._repo.update_transfer(
                transfer.id,
                transfer_status=TransferStatus.ACCEPTED,
                download_id=dl.id,
            )
            if (
                dl.id is not None
                and self._dl_service._settings.config.popup_on_download_start
                and callable(self._on_open_desktop)
            ):
                self._dl_service.mark_popup_shown(dl.id)
                self._on_open_desktop()
            return build_response(
                request_id=msg.request_id,
                ok=True,
                msg_type="add_download",
                data={
                    "transfer_id": transfer.id,
                    "download_id": dl.id,
                    "filename": dl.filename,
                    "status": dl.status.value,
                    "category": dl.category_name,
                },
            )
        except Exception as exc:
            logger.warning("Rejected browser download (%s): %s", redact_url(raw_url), exc)
            self._repo.update_transfer(
                transfer.id,
                transfer_status=TransferStatus.REJECTED
                if isinstance(exc, ValidationError)
                else TransferStatus.FAILED,
                error_message=str(exc),
            )
            return build_response(
                request_id=msg.request_id,
                ok=False,
                msg_type="add_download",
                error_code="download_rejected",
                error_message=str(exc),
                data={"transfer_id": transfer.id},
            )

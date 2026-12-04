"""Per-Domain Protected Site Logins Vault (IDM Site Logins parity)."""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import asdict, dataclass
from urllib.parse import urlparse

from infrastructure.database.repositories import SettingsRepository

_STORAGE_KEY = "site_logins_v1"
logger = logging.getLogger(__name__)


@dataclass(slots=True)
class SiteLoginEntry:
    """Stored HTTP Basic / FTP authentication entry scoped to a hostname."""

    host: str
    username: str
    password: str
    notes: str = ""


class SiteLoginsManager:
    """Manages domain credentials injected automatically for protected servers."""

    def __init__(self, settings_repo: SettingsRepository) -> None:
        self._repo = settings_repo
        self._lock = threading.Lock()
        self._entries: dict[str, SiteLoginEntry] = self._load()

    def _load(self) -> dict[str, SiteLoginEntry]:
        raw = self._repo.get_all().get(_STORAGE_KEY)
        if not raw:
            return {}
        try:
            items = json.loads(raw)
        except Exception:
            return {}
        loaded: dict[str, SiteLoginEntry] = {}
        if isinstance(items, list):
            for entry in items:
                if not isinstance(entry, dict):
                    continue
                try:
                    host = str(entry.get("host") or "").strip().lower()
                    user = str(entry.get("username") or "")
                    pw = str(entry.get("password") or "")
                    if host and user:
                        loaded[host] = SiteLoginEntry(
                            host=host,
                            username=user,
                            password=pw,
                            notes=str(entry.get("notes") or ""),
                        )
                except Exception as exc:
                    logger.debug("Skipping malformed SiteLogin entry: %s", exc)
        return loaded

    def _save_locked(self) -> None:
        payload = json.dumps([asdict(v) for v in self._entries.values()], indent=2)
        self._repo.set_many({_STORAGE_KEY: payload})

    def list_entries(self) -> list[SiteLoginEntry]:
        with self._lock:
            return [SiteLoginEntry(**asdict(v)) for v in self._entries.values()]

    def upsert(self, host: str, username: str, password: str, *, notes: str = "") -> SiteLoginEntry:
        norm = urlparse(host).hostname if "://" in host else host
        clean_host = (norm or host).strip().lower()
        if not clean_host or not username.strip():
            raise ValueError("Host and username are required for Site Logins.")
        item = SiteLoginEntry(
            host=clean_host,
            username=username.strip(),
            password=password,
            notes=notes.strip(),
        )
        with self._lock:
            self._entries[clean_host] = item
            self._save_locked()
            return SiteLoginEntry(**asdict(item))

    def remove(self, host: str) -> bool:
        clean = host.strip().lower()
        with self._lock:
            if clean in self._entries:
                del self._entries[clean]
                self._save_locked()
                return True
            return False

    def get_for_url(self, url: str) -> tuple[str, str] | None:
        host = (urlparse(url).hostname or "").strip().lower()
        if not host:
            return None
        with self._lock:
            exact = self._entries.get(host)
            if exact is not None:
                return exact.username, exact.password
            for stored_host, entry in self._entries.items():
                if host.endswith(f".{stored_host}"):
                    return entry.username, entry.password
        return None

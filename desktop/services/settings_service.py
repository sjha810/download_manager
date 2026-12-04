"""Application settings persistence, validation, and Windows startup integration."""

from __future__ import annotations

import contextlib
import json
import logging
import platform
from pathlib import Path
from typing import Any

from config.settings_schema import AppConfig
from infrastructure.database.repositories import SettingsRepository
from infrastructure.logging_setup import configure_logging

logger = logging.getLogger(__name__)


class SettingsService:
    """Loads, validates, persists, and resets AppConfig."""

    def __init__(self, repo: SettingsRepository, *, base_dir: Path | None = None) -> None:
        self._repo = repo
        self._base_dir = base_dir
        self._config = self._load_config()

    @property
    def config(self) -> AppConfig:
        return self._config

    def _load_config(self) -> AppConfig:
        raw_map = self._repo.get_all()
        parsed: dict[str, Any] = {}
        for k, v in raw_map.items():
            try:
                parsed[k] = json.loads(v)
            except json.JSONDecodeError:
                parsed[k] = v
        cfg = AppConfig.from_dict(parsed)
        if self._base_dir is not None and not raw_map:
            cfg.default_download_dir = str(self._base_dir / "downloads")
            cfg.temp_dir = str(self._base_dir / "temp")
            cfg.backup_dir = str(self._base_dir / "backups")
            cfg.logs_dir = str(self._base_dir / "logs")
        return cfg

    def save(self, new_config: AppConfig) -> AppConfig:
        """Persist updated configuration and apply runtime logging level."""
        self._config = new_config
        serialized = {k: json.dumps(v) for k, v in new_config.to_dict().items()}
        self._repo.set_many(serialized)
        configure_logging(Path(new_config.logs_dir), level=new_config.log_level)
        return self._config

    def update(self, **changes: Any) -> AppConfig:
        data = self._config.to_dict()
        for key, value in changes.items():
            if key in data:
                data[key] = value
        updated = AppConfig.from_dict(data)
        return self.save(updated)

    def reset_defaults(self) -> AppConfig:
        self._repo.clear_all()
        self._config = self._load_config()
        return self.save(self._config)

    @staticmethod
    def configure_windows_startup(enabled: bool, command_line: str) -> bool:
        """Register or remove FluxDM from HKCU Run startup key on Windows."""
        if platform.system() != "Windows":
            return False
        try:
            import winreg

            key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
                if enabled:
                    winreg.SetValueEx(key, "FluxDM", 0, winreg.REG_SZ, command_line)
                else:
                    with contextlib.suppress(FileNotFoundError):
                        winreg.DeleteValue(key, "FluxDM")
            return True
        except Exception:
            logger.exception("Failed to update Windows startup registry entry")
            return False

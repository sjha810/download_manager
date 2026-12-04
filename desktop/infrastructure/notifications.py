"""Desktop notification dispatcher (Windows toast / UI callback)."""

from __future__ import annotations

import logging
import platform
import subprocess
import threading
from collections.abc import Callable

logger = logging.getLogger(__name__)


class NotificationService:
    """Dispatches non-blocking user notifications respecting user preferences."""

    def __init__(self, ui_callback: Callable[[str, str], None] | None = None) -> None:
        self._ui_callback = ui_callback
        self._enabled = True

    def set_ui_callback(self, callback: Callable[[str, str], None] | None) -> None:
        self._ui_callback = callback

    def notify(self, title: str, message: str) -> None:
        if not self._enabled:
            return
        if self._ui_callback is not None:
            try:
                self._ui_callback(title, message)
            except Exception:
                logger.exception("UI notification callback error")

        if platform.system() == "Windows":
            threading.Thread(
                target=self._send_windows_balloon,
                args=(title, message),
                daemon=True,
                name="fluxdm-notify",
            ).start()

    @staticmethod
    def _send_windows_balloon(title: str, message: str) -> None:
        # Safe static PowerShell snippet reading title/msg via env vars (no shell injection)
        script = (
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$n = New-Object System.Windows.Forms.NotifyIcon; "
            "$n.Icon = [System.Drawing.SystemIcons]::Information; "
            "$n.Visible = $true; "
            "$n.ShowBalloonTip(4000, $env:FLUXDM_TITLE, $env:FLUXDM_MSG, "
            "[System.Windows.Forms.ToolTipIcon]::Info); "
            "Start-Sleep -Milliseconds 150; "
            "$n.Dispose()"
        )
        try:
            import os

            env = dict(os.environ)
            env["FLUXDM_TITLE"] = title[:120]
            env["FLUXDM_MSG"] = message[:250]
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
                creationflags=creation_flags,
            )
        except Exception:
            # Never crash on desktop notification failure
            logger.debug("Windows balloon notification skipped", exc_info=True)

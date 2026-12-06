"""Application composition root wiring DB, services, IPC bridge, and Tkinter GUI."""

from __future__ import annotations

import logging
import platform
import sys
import time
from pathlib import Path

import ttkbootstrap as tb

from config.constants import DEFAULT_DB_FILENAME, get_default_base_dir
from infrastructure.database.repositories import BrowserIntegrationRepository, SettingsRepository
from infrastructure.database.session import DatabaseManager
from infrastructure.logging_setup import configure_logging
from modules.browser_integration.local_api import LocalBridgeServer
from modules.browser_integration.manager import BrowserIntegrationManager
from native_host.installer.registry import auto_register_installed_browsers
from services.download_service import DownloadService
from services.settings_service import SettingsService
from ui.windows.main_window import MainWindow

logger = logging.getLogger(__name__)


def _resolve_migrations_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        bundled = Path(sys._MEIPASS) / "migrations"  # type: ignore[attr-defined]
        if bundled.exists():
            return bundled
    return Path(__file__).resolve().parents[1] / "migrations"


def run_application(*, base_dir: Path | None = None, headless: bool = False) -> int:
    """Initialize all FluxDM layers and run either the desktop GUI or headless IPC server."""
    app_dir = base_dir or get_default_base_dir()
    app_dir.mkdir(parents=True, exist_ok=True)
    configure_logging(app_dir / "logs", level="INFO", console=headless)
    logger.info(
        "Starting FluxDM desktop application (base_dir=%s, headless=%s)", app_dir, headless
    )

    try:
        db = DatabaseManager(app_dir / DEFAULT_DB_FILENAME)
        db.initialize(migrations_dir=_resolve_migrations_dir())

        settings_service = SettingsService(SettingsRepository(db), base_dir=app_dir)
        configure_logging(
            Path(settings_service.config.logs_dir),
            level=settings_service.config.log_level,
            console=headless,
        )

        download_service = DownloadService(db, settings_service)
        window_holder: list[MainWindow] = []

        def _bring_to_front() -> None:
            if window_holder:
                window_holder[0].root.after(0, window_holder[0].show_window)

        browser_mgr = BrowserIntegrationManager(
            BrowserIntegrationRepository(db),
            download_service,
            on_open_desktop=_bring_to_front,
        )

        bridge = LocalBridgeServer(
            browser_mgr,
            app_dir / "ipc_bridge.json",
            allow_extension_origins=settings_service.config.enable_local_api_fallback,
        )
        bridge.start()
        if (
            base_dir is None
            and not headless
            and platform.system() == "Windows"
            and settings_service.config.auto_pair_extensions
        ):
            try:
                updated_browsers = auto_register_installed_browsers(app_dir / "native_hosts")
                if updated_browsers:
                    logger.info(
                        "Auto-registered native messaging host for: %s",
                        ", ".join(updated_browsers),
                    )
            except Exception as exc:
                logger.debug("Auto-registration of native host skipped: %s", exc)
        download_service.start_background_services()
    except Exception:
        logger.exception("Fatal error during FluxDM initialization")
        raise

    def _shutdown() -> None:
        logger.info("Shutting down FluxDM desktop application...")
        bridge.stop()
        download_service.stop_background_services()
        db.close()

    if headless:
        logger.info("FluxDM headless server running on 127.0.0.1:%s", bridge.port)
        try:
            while True:
                time.sleep(1.0)
        except KeyboardInterrupt:
            pass
        finally:
            _shutdown()
        return 0

    root = tb.Window(
        themename="flatly" if settings_service.config.theme_mode == "light" else "darkly"
    )
    if settings_service.config.start_minimized:
        root.withdraw()
    else:
        root.deiconify()
        root.state("normal")
        root.lift()

    try:
        main_win = MainWindow(
            root,
            db=db,
            settings_service=settings_service,
            download_service=download_service,
            browser_manager=browser_mgr,
            bridge_port=bridge.port,
            on_shutdown=_shutdown,
            enable_tray=True,
        )
        window_holder.append(main_win)
        if not settings_service.config.start_minimized:
            root.after(100, main_win.show_window)
        logger.info("Entering Tkinter mainloop.")
        root.mainloop()
    except Exception:
        logger.exception("Fatal error in FluxDM UI")
        _shutdown()
        raise
    return 0

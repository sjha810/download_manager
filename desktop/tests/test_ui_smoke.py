"""Tkinter UI smoke test verifying MainWindow, responsive search/category, and shutdown."""

from __future__ import annotations

import time
from pathlib import Path

import ttkbootstrap as tb

from domain.enums import DownloadStatus
from infrastructure.database.repositories import BrowserIntegrationRepository, SettingsRepository
from infrastructure.database.session import DatabaseManager
from modules.browser_integration.manager import BrowserIntegrationManager
from services.download_service import DownloadService
from services.settings_service import SettingsService
from ui.windows.main_window import MainWindow


def test_main_window_renders_and_updates_without_blocking(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "ui_test.db")
    db.initialize(migrations_dir=Path(__file__).resolve().parents[1] / "migrations")
    settings = SettingsService(SettingsRepository(db), base_dir=tmp_path)
    settings.update(
        minimize_to_tray=False,
        notify_on_complete=False,
        notify_on_fail=False,
        allow_private_network_urls=True,
    )

    dl_svc = DownloadService(db, settings)
    br_mgr = BrowserIntegrationManager(BrowserIntegrationRepository(db), dl_svc)

    # Seed two downloads in different categories
    dl_svc.add_download("https://example.com/report.pdf", start_immediately=False)
    dl_svc.add_download("https://example.com/archive.zip", start_immediately=False)

    root = tb.Window(themename="darkly")
    root.withdraw()
    win = MainWindow(
        root,
        db=db,
        settings_service=settings,
        download_service=dl_svc,
        browser_manager=br_mgr,
        bridge_port=None,
        enable_tray=False,
    )
    win.refresh_downloads()
    assert len(win.table.tree.get_children("")) == 2

    # Category filter test
    win._category_filter_var.set("Documents")
    win._on_category_filter_change()
    assert len(win.table.tree.get_children("")) == 1

    # Reset filters & search filter test
    win._reset_all_filters()
    assert len(win.table.tree.get_children("")) == 2
    win._search_var.set("archive")
    win._flush_search_refresh()
    assert len(win.table.tree.get_children("")) == 1
    win._clear_search()
    assert len(win.table.tree.get_children("")) == 2

    # Responsive layout check (narrow/compact/wide sidebar, toolbar wrap, stats, filter, status bar)
    assert not hasattr(win, "_reset_filters_btn")
    assert not any(key == "menu" for key, _btn in win._toolbar_icon_btns)
    assert len(win._filter_bar.winfo_children()) == 7
    assert win._icons.size >= 22
    sample_icon = win._icons.get("all")
    assert sample_icon is not None and sample_icon.width() >= 22 and sample_icon.height() >= 22
    win._apply_sidebar_mode("compact")
    assert win.sidebar.mode == "compact"
    win._apply_sidebar_mode("hidden")
    assert win.sidebar.mode == "hidden"
    assert not win.sidebar.winfo_manager()
    win._apply_sidebar_mode("full")
    assert win.sidebar.mode == "full"
    assert bool(win.sidebar.winfo_manager())

    win._layout_toolbar(460)
    win._layout_stats_cards(cols=1)
    win._layout_stats_cards(cols=2)
    win._layout_filter_bar(stacked=True)
    win._layout_status_bar(stacked=True)
    win._layout_stats_cards(cols=4)
    win._layout_toolbar(1200)
    win._layout_filter_bar(stacked=False)
    win._layout_status_bar(stacked=False)
    win._layout_stats_cards(cols=7)
    win.speed_graph.redraw()
    root.update_idletasks()
    assert "Glass.Combobox.downarrow" in root.style.element_names()
    layout_children = root.style.layout("TCombobox")[0][1]["children"]
    assert ("Glass.Combobox.downarrow", {"side": "right", "sticky": ""}) in layout_children

    win._theme_mgr._animate_combobox_arrow(win._cat_combo, opening=True)
    deadline = time.monotonic() + 0.25
    while win._theme_mgr._combo_anim_step != 4 and time.monotonic() < deadline:
        root.update()
        time.sleep(0.01)
    assert win._theme_mgr._combo_anim_step == 4
    assert "alternate" in win._cat_combo.state()

    win._theme_mgr._animate_combobox_arrow(win._cat_combo, opening=False)
    deadline = time.monotonic() + 0.25
    while win._theme_mgr._combo_anim_step != 0 and time.monotonic() < deadline:
        root.update()
        time.sleep(0.01)
    assert win._theme_mgr._combo_anim_step == 0
    assert "alternate" not in win._cat_combo.state()

    win.toggle_theme()
    root.update_idletasks()
    assert "Glass.Combobox.downarrow" in root.style.element_names()
    layout_children_light = root.style.layout("TCombobox")[0][1]["children"]
    assert (
        "Glass.Combobox.downarrow",
        {"side": "right", "sticky": ""},
    ) in layout_children_light
    win._speed_limit_var.set("1 MB/s")
    win._on_speed_preset_change()
    assert settings.config.global_bandwidth_limit_kbps == 1024

    win.toggle_inspector()
    assert win._inspector_visible is True
    win.table.tree.selection_set(win.table.tree.get_children("")[0])
    win._sync_inspector_selection()
    assert "Status:" in win.inspector._meta_var.get()
    win.toggle_inspector()
    assert win._inspector_visible is False

    win.toggle_clipboard_watch()
    assert win._clip_watch_enabled is True
    win.toggle_clipboard_watch()
    assert win._clip_watch_enabled is False

    win.toggle_theme()
    root.update_idletasks()
    assert win.stat_total.value_lbl.cget("text") == "2"

    # Soft delete (Move to Trash) & Restore from Trash via toolbar actions
    first_iid = win.table.tree.get_children("")[0]
    first_id = int(first_iid)
    win.table.tree.selection_set(first_iid)
    win.trash_selected()
    trashed = dl_svc.get_download(first_id)
    assert trashed is not None and trashed.status == DownloadStatus.TRASHED
    win._on_filter_selected("trash")
    assert "Restore" in win._trash_btn.cget("text")
    win.table.tree.selection_set(win.table.tree.get_children("")[0])
    win.restore_selected()
    restored = dl_svc.get_download(first_id)
    assert restored is not None and restored.status != DownloadStatus.TRASHED
    win._on_filter_selected("all")
    assert "Trash" in win._trash_btn.cget("text")

    # Verify popup_window event invokes show_window cleanly
    from services.download_service import UiEvent

    show_calls = 0
    orig_show = win.show_window

    def _spy_show() -> None:
        nonlocal show_calls
        show_calls += 1
        orig_show()

    win.show_window = _spy_show  # type: ignore[method-assign]
    dl_svc._push_ui_event(UiEvent(kind="status", payload="popup_window"))
    win._drain_ui_events()
    assert show_calls == 1

    win.quit_app()
    dl_svc.stop_background_services()
    db.close()


def test_advanced_service_features(tmp_path: Path) -> None:
    import hashlib

    db = DatabaseManager(tmp_path / "adv_test.db")
    db.initialize(migrations_dir=Path(__file__).resolve().parents[1] / "migrations")
    settings = SettingsService(SettingsRepository(db), base_dir=tmp_path)
    settings.update(
        minimize_to_tray=False,
        notify_on_complete=False,
        notify_on_fail=False,
        allow_private_network_urls=True,
    )
    dl_svc = DownloadService(db, settings)

    # URL extraction & batch download creation
    urls = dl_svc.extract_urls_from_text(
        "Links:\nhttps://example.com/a.zip, and https://example.com/b.pdf)\nhttps://example.com/a.zip"
    )
    assert urls == ["https://example.com/a.zip", "https://example.com/b.pdf"]
    added, errors = dl_svc.add_batch_downloads(
        [*urls, "gopher://invalid.example.com/bad"], start_immediately=False
    )
    assert len(added) == 2
    assert len(errors) == 1

    # Global bandwidth limiter persistence
    assert dl_svc.set_global_bandwidth_limit(2048) == 2048
    assert settings.config.global_bandwidth_limit_kbps == 2048

    # Streaming SHA-256 & MD5 checksum verifier
    first = added[0]
    assert first.id is not None
    payload = b"fluxdm-checksum-integrity-payload" * 128
    Path(first.save_path).parent.mkdir(parents=True, exist_ok=True)
    Path(first.save_path).write_bytes(payload)
    expected_sha = hashlib.sha256(payload).hexdigest()
    expected_md5 = hashlib.md5(payload, usedforsecurity=False).hexdigest()

    res_sha = dl_svc.verify_download_checksum(first.id, f"sha256:{expected_sha}")
    assert res_sha["matched"] is True and res_sha["algorithm"] == "sha256"

    res_md5 = dl_svc.verify_download_checksum(first.id, expected_md5)
    assert res_md5["matched"] is True and res_md5["algorithm"] == "md5"

    res_bad = dl_svc.verify_download_checksum(first.id, "0" * 64)
    assert res_bad["matched"] is False

    # Per-download bandwidth cap & Retry All Failed
    assert dl_svc.set_download_bandwidth_limit(first.id, 512) == 512
    updated_dl = dl_svc.get_download(first.id)
    assert updated_dl is not None and updated_dl.bandwidth_limit_kbps == 512
    dl_svc._dl_repo.update_fields(first.id, status=DownloadStatus.COMPLETED, progress=100.0)

    # Safe ZIP extraction & Zip-Slip rejection
    import zipfile

    zip_path = Path(first.save_path)
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("docs/readme.txt", "hello fluxdm")
    extracted = dl_svc.extract_archive(first.id)
    assert (extracted / "docs" / "readme.txt").read_text(encoding="utf-8") == "hello fluxdm"

    evil_zip_dl = dl_svc.add_download("https://example.com/evil.zip", start_immediately=False)
    assert evil_zip_dl.id is not None
    with zipfile.ZipFile(Path(evil_zip_dl.save_path), "w") as zf:
        zf.writestr("../../outside.txt", "pwn")
    dl_svc._dl_repo.update_fields(evil_zip_dl.id, status=DownloadStatus.COMPLETED, progress=100.0)
    import pytest

    from domain.exceptions import ValidationError

    with pytest.raises(ValidationError, match="Unsafe path traversal"):
        dl_svc.extract_archive(evil_zip_dl.id)

    # Site Link Grabber webpage scanning
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class _HtmlHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            body = (
                b"<html><body>"
                b'<a href="/files/installer.exe">exe</a>'
                b'<video src="https://cdn.example.org/demo.mp4"></video>'
                b"</body></html>"
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _fmt: str, *_args: object) -> None:
            return

    httpd = HTTPServer(("127.0.0.1", 0), _HtmlHandler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        links = dl_svc.scan_webpage_links(f"http://127.0.0.1:{httpd.server_port}/")
        assert len(links) == 2
        assert links[0]["filename"] == "installer.exe"
        assert links[1]["category"] == "Videos"
    finally:
        httpd.shutdown()
        httpd.server_close()

    # Retry all failed
    second = added[1]
    assert second.id is not None
    dl_svc._dl_repo.update_fields(second.id, status=DownloadStatus.FAILED)
    assert dl_svc.retry_all_failed() == 1

    dl_svc.stop_background_services()
    db.close()


def test_popup_on_download_start_triggers_window_raise(tmp_path: Path) -> None:
    import base64

    from native_host.protocol import NativeMessage

    db = DatabaseManager(tmp_path / "popup_test.db")
    db.initialize(migrations_dir=Path(__file__).resolve().parents[1] / "migrations")
    settings = SettingsService(SettingsRepository(db), base_dir=tmp_path)
    settings.update(
        minimize_to_tray=False,
        notify_on_complete=False,
        notify_on_fail=False,
        allow_private_network_urls=True,
        popup_on_download_start=True,
    )
    dl_svc = DownloadService(db, settings)
    opened_calls = 0

    def _on_open() -> None:
        nonlocal opened_calls
        opened_calls += 1

    browser_mgr = BrowserIntegrationManager(
        BrowserIntegrationRepository(db), dl_svc, on_open_desktop=_on_open
    )
    code = browser_mgr.get_active_pairing_code()
    _, token = browser_mgr.pair_browser(
        browser_name="chrome", extension_id="ext-popup-test", pairing_code=code
    )
    data_b64 = base64.b64encode(b"auto-popup-payload").decode("ascii")

    resp = browser_mgr.handle_message(
        NativeMessage(
            version="1.0",
            msg_type="add_download",
            request_id="req-pop-1",
            browser_name="chrome",
            auth_token=token,
            payload={"url": f"data:text/plain;base64,{data_b64}", "filename": "pop.txt"},
        )
    )
    assert resp["ok"] is True
    assert opened_calls == 1

    # Respects disabling popup_on_download_start
    settings.update(popup_on_download_start=False)
    resp2 = browser_mgr.handle_message(
        NativeMessage(
            version="1.0",
            msg_type="add_download",
            request_id="req-pop-2",
            browser_name="chrome",
            auth_token=token,
            payload={"url": f"data:text/plain;base64,{data_b64}", "filename": "pop2.txt"},
        )
    )
    assert resp2["ok"] is True
    assert opened_calls == 1

    dl_svc.stop_background_services()
    db.close()

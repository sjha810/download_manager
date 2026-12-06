"""Main FluxDM Desktop Application Window."""

from __future__ import annotations

import contextlib
import ctypes
import gc
import logging
import platform
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Any

import ttkbootstrap as tb
from PIL import Image

from config.constants import APP_DISPLAY_NAME, APP_VERSION
from domain.entities import DownloadEntity, ProgressSnapshot
from domain.enums import DownloadStatus
from infrastructure.database.session import DatabaseManager
from modules.browser_integration.manager import BrowserIntegrationManager
from services.download_service import DownloadService
from services.settings_service import SettingsService
from ui.dialogs.add_download_dialog import AddDownloadDialog
from ui.dialogs.autopilot_dialog import AutoPilotDialog
from ui.dialogs.drop_target_window import DropTargetWindow
from ui.dialogs.flight_recorder_dialog import FlightRecorderDialog
from ui.dialogs.link_grabber_dialog import LinkGrabberDialog
from ui.dialogs.remote_zip_dialog import RemoteZipXRayDialog
from ui.dialogs.site_logins_dialog import SiteLoginsDialog
from ui.formatting import format_bytes, format_speed
from ui.themes.icons import IconPack
from ui.themes.theme_manager import ThemeManager
from ui.views.browser_integration_view import BrowserIntegrationDialog
from ui.views.queues_scheduler_view import CategoriesDialog, QueuesSchedulerDialog
from ui.views.settings_view import SettingsDialog
from ui.views.sidebar import SidebarMode, SidebarNav
from ui.widgets.download_table import DownloadTable
from ui.widgets.inspector_panel import InspectorPanel
from ui.widgets.speed_graph import SpeedGraph
from ui.widgets.stat_card import StatCard

logger = logging.getLogger(__name__)


_SPEED_PRESETS: tuple[tuple[str, int], ...] = (
    ("Unlimited", 0),
    ("10 MB/s", 10240),
    ("5 MB/s", 5120),
    ("1 MB/s", 1024),
    ("512 KB/s", 512),
    ("256 KB/s", 256),
)


class MainWindow:
    """Tkinter/ttkbootstrap main dashboard window with thread-safe event polling."""

    def __init__(
        self,
        root: tb.Window,
        *,
        db: DatabaseManager,
        settings_service: SettingsService,
        download_service: DownloadService,
        browser_manager: BrowserIntegrationManager,
        bridge_port: int | None = None,
        on_shutdown: object | None = None,
        enable_tray: bool = True,
    ) -> None:
        self.root = root
        self._db = db
        self._settings = settings_service
        self._svc = download_service
        self._browser_mgr = browser_manager
        self._bridge_port = bridge_port
        self._on_shutdown = on_shutdown

        cfg = self._settings.config
        self.root.title(f"{APP_DISPLAY_NAME} v{APP_VERSION}")
        screen_w = max(640, self.root.winfo_screenwidth())
        screen_h = max(480, self.root.winfo_screenheight())
        init_w = min(1220, max(480, screen_w - 40))
        init_h = min(760, max(500, screen_h - 60))
        self.root.geometry(f"{init_w}x{init_h}")
        self.root.minsize(420, 460)
        self._apply_window_icon()

        self._theme_mgr = ThemeManager(
            self.root.style,
            theme_mode=cfg.theme_mode,
            font_scale=cfg.font_scale,
            glass_effect=cfg.glass_effect,
            window_opacity=cfg.window_opacity,
        )
        pal = self._theme_mgr.palette
        self._icons = IconPack(
            pal.text, pal.accent, pal.on_accent, size=self._compute_icon_size(cfg.font_scale)
        )
        self._theme_mgr.apply_window_glass(self.root)

        self._current_filter = "all"
        self._category_filter_id: int | None = None
        self._search_var = tk.StringVar()
        self._category_filter_var = tk.StringVar(value="All Categories")
        self._speed_limit_var = tk.StringVar(
            value=self._speed_label_for_kbps(cfg.global_bandwidth_limit_kbps)
        )
        self._status_text_var = tk.StringVar(value="Ready")
        self._activity_var = tk.StringVar(value="No active transfers")
        self._live_snapshots: dict[int, ProgressSnapshot] = {}
        self._cached_rows: dict[int, DownloadEntity] = {}
        self._search_after_id: str | None = None
        self._stats_cols: int = 0
        self._filter_stacked: bool | None = None
        self._toolbar_width: int = 0
        self._status_stacked: bool | None = None
        self._last_root_tier: SidebarMode | None = None
        self._sidebar_user_mode: SidebarMode | None = None
        self._compact_content_pad: bool | None = None
        self._inspector_visible: bool = False
        self._clip_watch_enabled: bool = False
        self._last_clipboard_url: str = ""
        self._pending_clip_url: str = ""
        self._clip_url_var = tk.StringVar(value="")
        self._tray_icon: Any = None
        self._closed = False
        self._drop_window: DropTargetWindow | None = None

        self._build_layout()
        self._bind_shortcuts()

        self.root.protocol("WM_DELETE_WINDOW", self._on_window_close)
        if enable_tray:
            self._init_tray()

        self.refresh_downloads()
        self._schedule_ui_tick()
        self.root.after(1500, self._trim_working_set)

    @staticmethod
    def _trim_working_set() -> None:
        gc.collect()
        if platform.system() == "Windows":
            with contextlib.suppress(Exception):
                from ctypes import wintypes

                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel32.GetCurrentProcess.restype = wintypes.HANDLE
                kernel32.SetProcessWorkingSetSize.argtypes = [
                    wintypes.HANDLE,
                    ctypes.c_size_t,
                    ctypes.c_size_t,
                ]
                kernel32.SetProcessWorkingSetSize.restype = wintypes.BOOL
                max_sz = ctypes.c_size_t(-1).value
                kernel32.SetProcessWorkingSetSize(
                    kernel32.GetCurrentProcess(), max_sz, max_sz
                )

    def _compute_icon_size(self, font_scale: float) -> int:
        dpi_factor = 1.0
        with contextlib.suppress(tk.TclError):
            dpi_factor = max(1.0, float(self.root.winfo_fpixels("1i")) / 96.0)
        return max(22, min(36, int(round(22 * font_scale * dpi_factor))))

    def _apply_window_icon(self) -> None:
        assets_dir = Path(__file__).resolve().parents[1] / "assets"
        ico_path = assets_dir / "fluxdm.ico"
        png_path = assets_dir / "fluxdm.png"
        try:
            if ico_path.exists():
                self.root.iconbitmap(default=str(ico_path))
            elif png_path.exists():
                img = tk.PhotoImage(file=str(png_path))
                self.root.iconphoto(True, img)
        except Exception:
            logger.debug("Could not attach window icon", exc_info=True)

    def _build_layout(self) -> None:
        # Top Responsive Glass Toolbar
        self._toolbar = ttk.Frame(self.root, padding=(10, 8), style="GlassPanel.TFrame")
        self._toolbar.pack(fill="x", side="top")

        self._toolbar_icon_btns: list[tuple[str, ttk.Button]] = []
        self._toolbar_left_btns: list[ttk.Button] = []
        self._toolbar_right_btns: list[ttk.Button] = []

        def _tbtn(
            icon_key: str, text: str, cmd: Any, *, primary: bool = False, right: bool = False
        ) -> ttk.Button:
            btn_text = f" {text}" if text else ""
            btn = ttk.Button(
                self._toolbar,
                text=btn_text,
                command=cmd,
                style="GlassPrimary.TButton" if primary else "GlassTool.TButton",
                compound="left" if text else "image",
            )
            img = self._icons.get(icon_key)
            if img is not None:
                btn.configure(image=img)
            self._toolbar_icon_btns.append((icon_key, btn))
            if right:
                self._toolbar_right_btns.append(btn)
            else:
                self._toolbar_left_btns.append(btn)
            return btn

        _tbtn("add", "Add URL", self.open_add_dialog, primary=True)
        _tbtn("video", "Video / HLS", lambda: self.open_add_dialog(video_mode=True))
        _tbtn("grab", "Site Grabber", self.open_link_grabber)
        _tbtn("xray", "X-Ray ZIP", self.open_zip_xray)
        _tbtn("paste", "Paste", self.paste_url_download)
        _tbtn("resume", "Resume", self.resume_selected)
        _tbtn("pause", "Pause", self.pause_selected)
        _tbtn("pause", "Pause All", self._pause_all)
        _tbtn("resume", "Resume All", self._resume_all)
        _tbtn("retry", "Retry Failed", self._retry_failed)
        self._trash_btn = _tbtn("trash", "Move to Trash", self.trash_selected)
        _tbtn("delete", "Delete", self.delete_selected)
        _tbtn("import", "Import", self._import_list)
        _tbtn("export", "Export", self._export_list)
        self._clip_watch_btn = _tbtn("clipboard", "Clip Watch", self.toggle_clipboard_watch)
        self._inspector_btn = _tbtn("inspector", "Inspector", self.toggle_inspector)
        _tbtn("grab", "Drop Box", self.toggle_drop_box)

        _tbtn("settings", "Settings", self.open_settings, right=True)
        _tbtn("theme", "Theme", self.toggle_theme, right=True)

        self._toolbar.bind("<Configure>", self._relayout_toolbar)
        self._layout_toolbar(1200)

        ttk.Separator(self.root, orient="horizontal").pack(fill="x")

        # Main Split Area: Responsive Sidebar + Content
        self._body = ttk.Frame(self.root, style="GlassBackdrop.TFrame")
        self._body.pack(fill="both", expand=True)

        pal = self._theme_mgr.palette
        self.sidebar = SidebarNav(
            self._body,
            icons=self._icons,
            palette=pal,
            on_select_filter=self._on_filter_selected,
            on_open_queues=self.open_queues_scheduler,
            on_open_categories=self.open_categories,
            on_open_browser_integration=self.open_browser_integration,
            on_open_settings=self.open_settings,
            on_open_autopilot=self.open_autopilot,
            on_open_site_logins=self.open_site_logins,
            on_toggle_mode=self.toggle_sidebar,
        )
        self.sidebar.pack(side="left", fill="y")
        self._sidebar_sep = ttk.Separator(self._body, orient="vertical")
        self._sidebar_sep.pack(side="left", fill="y")

        self._content = ttk.Frame(self._body, padding=12, style="GlassBackdrop.TFrame")
        self._content.pack(side="left", fill="both", expand=True)
        content = self._content
        self.root.bind("<Configure>", self._on_root_configure)

        # Stats Row (7 frosted glass cards in responsive grid)
        self._stats_row = ttk.Frame(content, style="GlassBackdrop.TFrame")
        self._stats_row.pack(fill="x", pady=(0, 10))
        self.stat_total = StatCard(
            self._stats_row, "Total", "0", accent_role="accent", palette=pal
        )
        self.stat_active = StatCard(
            self._stats_row, "Active", "0", accent_role="success", palette=pal
        )
        self.stat_queued = StatCard(
            self._stats_row, "Queued", "0", accent_role="warning", palette=pal
        )
        self.stat_completed = StatCard(
            self._stats_row, "Completed", "0", accent_role="success", palette=pal
        )
        self.stat_failed = StatCard(
            self._stats_row, "Failed", "0", accent_role="danger", palette=pal
        )
        self.stat_speed = StatCard(
            self._stats_row, "Current Speed", "0 B/s", accent_role="accent", palette=pal
        )
        self.stat_data = StatCard(
            self._stats_row, "Downloaded Data", "0 B", accent_role="accent", palette=pal
        )
        self._stat_cards = (
            self.stat_total,
            self.stat_active,
            self.stat_queued,
            self.stat_completed,
            self.stat_failed,
            self.stat_speed,
            self.stat_data,
        )
        self._stats_row.bind("<Configure>", self._relayout_stats_cards)
        self._layout_stats_cards(cols=7)

        # Activity + Speed Graph
        graph_box = ttk.LabelFrame(
            content,
            text="Live Transfer Activity & Throughput",
            padding=8,
            style="Glass.TLabelframe",
        )
        graph_box.pack(fill="x", pady=(0, 10))
        ttk.Label(
            graph_box, textvariable=self._activity_var, style="GlassMuted.TLabel"
        ).pack(anchor="w", padx=4, pady=(0, 6))
        self.speed_graph = SpeedGraph(graph_box, height=92, palette=pal)
        self.speed_graph.pack(fill="x")

        # Responsive Search & Category Filter Bar
        self._filter_bar = ttk.Frame(content, padding=(10, 8), style="GlassPanel.TFrame")
        self._filter_bar.pack(fill="x", pady=(0, 8))

        self._search_lbl = ttk.Label(
            self._filter_bar, text="Search:", style="GlassMuted.TLabel"
        )
        self._search_entry = ttk.Entry(self._filter_bar, textvariable=self._search_var)
        self._search_var.trace_add("write", lambda *_a: self._schedule_search_refresh())
        self._search_entry.bind("<Escape>", lambda _e: self._clear_search())

        self._clear_search_btn = ttk.Button(
            self._filter_bar,
            text="Clear",
            command=self._clear_search,
            style="GlassTool.TButton",
        )

        self._cat_lbl = ttk.Label(
            self._filter_bar, text="Category:", style="GlassMuted.TLabel"
        )
        self._cat_combo = ttk.Combobox(
            self._filter_bar,
            textvariable=self._category_filter_var,
            state="readonly",
            width=18,
        )
        self._cat_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_category_filter_change())
        self._theme_mgr.bind_combobox_animation(self._cat_combo)
        self._reload_category_combo()

        self._speed_lbl = ttk.Label(
            self._filter_bar, text="Speed Limit:", style="GlassMuted.TLabel"
        )
        self._speed_combo = ttk.Combobox(
            self._filter_bar,
            textvariable=self._speed_limit_var,
            values=[label for label, _ in _SPEED_PRESETS],
            state="readonly",
            width=12,
        )
        self._speed_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_speed_preset_change())
        self._theme_mgr.bind_combobox_animation(self._speed_combo)

        self._filter_bar.bind("<Configure>", self._relayout_filter_bar)
        self._layout_filter_bar(stacked=False)

        # Non-intrusive Clipboard Monitor Banner (hidden until Clip Watch spots a URL)
        self._clip_banner = ttk.Frame(content, padding=(10, 6), style="GlassToast.TFrame")
        ttk.Label(
            self._clip_banner, textvariable=self._clip_url_var, style="GlassToast.TLabel"
        ).pack(side="left", fill="x", expand=True, padx=(0, 8))
        ttk.Button(
            self._clip_banner,
            text="Dismiss",
            command=self._dismiss_clip_banner,
            style="GlassTool.TButton",
        ).pack(side="right", padx=(4, 0))
        ttk.Button(
            self._clip_banner,
            text="Inspect & Add",
            command=self._open_clip_banner_dialog,
            style="GlassTool.TButton",
        ).pack(side="right", padx=2)
        ttk.Button(
            self._clip_banner,
            text="Quick Start",
            command=self._quick_start_clip_url,
            style="GlassPrimary.TButton",
        ).pack(side="right", padx=2)

        # Download Table
        self.table = DownloadTable(
            content,
            visible_columns=self._settings.config.visible_columns,
            on_selection_change=self._on_table_selection,
            on_double_click=self._on_table_double_click,
            context_menu_builder=self._build_context_menu,
        )
        self.table.apply_palette(pal)
        self.table.pack(fill="both", expand=True)

        # Collapsible Modern Inspector Panel (hidden until toggled)
        self.inspector = InspectorPanel(
            content,
            self._svc,
            palette=pal,
            on_open_file=lambda dl_id: self._safe_action(self._svc.open_file, dl_id),
            on_open_folder=lambda dl_id: self._safe_action(
                self._svc.open_containing_folder, dl_id
            ),
            on_close=self.toggle_inspector,
        )

        # Status Bar (responsive single-row or stacked)
        ttk.Separator(self.root, orient="horizontal").pack(fill="x")
        self._status_bar = ttk.Frame(self.root, padding=(12, 6), style="GlassPanel.TFrame")
        self._status_bar.pack(fill="x", side="bottom")
        self._status_left_lbl = ttk.Label(
            self._status_bar, textvariable=self._status_text_var, style="GlassStatus.TLabel"
        )
        bridge_txt = (
            f"Browser IPC: 127.0.0.1:{self._bridge_port}"
            if self._bridge_port
            else "Browser IPC: Offline"
        )
        self._status_right_lbl = ttk.Label(
            self._status_bar, text=bridge_txt, style="GlassStatus.TLabel"
        )
        self._status_bar.bind("<Configure>", self._relayout_status_bar)
        self._layout_status_bar(stacked=False)

    def _bind_shortcuts(self) -> None:
        self.root.bind("<Control-n>", lambda _e: self.open_add_dialog())
        self.root.bind("<Control-f>", lambda _e: self._focus_search())
        self.root.bind("<Control-a>", lambda _e: self._select_all_shortcut())
        self.root.bind("<Delete>", lambda _e: self._delete_shortcut(permanent=False))
        self.root.bind("<Shift-Delete>", lambda _e: self._delete_shortcut(permanent=True))

    def _focus_search(self) -> None:
        self._search_entry.focus_set()
        self._search_entry.select_range(0, tk.END)

    def _select_all_shortcut(self) -> None:
        if self.root.focus_get() != self._search_entry:
            self.table.select_all()

    def _delete_shortcut(self, *, permanent: bool = False) -> None:
        if self.root.focus_get() != self._search_entry:
            if permanent or self._current_filter == "trash":
                self.delete_selected()
            else:
                self.trash_selected()

    def _relayout_toolbar(self, event: tk.Event[Any]) -> None:
        if abs(event.width - self._toolbar_width) >= 12:
            self._layout_toolbar(event.width)

    def _layout_toolbar(self, avail_width: int) -> None:
        self._toolbar_width = avail_width
        all_btns = self._toolbar_left_btns + self._toolbar_right_btns
        for btn in all_btns:
            btn.grid_forget()

        usable_w = max(260, avail_width - 24)
        right_w = sum(max(72, b.winfo_reqwidth()) + 4 for b in self._toolbar_right_btns)
        left_w = sum(max(36, b.winfo_reqwidth()) + 4 for b in self._toolbar_left_btns)

        for c in range(len(all_btns) + 1):
            self._toolbar.columnconfigure(c, weight=0)

        if left_w + right_w + 16 <= usable_w:
            col = 0
            for btn in self._toolbar_left_btns:
                btn.grid(row=0, column=col, sticky="w", padx=2, pady=2)
                col += 1
            self._toolbar.columnconfigure(col, weight=1)
            col += 1
            for btn in self._toolbar_right_btns:
                btn.grid(row=0, column=col, sticky="e", padx=2, pady=2)
                col += 1
            return

        row = 0
        col = 0
        cur_x = 0
        for btn in all_btns:
            bw = max(36, btn.winfo_reqwidth()) + 4
            if col > 0 and cur_x + bw > usable_w:
                row += 1
                col = 0
                cur_x = 0
            btn.grid(row=row, column=col, sticky="w", padx=2, pady=2)
            cur_x += bw
            col += 1

    def _on_root_configure(self, event: tk.Event[Any]) -> None:
        if event.widget is not self.root:
            return
        tier: SidebarMode = "full" if event.width >= 960 else "compact"

        if tier != self._last_root_tier:
            self._last_root_tier = tier
            self._sidebar_user_mode = None
            self._apply_sidebar_mode(tier)

        compact_pad = event.width < 600
        if compact_pad != self._compact_content_pad:
            self._compact_content_pad = compact_pad
            self._content.configure(padding=6 if compact_pad else 12)

    def toggle_sidebar(self) -> None:
        """Toggle sidebar visibility/compactness cleanly for the current viewport."""
        cur = self.sidebar.mode
        tier = self._last_root_tier or "full"
        if tier == "hidden":
            next_mode: SidebarMode = "compact" if cur == "hidden" else "hidden"
        else:
            next_mode = "compact" if cur == "full" else "full"
        self._sidebar_user_mode = next_mode
        self._apply_sidebar_mode(next_mode)

    def _apply_sidebar_mode(self, mode: SidebarMode) -> None:
        self.sidebar.set_mode(mode)
        if mode == "hidden":
            self._sidebar_sep.pack_forget()
            self.sidebar.pack_forget()
        else:
            if not self.sidebar.winfo_manager():
                self.sidebar.pack(side="left", fill="y", before=self._content)
            if not self._sidebar_sep.winfo_manager():
                self._sidebar_sep.pack(side="left", fill="y", before=self._content)

    def _relayout_status_bar(self, event: tk.Event[Any]) -> None:
        stacked = event.width < 520
        if stacked != self._status_stacked:
            self._layout_status_bar(stacked=stacked)

    def _layout_status_bar(self, *, stacked: bool) -> None:
        self._status_stacked = stacked
        self._status_left_lbl.grid_forget()
        self._status_right_lbl.grid_forget()
        self._status_bar.columnconfigure(0, weight=1)
        if stacked:
            self._status_bar.columnconfigure(1, weight=0)
            self._status_left_lbl.grid(row=0, column=0, sticky="w")
            self._status_right_lbl.grid(row=1, column=0, sticky="w", pady=(2, 0))
        else:
            self._status_bar.columnconfigure(1, weight=0)
            self._status_left_lbl.grid(row=0, column=0, sticky="w")
            self._status_right_lbl.grid(row=0, column=1, sticky="e")

    def _relayout_stats_cards(self, event: tk.Event[Any]) -> None:
        if event.width >= 860:
            cols = 7
        elif event.width >= 520:
            cols = 4
        elif event.width >= 320:
            cols = 2
        else:
            cols = 1
        if cols != self._stats_cols:
            self._layout_stats_cards(cols=cols)

    def _layout_stats_cards(self, *, cols: int) -> None:
        self._stats_cols = cols
        for c in range(7):
            self._stats_row.columnconfigure(
                c, weight=1 if c < cols else 0, uniform="stat" if c < cols else ""
            )
        for idx, card in enumerate(self._stat_cards):
            card.grid_forget()
            r, c = divmod(idx, cols)
            card.grid(row=r, column=c, sticky="nsew", padx=4, pady=3)

    def _relayout_filter_bar(self, event: tk.Event[Any]) -> None:
        stacked = event.width < 620
        if stacked != self._filter_stacked:
            self._layout_filter_bar(stacked=stacked)

    def _layout_filter_bar(self, *, stacked: bool) -> None:
        self._filter_stacked = stacked
        for w in (
            self._search_lbl,
            self._search_entry,
            self._clear_search_btn,
            self._cat_lbl,
            self._cat_combo,
            self._speed_lbl,
            self._speed_combo,
        ):
            w.grid_forget()

        for c in range(7):
            self._filter_bar.columnconfigure(c, weight=0)

        self._filter_bar.columnconfigure(1, weight=1)
        if stacked:
            self._search_lbl.grid(row=0, column=0, sticky="w", padx=(0, 6), pady=(0, 6))
            self._search_entry.grid(row=0, column=1, sticky="ew", padx=(0, 6), pady=(0, 6))
            self._clear_search_btn.grid(row=0, column=2, sticky="e", pady=(0, 6))
            self._cat_lbl.grid(row=1, column=0, sticky="w", padx=(0, 6), pady=(0, 6))
            self._cat_combo.grid(row=1, column=1, columnspan=2, sticky="ew", pady=(0, 6))
            self._speed_lbl.grid(row=2, column=0, sticky="w", padx=(0, 6))
            self._speed_combo.grid(row=2, column=1, columnspan=2, sticky="ew")
        else:
            self._search_lbl.grid(row=0, column=0, sticky="w", padx=(0, 6))
            self._search_entry.grid(row=0, column=1, sticky="ew", padx=(0, 6))
            self._clear_search_btn.grid(row=0, column=2, sticky="w", padx=(0, 12))
            self._cat_lbl.grid(row=0, column=3, sticky="w", padx=(0, 6))
            self._cat_combo.grid(row=0, column=4, sticky="e", padx=(0, 12))
            self._speed_lbl.grid(row=0, column=5, sticky="w", padx=(0, 6))
            self._speed_combo.grid(row=0, column=6, sticky="e")

    def _schedule_search_refresh(self) -> None:
        if self._search_after_id is not None:
            self.root.after_cancel(self._search_after_id)
        self._search_after_id = self.root.after(120, self._flush_search_refresh)

    def _flush_search_refresh(self) -> None:
        self._search_after_id = None
        self.refresh_downloads()

    def _clear_search(self) -> None:
        if self._search_var.get():
            self._search_var.set("")
            self.refresh_downloads()

    def _reset_all_filters(self) -> None:
        self._search_var.set("")
        self._category_filter_var.set("All Categories")
        self._category_filter_id = None
        self.refresh_downloads()

    def _reload_category_combo(self) -> None:
        names = ["All Categories"] + [c.name for c in self._svc.list_categories()]
        self._cat_combo["values"] = names
        if self._category_filter_var.get() not in names:
            self._category_filter_var.set("All Categories")
            self._category_filter_id = None

    def _on_category_filter_change(self) -> None:
        self._cat_combo.selection_clear()
        selected = self._category_filter_var.get()
        self._category_filter_id = None
        if selected != "All Categories":
            for cat in self._svc.list_categories():
                if cat.name == selected:
                    self._category_filter_id = cat.id
                    break
        self.refresh_downloads()

    def _on_filter_selected(self, filter_key: str) -> None:
        self._current_filter = filter_key
        if filter_key == "trash":
            self._trash_btn.configure(
                text=" Restore",
                image=self._icons.get("resume") or "",
                command=self.restore_selected,
            )
        else:
            self._trash_btn.configure(
                text=" Move to Trash",
                image=self._icons.get("trash") or "",
                command=self.trash_selected,
            )
        self.refresh_downloads()

    def refresh_downloads(self) -> None:
        status_map: dict[str, DownloadStatus] = {
            "downloading": DownloadStatus.DOWNLOADING,
            "queued": DownloadStatus.QUEUED,
            "completed": DownloadStatus.COMPLETED,
            "paused": DownloadStatus.PAUSED,
            "failed": DownloadStatus.FAILED,
            "scheduled": DownloadStatus.SCHEDULED,
            "trash": DownloadStatus.TRASHED,
        }
        status_filter = status_map.get(self._current_filter)
        video_only = self._current_filter == "video"
        include_trashed = self._current_filter == "trash"

        rows = self._svc.list_downloads(
            status_filter=status_filter,
            search_query=self._search_var.get() or None,
            category_id=self._category_filter_id,
            video_only=video_only,
            include_trashed=include_trashed,
        )

        # Merge freshest live progress snapshot values and prune terminal ones
        active_ids: set[int] = set()
        merged: list[DownloadEntity] = []
        for dl in rows:
            if dl.id is not None and dl.id in self._live_snapshots:
                snap = self._live_snapshots[dl.id]
                if snap.status in (
                    DownloadStatus.DOWNLOADING,
                    DownloadStatus.PROBING,
                    DownloadStatus.RETRYING,
                    DownloadStatus.MERGING,
                ):
                    active_ids.add(dl.id)
                    dl.downloaded_size = snap.downloaded_size
                    if snap.file_size > 0:
                        dl.file_size = snap.file_size
                    dl.progress = snap.progress
                    dl.speed = snap.speed_bps
                    dl.eta_seconds = snap.eta_seconds
                    dl.status = snap.status
            merged.append(dl)

        for stale_id in [k for k in self._live_snapshots if k not in active_ids]:
            self._live_snapshots.pop(stale_id, None)

        self._cached_rows = {dl.id: dl for dl in merged if dl.id is not None}
        self.table.set_items(merged)
        self._refresh_stats()
        self._sync_inspector_selection()

    def _refresh_stats(self) -> None:
        stats = self._svc.get_statistics()
        video_cnt = int(stats.get("videos", 0))
        self.sidebar.update_counts({
            "all": int(stats["total"]),
            "downloading": int(stats["active"]),
            "queued": int(stats["queued"]),
            "completed": int(stats["completed"]),
            "paused": int(stats["paused"]),
            "failed": int(stats["failed"]),
            "scheduled": int(stats["scheduled"]),
            "video": video_cnt,
            "trash": int(stats["trashed"]),
        })

        total_speed = sum(
            s.speed_bps
            for s in self._live_snapshots.values()
            if s.status == DownloadStatus.DOWNLOADING
        )
        self.stat_total.set_value(str(stats["total"]))
        self.stat_active.set_value(str(stats["active"]))
        self.stat_queued.set_value(str(stats["queued"]))
        self.stat_completed.set_value(str(stats["completed"]))
        self.stat_failed.set_value(str(stats["failed"]))
        self.stat_speed.set_value(format_speed(total_speed))
        self.stat_data.set_value(format_bytes(int(stats["total_downloaded_bytes"])))

        if int(stats["active"]) > 0:
            self._activity_var.set(
                f"{stats['active']} active download(s) running at {format_speed(total_speed)}"
            )
        else:
            self._activity_var.set("No active transfers")

    def _schedule_ui_tick(self) -> None:
        if self._closed:
            return
        self._drain_ui_events()
        base_ms = max(100, int(self._settings.config.ui_refresh_interval_ms))
        interval = base_ms
        with contextlib.suppress(Exception):
            if self.root.state() in ("withdrawn", "iconic"):
                interval = max(1000, base_ms)
            elif not self._live_snapshots:
                interval = max(500, base_ms)
        self.root.after(interval, self._schedule_ui_tick)

    def _drain_ui_events(self) -> None:
        events = self._svc.pop_ui_events(max_items=250)
        needs_full_refresh = False
        latest_per_dl: dict[int, ProgressSnapshot] = {}

        for ev in events:
            if ev.kind == "status" and ev.payload == "queue_exit":
                self.root.after(200, self.quit_app)
                return
            if ev.kind == "status" and ev.payload == "popup_window":
                self.show_window()
                continue
            if ev.kind == "refresh":
                needs_full_refresh = True
            elif ev.kind == "progress" and isinstance(ev.payload, ProgressSnapshot):
                snap: ProgressSnapshot = ev.payload
                self._live_snapshots[snap.download_id] = snap
                latest_per_dl[snap.download_id] = snap
                if snap.status in (
                    DownloadStatus.COMPLETED,
                    DownloadStatus.FAILED,
                    DownloadStatus.PAUSED,
                    DownloadStatus.TRASHED,
                ):
                    needs_full_refresh = True

        total_speed = sum(
            s.speed_bps
            for s in self._live_snapshots.values()
            if s.status == DownloadStatus.DOWNLOADING
        )
        is_hidden = False
        with contextlib.suppress(Exception):
            is_hidden = self.root.state() in ("withdrawn", "iconic")
        if not is_hidden:
            self.speed_graph.push_speed(total_speed)
            self.stat_speed.set_value(format_speed(total_speed))
        if self._drop_window is not None and self._drop_window.winfo_exists():
            self._drop_window.update_speed(total_speed)

        if needs_full_refresh:
            self.refresh_downloads()
            if not self._live_snapshots:
                self._trim_working_set()
        elif latest_per_dl:
            for dl_id, snap in latest_per_dl.items():
                dl = self._cached_rows.get(dl_id)
                if dl is None:
                    dl = self._svc.get_download(dl_id)
                    if dl is not None:
                        self._cached_rows[dl_id] = dl
                if dl is not None:
                    dl.downloaded_size = snap.downloaded_size
                    if snap.file_size > 0:
                        dl.file_size = snap.file_size
                    dl.progress = snap.progress
                    dl.speed = snap.speed_bps
                    dl.eta_seconds = snap.eta_seconds
                    dl.status = snap.status
                    self.table.update_row(dl)
            self._refresh_stats()
            self._sync_inspector_selection()

    @staticmethod
    def _speed_label_for_kbps(kbps: int) -> str:
        for label, val in _SPEED_PRESETS:
            if val == kbps:
                return label
        return f"{kbps} KB/s" if kbps > 0 else "Unlimited"

    def _on_speed_preset_change(self) -> None:
        self._speed_combo.selection_clear()
        chosen = self._speed_limit_var.get()
        for label, kbps in _SPEED_PRESETS:
            if label == chosen:
                self._svc.set_global_bandwidth_limit(kbps)
                self._status_text_var.set(f"Global speed limit set to {label}")
                break

    def toggle_inspector(self) -> None:
        """Show or hide the bottom Download Details & Integrity Inspector panel."""
        self._inspector_visible = not self._inspector_visible
        if self._inspector_visible:
            self._inspector_btn.configure(style="GlassPrimary.TButton")
            self.inspector.pack(fill="x", pady=(8, 0))
            self._sync_inspector_selection()
        else:
            self._inspector_btn.configure(style="GlassTool.TButton")
            self.inspector.pack_forget()

    def _sync_inspector_selection(self) -> None:
        if not self._inspector_visible:
            return
        ids = self.table.selected_ids()
        dl = self._svc.get_download(ids[0]) if len(ids) == 1 else None
        if dl is not None and dl.id is not None and dl.id in self._live_snapshots:
            snap = self._live_snapshots[dl.id]
            dl.downloaded_size = snap.downloaded_size
            if snap.file_size > 0:
                dl.file_size = snap.file_size
            dl.progress = snap.progress
            dl.speed = snap.speed_bps
            dl.eta_seconds = snap.eta_seconds
            dl.status = snap.status
        self.inspector.set_download(dl)

    def toggle_clipboard_watch(self) -> None:
        """Enable or disable non-intrusive clipboard URL auto-detection."""
        self._clip_watch_enabled = not self._clip_watch_enabled
        if self._clip_watch_enabled:
            self._clip_watch_btn.configure(
                text=" Clip Watch: On", style="GlassPrimary.TButton"
            )
            with contextlib.suppress(tk.TclError):
                clip = self.root.clipboard_get()
                if isinstance(clip, str):
                    urls = self._svc.extract_urls_from_text(clip)
                    if urls:
                        self._last_clipboard_url = urls[0]
            self._status_text_var.set("Clipboard monitor active")
            self.root.after(1200, self._poll_clipboard)
        else:
            self._clip_watch_btn.configure(text=" Clip Watch", style="GlassTool.TButton")
            self._dismiss_clip_banner()
            self._status_text_var.set("Clipboard monitor paused")

    def _poll_clipboard(self) -> None:
        if self._closed or not self._clip_watch_enabled:
            return
        with contextlib.suppress(tk.TclError):
            clip = self.root.clipboard_get()
            if isinstance(clip, str):
                urls = self._svc.extract_urls_from_text(clip)
                if urls and urls[0] != self._last_clipboard_url:
                    self._last_clipboard_url = urls[0]
                    self._pending_clip_url = urls[0]
                    preview = urls[0][:75] + ("..." if len(urls[0]) > 75 else "")
                    self._clip_url_var.set(f"Clipboard URL detected: {preview}")
                    if not self._clip_banner.winfo_manager():
                        self._clip_banner.pack(fill="x", pady=(0, 8), before=self.table)
        self.root.after(1200, self._poll_clipboard)

    def _dismiss_clip_banner(self) -> None:
        self._pending_clip_url = ""
        if self._clip_banner.winfo_manager():
            self._clip_banner.pack_forget()

    def _open_clip_banner_dialog(self) -> None:
        url = self._pending_clip_url
        self._dismiss_clip_banner()
        if url:
            self.open_add_dialog(initial_url=url)

    def _quick_start_clip_url(self) -> None:
        url = self._pending_clip_url
        self._dismiss_clip_banner()
        if url:
            self._safe_action(self._svc.add_download, url, start_immediately=True)
            self.refresh_downloads()

    def _on_table_selection(self, selected: list[int]) -> None:
        if not selected:
            self._status_text_var.set("Ready")
        else:
            self._status_text_var.set(f"{len(selected)} item(s) selected")
        self._sync_inspector_selection()

    def _on_table_double_click(self, download_id: int) -> None:
        dl = self._svc.get_download(download_id)
        if dl is None:
            return
        if dl.status == DownloadStatus.COMPLETED:
            try:
                self._svc.open_file(download_id)
            except Exception as exc:
                messagebox.showerror("Open File", str(exc), parent=self.root)
        elif dl.status in (DownloadStatus.PAUSED, DownloadStatus.FAILED):
            self._svc.resume(download_id)
            self.refresh_downloads()

    def _build_context_menu(self, menu: tk.Menu, selected_ids: list[int]) -> None:
        single = len(selected_ids) == 1
        dl_id = selected_ids[0]
        dl = self._svc.get_download(dl_id) if single else None

        if single and dl is not None and dl.status == DownloadStatus.COMPLETED:
            menu.add_command(
                label="Open File", command=lambda: self._safe_action(self._svc.open_file, dl_id)
            )
        if single:
            menu.add_command(
                label="Open Containing Folder",
                command=lambda: self._safe_action(self._svc.open_containing_folder, dl_id),
            )
            menu.add_separator()

        menu.add_command(label="Resume", command=self.resume_selected)
        menu.add_command(label="Pause", command=self.pause_selected)
        menu.add_command(label="Re-download", command=self.redownload_selected)

        if single and dl is not None:
            menu.add_separator()
            menu.add_command(
                label="Inspect Details & Checksum",
                command=lambda: self._open_inspector_for_row(),
            )
            if dl.status == DownloadStatus.COMPLETED and dl.save_path.lower().endswith(".zip"):
                menu.add_command(
                    label="Extract ZIP Archive",
                    command=lambda: self._extract_selected_archive(dl_id),
                )
            elif dl.status in (DownloadStatus.PAUSED, DownloadStatus.FAILED, DownloadStatus.QUEUED):
                menu.add_command(
                    label="Hot-Swap Source URL (Resume)...",
                    command=lambda: self._hot_swap_item_url(dl_id),
                )
            menu.add_command(
                label="Set Item Speed Limit...",
                command=lambda: self._set_item_speed_limit(dl_id),
            )
            menu.add_command(
                label="Flight Recorder & Diagnosis...",
                command=lambda: self.open_flight_recorder(dl_id),
            )
            menu.add_command(label="Rename...", command=lambda: self._rename_item(dl_id))
            menu.add_command(label="Copy URL", command=lambda: self._copy_text(dl.url))
            menu.add_command(label="Copy File Path", command=lambda: self._copy_text(dl.save_path))

        menu.add_separator()
        if self._current_filter == "trash":
            menu.add_command(label="Restore from Trash", command=self.restore_selected)
            menu.add_command(label="Delete Permanently", command=self.delete_selected)
        else:
            menu.add_command(label="Move to Trash (Soft Delete)", command=self.trash_selected)
            menu.add_command(label="Delete Permanently", command=self.delete_selected)

    def _safe_action(self, fn: Any, *args: Any, **kwargs: Any) -> None:
        try:
            fn(*args, **kwargs)
        except Exception as exc:
            messagebox.showerror("Action Failed", str(exc), parent=self.root)

    def _copy_text(self, text: str) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self._status_text_var.set("Copied to clipboard")

    def _open_inspector_for_row(self) -> None:
        if not self._inspector_visible:
            self.toggle_inspector()
        else:
            self._sync_inspector_selection()

    def open_add_dialog(self, *, initial_url: str = "", video_mode: bool = False) -> None:
        AddDownloadDialog(
            self.root,
            self._svc,
            initial_url=initial_url,
            video_mode=video_mode,
            on_added=self.refresh_downloads,
            theme_manager=self._theme_mgr,
        )

    def open_link_grabber(self) -> None:
        LinkGrabberDialog(
            self.root,
            self._svc,
            on_added=self.refresh_downloads,
            theme_manager=self._theme_mgr,
        )

    def open_zip_xray(self, *, initial_url: str = "") -> None:
        RemoteZipXRayDialog(
            self.root,
            self._svc,
            initial_url=initial_url,
            theme_manager=self._theme_mgr,
        )

    def open_autopilot(self) -> None:
        AutoPilotDialog(self.root, self._svc, theme_manager=self._theme_mgr)

    def open_site_logins(self) -> None:
        SiteLoginsDialog(self.root, self._svc, theme_manager=self._theme_mgr)

    def toggle_drop_box(self) -> None:
        if self._drop_window is not None and self._drop_window.winfo_exists():
            self._drop_window.destroy()
            self._drop_window = None
            return
        self._drop_window = DropTargetWindow(
            self.root,
            self._svc,
            on_added=self.refresh_downloads,
            on_show_main=self.show_window,
            theme_manager=self._theme_mgr,
        )

    def open_flight_recorder(self, download_id: int) -> None:
        FlightRecorderDialog(self.root, self._svc, download_id, theme_manager=self._theme_mgr)

    def _hot_swap_item_url(self, download_id: int) -> None:
        dl = self._svc.get_download(download_id)
        if dl is None:
            return
        new_url = simpledialog.askstring(
            "Hot-Swap Expired / Mirror URL",
            "Enter compatible replacement URL (preserves downloaded segments):",
            initialvalue=dl.url,
            parent=self.root,
        )
        if not new_url or not new_url.strip():
            return
        try:
            self._svc.hot_swap_url(download_id, new_url.strip())
            self._status_text_var.set(f"Hot-swapped URL for #{download_id}; resuming.")
            self.refresh_downloads()
        except Exception as exc:
            messagebox.showerror("Hot-Swap Rejected", str(exc), parent=self.root)

    def _retry_failed(self) -> None:
        retried = self._svc.retry_all_failed()
        self._status_text_var.set(
            f"Retried {retried} failed download(s)" if retried else "No failed downloads to retry"
        )
        self.refresh_downloads()

    def _extract_selected_archive(self, download_id: int) -> None:
        try:
            dest = self._svc.extract_archive(download_id)
            self._status_text_var.set(f"Extracted archive to {dest}")
            messagebox.showinfo(
                "Extract Complete", f"Extracted archive to:\n{dest}", parent=self.root
            )
        except Exception as exc:
            messagebox.showerror("Extract Error", str(exc), parent=self.root)

    def _set_item_speed_limit(self, download_id: int) -> None:
        dl = self._svc.get_download(download_id)
        cur = dl.bandwidth_limit_kbps if dl is not None else 0
        val = simpledialog.askinteger(
            "Per-Download Speed Limit",
            "Max speed for this download in KB/s (0 = unlimited):",
            initialvalue=cur,
            minvalue=0,
            maxvalue=1_000_000,
            parent=self.root,
        )
        if val is not None:
            applied = self._svc.set_download_bandwidth_limit(download_id, val)
            self._status_text_var.set(
                f"Download #{download_id} cap: {applied} KB/s"
                if applied > 0
                else f"Download #{download_id} cap: Unlimited"
            )
            self.refresh_downloads()

    def paste_url_download(self) -> None:
        try:
            clip = self.root.clipboard_get()
        except tk.TclError:
            clip = ""
        text = clip.strip() if isinstance(clip, str) else ""
        self.open_add_dialog(initial_url=text)

    def resume_selected(self) -> None:
        for dl_id in self.table.selected_ids():
            self._svc.resume(dl_id)
        self.refresh_downloads()

    def pause_selected(self) -> None:
        for dl_id in self.table.selected_ids():
            self._svc.pause(dl_id)
        self.refresh_downloads()

    def redownload_selected(self) -> None:
        ids = self.table.selected_ids()
        if not ids:
            return
        if messagebox.askyesno(
            "Re-download",
            f"Restart {len(ids)} selected download(s) from the beginning?",
            parent=self.root,
        ):
            for dl_id in ids:
                self._svc.redownload(dl_id)
            self.refresh_downloads()

    def trash_selected(self) -> None:
        for dl_id in self.table.selected_ids():
            self._svc.move_to_trash(dl_id)
        self.refresh_downloads()

    def restore_selected(self) -> None:
        for dl_id in self.table.selected_ids():
            self._svc.restore_from_trash(dl_id)
        self.refresh_downloads()

    def delete_selected(self) -> None:
        ids = self.table.selected_ids()
        if not ids:
            return
        if self._current_filter != "trash":
            choice = messagebox.askyesnocancel(
                "Delete Selected Downloads",
                f"Move {len(ids)} selected download(s) to Trash (Soft Delete)?\n\n"
                "Yes = Move to Trash (recoverable)\n"
                "No = Delete Permanently\n"
                "Cancel = Keep",
                parent=self.root,
            )
            if choice is None:
                return
            if choice is True:
                self.trash_selected()
                return
        else:
            confirm = messagebox.askyesno(
                "Confirm Permanent Delete",
                f"Permanently delete {len(ids)} selected download(s) from Trash?",
                parent=self.root,
            )
            if not confirm:
                return

        del_disk = messagebox.askyesno(
            "Delete Files from Disk?",
            "Also delete the downloaded file(s) from disk?",
            parent=self.root,
        )
        for dl_id in ids:
            self._svc.delete_download(dl_id, delete_file=del_disk)
            self._live_snapshots.pop(dl_id, None)
        self.refresh_downloads()

    def _rename_item(self, download_id: int) -> None:
        dl = self._svc.get_download(download_id)
        if dl is None:
            return
        new_name = simpledialog.askstring(
            "Rename File", "New file name:", initialvalue=dl.filename, parent=self.root
        )
        if new_name:
            self._safe_action(self._svc.rename_download, download_id, new_name)
            self.refresh_downloads()

    def _pause_all(self) -> None:
        self._svc.pause_all()
        self.refresh_downloads()

    def _resume_all(self) -> None:
        self._svc.resume_all()
        self.refresh_downloads()

    def _import_list(self) -> None:
        chosen = filedialog.askopenfilename(
            parent=self.root,
            filetypes=[("URL Lists", "*.txt *.json"), ("All Files", "*.*")],
        )
        if not chosen:
            return
        try:
            added = self._svc.import_download_list(Path(chosen))
            self.refresh_downloads()
            messagebox.showinfo(
                "Import Complete", f"Imported {len(added)} download(s) as paused.", parent=self.root
            )
        except Exception as exc:
            messagebox.showerror("Import Error", str(exc), parent=self.root)

    def _export_list(self) -> None:
        chosen = filedialog.asksaveasfilename(
            parent=self.root,
            defaultextension=".json",
            filetypes=[("JSON List", "*.json"), ("Text URLs", "*.txt")],
        )
        if not chosen:
            return
        path = Path(chosen)
        fmt = "txt" if path.suffix.lower() == ".txt" else "json"
        self._svc.export_download_list(path, fmt=fmt)
        messagebox.showinfo("Export Complete", f"Exported downloads to:\n{path}", parent=self.root)

    def toggle_theme(self) -> None:
        next_mode = "light" if self._theme_mgr.mode == "dark" else "dark"
        self._settings.update(theme_mode=next_mode)
        self.apply_appearance()

    def apply_appearance(self) -> None:
        cfg = self._settings.config
        palette = self._theme_mgr.apply(
            cfg.theme_mode, cfg.font_scale, glass_effect=cfg.glass_effect
        )
        self._theme_mgr.apply_window_glass(self.root)
        self._icons.refresh(
            palette.text,
            palette.accent,
            palette.on_accent,
            size=self._compute_icon_size(cfg.font_scale),
        )
        for icon_key, btn in self._toolbar_icon_btns:
            img = self._icons.get(icon_key)
            if img is not None:
                btn.configure(image=img)
        self.sidebar.apply_palette(palette)
        self.sidebar.refresh_icons(self._icons)
        for card in self._stat_cards:
            card.apply_palette(palette)
        self.speed_graph.apply_palette(palette)
        self.table.apply_palette(palette)
        self.table.set_visible_columns(cfg.visible_columns)
        self.inspector.apply_palette(palette)
        self._speed_limit_var.set(self._speed_label_for_kbps(cfg.global_bandwidth_limit_kbps))
        popdown_updater = getattr(self.root.style, "update_combobox_popdown_style", None)
        if callable(popdown_updater):
            with contextlib.suppress(tk.TclError):
                popdown_updater(self._cat_combo)
                popdown_updater(self._speed_combo)
        self._reload_category_combo()
        self.refresh_downloads()

    def open_queues_scheduler(self) -> None:
        dlg = QueuesSchedulerDialog(self.root, self._svc, on_change=self.refresh_downloads)
        self._theme_mgr.style_dialog(dlg, width=760, height=500)

    def _on_categories_changed(self) -> None:
        self._reload_category_combo()
        self.refresh_downloads()

    def open_categories(self) -> None:
        dlg = CategoriesDialog(
            self.root,
            self._svc,
            on_change=self._on_categories_changed,
        )
        self._theme_mgr.style_dialog(dlg)

    def open_browser_integration(self) -> None:
        dlg = BrowserIntegrationDialog(
            self.root, self._browser_mgr, bridge_port=self._bridge_port
        )
        self._theme_mgr.style_dialog(dlg, width=820, height=580)

    def open_settings(self) -> None:
        dlg = SettingsDialog(
            self.root,
            self._settings,
            self._svc,
            self._db,
            on_applied=self.apply_appearance,
        )
        self._theme_mgr.style_dialog(dlg, width=700, height=540)

    def _init_tray(self) -> None:
        try:
            import pystray

            icon_path = Path(__file__).resolve().parents[1] / "assets" / "fluxdm.png"
            img = (
                Image.open(icon_path)
                if icon_path.exists()
                else Image.new("RGBA", (64, 64), (37, 99, 235, 255))
            )
            menu = pystray.Menu(
                pystray.MenuItem(
                    "Show FluxDM", lambda _i, _m: self.root.after(0, self.show_window)
                ),
                pystray.MenuItem(
                    "Pause All", lambda _i, _m: self.root.after(0, self._pause_all)
                ),
                pystray.MenuItem(
                    "Resume All", lambda _i, _m: self.root.after(0, self._resume_all)
                ),
                pystray.MenuItem("Exit", lambda _i, _m: self.root.after(0, self.quit_app)),
            )
            self._tray_icon = pystray.Icon("FluxDM", img, APP_DISPLAY_NAME, menu)
            threading.Thread(target=self._tray_icon.run, name="fluxdm-tray", daemon=True).start()
        except Exception:
            logger.debug("System tray initialization skipped", exc_info=True)
            self._tray_icon = None

    def _clear_topmost(self) -> None:
        if not self._closed:
            with contextlib.suppress(Exception):
                self.root.attributes("-topmost", False)

    def show_window(self) -> None:
        self.root.deiconify()
        with contextlib.suppress(Exception):
            if self.root.state() == "iconic":
                self.root.state("normal")
        self.root.lift()
        with contextlib.suppress(Exception):
            # Temporarily toggle -topmost so Windows brings FluxDM above the active browser window
            self.root.attributes("-topmost", True)
            self.root.after(150, self._clear_topmost)
        with contextlib.suppress(Exception):
            self.root.focus_force()

    def _on_window_close(self) -> None:
        if self._settings.config.minimize_to_tray and self._tray_icon is not None:
            self.root.withdraw()
            self._trim_working_set()
            return
        self.quit_app()

    def quit_app(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._tray_icon is not None:
            with contextlib.suppress(Exception):
                self._tray_icon.stop()
        if callable(self._on_shutdown):
            self._on_shutdown()
        self.root.destroy()

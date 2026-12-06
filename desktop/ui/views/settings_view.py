"""Comprehensive tabbed Settings dialog covering all 6 configuration sections."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

from config.settings_schema import AppConfig
from infrastructure.database.session import DatabaseManager
from services.download_service import DownloadService
from services.settings_service import SettingsService
from ui.widgets.download_table import ALL_COLUMNS


class SettingsDialog(tk.Toplevel):
    """Tabbed application settings dialog with live apply, backup, diagnostics, and reset."""

    def __init__(
        self,
        parent: tk.Misc,
        settings_service: SettingsService,
        download_service: DownloadService,
        db_manager: DatabaseManager,
        *,
        on_applied: object | None = None,
    ) -> None:
        super().__init__(parent)
        self.title("FluxDM Settings")
        self.geometry("700x540")
        if isinstance(parent, tk.Wm):
            self.transient(parent)
        self.grab_set()

        self._settings_svc = settings_service
        self._dl_svc = download_service
        self._db = db_manager
        self._on_applied = on_applied

        cfg = self._settings_svc.config
        self._vars: dict[str, tk.Variable] = {}
        self._col_vars: dict[str, tk.BooleanVar] = {}

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=12, pady=(12, 6))

        self._build_general_tab(nb, cfg)
        self._build_downloads_tab(nb, cfg)
        self._build_network_tab(nb, cfg)
        self._build_appearance_tab(nb, cfg)
        self._build_notifications_tab(nb, cfg)
        self._build_advanced_tab(nb, cfg)

        footer = ttk.Frame(self, padding=(12, 6))
        footer.pack(fill="x")
        ttk.Button(footer, text="Reset Defaults", command=self._reset_defaults).pack(side="left")
        ttk.Button(footer, text="Cancel", command=self.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(footer, text="Save & Apply", command=self._save).pack(side="right")

    def _add_path_row(
        self, parent: ttk.Frame, row: int, label: str, key: str, value: str
    ) -> None:
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=4)
        var = tk.StringVar(value=value)
        self._vars[key] = var
        ttk.Entry(parent, textvariable=var, width=42).grid(
            row=row, column=1, sticky="ew", padx=6, pady=4
        )
        ttk.Button(
            parent,
            text="Browse...",
            command=self._make_pick_dir_cmd(var),
        ).grid(row=row, column=2, pady=4)

    def _make_pick_dir_cmd(self, var: tk.StringVar) -> Callable[[], None]:
        def _cmd() -> None:
            self._pick_dir(var)

        return _cmd

    def _pick_dir(self, var: tk.StringVar) -> None:
        chosen = filedialog.askdirectory(parent=self)
        if chosen:
            var.set(chosen)

    def _build_general_tab(self, nb: ttk.Notebook, cfg: AppConfig) -> None:
        tab = ttk.Frame(nb, padding=12)
        nb.add(tab, text="General")
        tab.columnconfigure(1, weight=1)

        self._add_path_row(
            tab, 0, "Default Download Folder:", "default_download_dir", cfg.default_download_dir
        )
        self._vars["minimize_to_tray"] = tk.BooleanVar(value=cfg.minimize_to_tray)
        self._vars["start_with_windows"] = tk.BooleanVar(value=cfg.start_with_windows)
        self._vars["start_minimized"] = tk.BooleanVar(value=cfg.start_minimized)
        self._vars["auto_resume_on_startup"] = tk.BooleanVar(value=cfg.auto_resume_on_startup)

        ttk.Checkbutton(
            tab, text="Minimize to system tray on close", variable=self._vars["minimize_to_tray"]
        ).grid(row=1, column=0, columnspan=3, sticky="w", pady=4)
        ttk.Checkbutton(
            tab, text="Start FluxDM with Windows", variable=self._vars["start_with_windows"]
        ).grid(row=2, column=0, columnspan=3, sticky="w", pady=4)
        ttk.Checkbutton(
            tab, text="Start minimized", variable=self._vars["start_minimized"]
        ).grid(row=3, column=0, columnspan=3, sticky="w", pady=4)
        ttk.Checkbutton(
            tab,
            text="Automatically recover and resume interrupted downloads on startup",
            variable=self._vars["auto_resume_on_startup"],
        ).grid(row=4, column=0, columnspan=3, sticky="w", pady=4)

        ttk.Label(tab, text="Language:").grid(row=5, column=0, sticky="w", pady=6)
        self._vars["language"] = tk.StringVar(value=cfg.language)
        ttk.Combobox(
            tab, textvariable=self._vars["language"], values=["en"], state="readonly", width=16
        ).grid(row=5, column=1, sticky="w", padx=6, pady=6)

    def _build_downloads_tab(self, nb: ttk.Notebook, cfg: AppConfig) -> None:
        tab = ttk.Frame(nb, padding=12)
        nb.add(tab, text="Downloads")

        min_seg_mb = max(1, cfg.min_segment_size_bytes // (1024 * 1024))
        rows: list[tuple[str, str, int, int, int]] = [
            (
                "Max Simultaneous Downloads:",
                "max_concurrent_downloads",
                cfg.max_concurrent_downloads,
                1,
                16,
            ),
            ("Max Segments per Download:", "max_segments", cfg.max_segments, 1, 32),
            ("Min Segment Size (MB):", "min_segment_size_mb", min_seg_mb, 1, 512),
            ("Automatic Retries:", "max_retries", cfg.max_retries, 0, 20),
        ]
        for idx, (lbl, key, val, lo, hi) in enumerate(rows):
            ttk.Label(tab, text=lbl).grid(row=idx, column=0, sticky="w", pady=4)
            var = tk.IntVar(value=val)
            self._vars[key] = var
            ttk.Spinbox(tab, from_=lo, to=hi, textvariable=var, width=10).grid(
                row=idx, column=1, sticky="w", padx=8, pady=4
            )

        ttk.Label(tab, text="Default Category:").grid(row=4, column=0, sticky="w", pady=4)
        self._vars["default_category"] = tk.StringVar(value=cfg.default_category)
        cats = [c.name for c in self._dl_svc.list_categories()] or ["Other"]
        ttk.Combobox(
            tab,
            textvariable=self._vars["default_category"],
            values=cats,
            state="readonly",
            width=18,
        ).grid(row=4, column=1, sticky="w", padx=8, pady=4)

        ttk.Label(tab, text="Duplicate Filename Policy:").grid(row=5, column=0, sticky="w", pady=4)
        self._vars["duplicate_action"] = tk.StringVar(value=cfg.duplicate_action)
        ttk.Combobox(
            tab,
            textvariable=self._vars["duplicate_action"],
            values=["rename", "overwrite", "skip"],
            state="readonly",
            width=18,
        ).grid(row=5, column=1, sticky="w", padx=8, pady=4)

        self._vars["categorize_into_subfolders"] = tk.BooleanVar(
            value=cfg.categorize_into_subfolders
        )
        ttk.Checkbutton(
            tab,
            text="Organize downloads into category subfolders",
            variable=self._vars["categorize_into_subfolders"],
        ).grid(row=6, column=0, columnspan=2, sticky="w", pady=6)

        self._vars["auto_extract_archives"] = tk.BooleanVar(value=cfg.auto_extract_archives)
        ttk.Checkbutton(
            tab,
            text="Auto-extract completed .zip archives safely",
            variable=self._vars["auto_extract_archives"],
        ).grid(row=7, column=0, columnspan=2, sticky="w", pady=2)

        self._vars["block_virus_links"] = tk.BooleanVar(value=cfg.block_virus_links)
        ttk.Checkbutton(
            tab,
            text="Block virus, dropper & spoofed malware links automatically (Shield)",
            variable=self._vars["block_virus_links"],
        ).grid(row=8, column=0, columnspan=2, sticky="w", pady=2)

        self._vars["scan_completed_with_antivirus"] = tk.BooleanVar(
            value=cfg.scan_completed_with_antivirus
        )
        ttk.Checkbutton(
            tab,
            text="Scan completed files with Windows Defender / EICAR Shield",
            variable=self._vars["scan_completed_with_antivirus"],
        ).grid(row=9, column=0, columnspan=2, sticky="w", pady=2)

    def _build_network_tab(self, nb: ttk.Notebook, cfg: AppConfig) -> None:
        tab = ttk.Frame(nb, padding=12)
        nb.add(tab, text="Network")

        ttk.Label(tab, text="Global Speed Limit (KB/s, 0=unlimited):").grid(
            row=0, column=0, sticky="w", pady=4
        )
        self._vars["global_bandwidth_limit_kbps"] = tk.IntVar(
            value=cfg.global_bandwidth_limit_kbps
        )
        ttk.Spinbox(
            tab,
            from_=0,
            to=10_000_000,
            textvariable=self._vars["global_bandwidth_limit_kbps"],
            width=12,
        ).grid(row=0, column=1, sticky="w", padx=8, pady=4)

        ttk.Label(tab, text="Request Timeout (seconds):").grid(row=1, column=0, sticky="w", pady=4)
        self._vars["request_timeout_seconds"] = tk.DoubleVar(value=cfg.request_timeout_seconds)
        ttk.Spinbox(
            tab, from_=5, to=300, textvariable=self._vars["request_timeout_seconds"], width=12
        ).grid(row=1, column=1, sticky="w", padx=8, pady=4)

        ttk.Label(tab, text="Retry Base Delay (seconds):").grid(row=2, column=0, sticky="w", pady=4)
        self._vars["retry_base_delay_seconds"] = tk.DoubleVar(value=cfg.retry_base_delay_seconds)
        ttk.Spinbox(
            tab,
            from_=0.5,
            to=60.0,
            increment=0.5,
            textvariable=self._vars["retry_base_delay_seconds"],
            width=12,
        ).grid(row=2, column=1, sticky="w", padx=8, pady=4)

        self._vars["proxy_enabled"] = tk.BooleanVar(value=cfg.proxy_enabled)
        ttk.Checkbutton(
            tab, text="Use HTTP/HTTPS Proxy", variable=self._vars["proxy_enabled"]
        ).grid(row=3, column=0, sticky="w", pady=4)
        self._vars["proxy_url"] = tk.StringVar(value=cfg.proxy_url)
        ttk.Entry(tab, textvariable=self._vars["proxy_url"], width=36).grid(
            row=3, column=1, sticky="ew", padx=8, pady=4
        )

        self._vars["verify_ssl"] = tk.BooleanVar(value=cfg.verify_ssl)
        ttk.Checkbutton(
            tab,
            text="Verify HTTPS SSL/TLS Certificates (Recommended)",
            variable=self._vars["verify_ssl"],
        ).grid(row=4, column=0, columnspan=2, sticky="w", pady=4)

        self._vars["pause_on_battery"] = tk.BooleanVar(value=cfg.pause_on_battery)
        ttk.Checkbutton(
            tab,
            text="Pause downloads when on low battery (<20%)",
            variable=self._vars["pause_on_battery"],
        ).grid(row=5, column=0, columnspan=2, sticky="w", pady=4)

    def _build_appearance_tab(self, nb: ttk.Notebook, cfg: AppConfig) -> None:
        tab = ttk.Frame(nb, padding=12)
        nb.add(tab, text="Appearance")

        ttk.Label(tab, text="Theme Mode:").grid(row=0, column=0, sticky="w", pady=4)
        self._vars["theme_mode"] = tk.StringVar(value=cfg.theme_mode)
        ttk.Combobox(
            tab,
            textvariable=self._vars["theme_mode"],
            values=["dark", "light"],
            state="readonly",
            width=16,
        ).grid(row=0, column=1, sticky="w", padx=8, pady=4)

        ttk.Label(tab, text="Font Scale (0.8 - 1.4):").grid(row=1, column=0, sticky="w", pady=4)
        self._vars["font_scale"] = tk.DoubleVar(value=cfg.font_scale)
        ttk.Spinbox(
            tab,
            from_=0.8,
            to=1.4,
            increment=0.1,
            textvariable=self._vars["font_scale"],
            width=10,
        ).grid(row=1, column=1, sticky="w", padx=8, pady=4)

        self._vars["glass_effect"] = tk.BooleanVar(value=cfg.glass_effect)
        ttk.Checkbutton(
            tab,
            text="Enable Modern Frosted Glass Theme & Windows 11 DWM Mica Backdrop",
            variable=self._vars["glass_effect"],
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=6)

        cols_box = ttk.LabelFrame(tab, text="Visible Download Table Columns", padding=8)
        cols_box.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        for idx, (col_id, title, _w, _a) in enumerate(ALL_COLUMNS):
            var = tk.BooleanVar(value=col_id in cfg.visible_columns)
            self._col_vars[col_id] = var
            ttk.Checkbutton(cols_box, text=title, variable=var).grid(
                row=idx // 3, column=idx % 3, sticky="w", padx=8, pady=3
            )

    def _build_notifications_tab(self, nb: ttk.Notebook, cfg: AppConfig) -> None:
        tab = ttk.Frame(nb, padding=12)
        nb.add(tab, text="Notifications")
        for idx, (key, label) in enumerate((
            ("notify_on_complete", "Notify when a download completes"),
            ("notify_on_fail", "Notify when a download fails"),
            ("notify_on_queue_complete", "Notify when a download queue finishes"),
            ("notify_on_scheduled", "Notify when a scheduled download starts"),
            ("popup_on_download_start", "Pop up FluxDM window when a download starts"),
        )):
            var = tk.BooleanVar(value=bool(getattr(cfg, key)))
            self._vars[key] = var
            ttk.Checkbutton(tab, text=label, variable=var).grid(
                row=idx, column=0, columnspan=2, sticky="w", pady=5
            )

        ttk.Label(tab, text="Action When All Queues Finish:").grid(
            row=6, column=0, sticky="w", pady=(10, 4)
        )
        self._vars["on_queue_complete_action"] = tk.StringVar(
            value=cfg.on_queue_complete_action
        )
        ttk.Combobox(
            tab,
            textvariable=self._vars["on_queue_complete_action"],
            values=["none", "notify", "exit", "sleep", "shutdown"],
            state="readonly",
            width=16,
        ).grid(row=6, column=1, sticky="w", padx=8, pady=(10, 4))

    def _build_advanced_tab(self, nb: ttk.Notebook, cfg: AppConfig) -> None:
        tab = ttk.Frame(nb, padding=12)
        nb.add(tab, text="Advanced")
        tab.columnconfigure(1, weight=1)

        self._add_path_row(tab, 0, "Temporary Parts Folder:", "temp_dir", cfg.temp_dir)
        ttk.Label(tab, text="Log Level:").grid(row=1, column=0, sticky="w", pady=4)
        self._vars["log_level"] = tk.StringVar(value=cfg.log_level)
        ttk.Combobox(
            tab,
            textvariable=self._vars["log_level"],
            values=["DEBUG", "INFO", "WARNING", "ERROR"],
            state="readonly",
            width=14,
        ).grid(row=1, column=1, sticky="w", padx=6, pady=4)

        ttk.Label(tab, text="History Retention (days):").grid(row=2, column=0, sticky="w", pady=4)
        self._vars["history_retention_days"] = tk.IntVar(value=cfg.history_retention_days)
        ttk.Spinbox(
            tab, from_=0, to=3650, textvariable=self._vars["history_retention_days"], width=10
        ).grid(row=2, column=1, sticky="w", padx=6, pady=4)

        self._vars["enable_local_api_fallback"] = tk.BooleanVar(
            value=cfg.enable_local_api_fallback
        )
        ttk.Checkbutton(
            tab,
            text="Allow Localhost Fallback Bridge (127.0.0.1 token-authenticated)",
            variable=self._vars["enable_local_api_fallback"],
        ).grid(row=3, column=0, columnspan=3, sticky="w", pady=6)

        self._vars["auto_pair_extensions"] = tk.BooleanVar(value=cfg.auto_pair_extensions)
        ttk.Checkbutton(
            tab,
            text="Automatically pair installed browser extensions (zero-click pairing)",
            variable=self._vars["auto_pair_extensions"],
        ).grid(row=4, column=0, columnspan=3, sticky="w", pady=4)

        tools = ttk.LabelFrame(tab, text="Database & Diagnostics", padding=10)
        tools.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(10, 0))
        ttk.Button(tools, text="Backup Database", command=self._backup_db).pack(
            side="left", padx=4
        )
        ttk.Button(tools, text="Restore Database", command=self._restore_db).pack(
            side="left", padx=4
        )
        ttk.Button(tools, text="Export Diagnostics ZIP", command=self._export_diag).pack(
            side="left", padx=4
        )

    def _backup_db(self) -> None:
        dest = self._db.backup(Path(self._settings_svc.config.backup_dir))
        messagebox.showinfo("Backup Created", f"Database backed up to:\n{dest}", parent=self)

    def _restore_db(self) -> None:
        chosen = filedialog.askopenfilename(
            parent=self, filetypes=[("SQLite Database", "*.db"), ("All Files", "*.*")]
        )
        if not chosen:
            return
        if messagebox.askyesno(
            "Restore Database", "Replace current database with selected backup?", parent=self
        ):
            self._db.restore_from_backup(Path(chosen))
            if callable(self._on_applied):
                self._on_applied()
            messagebox.showinfo("Restored", "Database restored successfully.", parent=self)

    def _export_diag(self) -> None:
        chosen = filedialog.asksaveasfilename(
            parent=self, defaultextension=".zip", filetypes=[("ZIP Archive", "*.zip")]
        )
        if not chosen:
            return
        out = self._dl_svc.export_diagnostics_zip(Path(chosen))
        messagebox.showinfo(
            "Diagnostics Exported", f"Saved diagnostics bundle to:\n{out}", parent=self
        )

    def _save(self) -> None:
        changes: dict[str, Any] = {}
        for key, var in self._vars.items():
            if key == "min_segment_size_mb":
                changes["min_segment_size_bytes"] = max(1, int(var.get())) * 1024 * 1024
            else:
                changes[key] = var.get()

        changes["visible_columns"] = [
            col_id for col_id, bvar in self._col_vars.items() if bvar.get()
        ]
        self._settings_svc.update(**changes)
        self._dl_svc.apply_updated_settings()
        if callable(self._on_applied):
            self._on_applied()
        self.destroy()

    def _reset_defaults(self) -> None:
        if messagebox.askyesno("Reset Settings", "Restore all settings to defaults?", parent=self):
            self._settings_svc.reset_defaults()
            self._dl_svc.apply_updated_settings()
            if callable(self._on_applied):
                self._on_applied()
            self.destroy()

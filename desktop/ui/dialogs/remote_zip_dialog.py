"""Zero-Download Remote ZIP X-Ray & Selective HTTP Range Extraction Dialog."""

from __future__ import annotations

import contextlib
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Literal

from modules.xray.remote_zip import RemoteZipEntry, RemoteZipReport
from services.download_service import DownloadService
from ui.formatting import format_bytes
from ui.themes.theme_manager import ThemeManager


class RemoteZipXRayDialog(tk.Toplevel):
    """Peek inside remote .zip archives over HTTP Range and extract single files directly."""

    def __init__(
        self,
        parent: tk.Misc,
        download_service: DownloadService,
        *,
        initial_url: str = "",
        theme_manager: ThemeManager | None = None,
    ) -> None:
        super().__init__(parent)
        self.title("Remote ZIP X-Ray & Selective Range Extractor")
        if theme_manager is not None:
            theme_manager.style_dialog(self, width=880, height=580)
        else:
            self.geometry("880x580")
        if isinstance(parent, tk.Wm):
            self.transient(parent)
        self.grab_set()

        self._svc = download_service
        self._report: RemoteZipReport | None = None
        self._entry_by_iid: dict[str, RemoteZipEntry] = {}
        self._busy = False

        outer = ttk.Frame(self, padding=14)
        outer.pack(fill="both", expand=True)

        # URL input bar
        top = ttk.Frame(outer)
        top.pack(fill="x", pady=(0, 8))
        ttk.Label(top, text="Remote .zip URL:").pack(side="left", padx=(0, 6))
        self.url_var = tk.StringVar(value=initial_url)
        self.url_entry = ttk.Entry(top, textvariable=self.url_var)
        self.url_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        ttk.Button(
            top, text="Paste", command=self._paste_url, style="GlassTool.TButton"
        ).pack(side="left", padx=(0, 6))
        self._scan_btn = ttk.Button(
            top, text="X-Ray Archive", command=self._start_scan, style="GlassPrimary.TButton"
        )
        self._scan_btn.pack(side="left")

        # Telemetry & audit banner
        self._summary_var = tk.StringVar(
            value=(
                "Enter a direct .zip URL and click 'X-Ray Archive' "
                "to peek contents without downloading."
            )
        )
        ttk.Label(outer, textvariable=self._summary_var, style="GlassStatus.TLabel").pack(
            anchor="w", pady=(0, 8)
        )

        # Entries table
        wrap = ttk.Frame(outer)
        wrap.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(
            wrap,
            columns=("filename", "compressed", "uncompressed", "method", "risk"),
            show="headings",
            selectmode="browse",
        )
        col_specs: tuple[tuple[str, str, int, Literal["w", "e", "center"]], ...] = (
            ("filename", "Archive Entry", 360, "w"),
            ("compressed", "Compressed", 105, "e"),
            ("uncompressed", "Uncompressed", 110, "e"),
            ("method", "Method", 85, "center"),
            ("risk", "Security Audit", 180, "w"),
        )
        for col, title, width, anchor in col_specs:
            self.tree.heading(col, text=title)
            self.tree.column(col, width=width, anchor=anchor)

        self.tree.tag_configure("danger", foreground="#ef4444")
        self.tree.tag_configure("warn", foreground="#f59e0b")

        vsb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        # Destination + extract controls
        foot = ttk.Frame(outer, padding=(0, 10, 0, 0))
        foot.pack(fill="x")
        ttk.Label(foot, text="Extract To:").pack(side="left", padx=(0, 6))
        self.dest_var = tk.StringVar(value=str(self._svc._settings.config.default_download_dir))
        ttk.Entry(foot, textvariable=self.dest_var, width=36).pack(
            side="left", fill="x", expand=True, padx=(0, 6)
        )
        ttk.Button(
            foot, text="Browse...", command=self._browse_dest, style="GlassTool.TButton"
        ).pack(side="left", padx=(0, 10))

        ttk.Button(
            foot, text="Close", command=self.destroy, style="GlassTool.TButton"
        ).pack(side="right", padx=(6, 0))
        self._extract_btn = ttk.Button(
            foot,
            text="Extract Selected File Only",
            command=self._start_extract,
            style="GlassPrimary.TButton",
        )
        self._extract_btn.pack(side="right")

        self.url_entry.focus_set()
        if initial_url.strip():
            self.after(120, self._start_scan)

    def _paste_url(self) -> None:
        with contextlib.suppress(tk.TclError):
            clip = self.clipboard_get()
            if isinstance(clip, str):
                self.url_var.set(clip.strip())

    def _browse_dest(self) -> None:
        chosen = filedialog.askdirectory(parent=self)
        if chosen:
            self.dest_var.set(chosen)

    def _start_scan(self) -> None:
        url = self.url_var.get().strip()
        if not url or self._busy:
            return
        self._busy = True
        self._scan_btn.configure(state="disabled")
        self._extract_btn.configure(state="disabled")
        self._summary_var.set("Reading remote ZIP Central Directory via HTTP Range...")

        def _worker() -> None:
            try:
                report = self._svc.inspect_remote_zip(url)
                with contextlib.suppress(tk.TclError):
                    self.after(0, self._on_scan_done, report, None)
            except Exception as exc:
                err_msg = str(exc)
                with contextlib.suppress(tk.TclError):
                    self.after(0, self._on_scan_done, None, err_msg)

        threading.Thread(target=_worker, name="fluxdm-zip-xray", daemon=True).start()

    def _on_scan_done(self, report: RemoteZipReport | None, err: str | None) -> None:
        self._busy = False
        with contextlib.suppress(tk.TclError):
            self._scan_btn.configure(state="normal")
            self._extract_btn.configure(state="normal")
            for iid in self.tree.get_children(""):
                self.tree.delete(iid)
            self._entry_by_iid.clear()

            if err is not None or report is None:
                self._report = None
                self._summary_var.set(f"X-Ray error: {err}")
                return

            self._report = report
            saved_pct = (
                100.0 * (1.0 - report.bytes_fetched_for_xray / report.total_archive_size)
                if report.total_archive_size > 0
                else 0.0
            )
            self._summary_var.set(
                f"Archive: {format_bytes(report.total_archive_size)}  |  "
                f"Fetched: {format_bytes(report.bytes_fetched_for_xray)} "
                f"({saved_pct:.2f}% saved)  |  "
                f"{report.risk_summary}"
            )

            for idx, entry in enumerate(report.entries):
                iid = str(idx)
                self._entry_by_iid[iid] = entry
                if entry.is_dir:
                    method = "Dir"
                elif entry.compress_type == 0:
                    method = "Stored"
                elif entry.compress_type == 8:
                    method = "Deflate"
                else:
                    method = f"M{entry.compress_type}"
                flags_txt = ", ".join(entry.risk_flags) if entry.risk_flags else (
                    "Encrypted" if entry.encrypted else "Clean"
                )
                tag: tuple[str, ...] = ()
                if any(
                    f in ("path_traversal", "zip_bomb_ratio", "symlink")
                    for f in entry.risk_flags
                ):
                    tag = ("danger",)
                elif "executable" in entry.risk_flags or entry.encrypted:
                    tag = ("warn",)
                self.tree.insert(
                    "",
                    "end",
                    iid=iid,
                    values=(
                        entry.filename,
                        format_bytes(entry.compressed_size),
                        format_bytes(entry.uncompressed_size),
                        method,
                        flags_txt,
                    ),
                    tags=tag,
                )

    def _start_extract(self) -> None:
        if self._report is None or self._busy:
            return
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo(
                "Select Entry", "Select a file row inside the archive to extract.", parent=self
            )
            return
        entry = self._entry_by_iid.get(sel[0])
        if entry is None:
            return

        raw_dest = self.dest_var.get().strip() or self._svc._settings.config.default_download_dir
        dest_dir = Path(raw_dest)
        report = self._report
        self._busy = True
        self._extract_btn.configure(state="disabled")
        self._scan_btn.configure(state="disabled")
        self._summary_var.set(f"Extracting '{entry.filename}' via selective HTTP Range...")

        def _worker() -> None:
            try:
                out_path, fetched = self._svc.extract_remote_zip_entry(
                    report, entry, dest_dir=dest_dir
                )
                saved_pct = (
                    100.0 * (1.0 - fetched / report.total_archive_size)
                    if report.total_archive_size > 0
                    else 0.0
                )
                msg = (
                    f"Extracted '{out_path.name}' ({format_bytes(fetched)} transferred vs "
                    f"{format_bytes(report.total_archive_size)} archive — "
                    f"{saved_pct:.2f}% bandwidth saved) -> {out_path}"
                )
                with contextlib.suppress(tk.TclError):
                    self.after(0, self._on_extract_done, msg, None)
            except Exception as exc:
                err_msg = str(exc)
                with contextlib.suppress(tk.TclError):
                    self.after(0, self._on_extract_done, "", err_msg)

        threading.Thread(target=_worker, name="fluxdm-zip-range-extract", daemon=True).start()

    def _on_extract_done(self, msg: str, err: str | None) -> None:
        self._busy = False
        with contextlib.suppress(tk.TclError):
            self._extract_btn.configure(state="normal")
            self._scan_btn.configure(state="normal")
            if err is not None:
                self._summary_var.set(f"Extract error: {err}")
                messagebox.showerror("Selective Extract Error", err, parent=self)
                return
            self._summary_var.set(msg)
            messagebox.showinfo("Selective Extract Complete", msg, parent=self)

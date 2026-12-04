"""Collapsible modern glass download details & SHA-256/MD5 integrity inspector panel."""

from __future__ import annotations

import contextlib
import threading
import tkinter as tk
from collections.abc import Callable
from tkinter import simpledialog, ttk
from typing import Any

from domain.entities import DownloadEntity
from services.download_service import DownloadService
from ui.dialogs.flight_recorder_dialog import FlightRecorderDialog
from ui.formatting import format_bytes, format_eta, format_speed
from ui.themes.theme_manager import DARK_PALETTE, ThemePalette


class InspectorPanel(ttk.Frame):
    """Bottom glass drawer displaying download metadata, live progress, and hash verifier."""

    def __init__(
        self,
        parent: tk.Misc,
        download_service: DownloadService,
        *,
        palette: ThemePalette = DARK_PALETTE,
        on_open_file: Callable[[int], None] | None = None,
        on_open_folder: Callable[[int], None] | None = None,
        on_close: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent, padding=(12, 10), style="GlassPanel.TFrame")
        self._svc = download_service
        self._palette = palette
        self._on_open_file = on_open_file
        self._on_open_folder = on_open_folder
        self._on_close = on_close
        self._current_id: int | None = None
        self._current_url: str = ""
        self._verifying = False

        self._title_var = tk.StringVar(value="Select a download to inspect details")
        self._meta_var = tk.StringVar(value="No item selected")
        self._url_var = tk.StringVar(value="--")
        self._path_var = tk.StringVar(value="--")
        self._error_var = tk.StringVar(value="")
        self._expected_hash_var = tk.StringVar()
        self._hash_result_var = tk.StringVar(value="SHA-256 / MD5: Not verified yet")
        self._progress_var = tk.DoubleVar(value=0.0)

        # Header row
        hdr = ttk.Frame(self, style="GlassPanel.TFrame")
        hdr.pack(fill="x")
        ttk.Label(hdr, textvariable=self._title_var, style="GlassHeader.TLabel").pack(
            side="left", anchor="w"
        )
        ttk.Button(
            hdr, text="Hide", command=self._handle_close, style="GlassTool.TButton"
        ).pack(side="right", padx=(4, 0))
        ttk.Button(
            hdr, text="Copy URL", command=self._copy_url, style="GlassTool.TButton"
        ).pack(side="right", padx=2)
        ttk.Button(
            hdr, text="Open Folder", command=self._open_folder, style="GlassTool.TButton"
        ).pack(side="right", padx=2)
        ttk.Button(
            hdr, text="Open File", command=self._open_file, style="GlassTool.TButton"
        ).pack(side="right", padx=2)
        self._extract_btn = ttk.Button(
            hdr, text="Extract ZIP", command=self._start_extract, style="GlassTool.TButton"
        )
        self._extract_btn.pack(side="right", padx=2)
        ttk.Button(
            hdr, text="Hot-Swap URL", command=self._hot_swap_url, style="GlassTool.TButton"
        ).pack(side="right", padx=2)
        ttk.Button(
            hdr, text="Flight Log", command=self._open_flight_log, style="GlassTool.TButton"
        ).pack(side="right", padx=2)
        ttk.Button(
            hdr, text="Item Limit", command=self._edit_item_limit, style="GlassTool.TButton"
        ).pack(side="right", padx=2)

        ttk.Label(self, textvariable=self._meta_var, style="GlassMuted.TLabel").pack(
            anchor="w", pady=(3, 4)
        )
        self._pbar = ttk.Progressbar(
            self, variable=self._progress_var, maximum=100.0, mode="determinate"
        )
        self._pbar.pack(fill="x", pady=(0, 4))

        # IDM-style parallel connection segment progress map
        self._seg_canvas = tk.Canvas(
            self, height=14, highlightthickness=0, bd=0, bg=palette.panel_bg
        )
        self._seg_canvas.pack(fill="x", pady=(0, 6))
        self._last_seg_dl: DownloadEntity | None = None
        self._seg_canvas.bind("<Configure>", lambda _e: self._draw_segments(self._last_seg_dl))

        info_grid = ttk.Frame(self, style="GlassPanel.TFrame")
        info_grid.pack(fill="x")
        info_grid.columnconfigure(1, weight=1)
        ttk.Label(info_grid, text="Source URL:", style="GlassMuted.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 8)
        )
        ttk.Label(info_grid, textvariable=self._url_var, style="GlassStatus.TLabel").grid(
            row=0, column=1, sticky="ew"
        )
        ttk.Label(info_grid, text="Save Path:", style="GlassMuted.TLabel").grid(
            row=1, column=0, sticky="w", padx=(0, 8), pady=(2, 0)
        )
        ttk.Label(info_grid, textvariable=self._path_var, style="GlassStatus.TLabel").grid(
            row=1, column=1, sticky="ew", pady=(2, 0)
        )

        self._err_lbl = ttk.Label(self, textvariable=self._error_var, style="GlassMuted.TLabel")
        self._err_lbl.pack(anchor="w", pady=(2, 0))

        # Hash verifier strip
        hash_row = ttk.Frame(self, style="GlassPanel.TFrame")
        hash_row.pack(fill="x", pady=(6, 0))
        ttk.Label(hash_row, text="Checksum (SHA-256/MD5):", style="GlassMuted.TLabel").pack(
            side="left", padx=(0, 6)
        )
        self._hash_entry = ttk.Entry(hash_row, textvariable=self._expected_hash_var, width=32)
        self._hash_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self._verify_btn = ttk.Button(
            hash_row, text="Verify File Hash", command=self._start_verify, style="GlassTool.TButton"
        )
        self._verify_btn.pack(side="left")

        ttk.Label(self, textvariable=self._hash_result_var, style="GlassStatus.TLabel").pack(
            anchor="w", pady=(4, 0)
        )

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._seg_canvas.configure(bg=palette.panel_bg)
        self._draw_segments(self._last_seg_dl)

    def _draw_segments(self, dl: DownloadEntity | None) -> None:
        with contextlib.suppress(tk.TclError):
            self._seg_canvas.delete("all")
            w = max(120, self._seg_canvas.winfo_width())
            h = 14
            self._seg_canvas.create_rectangle(
                0, 2, w, h - 2, fill=self._palette.card_bg, outline=self._palette.border
            )
            if dl is None:
                return
            segs = sorted(dl.segments, key=lambda s: s.segment_index)
            if not segs:
                fill_w = round((max(0.0, min(100.0, dl.progress)) / 100.0) * (w - 2))
                if fill_w > 0:
                    self._seg_canvas.create_rectangle(
                        1, 3, 1 + fill_w, h - 3, fill=self._palette.accent, outline=""
                    )
                return
            slot_w = max(4.0, (w - 2) / len(segs))
            for idx, seg in enumerate(segs):
                x0 = 1 + idx * slot_w
                x1 = max(x0 + 2, x0 + slot_w - 2)
                total = max(1, (seg.end_byte - seg.start_byte + 1))
                frac = max(0.0, min(1.0, seg.downloaded_bytes / total))
                if dl.progress >= 100.0:
                    frac = 1.0
                self._seg_canvas.create_rectangle(
                    x0, 3, x1, h - 3, fill=self._palette.panel_bg, outline=""
                )
                if frac > 0:
                    fx1 = x0 + (x1 - x0) * frac
                    self._seg_canvas.create_rectangle(
                        x0, 3, fx1, h - 3, fill=self._palette.accent, outline=""
                    )

    def set_download(self, dl: DownloadEntity | None) -> None:
        self._last_seg_dl = dl
        if dl is None or dl.id is None:
            self._current_id = None
            self._current_url = ""
            self._title_var.set("No download selected")
            self._meta_var.set("Select a download row above to inspect progress, paths, and hash.")
            self._url_var.set("--")
            self._path_var.set("--")
            self._error_var.set("")
            self._progress_var.set(0.0)
            self._hash_result_var.set("SHA-256 / MD5: Select a downloaded file to verify")
            self._draw_segments(None)
            return

        changed = self._current_id != dl.id
        self._current_id = dl.id
        self._current_url = dl.url
        self._title_var.set(dl.filename)
        size_txt = format_bytes(dl.file_size) if dl.file_size > 0 else "Unknown"
        dl_txt = format_bytes(dl.downloaded_size)
        spd_txt = format_speed(dl.speed) if dl.speed > 0 else "--"
        eta_txt = format_eta(dl.eta_seconds)
        seg_count = max(1, len(dl.segments))
        cap_txt = f"{dl.bandwidth_limit_kbps} KB/s" if dl.bandwidth_limit_kbps > 0 else "Unlimited"
        resume_txt = "Yes" if dl.supports_resume else "No"
        self._meta_var.set(
            f"Status: {dl.status.value.upper()}  |  {dl_txt} / {size_txt} ({dl.progress:.1f}%)  |  "
            f"Speed: {spd_txt}  |  ETA: {eta_txt}  |  Segments: {seg_count}  |  "
            f"Resume: {resume_txt}  |  Cap: {cap_txt}"
        )
        self._progress_var.set(max(0.0, min(100.0, float(dl.progress))))
        self._url_var.set(dl.url[:110] + ("..." if len(dl.url) > 110 else ""))
        self._path_var.set(dl.save_path)
        self._error_var.set(f"Last Error: {dl.error_message}" if dl.error_message else "")
        self._draw_segments(dl)
        if changed:
            self._hash_result_var.set("SHA-256 / MD5: Click 'Verify File Hash' to compute")

    def _copy_url(self) -> None:
        if not self._current_url:
            return
        with contextlib.suppress(tk.TclError):
            self.clipboard_clear()
            self.clipboard_append(self._current_url)
            self._hash_result_var.set("Copied source URL to clipboard.")

    def _open_file(self) -> None:
        if self._current_id is not None and self._on_open_file is not None:
            self._on_open_file(self._current_id)

    def _open_folder(self) -> None:
        if self._current_id is not None and self._on_open_folder is not None:
            self._on_open_folder(self._current_id)

    def _handle_close(self) -> None:
        if self._on_close is not None:
            self._on_close()

    def _open_flight_log(self) -> None:
        if self._current_id is not None:
            FlightRecorderDialog(self, self._svc, self._current_id)

    def _hot_swap_url(self) -> None:
        if self._current_id is None:
            return
        new_url = simpledialog.askstring(
            "Hot-Swap Expired / Mirror URL",
            "Enter compatible replacement URL (keeps all downloaded segments):",
            initialvalue=self._current_url,
            parent=self,
        )
        if not new_url or not new_url.strip():
            return
        try:
            updated = self._svc.hot_swap_url(self._current_id, new_url.strip())
            self.set_download(updated)
            self._hash_result_var.set("Hot-swapped URL verified; resuming from saved progress.")
        except Exception as exc:
            self._hash_result_var.set(f"Hot-swap rejected: {exc}")

    def _edit_item_limit(self) -> None:
        if self._current_id is None:
            return
        dl = self._svc.get_download(self._current_id)
        cur = dl.bandwidth_limit_kbps if dl is not None else 0
        val = simpledialog.askinteger(
            "Per-Download Speed Limit",
            "Max speed for this download in KB/s (0 = unlimited):",
            initialvalue=cur,
            minvalue=0,
            maxvalue=1_000_000,
            parent=self,
        )
        if val is not None:
            applied = self._svc.set_download_bandwidth_limit(self._current_id, val)
            updated = self._svc.get_download(self._current_id)
            self.set_download(updated)
            self._hash_result_var.set(
                f"Per-item cap set to {applied} KB/s" if applied > 0 else "Per-item cap: Unlimited"
            )

    def _start_extract(self) -> None:
        if self._current_id is None:
            return
        dl_id = self._current_id
        self._extract_btn.configure(state="disabled")
        self._hash_result_var.set("Extracting ZIP archive safely...")

        def _worker() -> None:
            try:
                out_dir = self._svc.extract_archive(dl_id)
                msg = f"Extracted archive to: {out_dir}"
            except Exception as exc:
                msg = f"Extract failed: {exc}"
            with contextlib.suppress(tk.TclError):
                self.after(0, self._finish_extract, msg)

        threading.Thread(target=_worker, name="fluxdm-zip-extract", daemon=True).start()

    def _finish_extract(self, msg: str) -> None:
        with contextlib.suppress(tk.TclError):
            self._extract_btn.configure(state="normal")
            self._hash_result_var.set(msg)

    def _start_verify(self) -> None:
        if self._current_id is None or self._verifying:
            return
        dl_id = self._current_id
        expected = self._expected_hash_var.get().strip() or None
        self._verifying = True
        self._verify_btn.configure(state="disabled")
        self._hash_result_var.set("Computing streaming SHA-256 and MD5 checksum...")

        def _worker() -> None:
            try:
                res: dict[str, Any] = self._svc.verify_download_checksum(dl_id, expected)
                msg = f"SHA-256: {res['sha256']}  |  MD5: {res['md5']}"
                if res["matched"] is True:
                    msg = f"VERIFIED MATCH ({res['algorithm']})  |  {msg}"
                elif res["matched"] is False:
                    msg = f"HASH MISMATCH ({res['algorithm']})!  |  {msg}"
            except Exception as exc:
                msg = f"Checksum error: {exc}"
            with contextlib.suppress(tk.TclError):
                self.after(0, lambda: self._finish_verify(msg))

        threading.Thread(target=_worker, name="fluxdm-hash-verify", daemon=True).start()

    def _finish_verify(self, msg: str) -> None:
        self._verifying = False
        with contextlib.suppress(tk.TclError):
            self._verify_btn.configure(state="normal")
            self._hash_result_var.set(msg)

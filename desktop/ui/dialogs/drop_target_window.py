"""Floating Always-on-Top IDM-Style Drop Basket Widget."""

from __future__ import annotations

import contextlib
import tkinter as tk
from collections.abc import Callable
from tkinter import messagebox, ttk

from services.download_service import DownloadService
from ui.formatting import format_speed
from ui.themes.theme_manager import ThemeManager


class DropTargetWindow(tk.Toplevel):
    """Compact always-on-top floating basket for instant URL drop/paste queuing."""

    def __init__(
        self,
        parent: tk.Misc,
        download_service: DownloadService,
        *,
        on_added: Callable[[], None] | None = None,
        on_show_main: Callable[[], None] | None = None,
        theme_manager: ThemeManager | None = None,
    ) -> None:
        super().__init__(parent)
        self.title("FluxDM Drop Box")
        if theme_manager is not None:
            theme_manager.style_dialog(self, width=250, height=168)
        else:
            self.geometry("250x168")
        self.attributes("-topmost", True)
        self.resizable(False, False)

        self._svc = download_service
        self._on_added = on_added
        self._on_show_main = on_show_main
        self._speed_var = tk.StringVar(value="Speed: 0 B/s")
        self._status_var = tk.StringVar(value="Drop or Paste URLs here")

        frame = ttk.Frame(self, padding=10, style="GlassPanel.TFrame")
        frame.pack(fill="both", expand=True)

        top = ttk.Frame(frame, style="GlassPanel.TFrame")
        top.pack(fill="x")
        ttk.Label(top, text="FluxDM Drop Box", style="GlassHeader.TLabel").pack(side="left")
        ttk.Button(
            top, text="Main", command=self._show_main, style="GlassTool.TButton"
        ).pack(side="right")

        ttk.Label(frame, textvariable=self._speed_var, style="GlassStatus.TLabel").pack(
            anchor="w", pady=(4, 4)
        )

        self._drop_entry = ttk.Entry(frame)
        self._drop_entry.pack(fill="x", pady=(0, 6))
        self._drop_entry.insert(0, "Paste / drop link & press Enter")
        self._drop_entry.bind("<FocusIn>", self._clear_hint)
        self._drop_entry.bind("<Return>", lambda _e: self._submit_entry())

        btns = ttk.Frame(frame, style="GlassPanel.TFrame")
        btns.pack(fill="x")
        ttk.Button(
            btns, text="Paste & Queue", command=self._paste_and_queue, style="GlassPrimary.TButton"
        ).pack(side="left", fill="x", expand=True, padx=(0, 4))
        ttk.Button(
            btns, text="Add", command=self._submit_entry, style="GlassTool.TButton"
        ).pack(side="right")

        ttk.Label(frame, textvariable=self._status_var, style="GlassMuted.TLabel").pack(
            anchor="w", pady=(6, 0)
        )

    def update_speed(self, bps: float) -> None:
        with contextlib.suppress(tk.TclError):
            self._speed_var.set(f"Speed: {format_speed(bps)}")

    def _clear_hint(self, _evt: object) -> None:
        if self._drop_entry.get().startswith("Paste / drop"):
            self._drop_entry.delete(0, tk.END)

    def _show_main(self) -> None:
        if callable(self._on_show_main):
            self._on_show_main()

    def _paste_and_queue(self) -> None:
        with contextlib.suppress(tk.TclError):
            clip = self.clipboard_get()
            if isinstance(clip, str) and clip.strip():
                self._queue_raw_text(clip.strip())
                return
        self._status_var.set("Clipboard is empty.")

    def _submit_entry(self) -> None:
        raw = self._drop_entry.get().strip()
        if not raw or raw.startswith("Paste / drop"):
            return
        self._queue_raw_text(raw)
        self._drop_entry.delete(0, tk.END)

    def _queue_raw_text(self, raw: str) -> None:
        urls = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        try:
            if len(urls) == 1 and urls[0].lower().startswith("data:"):
                dl = self._svc.add_download(urls[0], start_immediately=True)
                self._status_var.set(f"Queued: {dl.filename}")
            else:
                added, errors = self._svc.add_batch_downloads(urls, start_immediately=True)
                if errors and not added:
                    raise ValueError(errors[0][1])
                self._status_var.set(f"Queued {len(added)} download(s).")
            if callable(self._on_added):
                self._on_added()
        except Exception as exc:
            self._status_var.set("Blocked / invalid URL.")
            messagebox.showerror("Drop Box Rejected URL", str(exc), parent=self)

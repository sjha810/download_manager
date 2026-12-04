"""Concurrent Multi-Mirror CDN Benchmarker & Fastest Mirror Selector Dialog."""

from __future__ import annotations

import contextlib
import threading
import tkinter as tk
from collections.abc import Callable
from tkinter import messagebox, ttk
from typing import Literal

from modules.xray.mirror_racer import MirrorBenchmarkResult
from services.download_service import DownloadService
from ui.formatting import format_bytes
from ui.themes.theme_manager import ThemeManager


class MirrorRaceDialog(tk.Toplevel):
    """Benchmark candidate mirror URLs concurrently, verify parity, and pick fastest CDN."""

    def __init__(
        self,
        parent: tk.Misc,
        download_service: DownloadService,
        *,
        initial_url: str = "",
        on_select_url: Callable[[str], None] | None = None,
        theme_manager: ThemeManager | None = None,
    ) -> None:
        super().__init__(parent)
        self.title("Multi-Mirror Speed Racer & Parity Verifier")
        if theme_manager is not None:
            theme_manager.style_dialog(self, width=820, height=540)
        else:
            self.geometry("820x540")
        if isinstance(parent, tk.Wm):
            self.transient(parent)
        self.grab_set()

        self._svc = download_service
        self._on_select = on_select_url
        self._results: list[MirrorBenchmarkResult] = []
        self._racing = False

        outer = ttk.Frame(self, padding=14)
        outer.pack(fill="both", expand=True)

        ttk.Label(
            outer,
            text=(
                "Paste 2+ candidate mirror URLs (one per line). FluxDM races TTFB + 64 KB burst "
                "throughput while verifying identical size & leading byte fingerprint:"
            ),
            style="GlassMuted.TLabel",
        ).pack(anchor="w", pady=(0, 6))

        self.urls_text = tk.Text(outer, height=5, wrap="none")
        if initial_url.strip():
            self.urls_text.insert("1.0", initial_url.strip())
        self.urls_text.pack(fill="x", pady=(0, 8))

        mid = ttk.Frame(outer)
        mid.pack(fill="x", pady=(0, 8))
        self._status_var = tk.StringVar(value="Ready to race candidate mirrors.")
        ttk.Label(mid, textvariable=self._status_var, style="GlassStatus.TLabel").pack(side="left")
        self._race_btn = ttk.Button(
            mid, text="Race Mirrors", command=self._start_race, style="GlassPrimary.TButton"
        )
        self._race_btn.pack(side="right")

        wrap = ttk.Frame(outer)
        wrap.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(
            wrap,
            columns=("status", "speed", "ttfb", "size", "range", "url"),
            show="headings",
            selectmode="browse",
        )
        specs: tuple[tuple[str, str, int, Literal["w", "e", "center"]], ...] = (
            ("status", "Parity Status", 120, "center"),
            ("speed", "Burst Speed", 100, "e"),
            ("ttfb", "TTFB", 80, "e"),
            ("size", "File Size", 95, "e"),
            ("range", "Range", 70, "center"),
            ("url", "Mirror URL / Error", 320, "w"),
        )
        for col, title, width, anchor in specs:
            self.tree.heading(col, text=title)
            self.tree.column(col, width=width, anchor=anchor)
        self.tree.tag_configure("bad", foreground="#ef4444")
        self.tree.tag_configure("winner", foreground="#22c55e")
        vsb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        foot = ttk.Frame(outer, padding=(0, 10, 0, 0))
        foot.pack(fill="x")
        ttk.Button(foot, text="Close", command=self.destroy, style="GlassTool.TButton").pack(
            side="right", padx=(6, 0)
        )
        ttk.Button(
            foot,
            text="Use Selected Mirror",
            command=self._choose_selected,
            style="GlassPrimary.TButton",
        ).pack(side="right")

    def _start_race(self) -> None:
        raw_lines = [
            ln.strip()
            for ln in self.urls_text.get("1.0", tk.END).splitlines()
            if ln.strip()
        ]
        if not raw_lines or self._racing:
            return
        self._racing = True
        self._race_btn.configure(state="disabled")
        self._status_var.set(f"Benchmarking {len(raw_lines)} mirror(s) concurrently...")

        def _worker() -> None:
            try:
                res = self._svc.benchmark_mirrors(raw_lines)
                with contextlib.suppress(tk.TclError):
                    self.after(0, self._on_race_done, res, None)
            except Exception as exc:
                err_msg = str(exc)
                with contextlib.suppress(tk.TclError):
                    self.after(0, self._on_race_done, [], err_msg)

        threading.Thread(target=_worker, name="fluxdm-mirror-race", daemon=True).start()

    def _on_race_done(self, results: list[MirrorBenchmarkResult], err: str | None) -> None:
        self._racing = False
        with contextlib.suppress(tk.TclError):
            self._race_btn.configure(state="normal")
            for iid in self.tree.get_children(""):
                self.tree.delete(iid)
            self._results = results
            if err is not None:
                self._status_var.set(f"Race error: {err}")
                return

            healthy_cnt = sum(1 for r in results if r.healthy)
            self._status_var.set(f"Verified {healthy_cnt}/{len(results)} compatible mirror(s).")
            for idx, r in enumerate(results):
                status_txt = (
                    "FASTEST OK"
                    if (idx == 0 and r.healthy)
                    else ("Verified OK" if r.healthy else "REJECTED")
                )
                spd_txt = f"{r.burst_kbps:.1f} KB/s" if r.healthy else "--"
                ttfb_txt = f"{r.ttfb_ms:.0f} ms"
                size_txt = format_bytes(r.file_size) if r.file_size is not None else "Unknown"
                rng_txt = "Yes" if r.accept_ranges else "No"
                detail = r.final_url if r.healthy else f"{r.url} ({r.error})"
                tag = ("winner",) if (idx == 0 and r.healthy) else (() if r.healthy else ("bad",))
                self.tree.insert(
                    "",
                    "end",
                    iid=str(idx),
                    values=(status_txt, spd_txt, ttfb_txt, size_txt, rng_txt, detail),
                    tags=tag,
                )
            if results and results[0].healthy:
                self.tree.selection_set("0")

    def _choose_selected(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        r = self._results[int(sel[0])]
        if not r.healthy:
            messagebox.showwarning(
                "Unsafe / Offline Mirror",
                f"Cannot select rejected mirror: {r.error}",
                parent=self,
            )
            return
        if callable(self._on_select):
            self._on_select(r.final_url)
        self.destroy()

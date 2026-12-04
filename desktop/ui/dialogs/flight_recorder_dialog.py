"""Per-Download Black-Box Flight Recorder & Bottleneck Diagnosis Dialog."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from services.download_service import DownloadService
from ui.themes.theme_manager import ThemeManager


class FlightRecorderDialog(tk.Toplevel):
    """Display telemetry diagnostics, peak speeds, and event timeline for one download."""

    def __init__(
        self,
        parent: tk.Misc,
        download_service: DownloadService,
        download_id: int,
        *,
        theme_manager: ThemeManager | None = None,
    ) -> None:
        super().__init__(parent)
        self._svc = download_service
        self._dl_id = download_id
        report = self._svc.get_flight_report(download_id)

        self.title(f"Flight Recorder — {report.filename}")
        if theme_manager is not None:
            theme_manager.style_dialog(self, width=780, height=520)
        else:
            self.geometry("780x520")
        if isinstance(parent, tk.Wm):
            self.transient(parent)
        self.grab_set()

        outer = ttk.Frame(self, padding=14)
        outer.pack(fill="both", expand=True)

        cap_txt = (
            f"{report.bandwidth_limit_kbps} KB/s"
            if report.bandwidth_limit_kbps > 0
            else "Unlimited"
        )
        summary = (
            f"Peak Speed: {report.peak_speed_kbps:.1f} KB/s  |  "
            f"Segments: {report.segment_count}  |  "
            f"Range Resume: {'Yes' if report.supports_ranges else 'No'}  |  "
            f"Retries: {report.retry_count}  |  Cap: {cap_txt}"
        )
        ttk.Label(outer, text=summary, style="GlassHeader.TLabel").pack(anchor="w", pady=(0, 8))

        diag_box = ttk.LabelFrame(outer, text="Automated Bottleneck Diagnosis", padding=8)
        diag_box.pack(fill="x", pady=(0, 8))
        for line in report.diagnosis:
            ttk.Label(diag_box, text=f"- {line}", style="GlassStatus.TLabel").pack(
                anchor="w", pady=1
            )

        wrap = ttk.Frame(outer)
        wrap.pack(fill="both", expand=True)
        tree = ttk.Treeview(
            wrap,
            columns=("time", "stage", "speed", "message"),
            show="headings",
        )
        for col, title, width in (
            ("time", "Time (UTC)", 145),
            ("stage", "Stage", 85),
            ("speed", "Speed", 90),
            ("message", "Telemetry Event", 420),
        ):
            tree.heading(col, text=title)
            tree.column(col, width=width)
        vsb = ttk.Scrollbar(wrap, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        for evt in report.events:
            tree.insert(
                "",
                "end",
                values=(evt.timestamp_utc, evt.stage, f"{evt.speed_kbps:.1f} KB/s", evt.message),
            )

        foot = ttk.Frame(outer, padding=(0, 10, 0, 0))
        foot.pack(fill="x")
        ttk.Button(
            foot,
            text="Export Flight Report (JSON)",
            command=self._export,
            style="GlassTool.TButton",
        ).pack(side="left")
        ttk.Button(foot, text="Close", command=self.destroy, style="GlassPrimary.TButton").pack(
            side="right"
        )

    def _export(self) -> None:
        chosen = filedialog.asksaveasfilename(
            parent=self,
            defaultextension=".json",
            filetypes=[("JSON Report", "*.json")],
        )
        if not chosen:
            return
        out = self._svc.export_flight_report(self._dl_id, Path(chosen))
        messagebox.showinfo("Flight Report Saved", f"Exported report to:\n{out}", parent=self)

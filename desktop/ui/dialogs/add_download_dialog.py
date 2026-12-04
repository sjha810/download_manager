"""Modern tabbed dialog for adding single, inspected, scheduled, or batch downloads."""

from __future__ import annotations

import contextlib
import threading
import tkinter as tk
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

from domain.enums import RecurrenceType
from services.download_service import DownloadService
from ui.dialogs.mirror_race_dialog import MirrorRaceDialog
from ui.dialogs.remote_zip_dialog import RemoteZipXRayDialog
from ui.formatting import format_bytes
from ui.themes.theme_manager import ThemeManager


class AddDownloadDialog(tk.Toplevel):
    """Modal dialog for creating single or batch downloads with URL probing and scheduling."""

    def __init__(
        self,
        parent: tk.Misc,
        download_service: DownloadService,
        *,
        initial_url: str = "",
        video_mode: bool = False,
        on_added: object | None = None,
        theme_manager: ThemeManager | None = None,
    ) -> None:
        super().__init__(parent)
        self.title("Add Video / Media Download" if video_mode else "Add New Download")
        if theme_manager is not None:
            theme_manager.style_dialog(self, width=700, height=620)
        else:
            self.geometry("700x620")
        if isinstance(parent, tk.Wm):
            self.transient(parent)
        self.grab_set()

        self._svc = download_service
        self._on_added = on_added
        self._video_mode = video_mode
        self._theme_manager = theme_manager
        self._probing = False

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=14, pady=(12, 8))

        single_tab = ttk.Frame(nb, padding=14)
        batch_tab = ttk.Frame(nb, padding=14)
        nb.add(single_tab, text="Single URL")
        nb.add(batch_tab, text="Batch URLs")

        self._build_single_tab(single_tab, initial_url=initial_url, video_mode=video_mode)
        self._build_batch_tab(batch_tab)

        self.url_entry.focus_set()

    def _build_single_tab(
        self, frame: ttk.Frame, *, initial_url: str, video_mode: bool
    ) -> None:
        frame.columnconfigure(1, weight=1)

        ttk.Label(frame, text="Download URL:").grid(row=0, column=0, sticky="w", pady=(0, 4))
        url_row = ttk.Frame(frame)
        url_row.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        self.url_var = tk.StringVar(value=initial_url)
        self.url_entry = ttk.Entry(url_row, textvariable=self.url_var)
        self.url_entry.pack(side="left", fill="x", expand=True)
        ttk.Button(
            url_row, text="Paste", command=self._paste_clipboard, style="GlassTool.TButton"
        ).pack(side="left", padx=(6, 0))
        self._probe_btn = ttk.Button(
            url_row, text="Inspect URL", command=self._inspect_url, style="GlassTool.TButton"
        )
        self._probe_btn.pack(side="left", padx=(6, 0))
        ttk.Button(
            url_row, text="X-Ray ZIP", command=self._open_zip_xray, style="GlassTool.TButton"
        ).pack(side="left", padx=(6, 0))
        ttk.Button(
            url_row, text="Mirror Race", command=self._open_mirror_race, style="GlassTool.TButton"
        ).pack(side="left", padx=(6, 0))

        self.probe_status_var = tk.StringVar(
            value="Tip: Click 'Inspect URL' to preview file size & resume support before starting."
        )
        ttk.Label(frame, textvariable=self.probe_status_var, style="GlassMuted.TLabel").grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(0, 8)
        )

        ttk.Label(frame, text="Custom File Name (optional):").grid(
            row=3, column=0, sticky="w", pady=4
        )
        self.filename_var = tk.StringVar()
        ttk.Entry(frame, textvariable=self.filename_var).grid(
            row=3, column=1, sticky="ew", pady=4
        )

        ttk.Label(frame, text="Category:").grid(row=4, column=0, sticky="w", pady=4)
        categories = ["Auto"] + [c.name for c in self._svc.list_categories()]
        self.category_var = tk.StringVar(value="Videos" if video_mode else "Auto")
        ttk.Combobox(
            frame, textvariable=self.category_var, values=categories, state="readonly", width=24
        ).grid(row=4, column=1, sticky="w", pady=4)

        ttk.Label(frame, text="Save Folder (optional):").grid(row=5, column=0, sticky="w", pady=4)
        dest_row = ttk.Frame(frame)
        dest_row.grid(row=5, column=1, sticky="ew", pady=4)
        self.dest_var = tk.StringVar()
        ttk.Entry(dest_row, textvariable=self.dest_var).pack(side="left", fill="x", expand=True)
        ttk.Button(
            dest_row, text="Browse...", command=self._browse_folder, style="GlassTool.TButton"
        ).pack(side="left", padx=(6, 0))

        ttk.Label(frame, text="Queue:").grid(row=6, column=0, sticky="w", pady=4)
        queues = [q.name for q in self._svc.queue_manager.list_queues()] or ["Default"]
        self.queue_var = tk.StringVar(value=queues[0])
        ttk.Combobox(
            frame, textvariable=self.queue_var, values=queues, state="readonly", width=24
        ).grid(row=6, column=1, sticky="w", pady=4)

        ttk.Label(frame, text="Speed Limit (KB/s, 0=unlimited):").grid(
            row=7, column=0, sticky="w", pady=4
        )
        self.limit_var = tk.IntVar(value=0)
        ttk.Spinbox(frame, from_=0, to=1_000_000, textvariable=self.limit_var, width=12).grid(
            row=7, column=1, sticky="w", pady=4
        )

        self.is_video_var = tk.BooleanVar(value=video_mode)
        ttk.Checkbutton(
            frame,
            text="Inspect as Video / Audio / Non-DRM HLS Media",
            variable=self.is_video_var,
        ).grid(row=8, column=0, columnspan=2, sticky="w", pady=(6, 4))

        self.schedule_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            frame,
            text="Schedule for later (UTC YYYY-MM-DD HH:MM)",
            variable=self.schedule_var,
            command=self._toggle_schedule_fields,
        ).grid(row=9, column=0, columnspan=2, sticky="w", pady=4)

        sched_frame = ttk.Frame(frame)
        sched_frame.grid(row=10, column=0, columnspan=2, sticky="ew", pady=4)
        default_time = (datetime.now(UTC) + timedelta(minutes=15)).strftime("%Y-%m-%d %H:%M")
        self.sched_time_var = tk.StringVar(value=default_time)
        self.sched_entry = ttk.Entry(sched_frame, textvariable=self.sched_time_var, width=22)
        self.sched_entry.pack(side="left")

        self.recurrence_var = tk.StringVar(value=RecurrenceType.ONCE.value)
        self.rec_combo = ttk.Combobox(
            sched_frame,
            textvariable=self.recurrence_var,
            values=[r.value for r in RecurrenceType],
            state="readonly",
            width=12,
        )
        self.rec_combo.pack(side="left", padx=(8, 0))
        self._toggle_schedule_fields()

        ttk.Label(frame, text="Referer URL (optional):").grid(row=11, column=0, sticky="w", pady=4)
        self.referer_var = tk.StringVar()
        ttk.Entry(frame, textvariable=self.referer_var).grid(row=11, column=1, sticky="ew", pady=4)

        ttk.Label(frame, text="Custom User-Agent (optional):").grid(
            row=12, column=0, sticky="w", pady=4
        )
        self.ua_var = tk.StringVar()
        ttk.Entry(frame, textvariable=self.ua_var).grid(row=12, column=1, sticky="ew", pady=4)

        ttk.Label(frame, text="Expected SHA-256 / MD5 (optional):").grid(
            row=13, column=0, sticky="w", pady=4
        )
        hash_wrap = ttk.Frame(frame)
        hash_wrap.grid(row=13, column=1, sticky="ew", pady=4)
        self.checksum_var = tk.StringVar()
        ttk.Entry(hash_wrap, textvariable=self.checksum_var).pack(
            side="left", fill="x", expand=True
        )
        self._sidecar_btn = ttk.Button(
            hash_wrap,
            text="Find .sha256",
            command=self._find_sidecar_checksum,
            style="GlassTool.TButton",
        )
        self._sidecar_btn.pack(side="left", padx=(6, 0))

        btn_row = ttk.Frame(frame)
        btn_row.grid(row=14, column=0, columnspan=2, sticky="e", pady=(14, 0))
        ttk.Button(
            btn_row, text="Cancel", command=self.destroy, style="GlassTool.TButton"
        ).pack(side="right", padx=(6, 0))
        ttk.Button(
            btn_row,
            text="Add & Pause",
            command=lambda: self._submit(start=False),
            style="GlassTool.TButton",
        ).pack(side="right", padx=(6, 0))
        ttk.Button(
            btn_row,
            text="Start Download",
            command=lambda: self._submit(start=True),
            style="GlassPrimary.TButton",
        ).pack(side="right")

    def _build_batch_tab(self, frame: ttk.Frame) -> None:
        frame.columnconfigure(1, weight=1)
        frame.rowconfigure(1, weight=1)

        top = ttk.Frame(frame)
        top.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        ttk.Label(top, text="Paste HTTP/HTTPS URLs (one per line or mixed text):").pack(
            side="left"
        )
        ttk.Button(
            top,
            text="Paste & Extract URLs",
            command=self._paste_extract_batch,
            style="GlassTool.TButton",
        ).pack(side="right")

        self.batch_text = tk.Text(frame, height=8, wrap="word")
        self.batch_text.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=(0, 10))

        ttk.Label(frame, text="Batch Category:").grid(row=2, column=0, sticky="w", pady=4)
        categories = ["Auto"] + [c.name for c in self._svc.list_categories()]
        self.batch_category_var = tk.StringVar(value="Auto")
        ttk.Combobox(
            frame,
            textvariable=self.batch_category_var,
            values=categories,
            state="readonly",
            width=24,
        ).grid(row=2, column=1, sticky="w", pady=4)

        ttk.Label(frame, text="Batch Queue:").grid(row=3, column=0, sticky="w", pady=4)
        queues = [q.name for q in self._svc.queue_manager.list_queues()] or ["Default"]
        self.batch_queue_var = tk.StringVar(value=queues[0])
        ttk.Combobox(
            frame, textvariable=self.batch_queue_var, values=queues, state="readonly", width=24
        ).grid(row=3, column=1, sticky="w", pady=4)

        b_btns = ttk.Frame(frame)
        b_btns.grid(row=4, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(
            b_btns, text="Cancel", command=self.destroy, style="GlassTool.TButton"
        ).pack(side="right", padx=(6, 0))
        ttk.Button(
            b_btns,
            text="Add All Paused",
            command=lambda: self._submit_batch(start=False),
            style="GlassTool.TButton",
        ).pack(side="right", padx=(6, 0))
        ttk.Button(
            b_btns,
            text="Start All Downloads",
            command=lambda: self._submit_batch(start=True),
            style="GlassPrimary.TButton",
        ).pack(side="right")

    def _paste_clipboard(self) -> None:
        with contextlib.suppress(tk.TclError):
            clip = self.clipboard_get()
            if isinstance(clip, str):
                self.url_var.set(clip.strip())

    def _paste_extract_batch(self) -> None:
        with contextlib.suppress(tk.TclError):
            clip = self.clipboard_get()
            if isinstance(clip, str):
                urls = self._svc.extract_urls_from_text(clip)
                if urls:
                    existing = self.batch_text.get("1.0", tk.END).strip()
                    joined = "\n".join(urls)
                    self.batch_text.delete("1.0", tk.END)
                    self.batch_text.insert("1.0", f"{existing}\n{joined}".strip())

    def _inspect_url(self) -> None:
        url = self.url_var.get().strip()
        if not url or self._probing:
            return
        self._probing = True
        self._probe_btn.configure(state="disabled")
        self.probe_status_var.set("Inspecting remote headers...")

        def _worker() -> None:
            try:
                info: dict[str, Any] = self._svc.probe_url(url)
                with contextlib.suppress(tk.TclError):
                    self.after(0, self._apply_probe_result, info, None)
            except Exception as exc:
                err_msg = str(exc)
                with contextlib.suppress(tk.TclError):
                    self.after(0, self._apply_probe_result, None, err_msg)

        threading.Thread(target=_worker, name="fluxdm-url-probe", daemon=True).start()

    def _apply_probe_result(self, info: dict[str, Any] | None, err: str | None) -> None:
        self._probing = False
        with contextlib.suppress(tk.TclError):
            self._probe_btn.configure(state="normal")
            if err is not None or info is None:
                self.probe_status_var.set(f"Probe failed: {err}")
                return
            size_val = info.get("file_size")
            size_txt = (
                format_bytes(size_val)
                if isinstance(size_val, int) and size_val > 0
                else "Unknown"
            )
            res_txt = "Yes" if info.get("accept_ranges") else "No"
            magic = info.get("magic_type") or info.get("content_type") or "unknown"
            risk = info.get("risk_level") or "SAFE"
            warnings = info.get("warnings") or []
            status_msg = (
                f"Detected: {info['filename']}  |  Size: {size_txt}  |  "
                f"Resume: {res_txt}  |  Magic: {magic}  |  Audit: {risk}"
            )
            if warnings:
                status_msg += f" — {warnings[0]}"
            self.probe_status_var.set(status_msg)
            if not self.filename_var.get().strip():
                self.filename_var.set(str(info["filename"]))
            if self.category_var.get() == "Auto" and info.get("category"):
                self.category_var.set(str(info["category"]))

    def _open_zip_xray(self) -> None:
        RemoteZipXRayDialog(
            self,
            self._svc,
            initial_url=self.url_var.get().strip(),
            theme_manager=self._theme_manager,
        )

    def _open_mirror_race(self) -> None:
        MirrorRaceDialog(
            self,
            self._svc,
            initial_url=self.url_var.get().strip(),
            on_select_url=lambda chosen: self.url_var.set(chosen),
            theme_manager=self._theme_manager,
        )

    def _find_sidecar_checksum(self) -> None:
        url = self.url_var.get().strip()
        if not url:
            return
        self._sidecar_btn.configure(state="disabled")
        self.probe_status_var.set("Checking origin for .sha256 / SHA256SUMS sidecar...")
        fname = self.filename_var.get().strip() or None

        def _worker() -> None:
            try:
                match = self._svc.discover_sidecar_checksum(url, filename=fname)
                with contextlib.suppress(tk.TclError):
                    self.after(0, self._on_sidecar_found, match, None)
            except Exception as exc:
                err_msg = str(exc)
                with contextlib.suppress(tk.TclError):
                    self.after(0, self._on_sidecar_found, None, err_msg)

        threading.Thread(target=_worker, name="fluxdm-sidecar-hash", daemon=True).start()

    def _on_sidecar_found(self, match: object | None, err: str | None) -> None:
        with contextlib.suppress(tk.TclError):
            self._sidecar_btn.configure(state="normal")
            if err is not None:
                self.probe_status_var.set(f"Sidecar probe error: {err}")
                return
            if match is None:
                self.probe_status_var.set("No .sha256 / SHA256SUMS / .md5 sidecar found.")
                return
            algo = getattr(match, "algorithm", "sha256")
            digest = getattr(match, "digest", "")
            src = getattr(match, "source_url", "")
            self.checksum_var.set(digest)
            self.probe_status_var.set(f"Auto-bound {algo.upper()} from sidecar: {src}")

    def _browse_folder(self) -> None:
        chosen = filedialog.askdirectory(parent=self)
        if chosen:
            self.dest_var.set(chosen)

    def _toggle_schedule_fields(self) -> None:
        state = "normal" if self.schedule_var.get() else "disabled"
        self.sched_entry.configure(state=state)
        self.rec_combo.configure(state="readonly" if self.schedule_var.get() else "disabled")

    def _submit(self, *, start: bool) -> None:
        url = self.url_var.get().strip()
        if not url:
            messagebox.showwarning("Missing URL", "Please enter an HTTP/HTTPS URL.", parent=self)
            return

        dest_dir = Path(self.dest_var.get().strip()) if self.dest_var.get().strip() else None
        cat = None if self.category_var.get() == "Auto" else self.category_var.get()
        fname = self.filename_var.get().strip() or None
        referer = self.referer_var.get().strip() or None
        ua = self.ua_var.get().strip()
        extra_headers = {"User-Agent": ua} if ua else None
        expected_hash = self.checksum_var.get().strip()

        try:
            if self.is_video_var.get():
                dl, _ = self._svc.add_video_download(
                    url, destination_dir=dest_dir, custom_filename=fname
                )
            else:
                should_start = start and not self.schedule_var.get()
                dl = self._svc.add_download(
                    url,
                    filename=fname,
                    destination_dir=dest_dir,
                    category_name=cat,
                    queue_name=self.queue_var.get(),
                    referer=referer,
                    bandwidth_limit_kbps=max(0, int(self.limit_var.get())),
                    start_immediately=should_start,
                    extra_headers=extra_headers,
                )
                if expected_hash and dl.id is not None:
                    self._svc.register_expected_checksum(dl.id, expected_hash)
                if self.schedule_var.get() and dl.id is not None:
                    when = datetime.strptime(self.sched_time_var.get().strip(), "%Y-%m-%d %H:%M")
                    self._svc.schedule_download(
                        dl.id,
                        when,
                        recurrence=RecurrenceType(self.recurrence_var.get()),
                    )
        except Exception as exc:
            messagebox.showerror("Download Error", str(exc), parent=self)
            return

        if callable(self._on_added):
            self._on_added()
        self.destroy()

    def _submit_batch(self, *, start: bool) -> None:
        raw = self.batch_text.get("1.0", tk.END)
        urls = self._svc.extract_urls_from_text(raw)
        if not urls:
            messagebox.showwarning(
                "No URLs Found",
                "Paste one or more valid http:// or https:// URLs.",
                parent=self,
            )
            return
        cat = None if self.batch_category_var.get() == "Auto" else self.batch_category_var.get()
        added, errors = self._svc.add_batch_downloads(
            urls,
            category_name=cat,
            queue_name=self.batch_queue_var.get(),
            start_immediately=start,
        )
        if errors:
            messagebox.showwarning(
                "Batch Partially Added",
                f"Added {len(added)} download(s); {len(errors)} failed:\n"
                + "\n".join(f"{u}: {e}" for u, e in errors[:5]),
                parent=self,
            )
        if callable(self._on_added):
            self._on_added()
        if added:
            self.destroy()

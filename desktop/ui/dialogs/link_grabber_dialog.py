"""Site Link Grabber dialog for scanning webpages and batch-queuing discovered resources."""

from __future__ import annotations

import contextlib
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from services.download_service import DownloadService
from ui.themes.theme_manager import ThemeManager


class LinkGrabberDialog(tk.Toplevel):
    """Scan a webpage URL, filter discovered links by category/keyword, and queue selections."""

    def __init__(
        self,
        parent: tk.Misc,
        download_service: DownloadService,
        *,
        on_added: object | None = None,
        theme_manager: ThemeManager | None = None,
    ) -> None:
        super().__init__(parent)
        self.title("Site Link Grabber & Harvester")
        if theme_manager is not None:
            theme_manager.style_dialog(self, width=820, height=560)
        else:
            self.geometry("820x560")
        if isinstance(parent, tk.Wm):
            self.transient(parent)
        self.grab_set()

        self._svc = download_service
        self._on_added = on_added
        self._all_items: list[dict[str, str]] = []
        self._scanning = False

        outer = ttk.Frame(self, padding=14)
        outer.pack(fill="both", expand=True)

        # URL bar
        top = ttk.Frame(outer)
        top.pack(fill="x", pady=(0, 8))
        ttk.Label(top, text="Webpage URL:").pack(side="left", padx=(0, 6))
        self.page_url_var = tk.StringVar()
        self.url_entry = ttk.Entry(top, textvariable=self.page_url_var)
        self.url_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        ttk.Button(
            top, text="Paste", command=self._paste_url, style="GlassTool.TButton"
        ).pack(side="left", padx=(0, 6))
        self._scan_btn = ttk.Button(
            top, text="Scan Page", command=self._start_scan, style="GlassPrimary.TButton"
        )
        self._scan_btn.pack(side="left")

        # Filter bar
        flt = ttk.Frame(outer)
        flt.pack(fill="x", pady=(0, 8))
        ttk.Label(flt, text="Filter Keyword:").pack(side="left", padx=(0, 6))
        self.keyword_var = tk.StringVar()
        self.keyword_var.trace_add("write", lambda *_a: self._apply_filters())
        ttk.Entry(flt, textvariable=self.keyword_var, width=24).pack(side="left", padx=(0, 12))

        ttk.Label(flt, text="Category:").pack(side="left", padx=(0, 6))
        cats = ["All"] + [c.name for c in self._svc.list_categories()]
        self.cat_var = tk.StringVar(value="All")
        cat_combo = ttk.Combobox(
            flt, textvariable=self.cat_var, values=cats, state="readonly", width=16
        )
        cat_combo.pack(side="left")
        cat_combo.bind("<<ComboboxSelected>>", lambda _e: self._apply_filters())

        self._status_var = tk.StringVar(
            value="Enter a URL and click 'Scan Page' to discover links."
        )
        ttk.Label(flt, textvariable=self._status_var, style="GlassMuted.TLabel").pack(
            side="right"
        )

        # Results table
        tree_wrap = ttk.Frame(outer)
        tree_wrap.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(
            tree_wrap,
            columns=("filename", "category", "tag", "url"),
            show="headings",
            selectmode="extended",
        )
        for col, title, w in (
            ("filename", "Detected File", 220),
            ("category", "Category", 100),
            ("tag", "Tag", 70),
            ("url", "URL", 380),
        ):
            self.tree.heading(col, text=title)
            self.tree.column(col, width=w)
        vsb = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        # Footer actions
        foot = ttk.Frame(outer, padding=(0, 10, 0, 0))
        foot.pack(fill="x")
        ttk.Button(
            foot, text="Select All", command=self._select_all, style="GlassTool.TButton"
        ).pack(side="left", padx=(0, 6))
        ttk.Button(
            foot, text="Select None", command=self._select_none, style="GlassTool.TButton"
        ).pack(side="left")

        ttk.Button(
            foot, text="Close", command=self.destroy, style="GlassTool.TButton"
        ).pack(side="right", padx=(6, 0))
        ttk.Button(
            foot,
            text="Add Paused",
            command=lambda: self._queue_selected(start=False),
            style="GlassTool.TButton",
        ).pack(side="right", padx=(6, 0))
        ttk.Button(
            foot,
            text="Start Selected",
            command=lambda: self._queue_selected(start=True),
            style="GlassPrimary.TButton",
        ).pack(side="right")

        self.url_entry.focus_set()

    def _paste_url(self) -> None:
        with contextlib.suppress(tk.TclError):
            clip = self.clipboard_get()
            if isinstance(clip, str):
                self.page_url_var.set(clip.strip())

    def _start_scan(self) -> None:
        url = self.page_url_var.get().strip()
        if not url or self._scanning:
            return
        self._scanning = True
        self._scan_btn.configure(state="disabled")
        self._status_var.set("Scanning page links...")

        def _worker() -> None:
            try:
                items = self._svc.scan_webpage_links(url)
                with contextlib.suppress(tk.TclError):
                    self.after(0, self._on_scan_done, items, None)
            except Exception as exc:
                err_msg = str(exc)
                with contextlib.suppress(tk.TclError):
                    self.after(0, self._on_scan_done, [], err_msg)

        threading.Thread(target=_worker, name="fluxdm-site-grabber", daemon=True).start()

    def _on_scan_done(self, items: list[dict[str, str]], err: str | None) -> None:
        self._scanning = False
        with contextlib.suppress(tk.TclError):
            self._scan_btn.configure(state="normal")
            if err is not None:
                self._status_var.set(f"Scan error: {err}")
                return
            self._all_items = items
            self._apply_filters()

    def _apply_filters(self) -> None:
        for iid in self.tree.get_children(""):
            self.tree.delete(iid)
        kw = self.keyword_var.get().strip().lower()
        cat = self.cat_var.get()
        shown = 0
        for idx, item in enumerate(self._all_items):
            if cat != "All" and item["category"] != cat:
                continue
            if kw and kw not in item["filename"].lower() and kw not in item["url"].lower():
                continue
            self.tree.insert(
                "",
                "end",
                iid=str(idx),
                values=(item["filename"], item["category"], item["tag"], item["url"]),
            )
            shown += 1
        self._status_var.set(f"Showing {shown} of {len(self._all_items)} links")

    def _select_all(self) -> None:
        children = self.tree.get_children("")
        if children:
            self.tree.selection_set(children)

    def _select_none(self) -> None:
        self.tree.selection_remove(*self.tree.selection())

    def _queue_selected(self, *, start: bool) -> None:
        sel = self.tree.selection()
        if not sel:
            messagebox.showwarning(
                "No Selection", "Select one or more discovered links first.", parent=self
            )
            return
        urls: list[str] = []
        for iid in sel:
            vals = self.tree.item(iid, "values")
            if isinstance(vals, tuple) and len(vals) >= 4:
                urls.append(str(vals[3]))
        added, errors = self._svc.add_batch_downloads(urls, start_immediately=start)
        if errors:
            messagebox.showwarning(
                "Partially Added",
                f"Queued {len(added)} URL(s); {len(errors)} skipped.",
                parent=self,
            )
        if callable(self._on_added):
            self._on_added()
        if added:
            self.destroy()

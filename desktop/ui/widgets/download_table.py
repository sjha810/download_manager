"""Sortable, filterable, multi-select download table with customizable columns and context menu."""

from __future__ import annotations

import contextlib
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk
from typing import Any, Literal

from domain.entities import DownloadEntity
from ui.formatting import format_bytes, format_datetime, format_eta, format_speed
from ui.themes.theme_manager import DARK_PALETTE, ThemePalette

AnchorType = Literal["w", "e", "center"]

ALL_COLUMNS: list[tuple[str, str, int, AnchorType]] = [
    ("filename", "File Name", 240, "w"),
    ("file_size", "File Size", 95, "e"),
    ("downloaded_size", "Downloaded", 100, "e"),
    ("progress", "Progress", 85, "e"),
    ("speed", "Speed", 95, "e"),
    ("eta", "ETA", 80, "e"),
    ("status", "Status", 95, "center"),
    ("category", "Category", 95, "center"),
    ("created_at", "Date Added", 130, "center"),
]


class DownloadTable(ttk.Frame):
    """Reusable Treeview wrapper for managing download rows."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        visible_columns: list[str] | None = None,
        on_selection_change: Callable[[list[int]], None] | None = None,
        on_double_click: Callable[[int], None] | None = None,
        context_menu_builder: Callable[[tk.Menu, list[int]], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self._on_selection_change = on_selection_change
        self._on_double_click = on_double_click
        self._context_menu_builder = context_menu_builder

        self._rows_by_id: dict[int, DownloadEntity] = {}
        self._sort_col: str = "created_at"
        self._sort_reverse: bool = True
        self._palette: ThemePalette = DARK_PALETTE
        self._visible_columns = list(visible_columns or [c[0] for c in ALL_COLUMNS])

        col_ids = [c[0] for c in ALL_COLUMNS]
        self.tree = ttk.Treeview(
            self,
            columns=col_ids,
            show="headings",
            selectmode="extended",
        )
        for col_id, heading, width, anchor in ALL_COLUMNS:
            self.tree.heading(
                col_id,
                text=heading,
                command=self._make_sort_cmd(col_id),
            )
            self.tree.column(col_id, width=width, minwidth=60, anchor=anchor)

        self.vsb = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        self.hsb = ttk.Scrollbar(self, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=self.vsb.set, xscrollcommand=self.hsb.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        self.vsb.grid(row=0, column=1, sticky="ns")
        self.hsb.grid(row=1, column=0, sticky="ew")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)

        self._empty_label = ttk.Label(
            self,
            text=(
                "No downloads in this view.\n"
                "Click '+ Add URL' or press Ctrl+N to start a download."
            ),
            justify="center",
            style="GlassMuted.TLabel",
        )

        self.tree.bind("<<TreeviewSelect>>", self._handle_select)
        self.tree.bind("<Double-1>", self._handle_double_click)
        self.tree.bind("<Button-3>", self._handle_right_click)
        self.apply_palette(self._palette)
        self.set_visible_columns(self._visible_columns)

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.tree.tag_configure("downloading", foreground=palette.highlight_border)
        self.tree.tag_configure("completed", foreground=palette.success)
        self.tree.tag_configure("paused", foreground=palette.warning)
        self.tree.tag_configure("failed", foreground=palette.danger)
        self.tree.tag_configure("queued", foreground=palette.muted)
        self.tree.tag_configure("scheduled", foreground=palette.muted)
        self.tree.tag_configure("trashed", foreground=palette.muted)

    def set_visible_columns(self, columns: list[str]) -> None:
        valid = [c for c in columns if any(spec[0] == c for spec in ALL_COLUMNS)]
        if not valid:
            valid = ["filename", "progress", "status"]
        self._visible_columns = valid
        self.tree["displaycolumns"] = valid

    def set_items(self, items: list[DownloadEntity]) -> None:
        selected = set(self.selected_ids())
        self._rows_by_id = {d.id: d for d in items if d.id is not None}
        sorted_items = self._sort_items(list(self._rows_by_id.values()))

        existing_iids = set(self.tree.get_children(""))
        desired_iids = [str(d.id) for d in sorted_items if d.id is not None]

        for iid in existing_iids - set(desired_iids):
            self.tree.delete(iid)

        for idx, dl in enumerate(sorted_items):
            assert dl.id is not None
            iid = str(dl.id)
            vals = self._row_values(dl)
            tag = (dl.status.value,)
            if self.tree.exists(iid):
                self.tree.item(iid, values=vals, tags=tag)
                self.tree.move(iid, "", idx)
            else:
                self.tree.insert("", idx, iid=iid, values=vals, tags=tag)

        restored = [str(did) for did in selected if self.tree.exists(str(did))]
        if restored:
            self.tree.selection_set(restored)

        if sorted_items:
            self._empty_label.place_forget()
        else:
            self._empty_label.place(relx=0.5, rely=0.45, anchor="center")

    def update_row(self, dl: DownloadEntity) -> None:
        if dl.id is None:
            return
        self._rows_by_id[dl.id] = dl
        iid = str(dl.id)
        if self.tree.exists(iid):
            self.tree.item(iid, values=self._row_values(dl), tags=(dl.status.value,))

    def selected_ids(self) -> list[int]:
        ids: list[int] = []
        for iid in self.tree.selection():
            with contextlib.suppress(ValueError):
                ids.append(int(iid))
        return ids

    def select_all(self) -> None:
        children = self.tree.get_children("")
        if children:
            self.tree.selection_set(children)

    def _row_values(self, dl: DownloadEntity) -> tuple[str, ...]:
        size_str = format_bytes(dl.file_size) if dl.file_size > 0 else "Unknown"
        dl_str = format_bytes(dl.downloaded_size)
        pct = max(0.0, min(100.0, float(dl.progress)))
        filled = int(round((pct / 100.0) * 8))
        bar = f"{'█' * filled}{'░' * (8 - filled)}"
        prog_str = f"{bar} {pct:5.1f}%"
        spd_str = format_speed(dl.speed) if dl.speed > 0 else "--"
        eta_str = format_eta(dl.eta_seconds)
        status_badges = {
            "downloading": "● Downloading",
            "completed": "✓ Completed",
            "paused": "⏸ Paused",
            "failed": "! Failed",
            "queued": "◷ Queued",
            "scheduled": "⏱ Scheduled",
            "trashed": "✕ Trashed",
        }
        status_str = status_badges.get(dl.status.value, dl.status.value.capitalize())
        cat_str = dl.category_name or "Other"
        date_str = format_datetime(dl.created_at)
        return (
            dl.filename,
            size_str,
            dl_str,
            prog_str,
            spd_str,
            eta_str,
            status_str,
            cat_str,
            date_str,
        )

    def _make_sort_cmd(self, col_id: str) -> Callable[[], None]:
        def _cmd() -> None:
            self._toggle_sort(col_id)

        return _cmd

    def _toggle_sort(self, col: str) -> None:
        if self._sort_col == col:
            self._sort_reverse = not self._sort_reverse
        else:
            self._sort_col = col
            self._sort_reverse = False
        self.set_items(list(self._rows_by_id.values()))

    def _sort_items(self, items: list[DownloadEntity]) -> list[DownloadEntity]:
        def key_fn(d: DownloadEntity) -> Any:
            if self._sort_col == "filename":
                return d.filename.lower()
            if self._sort_col == "file_size":
                return d.file_size
            if self._sort_col == "downloaded_size":
                return d.downloaded_size
            if self._sort_col == "progress":
                return d.progress
            if self._sort_col == "speed":
                return d.speed
            if self._sort_col == "eta":
                return d.eta_seconds if d.eta_seconds is not None else float("inf")
            if self._sort_col == "status":
                return d.status.value
            if self._sort_col == "category":
                return (d.category_name or "").lower()
            return d.created_at.timestamp() if d.created_at else 0.0

        return sorted(items, key=key_fn, reverse=self._sort_reverse)

    def _handle_select(self, _event: tk.Event[Any]) -> None:
        if self._on_selection_change is not None:
            self._on_selection_change(self.selected_ids())

    def _handle_double_click(self, _event: tk.Event[Any]) -> None:
        ids = self.selected_ids()
        if len(ids) == 1 and self._on_double_click is not None:
            self._on_double_click(ids[0])

    def _handle_right_click(self, event: tk.Event[Any]) -> None:
        iid = self.tree.identify_row(event.y)
        if iid:
            current = set(self.tree.selection())
            if iid not in current:
                self.tree.selection_set(iid)
        ids = self.selected_ids()
        if not ids or self._context_menu_builder is None:
            return
        menu = tk.Menu(self, tearoff=False)
        self._context_menu_builder(menu, ids)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

"""Responsive left sidebar navigation with icons, live counters, scrolling, and compact rail."""

from __future__ import annotations

import contextlib
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk
from typing import Any, Literal

from ui.themes.icons import IconPack
from ui.themes.theme_manager import DARK_PALETTE, ThemePalette

SidebarMode = Literal["full", "compact", "hidden"]

SIDEBAR_ITEMS: list[tuple[str, str]] = [
    ("all", "All Downloads"),
    ("downloading", "Downloading"),
    ("queued", "Queued"),
    ("completed", "Completed"),
    ("paused", "Paused"),
    ("failed", "Failed"),
    ("scheduled", "Scheduled"),
    ("video", "Video Downloads"),
    ("trash", "Trash"),
]


class SidebarNav(ttk.Frame):
    """Scrollable vertical navigation panel supporting full, compact icon-rail, and hidden modes."""

    FULL_WIDTH = 228
    COMPACT_WIDTH = 64

    def __init__(
        self,
        parent: tk.Misc,
        *,
        icons: IconPack | None = None,
        palette: ThemePalette = DARK_PALETTE,
        on_select_filter: Callable[[str], None],
        on_open_queues: Callable[[], None],
        on_open_categories: Callable[[], None],
        on_open_browser_integration: Callable[[], None],
        on_open_settings: Callable[[], None],
        on_open_autopilot: Callable[[], None] | None = None,
        on_open_site_logins: Callable[[], None] | None = None,
        on_toggle_mode: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent, width=self.FULL_WIDTH, style="GlassSidebar.TFrame")
        self.pack_propagate(False)
        self._icons = icons
        self._palette = palette
        self._on_select = on_select_filter
        self._on_toggle_mode = on_toggle_mode
        self._active_key = "all"
        self._mode: SidebarMode = "full"
        self._buttons: dict[str, ttk.Button] = {}
        self._tool_buttons: list[tuple[str, str, ttk.Button]] = []
        self._labels: dict[str, str] = {}
        self._counts: dict[str, int] = {}
        self._tooltip_win: tk.Toplevel | None = None

        # Scrollable canvas + auto-shown slim vertical scrollbar for short heights
        self._canvas = tk.Canvas(
            self,
            highlightthickness=0,
            bd=0,
            bg=palette.panel_bg,
            width=self.FULL_WIDTH,
        )
        self._vsb = ttk.Scrollbar(self, orient="vertical", command=self._canvas.yview)
        self._canvas.configure(yscrollcommand=self._on_canvas_scroll)
        self._canvas.pack(side="left", fill="both", expand=True)

        self._inner = ttk.Frame(self._canvas, padding=(8, 10), style="GlassSidebar.TFrame")
        self._window_id = self._canvas.create_window((0, 0), window=self._inner, anchor="nw")
        self._inner.bind("<Configure>", self._on_inner_configure)
        self._canvas.bind("<Configure>", self._on_canvas_configure)
        self._canvas.bind("<MouseWheel>", self._on_mousewheel)
        self._inner.bind("<MouseWheel>", self._on_mousewheel)

        # Header row with brand title + compact toggle button
        self._header_row = ttk.Frame(self._inner, style="GlassSidebar.TFrame")
        self._header_row.pack(fill="x", padx=2, pady=(0, 2))
        self._brand_lbl = ttk.Label(
            self._header_row, text="FluxDM", style="GlassHeader.TLabel"
        )
        self._brand_lbl.pack(side="left", anchor="w", padx=(4, 0))
        self._collapse_btn = ttk.Button(
            self._header_row,
            text="",
            command=self._handle_collapse_click,
            style="GlassNavCompact.TButton",
        )
        self._collapse_btn.pack(side="right")
        self._bind_tooltip(self._collapse_btn, lambda: "Collapse / Expand Sidebar")

        self._subtitle_lbl = ttk.Label(
            self._inner, text="Download Manager", style="GlassMuted.TLabel"
        )
        self._subtitle_lbl.pack(anchor="w", padx=6, pady=(0, 12))

        self._library_lbl = ttk.Label(
            self._inner, text="LIBRARY", style="GlassSection.TLabel"
        )
        self._library_lbl.pack(anchor="w", padx=6, pady=(0, 6))

        for key, title in SIDEBAR_ITEMS:
            self._labels[key] = title
            btn = ttk.Button(
                self._inner,
                text=f" {title}",
                command=self._make_select_cmd(key),
                style="GlassNav.TButton",
                compound="left",
            )
            btn.pack(fill="x", pady=2)
            btn.bind("<MouseWheel>", self._on_mousewheel)
            self._bind_tooltip(btn, self._make_tooltip_fn(key))
            self._buttons[key] = btn

        self._sep = ttk.Separator(self._inner, orient="horizontal")
        self._sep.pack(fill="x", pady=10)
        self._tools_lbl = ttk.Label(
            self._inner, text="TOOLS & INTEGRATIONS", style="GlassSection.TLabel"
        )
        self._tools_lbl.pack(anchor="w", padx=6, pady=(0, 6))

        tool_specs: list[tuple[str, str, Callable[[], None]]] = [
            ("queues", "Queues & Scheduler", on_open_queues),
            ("categories", "Categories & Rules", on_open_categories),
        ]
        if on_open_autopilot is not None:
            tool_specs.append(("autopilot", "Auto-Pilot Rules", on_open_autopilot))
        if on_open_site_logins is not None:
            tool_specs.append(("shield", "Site Logins", on_open_site_logins))
        tool_specs.extend([
            ("browser", "Browser Integration", on_open_browser_integration),
            ("settings", "Settings", on_open_settings),
        ])
        for icon_key, label, cmd in tool_specs:
            tbtn = ttk.Button(
                self._inner,
                text=f" {label}",
                command=cmd,
                style="GlassNav.TButton",
                compound="left",
            )
            tbtn.pack(fill="x", pady=2)
            tbtn.bind("<MouseWheel>", self._on_mousewheel)
            self._bind_tooltip(tbtn, self._make_static_tooltip_fn(label))
            self._tool_buttons.append((icon_key, label, tbtn))

        self.refresh_icons(self._icons)
        self._refresh_button_styles()

    @property
    def mode(self) -> SidebarMode:
        return self._mode

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._canvas.configure(bg=palette.panel_bg)

    def set_mode(self, mode: SidebarMode) -> None:
        """Switch sidebar between full (224px), compact icon rail (58px), and hidden."""
        if mode == self._mode and (mode != "hidden"):
            return
        self._hide_tooltip()
        self._mode = mode

        if mode == "hidden":
            self.pack_forget()
            return

        target_w = self.COMPACT_WIDTH if mode == "compact" else self.FULL_WIDTH
        self.configure(width=target_w)
        self._canvas.configure(width=target_w)

        compact = mode == "compact"
        if compact:
            self._brand_lbl.pack_forget()
            self._subtitle_lbl.pack_forget()
            self._library_lbl.pack_forget()
            self._tools_lbl.pack_forget()
            self._collapse_btn.pack_forget()
            self._collapse_btn.pack(fill="x")
            self._inner.configure(padding=(4, 8))
        else:
            self._brand_lbl.pack_forget()
            self._collapse_btn.pack_forget()
            self._brand_lbl.pack(side="left", anchor="w", padx=(4, 0))
            self._collapse_btn.pack(side="right")
            self._subtitle_lbl.pack(
                after=self._header_row, anchor="w", padx=6, pady=(0, 12)
            )
            self._library_lbl.pack(
                after=self._subtitle_lbl, anchor="w", padx=6, pady=(0, 6)
            )
            self._tools_lbl.pack(after=self._sep, anchor="w", padx=6, pady=(0, 6))
            self._inner.configure(padding=(8, 10))

        self._refresh_button_labels()
        self._refresh_button_styles()
        self._on_inner_configure()

    def _handle_collapse_click(self) -> None:
        if self._on_toggle_mode is not None:
            self._on_toggle_mode()
        else:
            self.set_mode("full" if self._mode == "compact" else "compact")

    def _on_canvas_scroll(self, first: float | str, last: float | str) -> None:
        self._vsb.set(first, last)
        if float(first) <= 0.0 and float(last) >= 1.0:
            if self._vsb.winfo_manager():
                self._vsb.pack_forget()
        elif not self._vsb.winfo_manager() and self._mode == "full":
            self._vsb.pack(side="right", fill="y")

    def _on_inner_configure(self, _event: tk.Event[Any] | None = None) -> None:
        with contextlib.suppress(tk.TclError):
            self._canvas.configure(scrollregion=self._canvas.bbox("all"))

    def _on_canvas_configure(self, event: tk.Event[Any]) -> None:
        with contextlib.suppress(tk.TclError):
            self._canvas.itemconfigure(self._window_id, width=event.width)

    def _on_mousewheel(self, event: tk.Event[Any]) -> None:
        first, last = self._canvas.yview()
        if first <= 0.0 and last >= 1.0:
            return
        delta = -1 if event.delta > 0 else 1
        self._canvas.yview_scroll(delta, "units")

    def _make_tooltip_fn(self, key: str) -> Callable[[], str]:
        return lambda: self._tooltip_text_for_filter(key)

    @staticmethod
    def _make_static_tooltip_fn(text: str) -> Callable[[], str]:
        return lambda: text

    def _tooltip_text_for_filter(self, key: str) -> str:
        title = self._labels.get(key, key)
        cnt = self._counts.get(key, 0)
        return f"{title} ({cnt})" if cnt > 0 else title

    def _bind_tooltip(self, widget: tk.Widget, text_fn: Callable[[], str]) -> None:
        def _enter(_e: tk.Event[Any]) -> None:
            if self._mode == "compact":
                self._show_tooltip(widget, text_fn())

        def _leave(_e: tk.Event[Any]) -> None:
            self._hide_tooltip()

        widget.bind("<Enter>", _enter, add="+")
        widget.bind("<Leave>", _leave, add="+")

    def _show_tooltip(self, widget: tk.Widget, text: str) -> None:
        self._hide_tooltip()
        with contextlib.suppress(tk.TclError):
            tip = tk.Toplevel(self)
            tip.wm_overrideredirect(True)
            x = widget.winfo_rootx() + widget.winfo_width() + 6
            y = widget.winfo_rooty() + 2
            tip.wm_geometry(f"+{x}+{y}")
            lbl = tk.Label(
                tip,
                text=text,
                bg=self._palette.card_bg,
                fg=self._palette.text,
                bd=1,
                relief="solid",
                padx=8,
                pady=4,
                font=("Segoe UI", 9),
            )
            lbl.pack()
            self._tooltip_win = tip

    def _hide_tooltip(self) -> None:
        if self._tooltip_win is not None:
            with contextlib.suppress(tk.TclError):
                self._tooltip_win.destroy()
            self._tooltip_win = None

    def refresh_icons(self, icons: IconPack | None) -> None:
        self._icons = icons
        if icons is None:
            return
        menu_img = icons.get("menu")
        if menu_img is not None:
            self._collapse_btn.configure(image=menu_img)
        for key, btn in self._buttons.items():
            img = icons.get(key, active=(key == self._active_key))
            if img is not None:
                btn.configure(image=img)
        for icon_key, _label, tbtn in self._tool_buttons:
            img = icons.get(icon_key)
            if img is not None:
                tbtn.configure(image=img)

    def _make_select_cmd(self, key: str) -> Callable[[], None]:
        def _cmd() -> None:
            self.select(key)

        return _cmd

    def select(self, key: str) -> None:
        self._active_key = key
        self._refresh_button_styles()
        self._on_select(key)

    def update_counts(self, counts: dict[str, int]) -> None:
        self._counts = dict(counts)
        self._refresh_button_labels()

    def _refresh_button_labels(self) -> None:
        compact = self._mode == "compact"
        for key, title in self._labels.items():
            btn = self._buttons[key]
            if compact:
                btn.configure(text="", compound="image")
            else:
                cnt = self._counts.get(key, 0)
                suffix = f" ({cnt})" if cnt > 0 else ""
                btn.configure(text=f" {title}{suffix}", compound="left")
        for _icon_key, label, tbtn in self._tool_buttons:
            if compact:
                tbtn.configure(text="", compound="image")
            else:
                tbtn.configure(text=f" {label}", compound="left")

    def _refresh_button_styles(self) -> None:
        compact = self._mode == "compact"
        for key, btn in self._buttons.items():
            is_active = key == self._active_key
            if compact:
                style_name = (
                    "GlassNavActiveCompact.TButton" if is_active else "GlassNavCompact.TButton"
                )
            else:
                style_name = "GlassNavActive.TButton" if is_active else "GlassNav.TButton"
            btn.configure(style=style_name)
            if self._icons is not None:
                img = self._icons.get(key, active=is_active)
                if img is not None:
                    btn.configure(image=img)
        tool_style = "GlassNavCompact.TButton" if compact else "GlassNav.TButton"
        for _icon_key, _label, tbtn in self._tool_buttons:
            tbtn.configure(style=tool_style)

"""Modern frosted-glass dashboard statistic card widget."""

from __future__ import annotations

import tkinter as tk

from ui.themes.theme_manager import DARK_PALETTE, ThemePalette


class StatCard(tk.Frame):
    """Displays a metric title and tabular numeric value inside a frosted glass card."""

    def __init__(
        self,
        parent: tk.Misc,
        title: str,
        initial_value: str = "0",
        *,
        accent_role: str = "accent",
        palette: ThemePalette = DARK_PALETTE,
    ) -> None:
        super().__init__(parent, highlightthickness=1, bd=0)
        self._title_var = tk.StringVar(value=title.upper())
        self._value_var = tk.StringVar(value=initial_value)
        self._accent_role = accent_role

        self._accent_bar = tk.Frame(self, height=3, bd=0)
        self._accent_bar.pack(fill="x", side="top")

        self._inner = tk.Frame(self, padx=10, pady=6, bd=0)
        self._inner.pack(fill="both", expand=True)

        self.title_lbl = tk.Label(
            self._inner,
            textvariable=self._title_var,
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        )
        self.title_lbl.pack(anchor="w")

        self.value_lbl = tk.Label(
            self._inner,
            textvariable=self._value_var,
            font=("Consolas", 13, "bold"),
            anchor="w",
        )
        self.value_lbl.pack(anchor="w", pady=(3, 0))

        self.apply_palette(palette)

    def apply_palette(self, palette: ThemePalette) -> None:
        accent_map = {
            "accent": palette.highlight_border,
            "success": palette.success,
            "warning": palette.warning,
            "danger": palette.danger,
        }
        bar_color = accent_map.get(self._accent_role, palette.highlight_border)
        self.configure(
            bg=palette.card_bg,
            highlightbackground=palette.border,
            highlightcolor=palette.highlight_border,
        )
        self._accent_bar.configure(bg=bar_color)
        self._inner.configure(bg=palette.card_bg)
        self.title_lbl.configure(bg=palette.card_bg, fg=palette.muted)
        self.value_lbl.configure(bg=palette.card_bg, fg=palette.text)

    def set_value(self, value: str) -> None:
        self._value_var.set(value)

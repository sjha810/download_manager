"""Real-time Tkinter Canvas download throughput chart following ui-ux-pro-max chart UX."""

from __future__ import annotations

import tkinter as tk
from collections import deque
from datetime import datetime

from ui.formatting import format_speed
from ui.themes.theme_manager import DARK_PALETTE, ThemePalette


class SpeedGraph(tk.Canvas):
    """Rolling time-series line/area chart with pause control and live status label."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        max_points: int = 60,
        height: int = 110,
        palette: ThemePalette = DARK_PALETTE,
    ) -> None:
        super().__init__(parent, height=height, highlightthickness=1, bd=0, cursor="hand2")
        self._max_points = max_points
        self._samples: deque[float] = deque([0.0] * max_points, maxlen=max_points)
        self._palette = palette
        self._paused = False
        self._all_zero = True
        self._idle_drawn = False
        self._last_updated = "--:--:--"
        self.bind("<Configure>", lambda _e: self.redraw())
        self.bind("<Button-1>", lambda _e: self.toggle_paused())
        self.apply_palette(palette)

    @property
    def is_paused(self) -> bool:
        return self._paused

    def toggle_paused(self) -> None:
        self._paused = not self._paused
        self.redraw()

    def apply_palette(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.configure(bg=palette.card_bg, highlightbackground=palette.border)
        self.redraw()

    def push_speed(self, speed_bps: float) -> None:
        if self._paused:
            return
        val = max(0.0, float(speed_bps))
        if val == 0.0 and self._all_zero and self._idle_drawn:
            return
        self._samples.append(val)
        self._all_zero = not any(self._samples)
        self._last_updated = datetime.now().strftime("%H:%M:%S")
        self.redraw()

    def redraw(self) -> None:
        self.delete("all")
        self._idle_drawn = True
        w = max(120, self.winfo_width())
        h = max(60, self.winfo_height())
        narrow = w < 480
        pad_l, pad_r, pad_t, pad_b = 10, 10, (38 if narrow else 28), 8
        plot_w = max(20, w - pad_l - pad_r)
        plot_h = max(18, h - pad_t - pad_b)

        peak = max(self._samples) if self._samples else 0.0
        scale_max = max(peak * 1.15, 64 * 1024.0)

        for frac in (0.25, 0.5, 0.75, 1.0):
            y = pad_t + plot_h * (1.0 - frac)
            self.create_line(pad_l, y, w - pad_r, y, fill=self._palette.grid_line, dash=(2, 4))

        pts: list[float] = []
        n = len(self._samples)
        for idx, val in enumerate(self._samples):
            x = pad_l + (idx / max(1, n - 1)) * plot_w
            y = pad_t + plot_h * (1.0 - min(1.0, val / scale_max))
            pts.extend([x, y])

        if len(pts) >= 4:
            poly = [pad_l, pad_t + plot_h, *pts, pad_l + plot_w, pad_t + plot_h]
            self.create_polygon(
                poly, fill=self._palette.accent_soft, outline="", stipple="gray25"
            )
            self.create_line(pts, fill=self._palette.highlight_border, width=3, smooth=False)
            self.create_line(pts, fill=self._palette.accent, width=2, smooth=False)

        cur_speed = self._samples[-1] if self._samples else 0.0
        state_tag = "PAUSED" if self._paused else ("LIVE" if cur_speed > 0 else "IDLE")
        state_color = (
            self._palette.warning
            if self._paused
            else (self._palette.success if cur_speed > 0 else self._palette.muted)
        )
        if w < 340:
            header_txt = f"[{state_tag}] {format_speed(cur_speed)} (Peak {format_speed(peak)})"
            hint_txt = f"{self._last_updated} • {'Resume' if self._paused else 'Pause'}"
        else:
            header_txt = (
                f"[{state_tag}]  Throughput: {format_speed(cur_speed)}  "
                f"|  Peak: {format_speed(peak)}"
            )
            hint_txt = (
                f"Updated {self._last_updated} (Click to {'Resume' if self._paused else 'Pause'})"
            )

        self.create_text(
            pad_l,
            12,
            anchor="w",
            text=header_txt,
            fill=self._palette.text,
            font=("Consolas", 9, "bold"),
        )
        if narrow:
            self.create_text(
                pad_l,
                27,
                anchor="w",
                text=hint_txt,
                fill=state_color,
                font=("Segoe UI", 8),
            )
        else:
            self.create_text(
                w - pad_r,
                12,
                anchor="e",
                text=hint_txt,
                fill=state_color,
                font=("Segoe UI", 8),
            )

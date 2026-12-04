"""Supersampled vector-rendered UI icons using Pillow for crisp, high-visibility Tkinter buttons."""

from __future__ import annotations

import math
import tkinter as tk

from PIL import Image, ImageDraw, ImageTk

_SCALE = 4  # 4x supersampling for clean anti-aliased icons


def _hex_to_rgba(hex_color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha)


def _draw_icon(name: str, color_hex: str, size: int = 22) -> ImageTk.PhotoImage:
    s = size * _SCALE
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = _hex_to_rgba(color_hex)

    # Proportional coordinates so glyphs fill ~78% of the canvas cleanly at any DPI/size
    pad = round(s * 0.11)
    hi = s - pad
    span = hi - pad
    mid = s / 2.0
    w = max(4, round(s * 0.105))
    thin = max(3, round(s * 0.085))
    r_sm = max(2, round(s * 0.06))
    r_md = max(3, round(s * 0.09))

    if name == "add":
        d.line([(mid, pad), (mid, hi)], fill=c, width=w + 2)
        d.line([(pad, mid), (hi, mid)], fill=c, width=w + 2)
    elif name == "menu":
        for frac in (0.20, 0.50, 0.80):
            y = pad + span * frac
            d.line([(pad, y), (hi, y)], fill=c, width=w)
    elif name == "video":
        body_r = pad + span * 0.66
        d.rounded_rectangle(
            [pad, pad + span * 0.14, body_r, hi - span * 0.14],
            radius=r_md,
            outline=c,
            width=w,
        )
        d.polygon(
            [
                (body_r + span * 0.04, mid - span * 0.16),
                (hi, pad + span * 0.16),
                (hi, hi - span * 0.16),
                (body_r + span * 0.04, mid + span * 0.16),
            ],
            fill=c,
        )
    elif name == "paste":
        d.rounded_rectangle(
            [pad + span * 0.08, pad + span * 0.14, hi - span * 0.08, hi],
            radius=r_md,
            outline=c,
            width=w,
        )
        d.rounded_rectangle(
            [mid - span * 0.22, pad, mid + span * 0.22, pad + span * 0.22],
            radius=r_sm,
            fill=c,
        )
    elif name == "resume":
        d.polygon(
            [
                (pad + span * 0.12, pad + span * 0.04),
                (hi - span * 0.04, mid),
                (pad + span * 0.12, hi - span * 0.04),
            ],
            fill=c,
        )
    elif name in ("pause", "paused"):
        bar_w = max(w, round(span * 0.24))
        inset = round(span * 0.14)
        d.rounded_rectangle(
            [pad + inset, pad + 2, pad + inset + bar_w, hi - 2], radius=r_sm, fill=c
        )
        d.rounded_rectangle([hi - inset - bar_w, pad + 2, hi - inset, hi - 2], radius=r_sm, fill=c)
    elif name == "delete":
        pad_x = span * 0.10
        d.line([(pad + pad_x, pad + pad_x), (hi - pad_x, hi - pad_x)], fill=c, width=w + 1)
        d.line([(hi - pad_x, pad + pad_x), (pad + pad_x, hi - pad_x)], fill=c, width=w + 1)
    elif name in ("import", "downloading"):
        tip_y = pad + span * 0.72
        head_y = pad + span * 0.44
        head_w = span * 0.28
        d.line([(mid, pad), (mid, head_y + thin)], fill=c, width=w + 1)
        d.polygon([(mid - head_w, head_y), (mid + head_w, head_y), (mid, tip_y)], fill=c)
        tray_y = hi - span * 0.16
        d.line([(pad, tray_y), (pad, hi), (hi, hi), (hi, tray_y)], fill=c, width=w)
    elif name == "export":
        tip_y = pad + span * 0.04
        head_y = pad + span * 0.34
        head_w = span * 0.28
        tray_y = hi - span * 0.16
        d.line([(mid, head_y - thin), (mid, hi - span * 0.12)], fill=c, width=w + 1)
        d.polygon([(mid - head_w, head_y), (mid + head_w, head_y), (mid, tip_y)], fill=c)
        d.line([(pad, tray_y), (pad, hi), (hi, hi), (hi, tray_y)], fill=c, width=w)
    elif name == "theme":
        ring_in = span * 0.06
        d.ellipse([pad + ring_in, pad + ring_in, hi - ring_in, hi - ring_in], outline=c, width=w)
        d.pieslice(
            [pad + ring_in, pad + ring_in, hi - ring_in, hi - ring_in],
            start=270,
            end=90,
            fill=c,
        )
    elif name == "settings":
        outer_r = span * 0.49
        inner_r = outer_r * 0.72
        tooth_half_angle = 0.22
        pts: list[tuple[float, float]] = []
        for idx in range(8):
            ang = idx * (math.pi / 4.0)
            pts.append((mid + inner_r * math.cos(ang - 0.34), mid + inner_r * math.sin(ang - 0.34)))
            pts.append(
                (
                    mid + outer_r * math.cos(ang - tooth_half_angle),
                    mid + outer_r * math.sin(ang - tooth_half_angle),
                )
            )
            pts.append(
                (
                    mid + outer_r * math.cos(ang + tooth_half_angle),
                    mid + outer_r * math.sin(ang + tooth_half_angle),
                )
            )
            pts.append((mid + inner_r * math.cos(ang + 0.34), mid + inner_r * math.sin(ang + 0.34)))
        d.polygon(pts, fill=c)
        hole_r = outer_r * 0.35
        d.ellipse([mid - hole_r, mid - hole_r, mid + hole_r, mid + hole_r], fill=(0, 0, 0, 0))
    elif name == "all":
        top_y = pad + span * 0.02
        mid_y = pad + span * 0.24
        bot_y = pad + span * 0.46
        d.polygon([(mid, top_y), (hi, mid_y), (mid, bot_y), (pad, mid_y)], outline=c, width=thin)
        d.line(
            [(pad, mid + span * 0.06), (mid, mid + span * 0.28), (hi, mid + span * 0.06)],
            fill=c,
            width=w,
            joint="curve",
        )
        d.line(
            [(pad, hi - span * 0.18), (mid, hi + span * 0.04), (hi, hi - span * 0.18)],
            fill=c,
            width=w,
            joint="curve",
        )
    elif name == "queued":
        dot_r = max(3, round(span * 0.09))
        for frac in (0.18, 0.50, 0.82):
            y = pad + span * frac
            d.ellipse([pad, y - dot_r, pad + dot_r * 2, y + dot_r], fill=c)
            d.line([(pad + dot_r * 3.2, y), (hi, y)], fill=c, width=w)
    elif name == "queues":
        p_h = span * 0.26
        d.polygon(
            [
                (pad, pad + span * 0.06),
                (pad + span * 0.24, pad + span * 0.06 + p_h / 2),
                (pad, pad + span * 0.06 + p_h),
            ],
            fill=c,
        )
        d.line([(pad + span * 0.34, pad + span * 0.19), (hi, pad + span * 0.19)], fill=c, width=w)
        d.line([(pad, mid + span * 0.04), (hi, mid + span * 0.04)], fill=c, width=w)
        d.line([(pad, hi - span * 0.12), (hi, hi - span * 0.12)], fill=c, width=w)
    elif name == "categories":
        gap = span * 0.09
        d.rounded_rectangle([pad, pad, mid - gap, mid - gap], radius=r_sm, outline=c, width=thin)
        d.rounded_rectangle([mid + gap, pad, hi, mid - gap], radius=r_sm, outline=c, width=thin)
        d.rounded_rectangle([pad, mid + gap, mid - gap, hi], radius=r_sm, outline=c, width=thin)
        d.rounded_rectangle([mid + gap, mid + gap, hi, hi], radius=r_sm, outline=c, width=thin)
    elif name == "browser":
        d.ellipse([pad, pad, hi, hi], outline=c, width=w)
        d.line([(pad, mid), (hi, mid)], fill=c, width=thin)
        d.ellipse([mid - span * 0.22, pad, mid + span * 0.22, hi], outline=c, width=thin)
    elif name == "completed":
        d.line(
            [
                (pad + span * 0.06, mid + span * 0.04),
                (mid - span * 0.08, hi - span * 0.14),
                (hi - span * 0.04, pad + span * 0.12),
            ],
            fill=c,
            width=w + 2,
            joint="curve",
        )
    elif name == "failed":
        d.ellipse([pad, pad, hi, hi], outline=c, width=w)
        d.line([(mid, pad + span * 0.20), (mid, mid + span * 0.08)], fill=c, width=w)
        dot_r = max(3, round(span * 0.075))
        dot_y = hi - span * 0.23
        d.ellipse([mid - dot_r, dot_y - dot_r, mid + dot_r, dot_y + dot_r], fill=c)
    elif name == "scheduled":
        d.ellipse([pad, pad, hi, hi], outline=c, width=w)
        d.line(
            [(mid, pad + span * 0.18), (mid, mid), (hi - span * 0.20, mid)],
            fill=c,
            width=w,
            joint="curve",
        )
    elif name == "clipboard":
        d.rounded_rectangle(
            [pad + span * 0.12, pad + span * 0.14, hi - span * 0.12, hi],
            radius=r_md,
            outline=c,
            width=w,
        )
        d.rounded_rectangle(
            [mid - span * 0.20, pad, mid + span * 0.20, pad + span * 0.20],
            radius=r_sm,
            fill=c,
        )
        d.line(
            [(mid, pad + span * 0.40), (mid, hi - span * 0.18)],
            fill=c,
            width=thin,
        )
        d.line(
            [(mid - span * 0.18, mid + span * 0.08), (mid + span * 0.18, mid + span * 0.08)],
            fill=c,
            width=thin,
        )
    elif name == "inspector":
        d.rounded_rectangle(
            [pad, pad + span * 0.06, hi, hi - span * 0.06],
            radius=r_sm,
            outline=c,
            width=thin,
        )
        d.line(
            [(pad, hi - span * 0.34), (hi, hi - span * 0.34)],
            fill=c,
            width=thin,
        )
    elif name == "shield":
        d.polygon(
            [
                (mid, pad),
                (hi - span * 0.06, pad + span * 0.18),
                (hi - span * 0.12, mid + span * 0.14),
                (mid, hi),
                (pad + span * 0.12, mid + span * 0.14),
                (pad + span * 0.06, pad + span * 0.18),
            ],
            outline=c,
            width=w,
        )
        d.line(
            [
                (mid - span * 0.18, mid),
                (mid - span * 0.03, mid + span * 0.16),
                (mid + span * 0.20, mid - span * 0.12),
            ],
            fill=c,
            width=thin,
            joint="curve",
        )
    elif name == "grab":
        d.ellipse([pad, pad, hi, hi], outline=c, width=w)
        d.line(
            [(pad + span * 0.25, pad + span * 0.25), (hi - span * 0.25, hi - span * 0.25)],
            fill=c,
            width=thin,
        )
        d.ellipse(
            [mid - span * 0.14, mid - span * 0.14, mid + span * 0.14, mid + span * 0.14],
            fill=c,
        )
    elif name == "retry":
        d.arc([pad, pad, hi, hi], start=45, end=325, fill=c, width=w)
        d.polygon(
            [
                (hi - span * 0.16, pad + span * 0.04),
                (hi, pad + span * 0.34),
                (hi - span * 0.34, pad + span * 0.28),
            ],
            fill=c,
        )
    elif name == "trash":
        lid_y = pad + span * 0.18
        d.rounded_rectangle(
            [mid - span * 0.16, pad, mid + span * 0.16, lid_y],
            radius=max(2, r_sm // 2),
            outline=c,
            width=thin,
        )
        d.line([(pad + span * 0.04, lid_y), (hi - span * 0.04, lid_y)], fill=c, width=w)
        body_inset = span * 0.14
        d.rounded_rectangle(
            [pad + body_inset, lid_y, hi - body_inset, hi],
            radius=r_sm,
            outline=c,
            width=w,
        )
        slat_top = lid_y + span * 0.16
        slat_bot = hi - span * 0.16
        d.line([(mid - span * 0.12, slat_top), (mid - span * 0.12, slat_bot)], fill=c, width=thin)
        d.line([(mid + span * 0.12, slat_top), (mid + span * 0.12, slat_bot)], fill=c, width=thin)
    elif name == "xray":
        lens_r = span * 0.32
        cx = pad + lens_r + span * 0.04
        cy = pad + lens_r + span * 0.04
        d.ellipse([cx - lens_r, cy - lens_r, cx + lens_r, cy + lens_r], outline=c, width=w)
        d.line([(cx - lens_r * 0.45, cy), (cx + lens_r * 0.45, cy)], fill=c, width=thin)
        d.line([(cx, cy - lens_r * 0.45), (cx, cy + lens_r * 0.45)], fill=c, width=thin)
        d.line([(cx + lens_r * 0.72, cy + lens_r * 0.72), (hi, hi)], fill=c, width=w + 2)
    elif name == "autopilot":
        d.polygon(
            [
                (mid + span * 0.06, pad),
                (pad + span * 0.14, mid + span * 0.05),
                (mid + span * 0.02, mid + span * 0.05),
                (mid - span * 0.08, hi),
                (hi - span * 0.12, mid - span * 0.06),
                (mid - span * 0.02, mid - span * 0.06),
            ],
            fill=c,
        )
    else:
        d.line([(mid, pad), (mid, hi - span * 0.16)], fill=c, width=w)
        d.polygon(
            [
                (mid - span * 0.24, hi - span * 0.34),
                (mid + span * 0.24, hi - span * 0.34),
                (mid, hi),
            ],
            fill=c,
        )

    resized = img.resize((size, size), Image.Resampling.LANCZOS)
    return ImageTk.PhotoImage(resized)


class IconPack:
    """Caches themed vector icons and retains PhotoImage references for Tkinter."""

    ICON_NAMES = (
        "add",
        "menu",
        "video",
        "paste",
        "resume",
        "pause",
        "delete",
        "import",
        "export",
        "theme",
        "settings",
        "queues",
        "categories",
        "browser",
        "all",
        "downloading",
        "queued",
        "completed",
        "paused",
        "failed",
        "scheduled",
        "trash",
        "clipboard",
        "inspector",
        "shield",
        "grab",
        "retry",
        "xray",
        "autopilot",
    )

    def __init__(
        self, fg_hex: str, accent_hex: str, on_accent_hex: str, *, size: int = 22
    ) -> None:
        self._icons: dict[str, ImageTk.PhotoImage] = {}
        self._size = max(16, int(size))
        self.refresh(fg_hex, accent_hex, on_accent_hex, size=self._size)

    @property
    def size(self) -> int:
        return self._size

    def refresh(
        self,
        fg_hex: str,
        accent_hex: str,
        on_accent_hex: str,
        *,
        size: int | None = None,
    ) -> None:
        if size is not None:
            self._size = max(16, int(size))
        self._icons.clear()
        for name in self.ICON_NAMES:
            color = on_accent_hex if name == "add" else fg_hex
            try:
                self._icons[name] = _draw_icon(name, color, size=self._size)
                self._icons[f"{name}_active"] = _draw_icon(name, accent_hex, size=self._size)
            except tk.TclError:
                pass

    def get(self, name: str, *, active: bool = False) -> ImageTk.PhotoImage | None:
        key = f"{name}_active" if active else name
        return self._icons.get(key) or self._icons.get(name)

"""Modern Glass Theme management aligned with ui-ux-pro-max FluxDM Design System."""

from __future__ import annotations

import contextlib
import ctypes
import platform
import tkinter as tk
from dataclasses import dataclass
from tkinter import font as tkfont
from tkinter import ttk
from typing import Any

import ttkbootstrap as tb
from PIL import Image, ImageDraw, ImageTk


@dataclass(frozen=True, slots=True)
class ThemePalette:
    """Color tokens synchronized between ttkbootstrap, Canvas, and native Windows DWM."""

    mode: str
    bg: str
    panel_bg: str
    card_bg: str
    card_hover: str
    border: str
    highlight_border: str
    text: str
    muted: str
    accent: str
    on_accent: str
    accent_soft: str
    success: str
    warning: str
    danger: str
    grid_line: str


DARK_PALETTE = ThemePalette(
    mode="dark",
    bg="#0F172A",
    panel_bg="#141C2E",
    card_bg="#1B2336",
    card_hover="#272F42",
    border="#475569",
    highlight_border="#38BDF8",
    text="#F8FAFC",
    muted="#94A3B8",
    accent="#22C55E",
    on_accent="#052E16",
    accent_soft="#1B3A32",
    success="#22C55E",
    warning="#F59E0B",
    danger="#EF4444",
    grid_line="#26334D",
)

LIGHT_PALETTE = ThemePalette(
    mode="light",
    bg="#EEF4FB",
    panel_bg="#F8FAFC",
    card_bg="#FFFFFF",
    card_hover="#E2E8F0",
    border="#CBD5E1",
    highlight_border="#2563EB",
    text="#0F172A",
    muted="#475569",
    accent="#16A34A",
    on_accent="#FFFFFF",
    accent_soft="#DCFCE7",
    success="#15803D",
    warning="#B45309",
    danger="#DC2626",
    grid_line="#DCE5F2",
)


class ThemeManager:
    """Applies Modern Glass ttkbootstrap styling, Windows DWM effects, and font scaling."""

    def __init__(
        self,
        style: tb.Style,
        *,
        theme_mode: str = "dark",
        font_scale: float = 1.0,
        glass_effect: bool = True,
        window_opacity: float = 0.96,
    ) -> None:
        self._style = style
        self._mode = "light" if theme_mode == "light" else "dark"
        self._font_scale = max(0.8, min(1.5, font_scale))
        self._glass_effect = glass_effect
        self._window_opacity = max(0.85, min(1.0, window_opacity))
        self._combo_arrow_images: dict[tuple[str, str], ImageTk.PhotoImage] = {}
        self._combo_open_frames: dict[str, list[Image.Image]] = {}
        self._combo_anim_step: int = 0
        self._combo_anim_after: str | None = None
        self._combo_anim_callbacks: dict[str, tuple[str, str]] = {}
        self.apply(self._mode, self._font_scale, glass_effect=glass_effect)

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def glass_effect(self) -> bool:
        return self._glass_effect

    @property
    def palette(self) -> ThemePalette:
        return LIGHT_PALETTE if self._mode == "light" else DARK_PALETTE

    def apply(
        self,
        mode: str,
        font_scale: float | None = None,
        *,
        glass_effect: bool | None = None,
    ) -> ThemePalette:
        self._mode = "light" if mode == "light" else "dark"
        if font_scale is not None:
            self._font_scale = max(0.8, min(1.5, font_scale))
        if glass_effect is not None:
            self._glass_effect = glass_effect

        theme_name = "flatly" if self._mode == "light" else "darkly"
        self._style.theme_use(theme_name)
        self._apply_font_scaling()
        self._configure_glass_styles(self.palette)
        return self.palette

    def apply_window_glass(self, window: tk.Misc) -> None:
        """Apply frosted glass opacity and Windows 11 DWM backdrop/titlebar attributes."""
        p = self.palette
        with contextlib.suppress(tk.TclError):
            if hasattr(window, "configure"):
                window.configure(bg=p.bg)  # type: ignore[call-arg]
            if hasattr(window, "wm_attributes"):
                alpha = self._window_opacity if self._glass_effect else 1.0
                window.wm_attributes("-alpha", alpha)  # type: ignore[attr-defined]

        if platform.system() != "Windows":
            return

        with contextlib.suppress(Exception):
            window.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(window.winfo_id()) or window.winfo_id()
            dwm = ctypes.windll.dwmapi

            dark_val = ctypes.c_int(1 if self._mode == "dark" else 0)
            dwm.DwmSetWindowAttribute(
                hwnd, 20, ctypes.byref(dark_val), ctypes.sizeof(dark_val)
            )
            corner_val = ctypes.c_int(2)
            dwm.DwmSetWindowAttribute(
                hwnd, 33, ctypes.byref(corner_val), ctypes.sizeof(corner_val)
            )
            backdrop_val = ctypes.c_int(2 if self._glass_effect else 1)
            dwm.DwmSetWindowAttribute(
                hwnd, 38, ctypes.byref(backdrop_val), ctypes.sizeof(backdrop_val)
            )

    def style_dialog(
        self,
        window: tk.Misc,
        *,
        width: int | None = None,
        height: int | None = None,
    ) -> None:
        """Apply Modern Glass backdrop styling and clamp dialog geometry to the current screen."""
        self.apply_window_glass(window)
        if width is not None and height is not None and hasattr(window, "wm_geometry"):
            with contextlib.suppress(tk.TclError):
                sw = max(480, window.winfo_screenwidth())
                sh = max(400, window.winfo_screenheight())
                cw = min(width, sw - 40)
                ch = min(height, sh - 60)
                window.wm_geometry(f"{cw}x{ch}")  # type: ignore[attr-defined]

    def _apply_font_scaling(self) -> None:
        base_size = int(round(10 * self._font_scale))
        with contextlib.suppress(tk.TclError):
            default_font = tkfont.nametofont("TkDefaultFont")
            default_font.configure(family="Segoe UI", size=base_size)
            text_font = tkfont.nametofont("TkTextFont")
            text_font.configure(family="Segoe UI", size=base_size)
            self._style.configure("Treeview", rowheight=int(round(32 * self._font_scale)))

    def _configure_glass_styles(self, p: ThemePalette) -> None:
        base_size = int(round(10 * self._font_scale))
        small_size = max(8, int(round(8.5 * self._font_scale)))
        active_theme = str(self._style.theme_use())
        self._ensure_combobox_arrow_element(active_theme, p)

        self._style.configure("TFrame", background=p.bg)
        self._style.configure("TLabel", background=p.bg, foreground=p.text)
        self._style.configure("GlassBackdrop.TFrame", background=p.bg)
        self._style.configure("GlassPanel.TFrame", background=p.panel_bg)
        self._style.configure("GlassCard.TFrame", background=p.card_bg)
        self._style.configure("GlassSidebar.TFrame", background=p.panel_bg)
        self._style.configure("GlassToast.TFrame", background=p.accent_soft)
        self._style.configure(
            "GlassToast.TLabel",
            background=p.accent_soft,
            foreground=p.text,
            font=("Segoe UI", base_size),
        )
        self._style.configure(
            "GlassCard.TLabel",
            background=p.card_bg,
            foreground=p.text,
            font=("Segoe UI", base_size),
        )
        self._style.configure(
            "GlassCardMuted.TLabel",
            background=p.card_bg,
            foreground=p.muted,
            font=("Segoe UI", base_size - 1),
        )

        self._style.configure(
            "GlassHeader.TLabel",
            background=p.panel_bg,
            foreground=p.text,
            font=("Segoe UI", int(round(16 * self._font_scale)), "bold"),
        )
        self._style.configure(
            "GlassMuted.TLabel",
            background=p.panel_bg,
            foreground=p.muted,
            font=("Segoe UI", base_size - 1),
        )
        self._style.configure(
            "GlassSection.TLabel",
            background=p.panel_bg,
            foreground=p.muted,
            font=("Segoe UI", small_size, "bold"),
        )
        self._style.configure(
            "GlassBackdrop.TLabel",
            background=p.bg,
            foreground=p.text,
        )
        self._style.configure(
            "GlassStatus.TLabel",
            background=p.panel_bg,
            foreground=p.muted,
            font=("Consolas", base_size - 1),
        )

        # Toolbar & Navigation Glass Buttons with visible keyboard focus ring
        self._style.configure(
            "GlassTool.TButton",
            background=p.card_bg,
            foreground=p.text,
            bordercolor=p.border,
            focuscolor=p.highlight_border,
            borderwidth=1,
            relief="flat",
            padding=(10, 6),
        )
        self._style.map(
            "GlassTool.TButton",
            background=[("active", p.card_hover), ("pressed", p.accent_soft)],
            bordercolor=[("focus", p.highlight_border), ("active", p.highlight_border)],
        )

        self._style.configure(
            "GlassPrimary.TButton",
            background=p.accent,
            foreground=p.on_accent,
            bordercolor=p.accent,
            focuscolor=p.highlight_border,
            borderwidth=1,
            relief="flat",
            font=("Segoe UI", base_size, "bold"),
            padding=(12, 6),
        )
        self._style.map(
            "GlassPrimary.TButton",
            background=[("active", p.success)],
            bordercolor=[("focus", p.highlight_border)],
        )

        self._style.configure(
            "GlassNav.TButton",
            background=p.panel_bg,
            foreground=p.text,
            focuscolor=p.highlight_border,
            borderwidth=0,
            relief="flat",
            anchor="w",
            padding=(10, 7),
        )
        self._style.map(
            "GlassNav.TButton",
            background=[("active", p.card_hover)],
        )

        self._style.configure(
            "GlassNavActive.TButton",
            background=p.accent_soft,
            foreground=p.accent,
            bordercolor=p.accent,
            focuscolor=p.highlight_border,
            borderwidth=1,
            relief="flat",
            anchor="w",
            font=("Segoe UI", base_size, "bold"),
            padding=(10, 7),
        )

        self._style.configure(
            "GlassNavCompact.TButton",
            background=p.panel_bg,
            foreground=p.text,
            focuscolor=p.highlight_border,
            borderwidth=0,
            relief="flat",
            anchor="center",
            padding=(6, 8),
        )
        self._style.map(
            "GlassNavCompact.TButton",
            background=[("active", p.card_hover)],
        )

        self._style.configure(
            "GlassNavActiveCompact.TButton",
            background=p.accent_soft,
            foreground=p.accent,
            bordercolor=p.accent,
            focuscolor=p.highlight_border,
            borderwidth=1,
            relief="flat",
            anchor="center",
            font=("Segoe UI", base_size, "bold"),
            padding=(6, 8),
        )

        # Labelframe & Treeview glass polish
        self._style.configure(
            "Glass.TLabelframe",
            background=p.panel_bg,
            bordercolor=p.border,
            borderwidth=1,
            relief="solid",
        )
        self._style.configure(
            "Glass.TLabelframe.Label",
            background=p.panel_bg,
            foreground=p.muted,
            font=("Segoe UI", small_size, "bold"),
        )
        self._style.configure(
            "Treeview",
            background=p.panel_bg,
            fieldbackground=p.panel_bg,
            foreground=p.text,
            bordercolor=p.border,
            borderwidth=1,
        )
        self._style.configure(
            "Treeview.Heading",
            background=p.card_bg,
            foreground=p.text,
            bordercolor=p.border,
            font=("Segoe UI", base_size, "bold"),
            padding=(8, 6),
        )
        self._style.map(
            "Treeview",
            background=[("selected", p.accent_soft)],
            foreground=[("selected", p.text)],
        )

        # Default buttons, notebooks, checkboxes, spinboxes, progress bars, scrollbars
        self._style.configure(
            "TButton",
            background=p.card_bg,
            foreground=p.text,
            bordercolor=p.border,
            focuscolor=p.highlight_border,
            borderwidth=1,
            relief="flat",
            padding=(10, 6),
        )
        self._style.map(
            "TButton",
            background=[("active", p.card_hover), ("pressed", p.accent_soft)],
            bordercolor=[("focus", p.highlight_border), ("active", p.highlight_border)],
        )
        self._style.configure(
            "TNotebook",
            background=p.bg,
            bordercolor=p.border,
            tabmargins=(2, 4, 2, 0),
        )
        self._style.configure(
            "TNotebook.Tab",
            background=p.card_bg,
            foreground=p.muted,
            padding=(14, 7),
            borderwidth=0,
            font=("Segoe UI", base_size),
        )
        self._style.map(
            "TNotebook.Tab",
            background=[("selected", p.panel_bg), ("active", p.card_hover)],
            foreground=[("selected", p.highlight_border), ("active", p.text)],
        )
        self._style.configure(
            "TLabelframe",
            background=p.panel_bg,
            bordercolor=p.border,
            borderwidth=1,
            relief="solid",
        )
        self._style.configure(
            "TLabelframe.Label",
            background=p.panel_bg,
            foreground=p.highlight_border,
            font=("Segoe UI", small_size, "bold"),
        )
        self._style.configure(
            "TCheckbutton",
            background=p.bg,
            foreground=p.text,
            focuscolor=p.highlight_border,
        )
        self._style.configure(
            "TRadiobutton",
            background=p.bg,
            foreground=p.text,
            focuscolor=p.highlight_border,
        )
        self._style.configure(
            "TSpinbox",
            background=p.card_bg,
            fieldbackground=p.card_bg,
            foreground=p.text,
            bordercolor=p.border,
            arrowcolor=p.text,
            padding=(8, 5),
        )
        self._style.configure(
            "Horizontal.TProgressbar",
            troughcolor=p.card_bg,
            background=p.accent,
            bordercolor=p.border,
            lightcolor=p.accent,
            darkcolor=p.accent,
            thickness=8,
        )
        for sb_style in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
            self._style.configure(
                sb_style,
                background=p.border,
                troughcolor=p.panel_bg,
                bordercolor=p.panel_bg,
                arrowcolor=p.muted,
            )

        # Input & Combobox Glass styling + vertically centered chevron dropdown arrow
        self._style.configure(
            "TEntry",
            background=p.card_bg,
            fieldbackground=p.card_bg,
            foreground=p.text,
            bordercolor=p.border,
            lightcolor=p.card_bg,
            darkcolor=p.card_bg,
            insertcolor=p.text,
            selectbackground=p.accent_soft,
            selectforeground=p.text,
            relief="flat",
            padding=(10, 6),
        )
        self._style.map(
            "TEntry",
            bordercolor=[
                ("focus", "!disabled", p.highlight_border),
                ("hover", "!disabled", p.highlight_border),
            ],
            lightcolor=[
                ("focus", "!disabled", p.highlight_border),
                ("hover", "!disabled", p.highlight_border),
            ],
            darkcolor=[
                ("focus", "!disabled", p.highlight_border),
                ("hover", "!disabled", p.highlight_border),
            ],
        )

        self._style.configure(
            "TCombobox",
            background=p.card_bg,
            fieldbackground=p.card_bg,
            foreground=p.text,
            bordercolor=p.border,
            lightcolor=p.card_bg,
            darkcolor=p.card_bg,
            insertcolor=p.text,
            selectbackground=p.accent_soft,
            selectforeground=p.text,
            relief="flat",
            padding=(10, 6),
        )
        self._style.map(
            "TCombobox",
            background=[
                ("disabled", p.panel_bg),
                ("readonly", "hover", p.card_hover),
                ("readonly", "focus", p.card_hover),
                ("readonly", p.card_bg),
                ("hover", p.card_hover),
            ],
            fieldbackground=[
                ("disabled", p.panel_bg),
                ("readonly", "hover", p.card_hover),
                ("readonly", "focus", p.card_hover),
                ("readonly", p.card_bg),
                ("hover", p.card_hover),
            ],
            foreground=[("disabled", p.muted), ("readonly", p.text)],
            bordercolor=[
                ("focus", "!disabled", p.highlight_border),
                ("hover", "!disabled", p.highlight_border),
            ],
            lightcolor=[
                ("focus", "!disabled", p.highlight_border),
                ("hover", "!disabled", p.highlight_border),
                ("readonly", p.card_bg),
            ],
            darkcolor=[
                ("focus", "!disabled", p.highlight_border),
                ("hover", "!disabled", p.highlight_border),
                ("readonly", p.card_bg),
            ],
        )
        combo_layout: Any = [
            (
                "combo.Spinbox.field",
                {
                    "side": tk.TOP,
                    "sticky": tk.NSEW,
                    "children": [
                        (
                            "Glass.Combobox.downarrow",
                            {"side": tk.RIGHT, "sticky": ""},
                        ),
                        (
                            "Combobox.padding",
                            {
                                "expand": "1",
                                "sticky": tk.NSEW,
                                "children": [
                                    ("Combobox.textarea", {"sticky": tk.NSEW}),
                                ],
                            },
                        ),
                    ],
                },
            )
        ]
        # Apply layout after configure() so ttkbootstrap's lazy create_combobox_style runs first.
        self._style.layout("TCombobox", combo_layout)

    @staticmethod
    def _render_chevron_rgba(hex_color: str, *, angle_deg: float = 0.0) -> Image.Image:
        """Render a crisp symmetric chevron centered in a 24x18 RGBA canvas."""
        scale = 4
        w, h = 24, 18
        sw, sh = w * scale, h * scale
        half = Image.new("RGBA", (sw // 2, sh), (0, 0, 0, 0))
        draw = ImageDraw.Draw(half)

        hx = int(hex_color.lstrip("#"), 16)
        rgba = ((hx >> 16) & 0xFF, (hx >> 8) & 0xFF, hx & 0xFF, 255)

        cx = sw // 2
        cy = sh // 2
        dx = 5 * scale
        dy = 3 * scale
        thickness = int(1.6 * scale)
        draw.polygon(
            [
                (cx - dx, cy - dy),
                (cx, cy + dy - thickness),
                (cx, cy + dy),
                (cx - dx, cy - dy + thickness),
            ],
            fill=rgba,
        )

        full = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        full.paste(half, (0, 0))
        full.paste(half.transpose(Image.Transpose.FLIP_LEFT_RIGHT), (sw // 2, 0))
        if angle_deg:
            full = full.rotate(
                angle_deg,
                resample=Image.Resampling.BICUBIC,
                center=(sw / 2.0, sh / 2.0),
            )
        return full.resize((w, h), Image.Resampling.LANCZOS)

    def _ensure_combobox_arrow_element(self, theme_name: str, p: ThemePalette) -> None:
        """Create or update the centered Glass.Combobox.downarrow element."""
        frames = [
            self._render_chevron_rgba(p.highlight_border, angle_deg=angle)
            for angle in (0.0, 45.0, 90.0, 135.0, 180.0)
        ]
        self._combo_open_frames[theme_name] = frames
        self._combo_anim_step = 0

        colors: dict[str, Image.Image] = {
            "normal": self._render_chevron_rgba(p.text),
            "active": frames[0],
            "disabled": self._render_chevron_rgba(p.muted),
            "open": frames[-1],
        }
        imgs: dict[str, ImageTk.PhotoImage] = {}
        for state, rgba in colors.items():
            key = (theme_name, state)
            if key in self._combo_arrow_images:
                self._combo_arrow_images[key].paste(rgba)
            else:
                self._combo_arrow_images[key] = ImageTk.PhotoImage(rgba)
            imgs[state] = self._combo_arrow_images[key]

        if "Glass.Combobox.downarrow" not in self._style.element_names():
            self._style.element_create(
                "Glass.Combobox.downarrow",
                "image",
                imgs["normal"],
                ("alternate", "disabled", imgs["disabled"]),
                ("alternate", imgs["open"]),
                ("disabled", imgs["disabled"]),
                ("pressed !disabled", imgs["active"]),
                ("focus !disabled", imgs["active"]),
                ("hover !disabled", imgs["active"]),
            )

    def bind_combobox_animation(self, combobox: ttk.Combobox) -> None:
        """Animate a ttk.Combobox dropdown arrow smoothly between down and up on open/close."""
        widget_key = str(combobox)
        if widget_key in self._combo_anim_callbacks:
            return
        with contextlib.suppress(tk.TclError):
            popdown = str(combobox.tk.eval(f"ttk::combobox::PopdownWindow {combobox}"))
            on_map = combobox.register(
                lambda w, cb=combobox, pd=popdown: self._on_popdown_visibility(
                    cb, w == pd, opening=True
                )
            )
            on_unmap = combobox.register(
                lambda w, cb=combobox, pd=popdown: self._on_popdown_visibility(
                    cb, w == pd, opening=False
                )
            )
            combobox.tk.call("bind", popdown, "<Map>", f"+{on_map} %W")
            combobox.tk.call("bind", popdown, "<Unmap>", f"+{on_unmap} %W")
            self._combo_anim_callbacks[widget_key] = (on_map, on_unmap)

    def _on_popdown_visibility(
        self, combobox: ttk.Combobox, matches_popdown: bool, *, opening: bool
    ) -> None:
        if not matches_popdown:
            return
        self._animate_combobox_arrow(combobox, opening=opening)

    def _animate_combobox_arrow(self, combobox: ttk.Combobox, *, opening: bool) -> None:
        if not combobox.winfo_exists():
            return
        if self._combo_anim_after is not None:
            with contextlib.suppress(tk.TclError):
                combobox.after_cancel(self._combo_anim_after)
            self._combo_anim_after = None

        theme_name = str(self._style.theme_use())
        frames = self._combo_open_frames.get(theme_name)
        open_img = self._combo_arrow_images.get((theme_name, "open"))
        if not frames or open_img is None:
            combobox.state(["alternate"] if opening else ["!alternate"])
            return

        target = len(frames) - 1 if opening else 0
        if opening:
            combobox.state(["alternate"])

        def _tick() -> None:
            self._combo_anim_after = None
            if not combobox.winfo_exists():
                return
            if self._combo_anim_step < target:
                self._combo_anim_step += 1
            elif self._combo_anim_step > target:
                self._combo_anim_step -= 1
            open_img.paste(frames[self._combo_anim_step])
            combobox.state(["!alternate"])
            if self._combo_anim_step != target:
                combobox.state(["alternate"])
                self._combo_anim_after = combobox.after(16, _tick)
            elif opening:
                combobox.state(["alternate"])

        _tick()

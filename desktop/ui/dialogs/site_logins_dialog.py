"""Site Logins Vault Dialog (IDM Options -> Site Logins parity)."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from services.download_service import DownloadService
from ui.themes.theme_manager import ThemeManager


class SiteLoginsDialog(tk.Toplevel):
    """Manage HTTP Basic / FTP authentication credentials per protected domain."""

    def __init__(
        self,
        parent: tk.Misc,
        download_service: DownloadService,
        *,
        theme_manager: ThemeManager | None = None,
    ) -> None:
        super().__init__(parent)
        self.title("Site Logins — Protected Servers & FTP")
        if theme_manager is not None:
            theme_manager.style_dialog(self, width=720, height=480)
        else:
            self.geometry("720x480")
        if isinstance(parent, tk.Wm):
            self.transient(parent)
        self.grab_set()

        self._svc = download_service
        outer = ttk.Frame(self, padding=14)
        outer.pack(fill="both", expand=True)

        ttk.Label(
            outer,
            text=(
                "Credentials saved here are attached automatically for matching HTTP/HTTPS "
                "and FTP/FTPS servers."
            ),
            style="GlassMuted.TLabel",
        ).pack(anchor="w", pady=(0, 8))

        wrap = ttk.Frame(outer)
        wrap.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(
            wrap,
            columns=("host", "username", "password", "notes"),
            show="headings",
            selectmode="browse",
        )
        for col, title, width in (
            ("host", "Host / Domain", 220),
            ("username", "Username", 160),
            ("password", "Password", 120),
            ("notes", "Notes", 180),
        ):
            self.tree.heading(col, text=title)
            self.tree.column(col, width=width)
        vsb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        form = ttk.LabelFrame(outer, text="Add / Update Site Login", padding=10)
        form.pack(fill="x", pady=(10, 0))
        form.columnconfigure(1, weight=1)
        form.columnconfigure(3, weight=1)

        self.host_var = tk.StringVar()
        self.user_var = tk.StringVar()
        self.pass_var = tk.StringVar()
        self.notes_var = tk.StringVar()

        ttk.Label(form, text="Host / URL:").grid(row=0, column=0, sticky="w", pady=3)
        ttk.Entry(form, textvariable=self.host_var).grid(
            row=0, column=1, sticky="ew", padx=(6, 12), pady=3
        )
        ttk.Label(form, text="Username:").grid(row=0, column=2, sticky="w", pady=3)
        ttk.Entry(form, textvariable=self.user_var).grid(
            row=0, column=3, sticky="ew", padx=6, pady=3
        )

        ttk.Label(form, text="Password:").grid(row=1, column=0, sticky="w", pady=3)
        ttk.Entry(form, textvariable=self.pass_var, show="*").grid(
            row=1, column=1, sticky="ew", padx=(6, 12), pady=3
        )
        ttk.Label(form, text="Notes (optional):").grid(row=1, column=2, sticky="w", pady=3)
        ttk.Entry(form, textvariable=self.notes_var).grid(
            row=1, column=3, sticky="ew", padx=6, pady=3
        )

        btns = ttk.Frame(outer, padding=(0, 8, 0, 0))
        btns.pack(fill="x")
        ttk.Button(
            btns, text="Remove Selected", command=self._remove, style="GlassTool.TButton"
        ).pack(side="left")
        ttk.Button(btns, text="Close", command=self.destroy, style="GlassTool.TButton").pack(
            side="right", padx=(6, 0)
        )
        ttk.Button(
            btns, text="Save Credentials", command=self._save, style="GlassPrimary.TButton"
        ).pack(side="right")

        self._refresh()

    def _refresh(self) -> None:
        for iid in self.tree.get_children(""):
            self.tree.delete(iid)
        for entry in self._svc.site_logins.list_entries():
            self.tree.insert(
                "",
                "end",
                iid=entry.host,
                values=(entry.host, entry.username, "********", entry.notes),
            )

    def _save(self) -> None:
        try:
            self._svc.site_logins.upsert(
                self.host_var.get(),
                self.user_var.get(),
                self.pass_var.get(),
                notes=self.notes_var.get(),
            )
            self.host_var.set("")
            self.user_var.set("")
            self.pass_var.set("")
            self.notes_var.set("")
            self._refresh()
        except Exception as exc:
            messagebox.showwarning("Invalid Login", str(exc), parent=self)

    def _remove(self) -> None:
        sel = self.tree.selection()
        if sel:
            self._svc.site_logins.remove(sel[0])
            self._refresh()

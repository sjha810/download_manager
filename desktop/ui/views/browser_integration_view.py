"""Desktop Browser Integration & Native Messaging diagnostic view."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from config.constants import get_default_base_dir
from modules.browser_integration.manager import BrowserIntegrationManager
from native_host.installer.registry import (
    detect_supported_browsers,
    register_native_messaging_host,
    unregister_native_messaging_host,
)
from ui.formatting import format_datetime


class BrowserIntegrationDialog(tk.Toplevel):
    """Manage browser detection, Native Messaging registration, pairing, and transfer logs."""

    def __init__(
        self,
        parent: tk.Misc,
        browser_mgr: BrowserIntegrationManager,
        *,
        manifests_dir: Path | None = None,
        bridge_port: int | None = None,
    ) -> None:
        super().__init__(parent)
        self.title("Browser Integration & Native Messaging")
        self.geometry("820x580")
        if isinstance(parent, tk.Wm):
            self.transient(parent)

        self._browser_mgr = browser_mgr
        self._manifests_dir = manifests_dir or (get_default_base_dir() / "native_hosts")
        self._bridge_port = bridge_port

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=10, pady=10)

        setup_tab = ttk.Frame(nb, padding=10)
        paired_tab = ttk.Frame(nb, padding=10)
        history_tab = ttk.Frame(nb, padding=10)
        nb.add(setup_tab, text="Browsers & Pairing")
        nb.add(paired_tab, text="Connected Browsers")
        nb.add(history_tab, text="Transfer History")

        # Pairing code banner
        pair_box = ttk.LabelFrame(setup_tab, text="Extension Pairing", padding=10)
        pair_box.pack(fill="x", pady=(0, 10))
        self.code_var = tk.StringVar(value=self._browser_mgr.get_active_pairing_code())
        ttk.Label(pair_box, text="Active Pairing Code:").pack(side="left")
        ttk.Label(
            pair_box, textvariable=self.code_var, font=("Consolas", 13, "bold")
        ).pack(side="left", padx=10)
        ttk.Button(pair_box, text="Regenerate Code", command=self._regen_code).pack(side="left")
        ttk.Button(pair_box, text="Run Diagnostics", command=self._run_diagnostics).pack(
            side="right"
        )

        # Extension ID override for Chromium unpacked/store IDs
        id_row = ttk.Frame(setup_tab)
        id_row.pack(fill="x", pady=(0, 8))
        ttk.Label(id_row, text="Chromium Extension ID (optional):").pack(side="left")
        self.ext_id_var = tk.StringVar()
        ttk.Entry(id_row, textvariable=self.ext_id_var, width=40).pack(side="left", padx=8)

        # Detected browsers
        self.det_tree = ttk.Treeview(
            setup_tab,
            columns=("browser", "installed", "registered", "path"),
            show="headings",
            height=6,
        )
        for col, title, w in (
            ("browser", "Browser", 140),
            ("installed", "Installed", 90),
            ("registered", "Native Host", 110),
            ("path", "Manifest / Executable", 410),
        ):
            self.det_tree.heading(col, text=title)
            self.det_tree.column(col, width=w)
        self.det_tree.pack(fill="both", expand=True)

        det_btns = ttk.Frame(setup_tab)
        det_btns.pack(fill="x", pady=(8, 0))
        ttk.Button(det_btns, text="Install Integration", command=self._install_selected).pack(
            side="left", padx=4
        )
        ttk.Button(det_btns, text="Uninstall Integration", command=self._uninstall_selected).pack(
            side="left", padx=4
        )
        ttk.Button(det_btns, text="Refresh", command=self._refresh_all).pack(side="right")

        # Paired browsers tab
        self.paired_tree = ttk.Treeview(
            paired_tab,
            columns=("browser", "ext_id", "status", "paired_at", "last_seen"),
            show="headings",
        )
        for col, title, w in (
            ("browser", "Browser", 100),
            ("ext_id", "Extension ID", 240),
            ("status", "Status", 110),
            ("paired_at", "Paired At", 140),
            ("last_seen", "Last Connected", 140),
        ):
            self.paired_tree.heading(col, text=title)
            self.paired_tree.column(col, width=w)
        self.paired_tree.pack(fill="both", expand=True)

        p_btns = ttk.Frame(paired_tab)
        p_btns.pack(fill="x", pady=(8, 0))
        ttk.Button(p_btns, text="Revoke Access", command=self._revoke_selected).pack(
            side="left", padx=4
        )
        ttk.Button(
            p_btns, text="Regenerate Credentials", command=self._regen_creds_selected
        ).pack(side="left", padx=4)

        # Transfer history tab
        self.hist_tree = ttk.Treeview(
            history_tab,
            columns=("id", "download_id", "status", "url", "error", "created"),
            show="headings",
        )
        for col, title, w in (
            ("id", "ID", 50),
            ("download_id", "DL ID", 60),
            ("status", "Status", 95),
            ("url", "Requested URL", 260),
            ("error", "Message", 170),
            ("created", "Time", 130),
        ):
            self.hist_tree.heading(col, text=title)
            self.hist_tree.column(col, width=w)
        self.hist_tree.pack(fill="both", expand=True)

        self._refresh_all()

    def _regen_code(self) -> None:
        self.code_var.set(self._browser_mgr.generate_pairing_code())

    def _refresh_all(self) -> None:
        for tree in (self.det_tree, self.paired_tree, self.hist_tree):
            for iid in tree.get_children(""):
                tree.delete(iid)

        for b in detect_supported_browsers(self._manifests_dir):
            self.det_tree.insert(
                "",
                "end",
                iid=b.browser_name,
                values=(
                    b.display_name,
                    "Yes" if b.installed else "Not found",
                    "Registered" if b.manifest_registered else "Not registered",
                    b.manifest_path or b.executable_path or "--",
                ),
            )

        for p in self._browser_mgr.list_integrations():
            self.paired_tree.insert(
                "",
                "end",
                iid=p.browser_name,
                values=(
                    p.browser_name.capitalize(),
                    p.extension_id or "--",
                    p.connection_status.value,
                    format_datetime(p.paired_at),
                    format_datetime(p.last_connected_at),
                ),
            )

        for tr in self._browser_mgr.list_transfers(limit=100):
            self.hist_tree.insert(
                "",
                "end",
                iid=str(tr.id),
                values=(
                    tr.id,
                    tr.download_id or "--",
                    tr.transfer_status.value,
                    tr.requested_url[:120],
                    tr.error_message or "",
                    format_datetime(tr.created_at),
                ),
            )

    def _install_selected(self) -> None:
        sel = self.det_tree.selection()
        if not sel:
            return
        browser = sel[0]
        ext_ids = [self.ext_id_var.get().strip()] if self.ext_id_var.get().strip() else None
        path = register_native_messaging_host(
            browser,
            self._manifests_dir,
            chromium_extension_ids=ext_ids,
        )
        self._refresh_all()
        messagebox.showinfo(
            "Integration Installed",
            f"Registered Native Messaging manifest for {browser} at:\n{path}",
            parent=self,
        )

    def _uninstall_selected(self) -> None:
        sel = self.det_tree.selection()
        if not sel:
            return
        browser = sel[0]
        unregister_native_messaging_host(browser, self._manifests_dir)
        self._refresh_all()

    def _revoke_selected(self) -> None:
        sel = self.paired_tree.selection()
        if not sel:
            return
        browser = sel[0]
        if messagebox.askyesno("Revoke Access", f"Revoke pairing for {browser}?", parent=self):
            self._browser_mgr.revoke_browser(browser)
            self._refresh_all()

    def _regen_creds_selected(self) -> None:
        sel = self.paired_tree.selection()
        if not sel:
            return
        browser = sel[0]
        new_code = self._browser_mgr.regenerate_credentials(browser)
        self.code_var.set(new_code)
        self._refresh_all()
        messagebox.showinfo(
            "Credentials Regenerated",
            f"Previous token for {browser} was invalidated.\n"
            f"Enter pairing code {new_code} in the extension popup.",
            parent=self,
        )

    def _run_diagnostics(self) -> None:
        browsers = detect_supported_browsers(self._manifests_dir)
        bridge_txt = (
            f"Active on 127.0.0.1:{self._bridge_port}" if self._bridge_port else "Inactive"
        )
        lines = [
            f"Local IPC Bridge: {bridge_txt}",
            f"Manifests Directory: {self._manifests_dir}",
            "",
        ]
        for b in browsers:
            lines.append(
                f"- {b.display_name}: installed={b.installed}, "
                f"native_host_registered={b.manifest_registered}"
            )
        messagebox.showinfo("Connection Diagnostics", "\n".join(lines), parent=self)

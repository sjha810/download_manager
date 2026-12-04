"""Auto-Pilot IF-THIS-THEN-THAT Automation Rules Dialog."""

from __future__ import annotations

import tkinter as tk
import uuid
from tkinter import messagebox, ttk

from modules.autopilot.rules import AutoPilotRule
from services.download_service import DownloadService
from ui.themes.theme_manager import ThemeManager


class AutoPilotDialog(tk.Toplevel):
    """Create, enable/disable, and manage automated IF/THEN download rules."""

    def __init__(
        self,
        parent: tk.Misc,
        download_service: DownloadService,
        *,
        theme_manager: ThemeManager | None = None,
    ) -> None:
        super().__init__(parent)
        self.title("Auto-Pilot Automation Rules")
        if theme_manager is not None:
            theme_manager.style_dialog(self, width=820, height=560)
        else:
            self.geometry("820x560")
        if isinstance(parent, tk.Wm):
            self.transient(parent)
        self.grab_set()

        self._svc = download_service
        outer = ttk.Frame(self, padding=14)
        outer.pack(fill="both", expand=True)

        ttk.Label(
            outer,
            text=(
                "Automatically route, cap, boost, auto-extract, or quarantine-pause incoming "
                "downloads matching your conditions."
            ),
            style="GlassMuted.TLabel",
        ).pack(anchor="w", pady=(0, 8))

        wrap = ttk.Frame(outer)
        wrap.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(
            wrap,
            columns=("name", "enabled", "conditions", "actions"),
            show="headings",
            selectmode="browse",
        )
        for col, title, width in (
            ("name", "Rule Name", 150),
            ("enabled", "State", 70),
            ("conditions", "IF Conditions", 260),
            ("actions", "THEN Actions", 300),
        ):
            self.tree.heading(col, text=title)
            self.tree.column(col, width=width)
        vsb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        row_btns = ttk.Frame(outer, padding=(0, 6))
        row_btns.pack(fill="x")
        ttk.Button(
            row_btns, text="Toggle Enable", command=self._toggle, style="GlassTool.TButton"
        ).pack(side="left", padx=(0, 6))
        ttk.Button(
            row_btns, text="Delete Rule", command=self._delete, style="GlassTool.TButton"
        ).pack(side="left")

        # Add Rule form
        form = ttk.LabelFrame(outer, text="Create New Auto-Pilot Rule", padding=10)
        form.pack(fill="x", pady=(6, 0))
        form.columnconfigure(1, weight=1)
        form.columnconfigure(3, weight=1)

        self.name_var = tk.StringVar()
        self.domain_var = tk.StringVar()
        self.ext_var = tk.StringVar()
        self.fname_var = tk.StringVar()
        self.queue_var = tk.StringVar()
        self.prio_var = tk.IntVar(value=0)
        self.cap_var = tk.IntVar(value=0)
        self.auto_zip_var = tk.BooleanVar(value=False)
        self.pause_review_var = tk.BooleanVar(value=False)

        ttk.Label(form, text="Rule Name:").grid(row=0, column=0, sticky="w", pady=3)
        ttk.Entry(form, textvariable=self.name_var).grid(
            row=0, column=1, sticky="ew", padx=(6, 12), pady=3
        )
        ttk.Label(form, text="IF Domain Contains:").grid(row=0, column=2, sticky="w", pady=3)
        ttk.Entry(form, textvariable=self.domain_var).grid(
            row=0, column=3, sticky="ew", padx=6, pady=3
        )

        ttk.Label(form, text="IF Extensions (.zip,.iso):").grid(row=1, column=0, sticky="w", pady=3)
        ttk.Entry(form, textvariable=self.ext_var).grid(
            row=1, column=1, sticky="ew", padx=(6, 12), pady=3
        )
        ttk.Label(form, text="IF Filename Contains:").grid(row=1, column=2, sticky="w", pady=3)
        ttk.Entry(form, textvariable=self.fname_var).grid(
            row=1, column=3, sticky="ew", padx=6, pady=3
        )

        ttk.Label(form, text="THEN Queue:").grid(row=2, column=0, sticky="w", pady=3)
        queues = [""] + [q.name for q in self._svc.queue_manager.list_queues()]
        ttk.Combobox(form, textvariable=self.queue_var, values=queues, width=18).grid(
            row=2, column=1, sticky="w", padx=(6, 12), pady=3
        )
        ttk.Label(form, text="THEN Priority Boost / Cap KB/s:").grid(
            row=2, column=2, sticky="w", pady=3
        )
        num_wrap = ttk.Frame(form)
        num_wrap.grid(row=2, column=3, sticky="w", padx=6, pady=3)
        ttk.Spinbox(num_wrap, from_=-10, to=20, textvariable=self.prio_var, width=6).pack(
            side="left", padx=(0, 6)
        )
        ttk.Spinbox(num_wrap, from_=0, to=1_000_000, textvariable=self.cap_var, width=10).pack(
            side="left"
        )

        opts = ttk.Frame(form)
        opts.grid(row=3, column=0, columnspan=4, sticky="ew", pady=(6, 0))
        ttk.Checkbutton(
            opts, text="Auto-extract .zip safely", variable=self.auto_zip_var
        ).pack(side="left", padx=(0, 14))
        ttk.Checkbutton(
            opts, text="Quarantine (start paused for review)", variable=self.pause_review_var
        ).pack(side="left")
        ttk.Button(
            opts, text="Close", command=self.destroy, style="GlassTool.TButton"
        ).pack(side="right", padx=(6, 0))
        ttk.Button(
            opts, text="Add Rule", command=self._add_rule, style="GlassPrimary.TButton"
        ).pack(side="right")

        self._refresh()

    def _refresh(self) -> None:
        for iid in self.tree.get_children(""):
            self.tree.delete(iid)
        for rule in self._svc.autopilot.list_rules():
            conds = []
            if rule.domain_contains:
                conds.append(f"domain~{rule.domain_contains}")
            if rule.extension_equals:
                conds.append(f"ext={rule.extension_equals}")
            if rule.filename_contains:
                conds.append(f"name~{rule.filename_contains}")

            acts = []
            if rule.target_queue:
                acts.append(f"queue={rule.target_queue}")
            if rule.priority_boost:
                acts.append(f"prio{rule.priority_boost:+d}")
            if rule.bandwidth_limit_kbps > 0:
                acts.append(f"cap={rule.bandwidth_limit_kbps}KB/s")
            if rule.auto_extract_zip:
                acts.append("auto-unzip")
            if rule.pause_for_review:
                acts.append("quarantine-pause")

            self.tree.insert(
                "",
                "end",
                iid=rule.rule_id,
                values=(
                    rule.name,
                    "Active" if rule.enabled else "Paused",
                    " & ".join(conds) or "(none)",
                    ", ".join(acts) or "(no-op)",
                ),
            )

    def _add_rule(self) -> None:
        if not (
            self.domain_var.get().strip()
            or self.ext_var.get().strip()
            or self.fname_var.get().strip()
        ):
            messagebox.showwarning(
                "Missing Condition",
                "Specify at least one IF condition (Domain, Extension, or Filename).",
                parent=self,
            )
            return
        name = self.name_var.get().strip() or "Custom Rule"
        rule = AutoPilotRule(
            rule_id=uuid.uuid4().hex[:8],
            name=name,
            domain_contains=self.domain_var.get().strip(),
            extension_equals=self.ext_var.get().strip(),
            filename_contains=self.fname_var.get().strip(),
            target_queue=self.queue_var.get().strip(),
            priority_boost=int(self.prio_var.get()),
            bandwidth_limit_kbps=max(0, int(self.cap_var.get())),
            auto_extract_zip=self.auto_zip_var.get(),
            pause_for_review=self.pause_review_var.get(),
        )
        self._svc.autopilot.add_rule(rule)
        self.name_var.set("")
        self._refresh()

    def _toggle(self) -> None:
        sel = self.tree.selection()
        if sel:
            self._svc.autopilot.toggle_rule(sel[0])
            self._refresh()

    def _delete(self) -> None:
        sel = self.tree.selection()
        if sel:
            self._svc.autopilot.delete_rule(sel[0])
            self._refresh()

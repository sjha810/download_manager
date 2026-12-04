"""Queues, Scheduler, and Category management dialogs."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from services.download_service import DownloadService


class QueuesSchedulerDialog(tk.Toplevel):
    """Manage download queues, item ordering, concurrency, and active schedules."""

    def __init__(
        self, parent: tk.Misc, svc: DownloadService, *, on_change: object | None = None
    ) -> None:
        super().__init__(parent)
        self.title("Queues & Scheduler")
        self.geometry("760x500")
        if isinstance(parent, tk.Wm):
            self.transient(parent)
        self._svc = svc
        self._on_change = on_change

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=10, pady=10)

        q_tab = ttk.Frame(nb, padding=10)
        s_tab = ttk.Frame(nb, padding=10)
        nb.add(q_tab, text="Queues")
        nb.add(s_tab, text="Scheduled Downloads")

        # Queues tab
        top_q = ttk.Frame(q_tab)
        top_q.pack(fill="x", pady=(0, 8))
        ttk.Label(top_q, text="Queue:").pack(side="left")
        self.queue_name_var = tk.StringVar()
        self.queue_combo = ttk.Combobox(
            top_q, textvariable=self.queue_name_var, state="readonly", width=22
        )
        self.queue_combo.pack(side="left", padx=6)
        self.queue_combo.bind("<<ComboboxSelected>>", lambda _e: self._refresh_queue_items())

        ttk.Button(top_q, text="Start Queue", command=self._start_queue).pack(side="left", padx=2)
        ttk.Button(top_q, text="Pause Queue", command=self._pause_queue).pack(side="left", padx=2)
        ttk.Button(top_q, text="Resume Queue", command=self._resume_queue).pack(
            side="left", padx=2
        )

        new_q_row = ttk.Frame(q_tab)
        new_q_row.pack(fill="x", pady=(0, 8))
        ttk.Label(new_q_row, text="New Queue Name:").pack(side="left")
        self.new_q_var = tk.StringVar()
        ttk.Entry(new_q_row, textvariable=self.new_q_var, width=20).pack(side="left", padx=6)
        ttk.Label(new_q_row, text="Max Concurrent:").pack(side="left")
        self.new_q_conc_var = tk.IntVar(value=2)
        ttk.Spinbox(new_q_row, from_=1, to=10, textvariable=self.new_q_conc_var, width=5).pack(
            side="left", padx=6
        )
        ttk.Button(new_q_row, text="Create Queue", command=self._create_queue).pack(side="left")

        self.q_tree = ttk.Treeview(
            q_tab,
            columns=("id", "filename", "priority", "status"),
            show="headings",
            height=12,
        )
        for col, title, w in (
            ("id", "ID", 60),
            ("filename", "File Name", 340),
            ("priority", "Priority", 90),
            ("status", "Status", 120),
        ):
            self.q_tree.heading(col, text=title)
            self.q_tree.column(col, width=w)
        self.q_tree.pack(fill="both", expand=True)

        order_row = ttk.Frame(q_tab)
        order_row.pack(fill="x", pady=(8, 0))
        ttk.Button(order_row, text="Move Up", command=lambda: self._move(-1)).pack(
            side="left", padx=2
        )
        ttk.Button(order_row, text="Move Down", command=lambda: self._move(1)).pack(
            side="left", padx=2
        )
        ttk.Button(
            order_row, text="Increase Priority", command=lambda: self._bump_priority(1)
        ).pack(side="left", padx=(12, 2))
        ttk.Button(
            order_row, text="Decrease Priority", command=lambda: self._bump_priority(-1)
        ).pack(side="left", padx=2)

        # Schedules tab
        self.s_tree = ttk.Treeview(
            s_tab,
            columns=("id", "download_id", "time", "recurrence", "window", "enabled"),
            show="headings",
        )
        for col, title, w in (
            ("id", "ID", 50),
            ("download_id", "Download ID", 90),
            ("time", "Scheduled Time (UTC)", 170),
            ("recurrence", "Recurrence", 100),
            ("window", "Window", 130),
            ("enabled", "Enabled", 80),
        ):
            self.s_tree.heading(col, text=title)
            self.s_tree.column(col, width=w)
        self.s_tree.pack(fill="both", expand=True)

        s_btns = ttk.Frame(s_tab)
        s_btns.pack(fill="x", pady=(8, 0))
        ttk.Button(s_btns, text="Delete Selected Schedule", command=self._delete_schedule).pack(
            side="left"
        )
        ttk.Button(s_btns, text="Refresh", command=self._refresh_schedules).pack(side="right")

        self._refresh_queues()
        self._refresh_schedules()

    def _refresh_queues(self) -> None:
        queues = self._svc.queue_manager.list_queues()
        names = [q.name for q in queues]
        self.queue_combo["values"] = names
        if names and self.queue_name_var.get() not in names:
            self.queue_name_var.set(names[0])
        self._refresh_queue_items()

    def _selected_queue_id(self) -> int | None:
        name = self.queue_name_var.get()
        for q in self._svc.queue_manager.list_queues():
            if q.name == name:
                return q.id
        return None

    def _refresh_queue_items(self) -> None:
        for iid in self.q_tree.get_children(""):
            self.q_tree.delete(iid)
        qid = self._selected_queue_id()
        if qid is None:
            return
        for dl in self._svc._queue_repo.list_queue_downloads(qid):
            if dl.id is None:
                continue
            self.q_tree.insert(
                "",
                "end",
                iid=str(dl.id),
                values=(dl.id, dl.filename, dl.priority, dl.status.value),
            )

    def _create_queue(self) -> None:
        name = self.new_q_var.get().strip()
        if not name:
            return
        self._svc.queue_manager.create_queue(name, max_concurrent=self.new_q_conc_var.get())
        self.new_q_var.set("")
        self._refresh_queues()

    def _start_queue(self) -> None:
        qid = self._selected_queue_id()
        if qid is not None:
            self._svc.queue_manager.start_queue(qid)
            self._refresh_queue_items()
            if callable(self._on_change):
                self._on_change()

    def _pause_queue(self) -> None:
        qid = self._selected_queue_id()
        if qid is not None:
            self._svc.queue_manager.pause_queue(qid)
            self._refresh_queue_items()
            if callable(self._on_change):
                self._on_change()

    def _resume_queue(self) -> None:
        qid = self._selected_queue_id()
        if qid is not None:
            self._svc.queue_manager.resume_queue(qid)
            self._refresh_queue_items()
            if callable(self._on_change):
                self._on_change()

    def _move(self, direction: int) -> None:
        qid = self._selected_queue_id()
        sel = self.q_tree.selection()
        if qid is None or not sel:
            return
        self._svc.queue_manager.move_item(qid, int(sel[0]), direction)
        self._refresh_queue_items()

    def _bump_priority(self, delta: int) -> None:
        sel = self.q_tree.selection()
        if not sel:
            return
        dl_id = int(sel[0])
        dl = self._svc.get_download(dl_id)
        if dl is not None:
            self._svc.queue_manager.set_priority(dl_id, dl.priority + delta)
            self._refresh_queue_items()

    def _refresh_schedules(self) -> None:
        for iid in self.s_tree.get_children(""):
            self.s_tree.delete(iid)
        for sched in self._svc._sched_repo.list_all():
            if sched.id is None:
                continue
            win = (
                f"{sched.window_start}-{sched.window_end}"
                if sched.window_start and sched.window_end
                else "--"
            )
            self.s_tree.insert(
                "",
                "end",
                iid=str(sched.id),
                values=(
                    sched.id,
                    sched.download_id,
                    sched.scheduled_time.strftime("%Y-%m-%d %H:%M"),
                    sched.recurrence.value,
                    win,
                    "Yes" if sched.enabled else "No",
                ),
            )

    def _delete_schedule(self) -> None:
        sel = self.s_tree.selection()
        if not sel:
            return
        self._svc._sched_repo.delete(int(sel[0]))
        self._refresh_schedules()


class CategoriesDialog(tk.Toplevel):
    """Manage automatic download categories, folders, and file extension rules."""

    def __init__(
        self,
        parent: tk.Misc,
        svc: DownloadService,
        *,
        on_change: object | None = None,
    ) -> None:
        super().__init__(parent)
        self.title("Download Categories & Extension Rules")
        self.geometry("680x420")
        if isinstance(parent, tk.Wm):
            self.transient(parent)
        self._svc = svc
        self._on_change = on_change

        frame = ttk.Frame(self, padding=12)
        frame.pack(fill="both", expand=True)

        self.tree = ttk.Treeview(
            frame, columns=("name", "folder", "extensions"), show="headings", height=9
        )
        self.tree.heading("name", text="Category")
        self.tree.heading("folder", text="Destination Folder")
        self.tree.heading("extensions", text="Extensions")
        self.tree.column("name", width=110)
        self.tree.column("folder", width=260)
        self.tree.column("extensions", width=260)
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        form = ttk.LabelFrame(frame, text="Add / Update Category", padding=10)
        form.pack(fill="x", pady=(10, 0))

        self.name_var = tk.StringVar()
        self.folder_var = tk.StringVar()
        self.ext_var = tk.StringVar()

        ttk.Label(form, text="Name:").grid(row=0, column=0, sticky="w", pady=3)
        ttk.Entry(form, textvariable=self.name_var, width=22).grid(
            row=0, column=1, sticky="w", padx=6, pady=3
        )
        ttk.Label(form, text="Extensions (comma-sep):").grid(row=0, column=2, sticky="w", pady=3)
        ttk.Entry(form, textvariable=self.ext_var, width=28).grid(
            row=0, column=3, sticky="ew", padx=6, pady=3
        )

        ttk.Label(form, text="Folder:").grid(row=1, column=0, sticky="w", pady=3)
        ttk.Entry(form, textvariable=self.folder_var, width=44).grid(
            row=1, column=1, columnspan=2, sticky="ew", padx=6, pady=3
        )
        ttk.Button(form, text="Browse...", command=self._browse).grid(row=1, column=3, sticky="w")

        btns = ttk.Frame(form)
        btns.grid(row=2, column=0, columnspan=4, sticky="e", pady=(8, 0))
        ttk.Button(btns, text="Save Category", command=self._save).pack(side="right", padx=4)
        ttk.Button(btns, text="Close", command=self.destroy).pack(side="right")

        self._refresh()

    def _refresh(self) -> None:
        for iid in self.tree.get_children(""):
            self.tree.delete(iid)
        for cat in self._svc.list_categories():
            self.tree.insert(
                "",
                "end",
                iid=str(cat.id),
                values=(cat.name, cat.destination_path, ", ".join(cat.extensions)),
            )

    def _on_select(self, _event: object) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        vals = self.tree.item(sel[0], "values")
        if len(vals) == 3:
            self.name_var.set(str(vals[0]))
            self.folder_var.set(str(vals[1]))
            self.ext_var.set(str(vals[2]))

    def _browse(self) -> None:
        chosen = filedialog.askdirectory(parent=self)
        if chosen:
            self.folder_var.set(chosen)

    def _save(self) -> None:
        name = self.name_var.get().strip()
        folder = self.folder_var.get().strip()
        if not name or not folder:
            messagebox.showwarning("Invalid Input", "Name and folder are required.", parent=self)
            return
        exts = [e.strip() for e in self.ext_var.get().split(",") if e.strip()]
        self._svc.category_manager.save_category(name, Path(folder), exts)
        self._refresh()
        if callable(self._on_change):
            self._on_change()

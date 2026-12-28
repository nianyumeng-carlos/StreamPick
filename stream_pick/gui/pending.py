"""On-demand review of local recordings awaiting verification."""
from __future__ import annotations

import os
import queue
import re
import threading
import tkinter as tk
from tkinter import ttk
from urllib.parse import unquote

from ..library import pending_directory
from .studio_ui import bar, button, label
from .theme import ui

REASONS = {
    "legacy": "旧记录未保存原因",
    "frames": "未读到可解码帧",
    "unknown": "校验未完成，请检查 FFmpeg 或稍后重试",
    "active": "录制中，请结束后重试",
    "changed": "文件或索引已变化，请刷新",
    "missing": "原位置找不到文件",
    "unavailable": "暂不可读，请检查权限或文件状态",
    "index": "索引暂不可用，请稍后重试",
    "cancelled": "已取消，可重试",
}


def display_name(value):
    # Filenames can contain pasted links, credentials or control characters.
    if re.search(r"https?[:_]|://|cookie|authorization|bearer|token|signature|wssecret|api[_-]?key|[?&].*=",
                 unquote(value), re.I):
        return "已隐藏敏感名称"
    return "".join(ch for ch in value if ch.isprintable())


class PendingWindow(tk.Toplevel):
    def __init__(self, page, root, items):
        super().__init__(page)
        self.page, self.folder = page, root
        self.title("待复核录播")
        self.configure(bg=ui.CARD, padx=16, pady=14)
        self.transient(page.winfo_toplevel())
        self.minsize(690, 300)
        self.stop = threading.Event()
        self.results = queue.Queue()
        self.busy = False
        self.reloading = False
        self.timer = None
        self.rows = {}
        self.bind("<Destroy>", self._destroy)
        self.bind("<Escape>", lambda _: self.destroy())
        label(self, "待复核录播", size=14, bold=True).pack(anchor="w")
        label(self, "待复核不代表文件损坏。重试只检查所选文件，保留原件。", ui.MUTED).pack(
            anchor="w", pady=(4, 12))
        tools = bar(self, side="bottom", pady=(12, 0))
        self.retry = button(tools, "重试所选", self._retry, "right", "Primary.TButton")
        self.locate = button(tools, "打开所在文件夹", self._locate, "right")
        self.reload = button(tools, "刷新列表", self._reload, "right")
        self.status = label(tools, "按 Ctrl 或 Shift 可多选", ui.MUTED, 9, width=1)
        self.status.pack(side="left", fill="x", expand=True)
        self.detail = label(self, "", ui.MUTED, 9, width=1)
        self.detail.pack(side="bottom", fill="x", pady=(8, 0))
        area = bar(self)
        area.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(area, columns=("file", "folder", "why"), show="headings",
                                 style="History.Treeview", selectmode="extended", height=9)
        for key, name, width in (("file", "文件", 300), ("folder", "相对目录", 165), ("why", "状态", 290)):
            self.tree.heading(key, text=name, anchor="w")
            self.tree.column(key, anchor="w", width=width, minwidth=100)
        scroll = ttk.Scrollbar(area, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._select)
        self._fill(items)

    def _reload(self):
        if not self.busy and not self.page.loading:
            self.reloading = True
            self._select()
            self.status.configure(text="正在读取索引…")
            self.page.refresh()

    def complete_reload(self, ok):
        if not self.reloading:
            return
        self.reloading = False
        if ok and self.page.pending_root == self.folder:
            self._fill(self.page.pending_items)
            self.status.configure(text=f"待复核 {len(self.rows)} 条")
        else:
            self._select()
            self.status.configure(text="索引不可用或目录已变化，请重新打开")

    def _fill(self, items):
        self.tree.delete(*self.tree.get_children())
        self.rows.clear()
        for item in items:
            p = item.path
            folder = display_name(str(p.parent.relative_to(self.folder)))
            key = self.tree.insert("", "end", values=(display_name(p.name), folder,
                                                       REASONS.get(item.reason, REASONS["legacy"])))
            self.rows[key] = item
        self._first()

    def _first(self):
        keys = self.tree.get_children()
        if keys:
            self.tree.selection_set(keys[0])
        self._select()

    def _select(self, *_):
        keys = self.tree.selection()
        idle = not self.busy and not self.reloading
        self.reload.configure(state="normal" if idle else "disabled")
        self.locate.configure(state="normal" if len(keys) == 1 and idle and os.name == "nt" else "disabled")
        if not self.busy:
            self.retry.configure(state="normal" if keys and idle else "disabled",
                                 text=f"重试所选 ({len(keys)})" if len(keys) > 1 else "重试所选")
        if len(keys) == 1:
            description = display_name(str(self.rows[keys[0]].path.relative_to(self.folder)))
        else:
            description = f"已选 {len(keys)} 条" if self.rows else "当前列表已全部复核"
        self.detail.configure(text=description)

    def _locate(self):
        keys = self.tree.selection()
        if self.busy or len(keys) != 1 or os.name != "nt":
            return
        try:
            if self.folder != self.page.manager.record_root():
                raise PermissionError
            directory = pending_directory(self.folder, self.rows[keys[0]].path)
            os.startfile(str(directory), "explore")
        except (OSError, ValueError):
            self.status.configure(text="无法打开目录，请确认位置和权限")

    def _retry(self):
        if self.busy:
            self.stop.set()
            self.retry.configure(text="正在取消…", state="disabled")
            return
        selected = [(k, self.rows[k]) for k in self.tree.selection()]
        if not selected:
            return
        self.busy = True
        self.stop.clear()
        self.retry.configure(text="取消重试")
        self.status.configure(text=f"正在检查 {len(selected)} 条…")
        self._select()
        manager, root = self.page.manager, self.folder
        stop, results = self.stop, self.results

        def verify():
            outcomes = {}
            try:
                for key, item in selected:
                    if stop.is_set():
                        break
                    if manager.record_root() != root:
                        outcomes[key] = "changed"
                        continue
                    outcomes[key] = manager.library.retry_one(root, item, manager.active_paths, stop)
            except Exception:
                # Do not surface raw decoder, path or database diagnostics in the UI.
                outcomes[key] = "index"
            finally:
                results.put(outcomes)

        threading.Thread(target=verify, daemon=False, name="pending-review").start()
        self.timer = self.after(60, self._poll)

    def _poll(self):
        try:
            outcomes = self.results.get_nowait()
        except queue.Empty:
            self.timer = self.after(60, self._poll)
            return
        self.timer = None
        restored = 0
        for key, state in outcomes.items():
            if state == "restored":
                restored += 1
                self.tree.delete(key)
                self.rows.pop(key)
            else:
                self.tree.set(key, "why", REASONS.get(state, REASONS["unknown"]))
        self.busy = False
        self.retry.configure(text="重试所选")
        self.status.configure(text=("已取消，" if self.stop.is_set() else "") +
                              f"已恢复 {restored} 条，待复核 {len(self.rows)} 条")
        if self.tree.selection():
            self._select()
        else:
            self._first()
        self.page.refresh()

    def _destroy(self, event):
        if event.widget is self:
            self.stop.set()
            if self.timer:
                self.after_cancel(self.timer)

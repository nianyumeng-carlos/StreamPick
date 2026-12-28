"""Background export status and recovery controls."""
from __future__ import annotations

import os
import sqlite3
import tkinter as tk
from tkinter import messagebox, ttk

from .studio_ui import bar, button, label
from .theme import ui
from .widgets import reveal_path

STATES = dict(waiting="等待中", running="合成中", done="已完成", cancelled="已取消",
              interrupted="已中断", failed="失败")


class JobsPage(tk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bg=ui.CARD, padx=28, pady=22)
        self.app, self.queue = app, app.exports
        self.last = None
        self.visible = False
        head = bar(self)
        label(head, "导出队列", size=18, bold=True).pack(side="left")
        self.pause = button(head, "暂停队列", self._pause, "right", "Soft.TButton")
        button(head, "每日回顾", lambda: app.select_page("review"), "right")
        self.stats = label(self, color=ui.MUTED)
        self.stats.pack(fill="x", pady=(3, 16))
        box = tk.Frame(self, bg=ui.SURFACE, padx=18, pady=14)
        box.pack(fill="x", pady=(0, 16))
        self.percent = label(box, color=ui.BLUE, size=15, bold=True)
        self.percent.pack(side="right", padx=12)
        self.title = label(box, size=12, bold=True, width=1)
        self.title.pack(fill="x")
        self.progress = ttk.Progressbar(box, maximum=1., length=1)
        self.progress.pack(fill="x", pady=(10, 6))
        self.info = label(box, color=ui.MUTED, size=9, width=1)
        self.info.pack(fill="x")

        tools = bar(self, side="bottom", pady=(10, 0))
        self.play = button(tools, "播放成片", lambda: self._action("play"), "right", "Primary.TButton")
        self.reveal = button(tools, "定位成片", lambda: self._action("reveal"), "right")
        self.cancel = button(tools, "取消任务", lambda: self._action("stop"))
        self.retry = button(tools, "重试", lambda: self._action("retry"))
        self.forget = button(tools, "移除记录", lambda: self._action("forget"))
        self.detail = label(self, color=ui.TEXT_SOFT, size=9, width=1, justify="left", wraplength=960)
        self.detail.pack(side="bottom", fill="x", pady=(12, 0))
        pane = tk.Frame(self, bg=ui.CARD)
        pane.pack(fill="both", expand=True)
        self.table = table = ttk.Treeview(pane, columns=("state", "title", "count", "mode"),
                                          show="headings", style="History.Treeview", height=1,
                                          selectmode="browse")
        for key, text, width in (("state", "状态", 120), ("title", "合集名称", 0),
                                 ("count", "原片", 96), ("mode", "合成内容", 170)):
            table.heading(key, text=text, anchor="w")
            table.column(key, width=width or 200, stretch=not width, anchor="w")
        scroll = ttk.Scrollbar(pane, command=table.yview)
        table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        table.pack(fill="both", expand=True)
        self.empty = label(pane, "在每日回顾里选择两条或更多录播，点击「直接合成」即可开始。", ui.MUTED)
        table.bind("<<TreeviewSelect>>", self._selection)
        table.bind("<Double-1>", lambda _: self._action("play"))
        self.apply_theme()

    def apply_theme(self):
        self.table.tag_configure("running", foreground=ui.BLUE)
        self.table.tag_configure("done", foreground=ui.GREEN)
        self.table.tag_configure("failed", foreground=ui.RED)
        self.last = None

    def on_show(self):
        self.visible = True
        self.last = None
        self.refresh()

    def on_hide(self):
        self.visible = False

    def _pause(self):
        if self.queue.save_blocked:
            self.queue.resume_save()
        elif not self.queue.error:
            self.queue.paused = not self.queue.paused
        self.refresh()

    def refresh(self):
        if not self.visible:
            return
        q = self.queue
        signature = (q.paused, q.error, q.cancel.is_set(), q.progress, tuple((j.id, j.state) for j in q.jobs))
        if self.last == signature:
            return
        self.last = signature
        if q.save_blocked:
            self.pause.configure(text="重试保存" if q.current else "重试并继续")
        else:
            self.pause.configure(text="继续队列" if q.paused else "完成当前后暂停" if q.current else "暂停队列")
        self.pause.configure(state="disabled" if q.error and not q.save_blocked else "normal")
        done = sum(j.state == "done" for j in q.jobs)
        failed = sum(j.state in ("failed", "interrupted") for j in q.jobs)
        self.stats.configure(text=f"{q.pending} 项待完成     /     {done} 项已完成     /     {failed} 项需处理")
        if q.current:
            fraction, message = q.progress
            heading = q.current.plan.name
            if q.cancel.is_set():
                message = "正在取消，请稍候…"
            elif q.paused:
                message += "    ·    本项完成后暂停"
        else:
            heading = "队列已暂停" if q.paused else "暂无运行中的任务"
            message = ("点击「继续队列」执行等待中的任务，已中断的项目可单独重试。" if q.paused else
                       "每次处理一份合集。可以切到其他页面继续操作，原片始终保留。")
            fraction = 0
        if not q.paused and not q.pending and done and not failed:
            heading = "合集已就绪"
            message = "选择下方记录可播放或定位成片。移除记录不会删除文件。"
            fraction = 1
        self.title.configure(text=heading)
        self.progress.configure(value=fraction)
        self.percent.configure(text=f"{fraction:.0%}" if q.current or fraction else "")
        self.info.configure(text=q.error or message, fg=ui.RED if q.error else ui.MUTED)
        rows = {str(j.id) for j in q.jobs}
        for k in self.table.get_children():
            if k not in rows:
                self.table.delete(k)
        for job in q.jobs:
            key = str(job.id)
            if not self.table.exists(key):
                self.table.insert("", "end", iid=key)
            if self.table.item(key, "tags") != (job.state,):
                self.table.item(key, tags=(job.state,), values=(STATES[job.state], job.plan.name,
                                f"{len(job.plan.rows)} 条", ("舞段" if job.plan.marked else "完整录播")
                                + (" · 含弹幕" if job.plan.burn else "")))
        if q.jobs:
            self.empty.place_forget()
            if not self.table.selection():
                self.table.selection_set(str((q.current or q.jobs[-1]).id))
        else:
            self.empty.place(relx=.5, rely=.5, anchor="center")
        self._selection()

    def _selected(self):
        ids = self.table.selection()
        return next((j for j in self.queue.jobs if str(j.id) in ids), None)

    def _selection(self, *_):
        job = self._selected()
        state = job.state if job else ""
        self.detail.configure(text=(job.detail or job.plan.folder)[:290] if job else "",
                              fg=ui.RED if state == "failed" else ui.TEXT_SOFT)
        for button_, enabled in ((self.play, state == "done"), (self.reveal, state == "done"),
                                 (self.cancel, state == "waiting" or (state == "running" and not self.queue.error)),
                                 (self.retry, state in ("cancelled", "failed", "interrupted")),
                                 (self.forget, bool(job) and state not in ("waiting", "running"))):
            button_.configure(state="normal" if enabled else "disabled")

    def _action(self, action):
        job = self._selected()
        if not job:
            return
        try:
            if action in ("play", "reveal"):
                if job.state != "done":
                    return
                if not os.path.isfile(job.detail) or not job.detail.lower().endswith(".mp4"):
                    raise ValueError("未找到这份成片，文件可能已经移动。")
                if action == "play":
                    os.startfile(job.detail)
                else:
                    reveal_path(job.detail)
            else:
                getattr(self.queue, action)(job)
                self.last = None
                self.refresh()
        except sqlite3.Error:
            messagebox.showerror("任务操作未完成", "队列写入未确认，请检查历史库后重试。", parent=self)
        except Exception as exc:
            messagebox.showerror("任务操作未完成", str(exc), parent=self)

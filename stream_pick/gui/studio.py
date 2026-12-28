"""Recording library and non-destructive, local highlight editor."""
from __future__ import annotations

import io
import os
import queue
import sqlite3
import subprocess
import tempfile
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from PIL import Image, ImageOps, ImageTk

from .. import clips, compilation, danmaku
from ..review import Entry, pin_ranges
from ..timeline import Timeline
from ..library import EXPORT_FOLDER, ScanStatus
from ..media import HIDDEN, available, clock_text, parse_clock, probe
from ..naming import human_size
from .artwork import glyph
from .compilation import CompilationView
from .studio_ui import bar, button, label, short_time
from .theme import DARK, ui, font, mono
from .widgets import open_path, reveal_path, truncate


INK = "#101114"
PANEL = "#1c1d21"
LILAC = "#aa9bff"
MINT = "#57d5bf"


def table(parent, columns):
    frame = tk.Frame(parent, bg=ui.CARD)
    frame.pack(fill="both", expand=True)
    tree = ttk.Treeview(frame, columns=[k for k, _ in columns], show="headings",
                        height=3, style="History.Treeview")
    for name, width in columns:
        tree.heading(name, text=name, anchor="w")
        tree.column(name, width=width or 120, stretch=not width, minwidth=32, anchor="w")
    scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    tree.pack(fill="both", expand=True)
    return tree


class Studio(tk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bg=ui.BG)
        self.app = app
        self.frame = None
        self.start = tk.StringVar()
        self.end = tk.StringVar()
        self.strip_cursor = None
        self.previews = {}
        self.tile_job = False
        self.tile_view = None
        self.manager = app.manager
        self.library = app.manager.library
        self.messages = queue.Queue()
        self.cancel = threading.Event()
        self.busy = False
        self.preview_busy = False
        self.preview_key = None
        self.item = None
        self.collection = None
        self.rows = []
        self.entries = []
        self._render_timer = None
        self._render_generation = 0
        self._restore = set()
        self._restored = set()
        self._matches = []
        self.ranges = []
        self.cursor = 0.
        self.history = tk.Frame(self, bg=ui.CARD, padx=26, pady=18)
        self.editor = tk.Frame(self, bg=INK)
        self._history_ui()
        self._editor_ui()
        self.foot = foot = bar(self, side="bottom", padx=16, pady=6)
        self.abort = button(foot, "取消任务", self.cancel.set, "right")
        self.abort.configure(state="disabled")
        self.progress = ttk.Progressbar(foot, length=110, maximum=1.)
        self.abort.pack_forget()
        self.note = label(foot, color=ui.MUTED, size=9, width=1)
        self.note.pack(fill="x", expand=True)
        self.history.pack(fill="both", expand=True)
        self.timer = self.after(90, self._poll)
        self.bind("<Destroy>", self._destroyed)

    def _destroyed(self, event):
        if event.widget is self:
            self.cancel.set()
            self.after_cancel(self.timer)
            if self._render_timer:
                self.after_cancel(self._render_timer)

    def apply_theme(self):
        if self.collection:
            self.collection.apply_theme()
        style = ttk.Style(self)
        style.configure("History.Treeview", background=ui.CARD, foreground=ui.TEXT_SOFT,
                        fieldbackground=ui.CARD, rowheight=44, borderwidth=0, font=font(9))
        style.configure("History.Treeview.Heading", background=ui.CARD_ALT, foreground=ui.MUTED,
                        padding=(4, 7), font=font(9, "bold"))
        style.map("History.Treeview", background=[("selected", ui.SELECTED)],
                  foreground=[("selected", ui.TEXT)])
        style.map("History.Treeview.Heading", background=[("active", ui.CARD_HOVER)])

    def _history_ui(self):
        self.apply_theme()
        head = bar(self.history)
        label(head, "录播库", size=18, bold=True).pack(side="left")
        button(head, "打开本地视频", self._import, "right", "Primary.TButton")
        button(head, "扫描录制目录", lambda: self.refresh(True), "right")
        self.stats = label(self.history, color=ui.MUTED)
        self.stats.pack(fill="x", pady=(4, 16))
        tools = bar(self.history, pady=(0, 10))
        label(tools, "搜索", ui.TEXT_SOFT).pack(side="left", padx=(0, 8))
        self.query = tk.StringVar()
        ttk.Entry(tools, width=26, textvariable=self.query).pack(side="left")
        self.filter = tk.StringVar(value="全部录制")
        ttk.Combobox(tools, values=("全部录制", "已有标记", "有打点", "有弹幕", "收藏", "已反馈", "仅今天"),
                     width=10, state="readonly", textvariable=self.filter).pack(side="left", padx=8)
        self.query.trace_add("write", self._filter)
        self.filter.trace_add("write", self._filter)
        button(tools, "刷新", self.refresh, "right")
        button(tools, "打开录制目录", lambda: open_path(self.manager.record_root()), "right")
        self.tree = table(self.history, [("收藏", 52), ("视频 / 主播", 0),
                                        ("录制时间", max(140, int(self.winfo_fpixels("1.4i")))), ("大小", 98), ("时间轴", 78), ("反馈", 86)])
        self.tree.configure(selectmode="extended")
        self.tree.bind("<Double-1>", lambda _: self._selected(self._open))
        self.tree.bind("<Return>", lambda _: self._selected(self._open))
        self.tree.bind("<<TreeviewSelect>>", self._select_feedback)
        self.empty = label(self.tree.master, "暂无记录，点击「扫描录制目录」或打开本地视频", ui.MUTED)
        actions = bar(self.history, pady=(14, 0))
        self.combine = button(actions, "制作合集", self._compile, "right", "Primary.TButton")
        self.single = button(actions, "智能切片", lambda: self._selected(self._open), "right", "Soft.TButton")
        button(actions, "播放", lambda: self._selected(lambda p: os.startfile(str(p))))
        button(actions, "定位", lambda: self._selected(reveal_path))
        button(actions, "收藏 / 取消", self._favorite)
        label(actions, "识别反馈", ui.MUTED, 9).pack(side="left", padx=6)
        self.feedback = ttk.Combobox(actions, width=11, state="readonly",
                                     values=("未标记", "正确", "误录", "聊天", "吃饭", "轮播", "多人舞蹈", "开头遗漏"))
        self.feedback.pack(side="left")
        self.feedback.bind("<<ComboboxSelected>>", self._feedback)

    def _editor_ui(self):
        style = ttk.Style(self)
        style.configure("Clips.Treeview", background=PANEL, fieldbackground=PANEL, foreground=DARK.TEXT,
                        bordercolor=PANEL, lightcolor=PANEL, darkcolor=PANEL,
                        borderwidth=0, rowheight=max(60, int(self.winfo_fpixels(".57i"))), font=font(9))
        style.map("Clips.Treeview", background=[("selected", "#37324b")],
                  foreground=[("selected", "#c4baff")])
        style.configure("Cut.TCombobox", background="#313139", bordercolor="#393942", padding=(7, 5),
                        lightcolor="#313139", darkcolor="#313139", arrowcolor=DARK.TEXT)
        style.map("Cut.TCombobox", fieldbackground=[("readonly", "#2a2b31")],
                  foreground=[("readonly", DARK.TEXT)], background=[("readonly", "#2a2b31")])
        style.configure("Cut.Vertical.TScrollbar", background="#35353d", troughcolor=PANEL,
                        arrowcolor=DARK.MUTED, bordercolor=PANEL, lightcolor=PANEL, darkcolor=PANEL, arrowsize=9)

        def tool(parent, text, command, side="left"):
            return button(parent, text, command, side, "Tool.TButton")

        def field(parent, variable, width):
            return tk.Entry(parent, textvariable=variable, font=mono(10), width=width,
                            bg="#292a30", fg=DARK.TEXT, insertbackground=DARK.TEXT, relief="flat",
                            highlightthickness=1, highlightbackground="#383941", highlightcolor=LILAC,
                            justify="center", selectbackground="#524881")

        # Keep the tracks visible below all three panes, including at minimum size.
        tracks = tk.Frame(self.editor, bg=PANEL, padx=18, pady=9)
        tracks.pack(side="bottom", fill="x", pady=(3, 0))
        title = bar(tracks, pady=(0, 3))
        label(title, "舞蹈时间轴", DARK.TEXT, 10, True).pack(side="left")
        label(title, "动作分数", MINT, 9).pack(side="left", padx=18)
        tool(title, "＋ 打点  F8", self.pin)
        self.pin_menu = ttk.Combobox(title, style="Cut.TCombobox", state="readonly", width=19)
        self.pin_menu.pack(side="left", padx=(2, 6))
        self.pin_menu.bind("<<ComboboxSelected>>", lambda _: self._seek_pin())
        self.pin_options = tool(title, "打点选项 ▾", self._pin_options)
        self.scale_button = tool(title, "滚轮缩放", lambda: self._zoom(0 if self.view.span < self.duration else 2))
        self.total = label(title, color=DARK.MUTED, size=9)
        self.total.pack(side="right")
        self.timeline = tk.Canvas(tracks, bg=INK, height=106, highlightthickness=0, cursor="crosshair")
        self.timeline.pack(fill="x", pady=(3, 9))
        self.timeline.bind("<Configure>", lambda _: self._draw())
        self.timeline.bind("<Button-1>", self._scrub)
        self.timeline.bind("<B1-Motion>", self._scrub)
        self.timeline.bind("<MouseWheel>", lambda e: self._zoom(2 if e.delta > 0 else .5))
        self.timeline.bind("<Button-3>", lambda _: self._zoom(0))
        self.timeline.bind("<Key-i>", lambda _: self.start.set(clock_text(self.cursor)))
        self.timeline.bind("<Key-o>", lambda _: self.end.set(clock_text(self.cursor)))
        self.timeline.bind("<Control-z>", lambda _: self._undo())
        self.timeline.bind("<Left>", lambda _: self._seek(self.cursor - .1))
        self.timeline.bind("<Right>", lambda _: self._seek(self.cursor + .1))
        tools = bar(tracks)
        for name, var in (("设为起点", self.start), ("设为终点", self.end)):
            tool(tools, name, lambda v=var: v.set(clock_text(self.cursor)))
        tool(tools, "从此处分开", self._split)
        tool(tools, "撤销", self._undo)
        self.back_to_mix = ttk.Button(tools, text="返回合集", command=self._back, style="Tool.TButton")
        tool(tools, "打开切片目录", lambda: open_path(self.path.parent / EXPORT_FOLDER), "right")
        tool(tools, "导出全部", lambda: self._export(True), "right")

        self.options = tk.Frame(tracks, bg=PANEL)
        self.params = []
        for name, value in (("片头", 3), ("片尾", 4), ("合并间隔", 8), ("最短动作", 4)):
            label(self.options, name, DARK.TEXT_SOFT, 9).pack(side="left")
            var = tk.StringVar(value=str(value))
            self.params.append(var)
            field(self.options, var, 4).pack(side="left", padx=(4, 2), ipady=3)
            label(self.options, "秒", DARK.MUTED, 9).pack(side="left", padx=(0, 9))
        tool(self.options, "重新划分", self._rebuild, "right")
        self.level = ttk.Combobox(self.options, style="Cut.TCombobox", state="readonly",
                                  values=("保守", "标准", "灵敏"), width=6)
        self.level.current(1)
        self.level.pack(side="right", padx=6)

        body = tk.Frame(self.editor, bg=INK)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)
        edge = max(226, int(self.winfo_fpixels("2i")))
        left = tk.Frame(body, bg=PANEL, width=edge, padx=10, pady=12)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 3))
        left.pack_propagate(False)
        strip = bar(left, pady=(0, 10))
        label(strip, "舞蹈片段", DARK.TEXT, 10, True).pack(side="left")
        self.chosen = label(strip, color=DARK.MUTED, size=9)
        self.chosen.pack(side="right")
        label(left, "Ctrl / Shift 多选", DARK.MUTED, 9).pack(side="bottom", anchor="w", pady=(9, 0))
        analyze = bar(left, side="bottom", pady=(9, 0))
        tool(analyze, "分析原片", self._analyze)
        tool(analyze, "划分参数", self._toggle_options, "right")
        clips_frame = tk.Frame(left, bg=PANEL)
        clips_frame.pack(fill="both", expand=True)
        self.listing = ttk.Treeview(clips_frame, show="tree", selectmode="extended", style="Clips.Treeview")
        self.listing.column("#0", width=1, minwidth=1)
        scroll = ttk.Scrollbar(clips_frame, style="Cut.Vertical.TScrollbar", command=self.listing.yview)
        scroll.pack(side="right", fill="y")
        self.listing.configure(yscrollcommand=scroll.set)
        self.listing.pack(fill="both", expand=True)
        self.listing.bind("<<TreeviewSelect>>", self._choose)
        self.listing.bind("<Double-1>", lambda _: self._play())
        self.blank = label(clips_frame, "还没有舞段\n\n分析原片或手动添加", DARK.MUTED, 9, justify="center")

        center = tk.Frame(body, bg=PANEL, padx=13, pady=10)
        center.grid(row=0, column=1, sticky="nsew")
        source = bar(center, pady=(0, 8))
        label(source, "原片预览   /  ", DARK.MUTED, 9).pack(side="left")
        self.runtime = label(source, color=MINT, size=9, bold=True)
        self.runtime.pack(side="right")
        self.chat_button = tk.Menubutton(source, text="弹幕 ▾", font=font(9, "bold"), fg=MINT, bg=PANEL,
                                         activeforeground=MINT, activebackground="#313139", cursor="hand2",
                                         relief="flat", bd=0, padx=7, pady=3)
        menu = tk.Menu(self.chat_button, tearoff=False, font=font(10))
        self.chat_button.configure(menu=menu)
        menu.add_command(label="播放 · 带弹幕", command=lambda: self._play_chat(True))
        menu.add_command(label="播放 · 无弹幕", command=lambda: self._play_chat(False))
        menu.add_separator()
        menu.add_command(label="导出带弹幕 MP4 · 整条原片", command=lambda: self._export(False, burn=True, whole=True))
        menu.add_command(label="导出带弹幕 MP4 · 已选舞段", command=lambda: self._export(False, burn=True))
        menu.add_separator()
        menu.add_command(label="定位弹幕文件", command=lambda: reveal_path(self.path.with_suffix(".ass")))
        self.title = label(source, color=DARK.TEXT_SOFT, size=9, width=1)
        self.title.pack(fill="x", expand=True)
        play = bar(center, side="bottom", pady=(10, 0))
        tool(play, "播放原片", lambda: os.startfile(str(self.path)), "right")
        tool(play, "播放选段", self._play)
        transport = tk.Frame(play, bg=PANEL)
        transport.pack(anchor="center")
        tool(transport, "−5 秒", lambda: self._seek(self.cursor - 5))
        self.position = label(transport, color=DARK.TEXT, size=9, bold=True)
        self.position.pack(side="left", padx=7)
        tool(transport, "+5 秒", lambda: self._seek(self.cursor + 5))
        self.thumb = tk.Label(center, bg="#0c0d10", fg=DARK.MUTED, text="正在提取画面",
                              width=1, height=1, bd=0)
        self.thumb.pack(fill="both", expand=True)
        self.thumb.bind("<Configure>", self._resize_preview)

        dense = self.winfo_fpixels("1i") > 120
        right = tk.Frame(body, bg=PANEL, width=edge+6, padx=14, pady=7 if dense else 12)
        right.grid(row=0, column=2, sticky="nsew", padx=(3, 0))
        right.pack_propagate(False)
        label(right, "片段属性", DARK.TEXT, 10, True).pack(anchor="w")
        tk.Frame(right, bg="#37373e", height=1).pack(fill="x", pady=4 if dense else 10)
        for name, var in (("起点", self.start), ("终点", self.end)):
            row = bar(right, pady=(0, 4 if dense else 7))
            label(row, name, DARK.MUTED, 9).pack(side="left")
            field(row, var, 13).pack(side="right", ipady=2 if dense else 4)
            var.trace_add("write", self._length)
        row = bar(right, pady=(1, 10))
        label(row, "时长", DARK.MUTED, 9).pack(side="left")
        self.length = label(row, color=DARK.TEXT, size=10, bold=True)
        self.length.pack(side="right")
        edit = bar(right)
        tool(edit, "更新选段", lambda: self._edit("edit"))
        tool(edit, "新增", lambda: self._edit("new"), "right")
        tool(tools, "移除标记", lambda: self._edit("remove"))
        ttk.Button(right, text="导出选段", style="Export.TButton", cursor="hand2",
                   image=glyph(right, "upload", "#181529"), compound="left",
                   command=lambda: self._export(False)).pack(side="bottom", fill="x", pady=(9, 0))
        self.mode = ttk.Combobox(right, state="readonly", style="Cut.TCombobox", width=1, values=(
            "精确剪辑 · MP4", "快速复制 · MKV", "合成合集 · MP4"))
        self.mode.current(0)
        self.mode.pack(side="bottom", fill="x")
        if not dense:
            label(right, "导出格式", DARK.MUTED, 9).pack(side="bottom", anchor="w", pady=(5, 4))
        self.mode.bind("<<ComboboxSelected>>", lambda _: self._status(
            ("精确模式重新编码，适合精细调整起止时间。", "快速复制可能多留开头和结尾。需要严格裁切时选精确剪辑。",
             "按原片时间顺序合成一个 MP4，原视频保持不变。")[self.mode.current()]))

    def _toggle_options(self):
        if self.options.winfo_manager():
            self.options.pack_forget()
        else:
            self.options.pack(fill="x", pady=(9, 0))

    def _length(self, *_):
        try:
            delta = parse_clock(self.end.get()) - parse_clock(self.start.get())
            self.length.configure(text=clock_text(delta) if delta > 0 else "—")
        except ValueError:
            self.length.configure(text="—")

    def _resize_preview(self, *_):
        if self.frame is None or not self.item:
            return
        size = (max(1, self.thumb.winfo_width()), max(1, self.thumb.winfo_height()))
        image = ImageOps.contain(self.frame, size, Image.Resampling.BILINEAR)
        self.photo = ImageTk.PhotoImage(image)
        self.thumb.configure(image=self.photo, text="")

    def _change_view(self):
        color = INK if self.item else ui.BG
        self.configure(bg=color)
        self.foot.configure(bg=color)
        self.note.configure(bg=color)
        self.abort.configure(style="Tool.TButton" if self.item else "Tab.TButton")
        if hasattr(self.app, "_update_nav_styles"):
            self.app._update_nav_styles()

    def _status(self, text, color=None):
        if self.item:
            color = {ui.GREEN: MINT, ui.RED: DARK.RED, ui.BLUE: LILAC}.get(color, DARK.MUTED)
        self.note.configure(text=truncate(text, 108), fg=color or ui.MUTED)

    def _run(self, title, work, callback, *, finished=None):
        if self.busy:
            return
        self.busy = True
        self.finished = finished
        self.cancel.clear()
        self.abort.pack(side="right")
        self.progress.pack(side="right", padx=10)
        self.abort.configure(state="normal")
        self.progress.configure(value=0)
        self._status(title, ui.BLUE)

        def report(percent, text):
            self.messages.put(("progress", (percent, text)))

        def worker():
            try:
                result = work(report)
                self.messages.put(("done", (callback, result)))
            except Exception as exc:
                self.messages.put(("error", str(exc)))

        threading.Thread(target=worker, daemon=False, name="clip-job").start()

    def _poll(self):
        try:
            while not self.messages.empty():
                kind, data = self.messages.get_nowait()
                if kind == "image":
                    self.preview_busy = False
                    key, raw = data
                    if key != self.preview_key:
                        self._preview()
                    elif raw:
                        self.frame = Image.open(io.BytesIO(raw)).convert("RGB")
                        self._resize_preview()
                    else:
                        self.frame = None
                        self.thumb.configure(image="", text="该位置没有预览画面")
                elif kind == "tile":
                    self.tile_job = False
                    key, raw = data
                    if self.item and key[0] == self.path:
                        self.previews[key] = None
                        if raw:
                            image = Image.open(io.BytesIO(raw))
                            self.previews[key] = ImageTk.PhotoImage(ImageOps.fit(image, (48, 34)))
                        if len(self.previews) > 60:
                            self.previews.pop(next(iter(self.previews)))
                        self.tile_view = None
                elif kind == "compilation_image":
                    view, key, raw = data
                    if view is self.collection:
                        view.receive_image(key, raw)
                elif kind == "progress":
                    self.progress.configure(value=data[0])
                    self._status(f"{data[1]}   {data[0]:.0%}", ui.BLUE)
                else:
                    self.busy = False
                    self.abort.pack_forget()
                    self.progress.pack_forget()
                    self.progress.configure(value=0)
                    if self.finished:
                        self.finished()
                        self.finished = None
                    if kind == "error":
                        self._status(data, ui.RED)
                    else:
                        callback, result = data
                        callback(result)
        except Exception as exc:
            self._status(str(exc), ui.RED)
        finally:
            self.timer = self.after(90, self._poll)
        if (self.collection and not self.busy and self.collection.winfo_viewable()
                and self.app._current_page == "studio"):
            self.collection.load_image()
        if (self.item and not self.busy and not self.tile_job and not self.preview_busy
                and getattr(self.app, "_current_page", "studio") == "studio" and self.winfo_viewable()
                and self.tile_view != self.listing.yview()):
            self._tiles()

    def _tiles(self):
        # Only decode visible rows, sequentially. Results from earlier files are ignored.
        if self.tile_job or not self.ranges or not self.media["video"]:
            return
        start, end = self.listing.yview()
        for i in range(int(start * len(self.ranges)), min(len(self.ranges), int(end * len(self.ranges))+1)):
            a, b = self.ranges[i]
            key = (self.path, min(a+.5, (a+b)/2))
            if key in self.previews:
                if self.previews[key]:
                    self.listing.item(str(i), image=self.previews[key])
                continue
            if self.busy or self.preview_busy:
                return
            self.tile_job = True
            def load(key=key):
                try:
                    raw = clips.preview(self.ffmpeg, *key, small=True)
                except Exception:
                    raw = None
                self.messages.put(("tile", (key, raw)))
            threading.Thread(target=load, daemon=True, name="clip-thumbnail").start()
            return
        self.tile_view = (start, end)

    def on_show(self):
        if not self.item and not self.collection:
            self.refresh()

    def on_hide(self):
        pass

    def refresh(self, scan=False):
        root = self.manager.record_root()
        status = ScanStatus()

        def work(report):
            active = self.manager.active_paths()
            if scan:
                self.library.scan(root, active, self.cancel, status=status)
            rows = [r for r in self.library.rows() if Path(r["path"]) not in active
                    and status.visible(Path(r["path"]))]
            for row in rows:
                row["chat"] = bool(danmaku.track_stamp(row["path"]))
            try:
                free = available(root)
            except OSError:
                free = None
                status.warning = status.warning or "无法读取录制盘可用空间，请检查连接后重试。"
            return rows, [Entry.from_row(r) for r in rows], free

        def show(result):
            # Read the latest user choice, not a snapshot from before the background scan.
            selected_paths = self._selection_paths()
            self.rows, self.entries, self.free = result
            self.tree.selection_remove(*self.tree.selection())
            self._status("选一条制作同日合集，或按 Ctrl / Shift 多选视频。双击单条进入智能切片。")
            self._filter(preserve=selected_paths)
            if status.warning:
                self._status(status.warning, ui.RED)
        self._run("正在读取本地视频记录…", work, show)

    def _sync_selection(self):
        visible = {int(i) for i in self.tree.selection()}
        if self._restore and visible != self._restored:
            # The user changed the selection while later rows were not yet visible.
            self._restore.clear()
        return visible

    def _selection_paths(self):
        return {self.rows[i]["path"] for i in self._sync_selection() | self._restore}

    def _filter(self, *_, preserve=None):
        if preserve is None:
            preserve = self._selection_paths()
        self._render_generation += 1
        if self._render_timer:
            self.after_cancel(self._render_timer)
            self._render_timer = None
        term = self.query.get().casefold().strip()
        category, today = self.filter.get(), datetime.now().date()
        self._matches = [i for i, e in enumerate(self.entries) if e.matches(term, category, today)]
        self._restore = {i for i in self._matches if self.rows[i]["path"] in preserve} if preserve else set()
        self._restored.clear()
        if len(preserve) > 1 and len(self._restore) != len(preserve):
            # Never turn a partial multi-selection into a single-row same-day compilation.
            self._restore.clear()
            self._status("部分选中项已不在当前列表，请重新选择合集素材。")
        self.tree.delete(*self.tree.get_children())
        count = len(self._matches)
        size = sum(self.rows[i]["size"] for i in self._matches)
        if count:
            self.empty.place_forget()
        else:
            self.empty.place(relx=.5, rely=.5, anchor="center")
        free = getattr(self, "free", None)
        space = human_size(free) if free is not None else "未知"
        self.stats.configure(text=f"{count} 条录制    /    共 {human_size(size)}    /    录制盘可用 {space}")
        self._render_batch(0, self._render_generation)
        self._select_feedback()

    def _render_batch(self, start, generation):
        if generation != self._render_generation:
            return
        if start and self._restore:
            self._sync_selection()
        # A new filter cancels outstanding batches. Never block typing on a long Tk insert loop.
        self._render_timer = None
        batch = self._matches[start:start+150]
        for idx in batch:
            entry = self.entries[idx]
            row, text, date = entry.row, entry.title, entry.start
            if row.get("chat"):
                text = "〔弹幕〕 " + text
            if row.get("pinned"):
                text = "◆  " + text
            self.tree.insert("", "end", iid=str(idx), values=(
                "★" if row["favorite"] else "", text, date.strftime("%Y-%m-%d %H:%M"),
                human_size(row["size"]), "已标记" if row["marked"] else "待分析", row["feedback"]))
        selected = self._restore.intersection(batch)
        if selected:
            self._restore.difference_update(selected)
            self._restored.update(selected)
            self.tree.selection_add([str(i) for i in selected])
        end = start + len(batch)
        if end < len(self._matches):
            self._render_timer = self.after(12, self._render_batch, end, generation)

    def _selected(self, action):
        if self.busy or self._restore:
            return
        if len(self.tree.selection()) != 1:
            self._status("此操作需要单选一条录制")
            return
        try:
            action(Path(self.rows[int(self.tree.selection()[0])]["path"]))
        except Exception as exc:
            self._status(str(exc), ui.RED)

    def _select_feedback(self, *_):
        if self._restore:
            self._sync_selection()
        selected = self.tree.selection()
        n = 0 if self._restore else len(selected)
        self.single.configure(state="normal" if n == 1 else "disabled")
        label = f"合成选中 · {n}" if n > 1 else ("同日合集" if n else "选取文件")
        self.combine.configure(text="恢复选择" if self._restore else label,
                               state="disabled" if self._restore else "normal")
        self.feedback.configure(state="readonly" if n == 1 else "disabled")
        self.feedback.set((self.rows[int(selected[0])]["feedback"] if n == 1 else "") or "未标记")

    def _favorite(self):
        self._selected(lambda p: self._mark(favorite=not self.rows[int(self.tree.selection()[0])]["favorite"]))

    def _feedback(self, *_):
        value = self.feedback.get()
        self._selected(lambda p: self._mark(feedback="" if value == "未标记" else value))

    def _change_record(self, item, **changes):
        try:
            self.library.change(item, **changes)
        except sqlite3.Error as exc:
            raise OSError("未能确认保存，请检查历史库是否可写后重试。") from exc

    def _mark(self, **changes):
        try:
            self._change_record(self.rows[int(self.tree.selection()[0])], **changes)
        except Exception:
            self._select_feedback()
            raise
        self._filter()
        self._status("录播信息已保存。", ui.GREEN)

    def _local_files(self):
        return filedialog.askopenfilenames(parent=self, title="选择录播视频（可多选）",
            filetypes=[("视频", "*.flv *.mkv *.mp4 *.ts *.mov *.webm *.m4v")])

    def _import(self):
        if self.busy:
            return
        paths = self._local_files()
        if len(paths) == 1:
            self._open(Path(paths[0]))
        elif paths:
            self.start_collection([{"path": p} for p in paths])

    def _compile(self):
        if self.busy or self._restore:
            return
        rows = [self.rows[int(i)] for i in self.tree.selection()]
        if not rows:
            rows = [{"path": p} for p in self._local_files()]
        elif len(rows) == 1:
            rows = compilation.same_day(rows[0], self.rows)
        if rows:
            self.start_collection(rows)

    def start_collection(self, rows):
        if self.busy:
            return
        exe = self.manager.ffmpeg_path()
        if not exe:
            self._status("请先在设置中配置 FFmpeg", ui.RED)
            return
        view = self.collection
        if view and self.item:
            self._back()
        existing = {s.path for s in view.sources} if view else set()
        rows = [r for r in rows if Path(r["path"]).resolve() not in existing]
        if not rows:
            self._status("所选视频已在列表中")
            return

        def work(report):
            return compilation.prepare(exe, rows, self.library, self.manager.active_paths,
                                       self.cancel, report)

        def show(sources):
            if view:
                view.append(sources)
                return
            self.history.pack_forget()
            self.editor.pack_forget()
            self.item = self.preview_key = self.frame = None
            self._change_view()
            self.collection = CompilationView(self, exe, sources)
            self.collection.pack(fill="both", expand=True)

        self._run("正在准备合集…", work, show)

    def close_collection(self, refresh=True):
        if self.busy or not self.collection:
            return
        self.collection.destroy()
        self.collection = None
        self.history.pack(fill="both", expand=True)
        if refresh:
            self.refresh()

    def _open(self, path):
        if self.busy:
            return
        if path.resolve() in self.manager.active_paths():
            self._status("请等待录制和合并结束")
            return
        self.ffmpeg = self.manager.ffmpeg_path()
        if not self.ffmpeg:
            self._status("请先在设置中配置 FFmpeg", ui.RED)
            return
        def load(report):
            media = probe(self.ffmpeg, path)
            item = self.library.item(path)
            self._change_record(item, duration=media["duration"])
            return media, item
        self._run("正在读取媒体信息…", load, self._loaded)

    def _loaded(self, result):
        self.media, self.item = result
        self.path = Path(self.item["path"])
        self.duration = self.media["duration"]
        self.view = Timeline(self.duration)
        self.scale_button.configure(text="滚轮缩放")
        self.title.configure(text=truncate(self.path.name, 48))
        if danmaku.track_stamp(self.path):
            self.chat_button.pack(side="right", padx=6, before=self.title)
        else:
            self.chat_button.pack_forget()
        self.history.pack_forget()
        if self.collection:
            self.collection.pack_forget()
            self.back_to_mix.pack(side="left", padx=(0, 6))
        else:
            self.back_to_mix.pack_forget()
        self.frame = None
        self.strip_cursor = None
        self.previews.clear()
        self.tile_view = None
        self.runtime.configure(text=short_time(self.duration))
        self.editor.pack(fill="both", expand=True)
        self.level.current(("low", "normal", "high").index(self.item["sensitivity"]))
        self.thumb.configure(text="正在提取画面", image="")
        self.start.set(clock_text(0))
        self.end.set(clock_text(self.duration))
        self.cursor = 0.
        self.undo = []
        self.bins = None
        for var, default in zip(self.params, (3, 4, 8, 4)):
            var.set(str(default))
        self._show_pins()
        self._render(self.item["edits"] if self.item["edits"] is not None else self._suggest())
        self._change_view()
        self._seek(self.ranges[0][0] if self.ranges else 0)
        self._status("时间轴上滚轮缩放，右键全览。方向键微调 0.1 秒，I / O 设起止点，F8 打点。")

    def _back(self):
        if self.busy:
            self._status("任务进行中，请先取消任务或等待完成")
            return
        self.item = self.preview_key = self.frame = None
        self.previews.clear()
        self.tile_view = None
        self._change_view()
        self.editor.pack_forget()
        if self.collection:
            view = self.collection
            view.pack(fill="both", expand=True)
            for i, source in enumerate(view.sources):
                if source.path == self.path:
                    source.marks = list(self.ranges)
                    view._render(i)
                    break
            return
        self.history.pack(fill="both", expand=True)
        self.refresh()

    def _suggest(self):
        try:
            before, after, gap, minimum = (int(v.get()) for v in self.params)
            if not (0 <= before <= 120 and 0 <= after <= 120 and 0 <= gap <= 300 and 1 <= minimum <= 300):
                raise ValueError
        except ValueError:
            raise ValueError("请输入整数，片头片尾 0–120 秒，合并间隔 0–300 秒，最短动作 1–300 秒") from None
        return clips.highlights(self.item["samples"] or [], self.duration,
                                ("low", "normal", "high")[self.level.current()],
                                gap, minimum, before, after)

    def _confirm(self):
        return self.item["edits"] is None or messagebox.askyesno(
            "重新划分", "重新划分会替换本视频已保存的片段标记，原视频保持不变。继续吗？", parent=self)

    def _rebuild(self):
        if self.busy or not self._confirm():
            return
        if not self.item["samples"]:
            self._status("没有动作分数，请先分析原片。")
            return
        try:
            self._save(self._suggest())
        except Exception as exc:
            self._status(str(exc), ui.RED)

    def _analyze(self):
        if self.busy or not self._confirm():
            return
        def done(samples):
            old = self.item["samples"]
            self.item["samples"] = samples
            try:
                ranges = self._suggest()
                self._change_record(self.item, samples=samples, edits=ranges)
            except Exception:
                self.item["samples"] = old
                raise
            self._remember()
            self.bins = None
            self._render(ranges)
            self._status(f"分析完成 · {len(ranges)} 个片段，调整参数可重新划分，也可以手动标记。", ui.GREEN)
        self._run("正在启动本地分析…", lambda report: clips.analyze(
            self.ffmpeg, self.path, self.media, self.cancel, report), done)

    def _render(self, ranges):
        self.tile_view = None
        self.ranges = [tuple(r) for r in ranges]
        self.listing.delete(*self.listing.get_children())
        for i, (a, b) in enumerate(self.ranges):
            start = short_time(a)[:-2]
            end = short_time(b)[:-2]
            self.listing.insert("", "end", iid=str(i), text=f"  舞段 {i+1:02d}\n  {start} – {end}")
        if self.ranges:
            self.blank.place_forget()
            self.listing.selection_set("0")
        else:
            self.blank.place(relx=.5, rely=.5, anchor="center")
        self._draw()

    def _show_pins(self, index=0):
        pins = self.item.get("pins", [])
        self.pin_menu.configure(values=[f"{short_time(t)}   {name or f'高光 {i+1:02d}'}"
                                       for i, (t, name) in enumerate(pins)])
        self.pin_options.configure(state="normal" if pins else "disabled")
        if pins:
            self.pin_menu.current(min(index, len(pins)-1))
        else:
            self.pin_menu.set("暂无打点")

    def _seek_pin(self):
        i = self.pin_menu.current()
        if i >= 0:
            self._seek(self.item["pins"][i][0])

    def pin(self):
        if self.busy or not self.item:
            return
        pins = list(self.item.get("pins", []))
        t = round(self.cursor, 3)
        if any(abs(pin[0] - t) < .25 for pin in pins):
            self._status("这个位置已有打点。")
            return
        pins.append([t, ""])
        pins.sort(key=lambda p: p[0])
        self._store_pins(pins, pins.index([t, ""]))

    def _store_pins(self, pins, index):
        try:
            self._change_record(self.item, pins=pins)
            self._show_pins(index)
            self._draw()
            self._status("打点已保存。可用「打点选项」从高光位置生成舞段。", ui.GREEN)
        except (ValueError, OSError) as exc:
            self._status(str(exc), ui.RED)

    def _pin_options(self):
        if self.busy or not self.item or self.pin_menu.current() < 0:
            return
        if hasattr(self, "pin_popup"):
            self.pin_popup.destroy()
        self.pin_popup = popup = tk.Menu(self, tearoff=False, bg=PANEL, fg=DARK.TEXT, font=font(10))
        popup.add_command(label="跳转到此处", command=self._seek_pin)
        popup.add_command(label="重命名打点", command=lambda: self._modify_pin(False))
        popup.add_command(label="删除此打点", command=lambda: self._modify_pin(True))
        popup.add_separator()
        for seconds in (5, 15, 30, 60):
            popup.add_command(label=f"全部打点前后各取 {seconds} 秒，追加到舞段",
                              command=lambda n=seconds: self._pins_to_ranges(n))
        popup.tk_popup(self.pin_options.winfo_rootx(),
                       self.pin_options.winfo_rooty()+self.pin_options.winfo_height())

    def _modify_pin(self, delete):
        pins = list(self.item["pins"])
        i = self.pin_menu.current()
        if delete:
            pins.pop(i)
        else:
            name = simpledialog.askstring("重命名打点", "名称（最多 40 字）", initialvalue=pins[i][1],
                                          parent=self)
            if name is None:
                return
            pins[i] = [pins[i][0], name.strip()[:40]]
        self._store_pins(pins, i)

    def _pins_to_ranges(self, seconds):
        if not self.busy:
            try:
                self._save(pin_ranges(self.item["pins"], self.duration, seconds, seconds, self.ranges))
            except (ValueError, OSError) as exc:
                self._status(str(exc), ui.RED)

    def _remember(self):
        self.undo.append(list(self.ranges))
        self.undo = self.undo[-30:]

    def _undo(self):
        if self.busy or not self.undo:
            self._status("没有可撤销的标记修改。")
            return
        try:
            self._change_record(self.item, edits=self.undo[-1])
            self._render(self.undo.pop())
            self._status("已恢复上一次的片段标记。", ui.GREEN)
        except Exception as exc:
            self._status(str(exc), ui.RED)

    def _split(self):
        if self.busy:
            return
        for i, (a, b) in enumerate(self.ranges):
            t = round(self.cursor, 1)
            if a+.1 <= t <= b-.1:
                try:
                    self._save(self.ranges[:i] + [(a, t), (t, b)] + self.ranges[i+1:])
                    self.listing.selection_set(str(i+1))
                    self.listing.see(str(i+1))
                except Exception as exc:
                    self._status(str(exc), ui.RED)
                return
        self._status("请将橙色指针移到紫色片段内部，离两端至少 0.1 秒。")

    def _save(self, ranges):
        self._change_record(self.item, edits=ranges)
        self._remember()
        self._render(ranges)
        self._status("标记已保存。重叠的片段会自动合并。", ui.GREEN)

    def _edit(self, action):
        if self.busy:
            return
        try:
            ids = [int(i) for i in self.listing.selection()]
            if action != "new" and (not ids or (action == "edit" and len(ids) != 1)):
                raise ValueError("请选择需要修改的片段，更新时只能选择一段。")
            ranges = [r for i, r in enumerate(self.ranges) if action == "new" or i not in ids]
            if action != "remove":
                a, b = parse_clock(self.start.get()), parse_clock(self.end.get())
                ranges.append((a, b))
            self._save(clips.normalize_ranges(ranges, self.duration))
            if action != "remove":
                i = next(i for i, (x, y) in enumerate(self.ranges) if x <= a < y)
                self.listing.selection_set(str(i))
                self.listing.see(str(i))
        except Exception as exc:
            self._status(str(exc), ui.RED)

    def _choose(self, *_):
        ids = self.listing.selection()
        if len(ids) == 1 and self.item:
            a, b = self.ranges[int(ids[0])]
            self.start.set(clock_text(a))
            self.end.set(clock_text(b))
            self._seek(a if self.strip_cursor is None else self.strip_cursor)
        self.strip_cursor = None
        self._draw()

    def _zoom(self, factor):
        if self.item:
            self.view.zoom(factor, self.cursor)
            zoom = self.duration / self.view.span
            self.scale_button.configure(text=f"{zoom:g}× 还原" if zoom.is_integer() and zoom > 1
                                        else f"{zoom:.1f}× 还原" if zoom > 1 else "滚轮缩放")
            self._draw()
        return "break"

    def _scrub(self, event):
        self.timeline.focus_set()
        width = max(1, self.timeline.winfo_width()-20)
        t = self.view.at((event.x-10) / width)
        if event.type == tk.EventType.ButtonPress and event.y <= 26:
            pins = self.item.get("pins", [])
            if pins:
                i = min(range(len(pins)), key=lambda j: abs(pins[j][0]-t))
                if abs(pins[i][0]-t) <= 7*self.view.span/width:
                    self.pin_menu.current(i)
                    self._seek_pin()
                    return
        if event.type == tk.EventType.ButtonPress and 26 <= event.y <= 62:
            for i, (a, b) in enumerate(self.ranges):
                if a <= t < b and self.listing.selection() != (str(i),):
                    self.strip_cursor = t
                    self.listing.selection_set(str(i))
                    self.listing.see(str(i))
                    return
        self._seek(t)

    def _seek(self, t):
        self.cursor = min(max(0, t), self.duration)
        self.view.follow(self.cursor)
        self.position.configure(text=short_time(self.cursor))
        self._draw()
        self.preview_key = (self.path, round(min(self.cursor, max(0., self.duration - .15)), 2))
        self._preview()

    def _preview(self):
        if self.preview_busy or not self.preview_key:
            return
        key = self.preview_key
        self.preview_busy = True
        def worker():
            try:
                raw = clips.preview(self.ffmpeg, *key)
            except Exception:
                raw = None
            self.messages.put(("image", (key, raw)))
        threading.Thread(target=worker, daemon=True, name="clip-preview").start()

    def _draw(self):
        if not self.item:
            return
        c = self.timeline
        width = max(1, c.winfo_width()-20)
        scale = width / self.view.span
        origin = self.view.start
        chosen = set(self.listing.selection())
        self.chosen.configure(text=f"已选 {len(chosen)} / {len(self.ranges)}")
        secs = sum(self.ranges[int(i)][1]-self.ranges[int(i)][0] for i in chosen)
        self.total.configure(text=f"选中 {short_time(secs)}    ·    共 {len(self.ranges)} 段")
        count = max(1, width // 5)
        key = count, origin, self.view.span
        if self.bins is None or self.bin_key != key:
            self.bins = self.view.scores(self.item["samples"], count)
            self.bin_key = key
        c.delete("all")
        for i in range(7):
            x = 10 + width*i/6
            c.create_line(x, 22, x, 101, fill="#26272d")
            stamp = short_time(self.view.at(i/6))
            c.create_text(x, 12, text=stamp if self.view.span < 12 else stamp[:-2], fill=DARK.MUTED, font=mono(8),
                          anchor="w" if i == 0 else "e" if i == 6 else "center")
        for i, (a, b) in enumerate(self.ranges):
            if b <= origin or a >= origin+self.view.span:
                continue
            x1, x2 = 10+max(0., a-origin)*scale, 10+min(b-origin, self.view.span)*scale
            active = str(i) in chosen
            c.create_rectangle(x1, 27, max(x2-1, x1+1), 60, fill=LILAC if active else "#494467", outline="")
            if x2-x1 > 38:
                text = f"{i+1:02d}"
                if x2-x1 > 120:
                    text += "   " + short_time(b-a)[:-2]
                c.create_text((x1+x2)/2, 44, text=text, fill=INK if active else DARK.TEXT, font=mono())
        for i, score in enumerate(self.bins):
            x = 12 + i*width/count
            height = max(1, min(17, score*.17))
            c.create_line(x, 82-height, x, 82+height, fill=MINT if score else "#30504e", width=3)
        for t, _ in self.item.get("pins", []):
            if not origin <= t <= origin+self.view.span:
                continue
            x = 10 + (t-origin)*scale
            c.create_line(x, 24, x, 101, fill="#ffcf72", dash=(3, 3))
            c.create_polygon(x-5, 24, x, 19, x+5, 24, x, 29, fill="#ffcf72", outline=INK)
        x = 10+(self.cursor-origin)*scale
        c.create_line(x, 24, x, 101, fill="#ffad67", width=2)
        c.create_polygon(x-6, 21, x+6, 21, x, 28, fill="#ffad67")

    def _play(self):
        ids = self.listing.selection()
        if not ids:
            self._status("请先选择一段")
            return
        a, b = self.ranges[int(ids[0])]
        player = Path(self.ffmpeg).with_name("ffplay.exe")
        if not player.is_file():
            self._status("未找到 ffplay.exe，可拖动时间轴查看画面，或使用「播放原片」。")
            return
        try:
            subprocess.Popen([str(player), "-v", "error", "-autoexit", "-x", "880", *clips.seek_input(a),
                              "-t", str(b-a), str(self.path)], creationflags=HIDDEN)
        except OSError as exc:
            self._status(str(exc), ui.RED)

    def _play_chat(self, enabled):
        player = Path(self.ffmpeg).resolve().with_name("ffplay.exe")
        if not player.is_file():
            self._status("未找到 ffplay.exe，可选择导出带弹幕 MP4。", ui.RED)
            return
        temp = tempfile.TemporaryDirectory(prefix="streampick-chat-")
        try:
            cmd = [str(player), "-v", "error", "-autoexit", "-x", "880"]
            if enabled:
                danmaku.stage(self.path, temp.name, danmaku.track_stamp(self.path))
                cmd.extend(["-vf", "setpts=PTS-STARTPTS,ass=chat.ass"])
            proc = subprocess.Popen(cmd + [str(self.path.resolve())], cwd=temp.name,
                                    creationflags=HIDDEN)
        except (OSError, ValueError) as exc:
            temp.cleanup()
            self._status(str(exc), ui.RED)
            return

        def finish():
            proc.wait()
            temp.cleanup()
        threading.Thread(target=finish, name="danmaku-player", daemon=True).start()

    def _export(self, all_clips, *, burn=False, whole=False):
        if self.busy:
            return
        selected = list(self.ranges) if all_clips else [self.ranges[int(i)] for i in self.listing.selection()]
        if whole:
            selected = [(0., self.duration)]
        if not selected:
            self._status("请先选择或添加舞蹈片段。")
            return
        mode = 0 if burn else self.mode.current()
        def work(report):
            item = self.library.item(self.path)
            if item["stamp"] != self.item["stamp"] or item["size"] != self.item["size"]:
                raise ValueError("原视频发生了变化，请重新打开")
            return clips.export(self.ffmpeg, self.path, selected, self.cancel, report,
                                precise=mode != 1, combine=mode == 2, burn=burn,
                                reserve=self.manager.get_settings().min_free_mb)
        def done(files):
            if burn and len(files) == 1:
                self._status(f"含弹幕视频已导出 · {files[0]}", ui.GREEN)
            else:
                self._status(f"已导出 {len(files)} 个视频 · {files[0].parent}", ui.GREEN)
        self._run("正在准备导出…", work, done)

"""Recording library and non-destructive, local highlight editor."""
from __future__ import annotations

import io
import os
import queue
import subprocess
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk

from .. import clips
from ..library import EXPORT_FOLDER
from ..media import HIDDEN, available, clock_text, parse_clock, probe
from ..naming import human_size
from .theme import (ACCENT, BG, BLUE, BORDER, CARD, CARD_ALT, FIELD, GREEN,
                    MUTED, RED, TEXT, TEXT_SOFT, font, mono)
from .widgets import open_path, reveal_path, truncate


def bar(parent, **kw):
    frame = tk.Frame(parent, bg=BG)
    frame.pack(fill="x", **kw)
    return frame


def label(parent, text="", color=TEXT, size=10, bold=False, **kw):
    return tk.Label(parent, text=text, bg=parent.cget("background"), fg=color,
                    font=font(size, "bold" if bold else "normal"), anchor="w", **kw)


def button(parent, text, command, side="left", style="TinyGhost.TButton"):
    btn = ttk.Button(parent, text=text, style=style, command=command)
    btn.pack(side=side, padx=(0, 6))
    return btn


def table(parent, columns):
    frame = tk.Frame(parent, bg=CARD)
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
        super().__init__(parent, bg=BG, padx=24, pady=18)
        self.manager = app.manager
        self.library = app.manager.library
        self.messages = queue.Queue()
        self.cancel = threading.Event()
        self.busy = False
        self.preview_busy = False
        self.preview_key = None
        self.item = None
        self.rows = []
        self.ranges = []
        self.cursor = 0.
        self.history = tk.Frame(self, bg=BG)
        self.editor = tk.Frame(self, bg=BG)
        self._history_ui()
        self._editor_ui()
        foot = bar(self, side="bottom", pady=(8, 0))
        self.abort = button(foot, "取消任务", self.cancel.set, "right")
        self.abort.configure(state="disabled")
        self.progress = ttk.Progressbar(foot, length=110, maximum=1.)
        self.progress.pack(side="right", padx=10)
        self.note = label(foot, color=MUTED, size=9, width=1)
        self.note.pack(fill="x", expand=True)
        self.history.pack(fill="both", expand=True)
        self.timer = self.after(90, self._poll)
        self.bind("<Destroy>", self._destroyed)

    def _destroyed(self, event):
        if event.widget is self:
            self.cancel.set()
            self.after_cancel(self.timer)

    def _history_ui(self):
        style = ttk.Style(self)
        style.configure("History.Treeview", background=CARD, foreground=TEXT_SOFT,
                        fieldbackground=CARD, rowheight=34, borderwidth=0, font=font(9))
        style.configure("History.Treeview.Heading", background=CARD_ALT, foreground=MUTED,
                        padding=(4, 7), font=font(9, "bold"))
        style.map("History.Treeview", background=[("selected", "#394354")],
                  foreground=[("selected", TEXT)])
        head = bar(self.history)
        label(head, "录制历史", size=18, bold=True).pack(side="left")
        button(head, "打开本地视频", self._import, "right", "Accent.TButton")
        button(head, "扫描录制目录", lambda: self.refresh(True), "right")
        self.stats = label(self.history, color=MUTED)
        self.stats.pack(fill="x", pady=(4, 16))
        tools = bar(self.history, pady=(0, 10))
        label(tools, "搜索", TEXT_SOFT).pack(side="left", padx=(0, 8))
        self.query = tk.StringVar()
        ttk.Entry(tools, width=26, textvariable=self.query).pack(side="left")
        self.filter = tk.StringVar(value="全部录制")
        ttk.Combobox(tools, values=("全部录制", "已有标记", "收藏", "已反馈", "仅今天"),
                     width=10, state="readonly", textvariable=self.filter).pack(side="left", padx=8)
        self.query.trace_add("write", self._filter)
        self.filter.trace_add("write", self._filter)
        button(tools, "刷新", self.refresh, "right")
        button(tools, "打开录制目录", lambda: open_path(self.manager.record_root()), "right")
        self.tree = table(self.history, [("收藏", 52), ("视频 / 主播", 0),
                                        ("录制时间", 140), ("大小", 92), ("时间轴", 78), ("反馈", 86)])
        self.tree.configure(selectmode="browse")
        self.tree.bind("<Double-1>", lambda _: self._selected(self._open))
        self.tree.bind("<Return>", lambda _: self._selected(self._open))
        self.tree.bind("<<TreeviewSelect>>", self._select_feedback)
        self.empty = label(self.tree.master, "暂无记录，点击「扫描录制目录」或打开本地视频", MUTED)
        actions = bar(self.history, pady=(14, 0))
        button(actions, "智能切片  →", lambda: self._selected(self._open), "right", "Accent.TButton")
        button(actions, "播放", lambda: self._selected(lambda p: os.startfile(str(p))))
        button(actions, "定位", lambda: self._selected(reveal_path))
        button(actions, "收藏 / 取消", self._favorite)
        label(actions, "识别反馈", MUTED, 9).pack(side="left", padx=6)
        self.feedback = ttk.Combobox(actions, width=11, state="readonly",
                                     values=("未标记", "正确", "误录", "聊天", "吃饭", "轮播", "多人舞蹈", "开头遗漏"))
        self.feedback.pack(side="left")
        self.feedback.bind("<<ComboboxSelected>>", self._feedback)

    def _editor_ui(self):
        head = bar(self.editor, pady=(0, 10))
        button(head, "‹  历史", self._back)
        label(head, "智能切片", size=15, bold=True).pack(side="left", padx=(4, 12))
        button(head, "分析原片", self._analyze, "right", "Accent.TButton")
        self.title = label(head, color=MUTED, size=9, width=1)
        self.title.pack(fill="x", expand=True)
        params = bar(self.editor, pady=(0, 10))
        self.params = []
        for name, value in (("片头", 3), ("片尾", 4), ("合并间隔", 8), ("最短动作", 4)):
            label(params, name, TEXT_SOFT, 9).pack(side="left")
            var = tk.StringVar(value=str(value))
            self.params.append(var)
            ttk.Entry(params, width=4, textvariable=var).pack(side="left", padx=(4, 2))
            label(params, "秒", MUTED, 9).pack(side="left", padx=(0, 9))
        button(params, "重新划分", self._rebuild, "right")
        self.level = ttk.Combobox(params, state="readonly", values=("保守", "标准", "灵敏"), width=6)
        self.level.current(1)
        self.level.pack(side="right", padx=6)

        out = bar(self.editor, side="bottom", pady=(12, 0))
        button(out, "导出选中", lambda: self._export(False), "right", "Accent.TButton")
        button(out, "导出全部", lambda: self._export(True), "right")
        button(out, "打开切片目录", lambda: open_path(self.path.parent / EXPORT_FOLDER), "right")
        self.mode = ttk.Combobox(out, state="readonly", width=21, values=(
            "精确剪辑 · MP4", "快速复制 · MKV", "合成一个合集 · MP4"))
        self.mode.current(0)
        self.mode.pack(side="left")
        self.mode.bind("<<ComboboxSelected>>", lambda _: self._status(
            ("精确模式重新编码，适合精细调整起止时间。", "快速复制不转码，实际起点可能提前到关键帧。",
             "按原片时间顺序合成一个 MP4，原视频保持不变。")[self.mode.current()]))
        self.total = label(out, color=GREEN, size=9)
        self.total.pack(side="left", padx=10)

        fields = bar(self.editor, side="bottom", pady=(6, 0))
        self.start = tk.StringVar()
        self.end = tk.StringVar()
        for title, var in (("设为起点", self.start), ("设为终点", self.end)):
            button(fields, title, lambda v=var: v.set(clock_text(self.cursor)))
            ttk.Entry(fields, width=12, textvariable=var, font=mono()).pack(side="left", padx=(0, 10))
        button(fields, "新增", lambda: self._edit("new"))
        button(fields, "更新选段", lambda: self._edit("edit"))
        button(fields, "移除标记", lambda: self._edit("remove"))
        self.timeline = tk.Canvas(self.editor, bg=FIELD, height=96, highlightthickness=0,
                                  cursor="crosshair")
        self.timeline.pack(side="bottom", fill="x", pady=(6, 2))
        self.timeline.bind("<Configure>", lambda _: self._draw())
        self.timeline.bind("<Button-1>", self._scrub)
        self.timeline.bind("<B1-Motion>", self._scrub)
        self.timeline.bind("<Left>", lambda _: self._seek(self.cursor - .1))
        self.timeline.bind("<Right>", lambda _: self._seek(self.cursor + .1))
        info = bar(self.editor, side="bottom", pady=(8, 0))
        self.position = label(info, color=ACCENT, size=10, bold=True)
        self.position.pack(side="left")
        button(info, "撤销", self._undo, "right")
        button(info, "从此处分开", self._split, "right")
        label(info, "蓝色动作分数 · 绿色舞段", MUTED, 9).pack(side="right", padx=8)
        for step in (-1, 1):
            button(info, f"{step:+} 秒", lambda d=step: self._seek(self.cursor + d))

        body = tk.Frame(self.editor, bg=BG)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1, uniform="panes")
        body.columnconfigure(1, weight=1, uniform="panes")
        body.rowconfigure(1, weight=1)
        left = tk.Frame(body, bg=BG)
        left.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        label(left, "画面预览", TEXT_SOFT, 10, True).pack(side="left")
        button(left, "播放选段", self._play, "right")
        button(left, "播放原片", lambda: os.startfile(str(self.path)), "right")
        label(body, "舞蹈片段    ·    Ctrl / Shift 多选", TEXT_SOFT, 10, True).grid(
            row=0, column=1, sticky="w", pady=(0, 6))
        self.thumb = tk.Label(body, bg=FIELD, fg=MUTED, text="正在提取画面", width=1, height=1)
        self.thumb.grid(row=1, column=0, sticky="nsew", padx=(0, 12))
        right = tk.Frame(body, bg=CARD)
        right.grid(row=1, column=1, sticky="nsew")
        self.listing = table(right, [("段", 40), ("开始", 0), ("结束", 0), ("时长", 78)])
        self.listing.bind("<<TreeviewSelect>>", self._choose)
        self.listing.bind("<Double-1>", lambda _: self._play())
        self.blank = label(right, "点击「分析原片」或手动标记起止点", MUTED, 9)
        self.blank.configure(bg=CARD)

    def _status(self, text, color=MUTED):
        self.note.configure(text=truncate(text, 90), fg=color)

    def _run(self, title, work, callback):
        if self.busy:
            return
        self.busy = True
        self.cancel.clear()
        self.abort.configure(state="normal")
        self.progress.configure(value=0)
        self._status(title, BLUE)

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
                        image = Image.open(io.BytesIO(raw))
                        image.thumbnail((max(40, self.thumb.winfo_width()), max(40, self.thumb.winfo_height())))
                        self.photo = ImageTk.PhotoImage(image)
                        self.thumb.configure(image=self.photo, text="")
                    else:
                        self.thumb.configure(image="", text="该位置没有预览画面")
                elif kind == "progress":
                    self.progress.configure(value=data[0])
                    self._status(f"{data[1]}   {data[0]:.0%}", BLUE)
                else:
                    self.busy = False
                    self.abort.configure(state="disabled")
                    self.progress.configure(value=0)
                    if kind == "error":
                        self._status(data, RED)
                    else:
                        callback, result = data
                        callback(result)
        except Exception as exc:
            self._status(str(exc), RED)
        finally:
            self.timer = self.after(90, self._poll)

    def on_show(self):
        if not self.item:
            self.refresh()

    def on_hide(self):
        pass

    def refresh(self, scan=False):
        root = self.manager.record_root()
        def work(report):
            active = self.manager.active_paths()
            if scan:
                self.library.scan(root, active, self.cancel)
            return ([r for r in self.library.rows() if Path(r["path"]) not in active
                     and Path(r["path"]).is_file()], available(root))
        def show(result):
            self.rows, self.free = result
            self._filter()
            self._status("双击录制进入智能切片。旧视频可通过扫描录制目录或打开本地视频添加。")
        self._run("正在读取本地视频记录…", work, show)

    def _filter(self, *_):
        term = self.query.get().casefold().strip()
        selected = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        size = count = 0
        for idx, row in enumerate(self.rows):
            date = datetime.fromtimestamp(row["stamp"]/1e9)
            text = f'{row["name"]}  {Path(row["path"]).name}'.strip()
            filters = {"已有标记": row["marked"], "收藏": row["favorite"], "已反馈": row["feedback"],
                       "仅今天": date.date() == datetime.now().date()}
            if not filters.get(self.filter.get(), True) or term not in f'{text} {row["room"]} {date:%Y-%m-%d}'.casefold():
                continue
            self.tree.insert("", "end", iid=str(idx), values=(
                "★" if row["favorite"] else "", text, date.strftime("%Y-%m-%d %H:%M"),
                human_size(row["size"]), "已标记" if row["marked"] else "待分析", row["feedback"]))
            size += row["size"]
            count += 1
        if selected and self.tree.exists(selected[0]):
            self.tree.selection_set(selected[0])
        if count:
            self.empty.place_forget()
        else:
            self.empty.place(relx=.5, rely=.5, anchor="center")
        self.stats.configure(text=f"{count} 条录制    /    共 {human_size(size)}    /    录制盘可用 {human_size(getattr(self, 'free', 0))}")

    def _selected(self, action):
        if self.busy:
            return
        if not self.tree.selection():
            self._status("请先选择一条录制")
            return
        try:
            action(Path(self.rows[int(self.tree.selection()[0])]["path"]))
        except Exception as exc:
            self._status(str(exc), RED)

    def _select_feedback(self, *_):
        selected = self.tree.selection()
        self.feedback.set((self.rows[int(selected[0])]["feedback"] if selected else "") or "未标记")

    def _favorite(self):
        self._selected(lambda p: self._mark(favorite=not self.rows[int(self.tree.selection()[0])]["favorite"]))

    def _feedback(self, *_):
        value = self.feedback.get()
        self._selected(lambda p: self._mark(feedback="" if value == "未标记" else value))

    def _mark(self, **changes):
        self.library.change(self.rows[int(self.tree.selection()[0])], **changes)
        self._filter()

    def _import(self):
        if self.busy:
            return
        path = filedialog.askopenfilename(parent=self, title="选择本地录制",
                                          filetypes=[("视频", "*.flv *.mkv *.mp4 *.ts *.mov *.webm *.m4v")])
        if path:
            self._open(Path(path))

    def _open(self, path):
        if self.busy:
            return
        if path.resolve() in self.manager.active_paths():
            self._status("请等待录制和合并结束")
            return
        self.ffmpeg = self.manager.ffmpeg_path()
        if not self.ffmpeg:
            self._status("请先在设置中配置 FFmpeg", RED)
            return
        def load(report):
            media = probe(self.ffmpeg, path)
            item = self.library.item(path)
            self.library.change(item, duration=media["duration"])
            return media, item
        self._run("正在读取媒体信息…", load, self._loaded)

    def _loaded(self, result):
        self.media, self.item = result
        self.path = Path(self.item["path"])
        self.duration = self.media["duration"]
        self.title.configure(text=truncate(self.path.name, 48))
        self.history.pack_forget()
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
        self._render(self.item["edits"] if self.item["edits"] is not None else self._suggest())
        self._seek(self.ranges[0][0] if self.ranges else 0)
        self._status("拖动时间轴查看画面，方向键微调 0.1 秒。导出保存在原片旁的「拾流切片」目录。")

    def _back(self):
        if self.busy:
            self._status("任务进行中，请先取消任务或等待完成")
            return
        self.item = self.preview_key = None
        self.editor.pack_forget()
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
            self._status(str(exc), RED)

    def _analyze(self):
        if self.busy or not self._confirm():
            return
        def done(samples):
            old = self.item["samples"]
            self.item["samples"] = samples
            try:
                ranges = self._suggest()
                self.library.change(self.item, samples=samples, edits=ranges)
            except Exception:
                self.item["samples"] = old
                raise
            self._remember()
            self.bins = None
            self._render(ranges)
            self._status(f"分析完成 · {len(ranges)} 个片段，调整参数可重新划分，也可以手动标记。", GREEN)
        self._run("正在启动本地分析…", lambda report: clips.analyze(
            self.ffmpeg, self.path, self.media, self.cancel, report), done)

    def _render(self, ranges):
        self.ranges = [tuple(r) for r in ranges]
        self.listing.delete(*self.listing.get_children())
        for i, (a, b) in enumerate(self.ranges):
            self.listing.insert("", "end", iid=str(i), values=(
                f"{i+1:02d}", clock_text(a), clock_text(b), clock_text(b-a)[3:] if b-a < 3600 else clock_text(b-a)))
        if self.ranges:
            self.blank.place_forget()
            self.listing.selection_set("0")
        else:
            self.blank.place(relx=.5, rely=.5, anchor="center")
        self.total.configure(text=f"{len(self.ranges)} 段 · {clock_text(sum(b-a for a,b in self.ranges))}")
        self._draw()

    def _remember(self):
        self.undo.append(list(self.ranges))
        self.undo = self.undo[-30:]

    def _undo(self):
        if self.busy or not self.undo:
            self._status("没有可撤销的标记修改。")
            return
        try:
            self.library.change(self.item, edits=self.undo[-1])
            self._render(self.undo.pop())
            self._status("已恢复上一次的片段标记。", GREEN)
        except Exception as exc:
            self._status(str(exc), RED)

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
                    self._status(str(exc), RED)
                return
        self._status("请将橙色指针移到绿色片段内部，离两端至少 0.1 秒。")

    def _save(self, ranges):
        self.library.change(self.item, edits=ranges)
        self._remember()
        self._render(ranges)
        self._status("标记已保存。重叠的片段会自动合并。", GREEN)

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
            self._status(str(exc), RED)

    def _choose(self, *_):
        ids = self.listing.selection()
        if len(ids) == 1 and self.item:
            a, b = self.ranges[int(ids[0])]
            self.start.set(clock_text(a))
            self.end.set(clock_text(b))
            self._seek(a)
        self._draw()

    def _scrub(self, event):
        self.timeline.focus_set()
        self._seek((event.x-10) / max(1, self.timeline.winfo_width()-20) * self.duration)

    def _seek(self, t):
        self.cursor = min(max(0, t), self.duration)
        self.position.configure(text=f"{clock_text(self.cursor)} / {clock_text(self.duration)}    ")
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
        scale = width / self.duration
        if self.bins is None or len(self.bins) != width:
            self.bins = [0]*width
            for t, score, loop in self.item["samples"] or []:
                i = min(width-1, int(t*scale))
                if not loop:
                    self.bins[i] = max(score, self.bins[i])
        c.delete("all")
        for i in range(7):
            x = 10 + width*i/6
            c.create_line(x, 22, x, 90, fill=BORDER)
            c.create_text(x, 12, text=clock_text(self.duration*i/6)[:-2], fill=MUTED, font=mono(8),
                          anchor="w" if i == 0 else "e" if i == 6 else "center")
        for i, score in enumerate(self.bins):
            if score:
                c.create_line(i+10, 61, i+10, 61-score*.36, fill=BLUE)
        c.create_rectangle(10, 66, width+10, 86, fill=CARD_ALT, outline="")
        chosen = set(self.listing.selection())
        for i, (a, b) in enumerate(self.ranges):
            x1, x2 = 10+a*scale, 10+b*scale
            c.create_rectangle(x1, 66, max(x2, x1+1), 86, fill=GREEN if str(i) in chosen else "#267661", outline="")
            if x2-x1 > 34:
                c.create_text((x1+x2)/2, 76, text=f"{i+1:02d}", fill=FIELD if str(i) in chosen else TEXT, font=mono())
        x = 10+self.cursor*scale
        c.create_line(x, 20, x, 90, fill=ACCENT, width=2)
        c.create_polygon(x-4, 20, x+4, 20, x, 26, fill=ACCENT)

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
            subprocess.Popen([str(player), "-v", "error", "-autoexit", "-x", "880", "-ss", str(a),
                              "-t", str(b-a), str(self.path)], creationflags=HIDDEN)
        except OSError as exc:
            self._status(str(exc), RED)

    def _export(self, all_clips):
        if self.busy:
            return
        selected = list(self.ranges) if all_clips else [self.ranges[int(i)] for i in self.listing.selection()]
        if not selected:
            self._status("请先选择或添加舞蹈片段。")
            return
        mode = self.mode.current()
        def work(report):
            item = self.library.item(self.path)
            if item["stamp"] != self.item["stamp"] or item["size"] != self.item["size"]:
                raise ValueError("原视频发生了变化，请重新打开")
            return clips.export(self.ffmpeg, self.path, selected, self.cancel, report,
                                precise=mode != 1, combine=mode == 2,
                                reserve=self.manager.get_settings().min_free_mb)
        def done(files):
            self._status(f"已导出 {len(files)} 个视频 · {files[0].parent}", GREEN)
        self._run("正在准备导出…", work, done)

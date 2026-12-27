"""Integrated multi-recording compilation view."""
from __future__ import annotations

import io
import os
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk

from PIL import Image, ImageOps, ImageTk

from .. import clips, compilation
from ..library import EXPORT_FOLDER
from .studio_ui import bar, button, label, short_time
from .theme import font, ui
from .widgets import chat_switch, reveal_path, truncate


class CompilationView(tk.Frame):
    def __init__(self, studio, ffmpeg, sources):
        super().__init__(studio, bg=ui.CARD, padx=24, pady=16)
        self.studio = studio
        self.ffmpeg = ffmpeg
        self.sources = sources
        self.folder = sources[0].path.parent / EXPORT_FOLDER
        self.auto_name = compilation.default_name(sources)
        self.name = tk.StringVar(value=self.auto_name)
        self.photos = {}
        self.loading = False
        self.current = None
        self.result = None
        self.bounds = []
        self.apply_theme()

        header = bar(self, pady=(0, 14))
        button(header, "←  录播库", studio.close_collection)
        label(header, "舞蹈合集", size=17, bold=True).pack(side="left", padx=(10, 16))
        self.add = button(header, "＋  添加视频", self._add, "right", "Soft.TButton")
        self.sort = button(header, "按时间排序", self._sort, "right")
        self.context = label(header, color=ui.MUTED, width=1)
        self.context.pack(fill="x", expand=True, pady=6)

        bottom = bar(self, side="bottom", pady=(12, 0))
        self.export_button = button(bottom, "导出 MP4", self._export, "right", "Primary.TButton")
        self.enqueue = button(bottom, "加入队列", self._enqueue, "right", "Soft.TButton")
        self.reveal = ttk.Button(bottom, text="定位成片", style="Soft.TButton", command=self._reveal)
        self.play = ttk.Button(bottom, text="播放成片", style="Soft.TButton", command=self._play)
        self.summary = label(bottom, size=13, bold=True)
        self.summary.pack(side="left")
        self.method = label(bottom, size=9, color=ui.MUTED, width=1)
        self.method.pack(side="left", fill="x", expand=True, padx=12, pady=8)

        self.track = tk.Canvas(self, height=46, highlightthickness=0, bd=0, bg=ui.CARD, cursor="hand2")
        self.track.pack(side="bottom", fill="x", pady=(10, 0))
        self.track.bind("<Configure>", self._draw)
        self.track.bind("<Button-1>", self._jump)

        body = tk.Frame(self, bg=ui.CARD)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=63, uniform="split")
        body.columnconfigure(1, weight=37, uniform="split")
        body.rowconfigure(0, weight=1)
        main = tk.Frame(body, bg=ui.CARD)
        main.grid(row=0, column=0, sticky="nsew", padx=(0, 20))
        tools = bar(main, pady=(0, 9))
        label(tools, "拼接顺序", size=11, bold=True).pack(side="left")
        self.remove = button(tools, "移除", self._remove, "right")
        self.down = button(tools, "↓  下移", lambda: self._move(1), "right")
        self.up = button(tools, "↑  上移", lambda: self._move(-1), "right")
        self.edit = button(tools, "编辑舞段", self._edit, "right", "Soft.TButton")
        self.listing = tree = ttk.Treeview(main, show="tree headings", columns=("time", "name", "len"),
                                          selectmode="browse", height=2, style="Mix.Treeview")
        for key, title, width in [("#0", "  片段", 135), ("time", "录制时间", 112),
                                  ("name", "视频", 0), ("len", "使用时长", 95)]:
            tree.heading(key, text=title, anchor="w")
            tree.column(key, width=round((width or 140) * self.winfo_fpixels("1i") / 96),
                        minwidth=42, stretch=not width, anchor="w")
        scroll = ttk.Scrollbar(main, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        tree.pack(fill="both", expand=True)
        tree.bind("<<TreeviewSelect>>", self._select)
        tree.bind("<Double-1>", lambda _: self._edit())
        tree.bind("<Delete>", lambda _: self._remove())
        tree.bind("<Alt-Up>", lambda _: self._move(-1))
        tree.bind("<Alt-Down>", lambda _: self._move(1))

        aside = tk.Frame(body, bg=ui.CARD_ALT, padx=14, pady=12)
        aside.grid(row=0, column=1, sticky="nsew")
        options = bar(aside, side="bottom")
        self.burn = tk.BooleanVar(value=False)
        self.chat = chat_switch(options, self.burn, command=lambda: self._render(self.index))
        mode = bar(options, pady=(10, 0))
        label(mode, "合成内容", ui.TEXT_SOFT, 9, True).pack(side="left", padx=(0, 12))
        self.mode = ttk.Combobox(mode, state="readonly", values=("完整录播", "仅保留已标记舞段"))
        self.mode.pack(fill="x", expand=True)
        self.mode.current(0)
        self.mode.bind("<<ComboboxSelected>>", lambda _: self._render(self.index))
        label(options, "合集名称", ui.TEXT_SOFT, 9, True).pack(anchor="w", pady=(8, 4))
        self.entry = ttk.Entry(options, textvariable=self.name)
        self.entry.pack(fill="x")
        save = bar(options, pady=(8, 0))
        self.browse = button(save, "更改目录", self._choose_folder, "right")
        self.dest = label(save, color=ui.MUTED, size=9, width=1)
        self.dest.pack(fill="x", pady=7)
        self.caption = label(aside, size=10, bold=True, width=1)
        self.caption.pack(fill="x", pady=(0, 9))
        self.preview = tk.Canvas(aside, width=1, height=1, highlightthickness=0, bg="#13161c")
        self.preview.pack(fill="both", expand=True)
        self.preview.bind("<Configure>", self._draw_preview)
        self.name.trace_add("write", self._edited)
        self._render(0)

    def apply_theme(self):
        style = ttk.Style(self)
        style.configure("Mix.Treeview", background=ui.CARD, foreground=ui.TEXT_SOFT,
                        fieldbackground=ui.CARD, rowheight=round(self.winfo_fpixels("0.69i")),
                        borderwidth=0, font=font(9))
        style.configure("Mix.Treeview.Heading", background=ui.CARD_ALT, foreground=ui.MUTED,
                        padding=(4, 7), font=font(9, "bold"))
        style.map("Mix.Treeview", background=[("selected", ui.SELECTED)], foreground=[("selected", ui.TEXT)])
        if hasattr(self, "track"):
            self._draw()

    @property
    def marked(self):
        return self.mode.current() == 1

    @property
    def index(self):
        selected = self.listing.selection()
        return int(selected[0]) if selected else 0

    def _edited(self, *_):
        if self.result:
            self.result = None
            self.reveal.pack_forget()
            self.play.pack_forget()
            self.export_button.configure(text="导出 MP4")
            self.method.configure(text=self.plan, fg=ui.MUTED)
            self.studio._status("修改只影响新合集，已导出的文件会保留。")

    def _render(self, index):
        self._edited()
        if self.name.get() == self.auto_name:
            self.auto_name = compilation.default_name(self.sources)
            self.name.set(self.auto_name)
        self.listing.delete(*self.listing.get_children())
        count = len(self.sources)
        dates = {s.start.date() for s in self.sources}
        room = self.sources[0].room
        who = (self.sources[0].name or room) if room and all(s.room == room for s in self.sources) else "自选视频"
        when = min(dates).isoformat() if len(dates) == 1 else f"跨 {len(dates)} 天"
        self.context.configure(text=f"{who}    /    {when}")
        marked = self.marked
        self.titles = []
        for i, s in enumerate(self.sources):
            stamp = s.start.strftime("%H:%M:%S" if len(dates) == 1 else "%m-%d %H:%M")
            title = s.path.stem
            if title.startswith("录制-"):
                title = title.split(s.start.strftime("%Y%m%d-%H%M%S") + "-")[-1]
                title = title.split("-", 1)[-1] or s.path.name
            self.titles.append(title)
            desc = f"{len(s.marks)} 个舞段" if s.marks else "未标记"
            key = self._key(s, True)
            self.listing.insert("", "end", str(i), text=f"   {i+1:02d}", image=self.photos.get(key) or "",
                                values=(stamp, title + "   ·   " + desc, short_time(s.duration(marked))))
        self._focus(index)
        total = sum(s.duration(marked) for s in self.sources)
        self.summary.configure(text=f"{count} 个视频    ·    {short_time(total)}")
        self.plan = "无损拼接优先" if not marked and compilation.can_copy(self.sources) else "统一格式  ·  H.264"
        n_chat = sum(bool(s.chat_stamp) for s in self.sources)
        if n_chat:
            self.chat.configure(text=f"导出带弹幕  ·  {n_chat}/{count} 条")
            self.chat.pack(anchor="w", pady=(6, 0))
        else:
            self.burn.set(False)
            self.chat.pack_forget()
        if self.burn.get():
            self.plan = "含弹幕  ·  H.264 转码"
        missing = sum(not s.marks for s in self.sources)
        if count < 2:
            tip = "请再添加至少一个视频"
        elif marked and missing:
            tip = f"有 {missing} 个视频未标记，请先标记、移除或选择完整录播"
        else:
            tip = ""
        self.method.configure(text=tip or self.plan, fg=ui.YELLOW if tip else ui.MUTED)
        self.export_button.configure(state="disabled" if tip else "normal")
        self.enqueue.configure(state="disabled" if tip else "normal")
        self.remove.configure(state="normal" if count > 1 else "disabled")
        self.dest.configure(text="保存至  " + (self.folder.name or str(self.folder)))
        self.studio._status(tip or f"按列表顺序拼接，保留原片    /    输出目录  {self.folder}")
        self._select()

    def _focus(self, index):
        self.listing.selection_set(str(index))
        self.listing.focus(str(index))
        self.listing.see(str(index))

    def _select(self, *_):
        i = self.index
        s = self.sources[i]
        self.up.configure(state="disabled" if i == 0 else "normal")
        self.down.configure(state="disabled" if i == len(self.sources) - 1 else "normal")
        self.caption.configure(text=f"{i+1:02d}    {truncate(self.titles[i], 22)}    ·    {s.start:%H:%M}")
        self._draw()
        self._draw_preview()

    def _draw(self, *_):
        bar = self.track
        bar.delete("all")
        self.bounds.clear()
        w = bar.winfo_width()
        seconds = [s.duration(self.marked) for s in self.sources]
        total = sum(seconds)
        if not total or w < 10:
            return
        position = 0.0
        for i, length in enumerate(seconds):
            a = round(position * w / total)
            position += length
            b = round(position * w / total)
            self.bounds.append(b)
            if b - a < 2:
                continue
            color = ui.ACCENT if self.index == i else ui.SELECTED
            bar.create_rectangle(a, 4, b-2, 44, fill=color, width=0)
            if b - a >= 44:
                text = f"{i+1:02d}" + (f"    {short_time(length)}" if b-a > 138 else "")
                bar.create_text((a+b)/2, 24, text=text, font=font(9, "bold"),
                                fill=ui.ACCENT_TEXT if self.index == i else ui.BLUE)

    def _jump(self, event):
        for i, boundary in enumerate(self.bounds):
            if event.x < boundary:
                self._focus(i)
                break

    def _key(self, s, small):
        start, end = s.marks[0] if self.marked and s.marks else (0, s.media["duration"])
        return s.path, s.stamp, min(start + 1, (start + end)/2), small

    def load_image(self):
        if self.loading:
            return
        start, end = self.listing.yview()
        n = len(self.sources)
        keys = [self._key(self.sources[self.index], False)]
        keys += [self._key(s, True) for s in self.sources[int(start*n):int(end*n)+1]]
        key = next((k for k in keys if k not in self.photos), None)
        if key is None:
            return
        self.loading = True

        def read():
            try:
                raw = clips.preview(self.ffmpeg, key[0], key[2], small=key[3])
            except Exception:
                raw = None
            self.studio.messages.put(("compilation_image", (self, key, raw)))
        threading.Thread(target=read, daemon=True, name="compilation-preview").start()

    def receive_image(self, key, raw):
        self.loading = False
        self.photos[key] = None
        if not raw:
            self._draw_preview()
            return
        image = Image.open(io.BytesIO(raw)).convert("RGB")
        if key[3]:
            edge = int(self.winfo_fpixels("0.78i"))
            photo = ImageTk.PhotoImage(ImageOps.fit(image, (edge, round(edge*9/16))), master=self)
            self.photos[key] = photo
            for i, s in enumerate(self.sources):
                if self._key(s, True) == key:
                    self.listing.item(str(i), image=photo)
        else:
            for old in list(self.photos):
                if old != key and not old[3]:
                    del self.photos[old]
            self.photos[key] = image
            self._draw_preview()

    def _draw_preview(self, *_):
        canvas = self.preview
        canvas.delete("all")
        w, h = canvas.winfo_width(), canvas.winfo_height()
        if w < 8 or h < 8:
            return
        key = self._key(self.sources[self.index], False)
        frame = self.photos.get(key)
        if frame is None:
            canvas.create_text(w/2, h/2, fill="#bfc6d5", font=font(9),
                               text="无可用预览" if key in self.photos else "正在读取画面…")
        else:
            self.current = ImageTk.PhotoImage(ImageOps.contain(frame, (w, h)), master=self)
            canvas.create_image(w/2, h/2, image=self.current)

    def _edit(self):
        if not self.studio.busy:
            self.studio._open(self.sources[self.index].path)

    def _add(self):
        if not self.studio.busy:
            paths = self.studio._local_files()
            if paths:
                by_path = {Path(r["path"]): r for r in self.studio.rows}
                self.studio.start_collection([by_path.get(Path(p), {"path": p}) for p in paths])

    def append(self, sources):
        index = len(self.sources)
        self.sources.extend(sources)
        self._render(index)

    def _sort(self):
        if not self.studio.busy:
            self.sources.sort(key=lambda s: (s.start, s.path.name.casefold()))
            self._render(0)

    def _move(self, delta):
        i = self.index
        if not self.studio.busy and 0 <= i + delta < len(self.sources):
            self.sources.insert(i + delta, self.sources.pop(i))
            self._render(i + delta)
        return "break"

    def _remove(self):
        if not self.studio.busy and len(self.sources) > 1:
            i = self.index
            self.sources.pop(i)
            self._render(min(i, len(self.sources)-1))

    def _choose_folder(self):
        if self.studio.busy:
            return
        folder = filedialog.askdirectory(parent=self, title="选择合集输出目录",
                                         initialdir=self.folder if self.folder.is_dir() else self.folder.parent)
        if folder:
            self.folder = Path(folder)
            self._render(self.index)

    def _enqueue(self):
        from ..jobs import Plan
        if not self.studio.busy:
            self.studio.app.enqueue([Plan.custom(self.sources, self.folder, self.name.get(), self.marked, self.burn.get())])

    def _export(self):
        if self.studio.busy:
            return
        sources = self.sources.copy()
        marked, name, folder = self.marked, self.name.get(), self.folder
        burn = self.burn.get()
        if not name.strip():
            self.studio._status("请填写合集名称", ui.RED)
            return
        self._edited()
        manager = self.studio.manager
        self.mode.configure(state="disabled")
        self.chat.configure(state="disabled")
        self.entry.configure(state="disabled")
        self.export_button.configure(state="disabled")

        def work(report):
            return compilation.export(self.ffmpeg, sources, folder, name, self.studio.cancel, report,
                                      active_paths=manager.active_paths, marked=marked, burn=burn,
                                      reserve=manager.get_settings().min_free_mb)

        def done(path):
            self.result = path
            self.method.configure(text="✓  已导出", fg=ui.GREEN)
            self.reveal.pack(side="right", padx=6, before=self.method)
            self.play.pack(side="right", before=self.method)
            self.export_button.configure(text="再次导出")
            self.studio._status(f"导出成功    {path}", ui.GREEN)

        self.studio._run("正在准备导出合集…", work, done, finished=self._unlock)

    def _unlock(self):
        self.mode.configure(state="readonly")
        self.chat.configure(state="normal")
        self.entry.configure(state="normal")
        self.export_button.configure(state="normal")

    def _play(self):
        try:
            os.startfile(str(self.result))
        except OSError as exc:
            self.studio._status(str(exc), ui.RED)

    def _reveal(self):
        reveal_path(self.result)

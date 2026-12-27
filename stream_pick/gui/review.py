"""Calendar, room albums and source selection. Decode only the selected preview."""
from __future__ import annotations

import io
import os
import queue
import threading
import tkinter as tk
from datetime import date, timedelta
from pathlib import Path
from tkinter import messagebox, ttk

from PIL import Image, ImageOps, ImageTk

from .. import clips
from ..jobs import Plan
from ..media import clock_text
from ..naming import human_size
from ..review import catalog
from .artwork import SKIES, landscape, rounded
from .studio_ui import bar, button, label
from .theme import font, mono, ui
from .widgets import truncate


def duration(seconds):
    return clock_text(seconds).split(".")[0] if seconds else "待读取"


class ReviewPage(tk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bg=ui.CARD)
        self.app, self.manager = app, app.manager
        self.days = {}
        self.day = self.album = None
        self.visible = self.loading = self.decoding = False
        self.cancel = threading.Event()
        self.messages = queue.Queue()
        self.checked = set()
        self.images = {}
        self.badges = {}
        self.wanted = self.backdrop = None
        self.index = 0
        self.week = []
        self._layout()
        self.apply_theme()
        self.timer = None
        self.bind("<Destroy>", self._destroy)

    def _layout(self):
        rail = tk.Frame(self, width=self.app.rail_width, bg=ui.SURFACE, padx=17, pady=18)
        rail.pack(side="left", fill="y")
        rail.pack_propagate(False)
        label(rail, "每日回顾", size=17, bold=True).pack(anchor="w", pady=(0, 12))
        nav = bar(rail)
        self.prev = button(nav, "‹", lambda: self._move(-1), style="Active.TButton")
        self.next = button(nav, "›", lambda: self._move(1), "right", "Active.TButton")
        self.dates = ttk.Combobox(nav, state="readonly", width=1, justify="center")
        self.dates.pack(fill="x", expand=True, padx=(2, 8), pady=3)
        self.dates.bind("<<ComboboxSelected>>", lambda _: self._day(date.fromisoformat(self.dates.get())))
        self.chart = tk.Canvas(rail, height=94, width=1, highlightthickness=0, bd=0,
                               bg=ui.SURFACE, cursor="hand2")
        self.chart.pack(fill="x", pady=(8, 10))
        self.chart.bind("<Configure>", self._chart)
        self.chart.bind("<Button-1>", self._pick_day)
        footer = bar(rail, side="bottom", pady=(12, 0))
        self.batch = ttk.Button(footer, text="批量合成当天合集", style="Active.TButton",
                                cursor="hand2", command=self._batch)
        self.batch.pack(fill="x")
        self.stats = label(rail, "正在读取录播…", ui.MUTED, 9)
        self.stats.pack(anchor="w", pady=(0, 10))
        self.rooms = ttk.Treeview(rail, show="tree", selectmode="browse", style="Album.Treeview", height=1)
        self.rooms.column("#0", width=1, stretch=True)
        scroll = ttk.Scrollbar(rail, command=self.rooms.yview)
        self.rooms.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.rooms.pack(fill="both", expand=True)
        self.rooms.bind("<<TreeviewSelect>>", self._room)

        body = tk.Frame(self, bg=ui.CARD, padx=24, pady=18)
        body.pack(fill="both", expand=True)
        foot = bar(body, side="bottom", pady=(14, 0))
        self.go = button(foot, "直接合成", self._quick, "right", "Primary.TButton")
        self.edit = button(foot, "调整合集", self._adjust, "right", "Soft.TButton")
        self.play = button(foot, "播放", self._play)
        self.cut = button(foot, "智能切片", self._cut)
        self.summary = label(foot, color=ui.MUTED, size=9, width=1)
        self.summary.pack(side="left", fill="x", expand=True, padx=8)

        self.hero = tk.Canvas(body, height=173, width=1, bg="#171b34", highlightthickness=0,
                              cursor="hand2")
        self.hero.pack(fill="x")
        self.hero.bind("<Configure>", self._draw)
        self.hero.bind("<Button-1>", lambda _: self._cut())
        self.axis = tk.Canvas(body, height=54, bg=ui.CARD, width=1, highlightthickness=0, cursor="hand2")
        self.axis.pack(fill="x", pady=(10, 0))
        self.axis.bind("<Configure>", self._axis)
        self.axis.bind("<Button-1>", self._jump)
        tools = bar(body, pady=(3, 9))
        self.all = button(tools, "全选", self._all)
        self.clean = button(tools, "排除误录", self._clean)
        button(tools, "刷新", self.refresh, "right")
        self.scan = button(tools, "扫描目录", lambda: self.refresh(True), "right")
        self.tip = label(tools, "单击预览，双击切片", ui.MUTED, 9, width=1)
        self.tip.pack(side="left", fill="x", expand=True, padx=9)

        pane = tk.Frame(body, bg=ui.CARD)
        pane.pack(fill="both", expand=True)
        self.listing = listing = ttk.Treeview(pane, show="headings", selectmode="browse", height=2,
                                               style="History.Treeview",
                                               columns=("check", "time", "name", "duration", "flag", "size"))
        for k, title, width in (("check", "选用", 55), ("time", "开始", 89), ("name", "录播", 0),
                                ("duration", "时长", 94), ("flag", "标记 / 反馈", 104), ("size", "大小", 94)):
            listing.heading(k, text=title, anchor="w")
            listing.column(k, width=width or 100, minwidth=20, stretch=not width, anchor="w")
        scroll = ttk.Scrollbar(pane, command=listing.yview)
        listing.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        listing.pack(fill="both", expand=True)
        listing.bind("<<TreeviewSelect>>", self._preview)
        listing.bind("<Button-1>", self._click)
        listing.bind("<space>", lambda _: self._toggle(self.index))
        listing.bind("<Double-1>", lambda e: self._cut() if listing.identify_column(e.x) != "#1" else None)
        listing.bind("<Return>", lambda _: self._cut())
        self.empty = label(pane, "扫描录制目录，按主播和日期整理已录好的视频", ui.MUTED)
        self._summary()

    def apply_theme(self):
        style = ttk.Style(self)
        style.layout("Album.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        style.configure("Album.Treeview", background=ui.SURFACE, foreground=ui.TEXT_SOFT,
                        fieldbackground=ui.SURFACE, rowheight=max(62, int(self.winfo_fpixels(".56i"))),
                        borderwidth=0, font=font(10))
        style.map("Album.Treeview", background=[("selected", ui.CARD)], foreground=[("selected", ui.BLUE)])
        self.listing.tag_configure("off", foreground=ui.MUTED)
        self._chart()
        self._axis()
        self._draw()

    def _destroy(self, event):
        if event.widget is self:
            self.cancel.set()
            if self.timer:
                self.after_cancel(self.timer)

    def on_show(self):
        self.visible = True
        self.refresh()

    def on_hide(self):
        self.visible = False

    def refresh(self, scan=False):
        if self.loading:
            if scan:
                self.cancel.set()
            return
        self.loading = True
        self.cancel.clear()
        self.tip.configure(text="正在扫描录制目录…" if scan else "正在读取录播…", fg=ui.MUTED)
        self.scan.configure(text="取消扫描" if scan else "扫描目录", state="normal" if scan else "disabled")

        def load():
            try:
                lib = self.manager.library
                if scan:
                    lib.scan(self.manager.record_root(), self.manager.active_paths(), self.cancel)
                self.messages.put(("catalog", catalog(lib.rows(), self.manager.active_paths())))
            except Exception as exc:
                self.messages.put(("error", str(exc)))
        threading.Thread(target=load, daemon=True, name="review-index").start()
        self._schedule()

    def _schedule(self):
        if not self.timer:
            self.timer = self.after(65, self._poll)

    def _poll(self):
        self.timer = None
        while not self.messages.empty():
            kind, result = self.messages.get_nowait()
            if kind == "image":
                self.decoding = False
                key, frame = result
                self.images[key] = frame
                if len(self.images) > 10:
                    self.images.pop(next(iter(self.images)))
                self._decode()
                continue
            self.loading = False
            self.scan.configure(text="扫描目录", state="normal")
            if kind == "error":
                self.tip.configure(text=result, fg=ui.RED)
                continue
            self.days = result
            self.dates.configure(values=[str(d) for d in sorted(self.days, reverse=True)])
            self.tip.configure(text="单击预览，双击切片", fg=ui.MUTED)
            self._day(self.day if self.day in self.days else max(self.days, default=date.today()), keep=True)
        if self.loading or self.decoding:
            self._schedule()

    def _move(self, direction):
        choices = [d for d in self.days if (d-self.day).days*direction > 0]
        if choices:
            self._day(min(choices) if direction > 0 else max(choices))

    def _pick_day(self, event):
        i = int(event.x*7/max(self.chart.winfo_width(), 1))
        if 0 <= i < len(self.week) and self.week[i] in self.days:
            self._day(self.week[i])

    def _chart(self, *_):
        c = self.chart
        c.delete("all")
        if not self.day:
            return
        end = min(max(self.days, default=self.day), self.day+timedelta(days=3))
        self.week = [end-timedelta(days=n) for n in range(6, -1, -1)]
        values = [sum(len(a.entries) for a in self.days.get(d, [])) for d in self.week]
        for i, (d, count) in enumerate(zip(self.week, values)):
            x = (i+.5)*c.winfo_width()/7
            h = round(38*count/max(max(values), 1))
            color = ui.ACCENT if d == self.day else ui.BORDER_LIGHT
            c.create_line(x, 62, x, 61-h, width=10, fill=color, capstyle="round")
            if count:
                c.create_text(x, 49-h, text=str(count), fill=ui.TEXT_SOFT, font=font(8))
            c.create_text(x, 83, text=str(d.day), fill=ui.BLUE if d == self.day else ui.MUTED,
                          font=font(9, "bold" if d == self.day else "normal"))

    def _day(self, day, keep=False):
        self.day = day
        self.dates.set(str(day))
        self.prev.configure(state="normal" if any(d < day for d in self.days) else "disabled")
        self.next.configure(state="normal" if any(d > day for d in self.days) else "disabled")
        self._chart()
        groups = self.days.get(day, [])
        self.stats.configure(text=f"当天 {sum(len(a.entries) for a in groups)} 条录播    /    {len(groups)} 组")
        self.batch.configure(state="normal" if any(len(a.entries)>1 for a in groups) else "disabled")
        self.rooms.delete(*self.rooms.get_children())
        selected = 0
        for i, album in enumerate(groups):
            if keep and self.album and album.room == self.album.room and (
                    album.room or album.entries[0].row["path"] == self.album.entries[0].row["path"]):
                selected = i
            caption = truncate(album.title, 18)
            art = sum(map(ord, album.room or album.title)) % len(SKIES)
            if art not in self.badges:
                self.badges[art] = ImageTk.PhotoImage(rounded(landscape(art), (48, 40), 9))
            runtime = duration(album.seconds) if all(e.row.get("duration") for e in album.entries) else "待读取"
            secondary = f"{len(album.entries)} 条    ·    {runtime}"
            if not album.room:
                secondary = truncate(Path(album.entries[0].row["path"]).name, 23)
            self.rooms.insert("", "end", iid=str(i), image=self.badges[art], text=f"   {caption}\n   {secondary}")
        if groups:
            self.rooms.selection_set(str(selected))
            self.rooms.see(str(selected))
        self._album(groups[selected] if groups else None, keep)

    def _room(self, *_):
        ids = self.rooms.selection()
        if ids:
            album = self.days[self.day][int(ids[0])]
            if album is not self.album:
                self._album(album, False)

    def _album(self, album, keep):
        old = self.album
        self.album = album
        self.tip.configure(text="单击预览，双击切片", fg=ui.MUTED)
        self.listing.delete(*self.listing.get_children())
        self.wanted = self.backdrop = None
        self.index = 0
        self.checked = set()
        if album:
            self.empty.place_forget()
            self.checked = set(range(len(album.entries)))
            if keep and old and old.room == album.room and old.day == album.day:
                selected = getattr(self, "_selected_paths", set())
                previous = {e.row["path"] for e in old.entries}
                self.checked = {i for i, e in enumerate(album.entries)
                                if e.row["path"] in selected or e.row["path"] not in previous}
                self.index = next((i for i, e in enumerate(album.entries)
                                   if e.row["path"] == self._last_path), 0)
            for i, entry in enumerate(album.entries):
                row = entry.row
                path = Path(row["path"])
                name = path.stem.split("-", 5)[-1] if path.stem.startswith("录制-") else path.name
                flag = row.get("feedback") or ("有打点" if row["pinned"] else "已标记" if row["marked"] else "—")
                self.listing.insert("", "end", iid=str(i), values=(
                    "", entry.start.strftime("%H:%M:%S"), ("★  " if row["favorite"] else "") + name,
                    duration(row["duration"]), flag, human_size(row["size"])))
            self._select(self.index)
        else:
            self.empty.place(relx=.5, rely=.45, anchor="center")
            self._draw()
        self._summary()

    def _select(self, i):
        self.listing.selection_set(str(i))
        self.listing.see(str(i))
        self._preview()

    def _preview(self, *_):
        ids = self.listing.selection()
        if self.album and ids:
            self.index = int(ids[0])
            row = self.album.entries[self.index].row
            self._last_path = row["path"]
            self.wanted = (row["path"], row["stamp"], row["size"])
            self._decode()
            self._axis()

    def _decode(self):
        if not self.wanted:
            return
        key = self.wanted
        self.backdrop = self.images.get(key)
        self._draw()
        if self.decoding or key in self.images or not self.visible:
            return
        self.decoding = True

        def worker():
            frame = None
            try:
                path = Path(key[0])
                exe = self.manager.ffmpeg_path()
                if exe and path not in self.manager.active_paths():
                    raw = clips.preview(exe, path, .4) or clips.preview(exe, path, 0)
                    if raw:
                        frame = Image.open(io.BytesIO(raw)).convert("RGB")
            except Exception:
                pass
            finally:
                self.messages.put(("image", (key, frame)))
        threading.Thread(target=worker, name="review-frame", daemon=True).start()
        self._schedule()

    def _draw(self, *_):
        c = self.hero
        w, h = c.winfo_width(), c.winfo_height()
        if w < 2 or h < 2:
            return
        c.delete("all")
        album = self.album
        source = self.backdrop or landscape(2)
        photo = ImageOps.fit(source, (w, h), Image.Resampling.BILINEAR, centering=(.5, .42))
        shade = Image.linear_gradient("L").rotate(90).resize((w, h)).point(lambda p: max(15, min(242, 328-p*1.35)))
        photo = Image.composite(Image.new("RGB", (w, h), "#10172d"), photo, shade)
        self.hero_image = ImageTk.PhotoImage(rounded(photo, (w, h), 16))
        c.configure(bg=ui.CARD)
        c.create_image(0, 0, image=self.hero_image, anchor="nw")
        def text(y, value, size, color="#ffffff", weight="normal"):
            c.create_text(26, y, text=value, anchor="w", font=font(size, weight), fill=color)
        if not album:
            text(46, "拾流   /   每日回顾", 10, "#bfceff")
            text(87, "把散落的录播，连成一天", 19, weight="bold")
            text(132, "扫描已有录播，或等待第一条录制完成", 10)
            return
        art = "录播画面" if self.backdrop else "回顾封面"
        text(34, f"{album.day:%Y   /   %m   /   %d}      ·      {album.room or '本地视频'}", 10, "#dae4ff")
        text(81, truncate(album.title, 26), 22, weight="bold")
        total = sum(e.row["size"] for e in album.entries)
        known = all(e.row.get("duration") for e in album.entries)
        runtime = f"{duration(album.seconds)}    ·    " if known else ""
        text(132, f"{len(album.entries)} 条录播    ·    {runtime}{human_size(total)}", 10)
        caption = f"{art}    {self.index+1:02d}   /   {len(album.entries):02d}"
        item = c.create_text(w-33, h-30, text=caption, fill="#ffffff", font=font(9), anchor="e")
        x1, y1, x2, y2 = c.bbox(item)
        pill = c.create_line(x1, h-30, x2, h-30, width=y2-y1+9, fill="#151a30", capstyle="round")
        c.tag_lower(pill, item)

    def _axis(self, *_):
        c = self.axis
        c.delete("all")
        self.points = []
        if not self.album:
            return
        width = max(1, c.winfo_width()-28)
        c.create_line(14, 13, width+14, 13, width=3, fill=ui.BORDER)
        for hour in range(0, 25, 3):
            x = 14+width*hour/24
            c.create_text(x, 38, text=f"{hour:02d}", font=mono(9), fill=ui.MUTED)
        for i, entry in enumerate(self.album.entries):
            t = entry.start
            x = 14+width*(t.hour*3600+t.minute*60+t.second)/86400
            length = max(3, width*(entry.row.get("duration") or 0)/86400)
            self.points.append(x)
            color = ui.BLUE if i in self.checked else ui.BORDER_LIGHT
            c.create_line(x, 13, min(width+14, x+length), 13, fill=color, width=9, capstyle="round")
        x = self.points[self.index]
        c.create_oval(x-8, 5, x+8, 21, fill=ui.ACCENT, outline=ui.CARD, width=2)

    def _jump(self, event):
        if self.points:
            self._select(min(range(len(self.points)), key=lambda i: abs(event.x-self.points[i])))

    def _click(self, event):
        key = self.listing.identify_row(event.y)
        if key and self.listing.identify_column(event.x) == "#1":
            self._toggle(int(key))

    def _toggle(self, i):
        if self.album:
            self.checked.symmetric_difference_update({i})
            self._summary()

    def _all(self):
        if self.album:
            n = len(self.album.entries)
            self.checked = set() if len(self.checked) == n else set(range(n))
            self._summary()

    def _clean(self):
        if self.album:
            bad = {"误录", "吃饭", "聊天", "轮播"}
            self.checked.difference_update(i for i, e in enumerate(self.album.entries) if e.row.get("feedback") in bad)
            self.tip.configure(text="已排除反馈为误录、吃饭、聊天或轮播的条目")
            self._summary()

    def _summary(self):
        entries = self.album.entries if self.album else ()
        for i in range(len(entries)):
            self.listing.set(str(i), "check", "  ✓" if i in self.checked else "  —")
            self.listing.item(str(i), tags=() if i in self.checked else ("off",))
        self._selected_paths = {entries[i].row["path"] for i in self.checked}
        n = len(self.checked)
        size = sum(entries[i].row["size"] for i in self.checked)
        self.all.configure(text="取消全选" if entries and n == len(entries) else "全选")
        self.go.configure(text=f"直接合成 · {n}", state="normal" if n >= 2 else "disabled")
        self.summary.configure(text=f"已选 {n} 条    ·    {human_size(size)}" if n else "")
        for btn in (self.play, self.cut, self.all, self.clean):
            btn.configure(state="normal" if entries else "disabled")
        self.edit.configure(state="normal" if n else "disabled")
        self._axis()

    def _chosen(self):
        return [self.album.entries[i] for i in sorted(self.checked)]

    def _quick(self):
        self.app.enqueue([Plan.daily(self.album, self._chosen())])

    def _batch(self):
        plans = [Plan.daily(a, a.entries) for a in self.days[self.day] if len(a.entries) >= 2]
        if not plans:
            return
        count = sum(len(p.rows) for p in plans)
        if messagebox.askyesno("按主播批量合成",
                f"{self.day}    ·    {len(plans)} 个主播    ·    {count} 条原片\n\n"
                "每个房间单独导出一个 MP4，仅处理有两条及以上录播的房间。\n"
                "此操作使用当天全部完整录播，忽略当前勾选和反馈。\n\n"
                "保存至各自第一条原片旁的「拾流切片」文件夹。继续吗？", parent=self):
            self.app.enqueue(plans)

    def _adjust(self):
        studio = self.app.studio
        if studio.busy:
            self.tip.configure(text="请等待当前切片任务结束")
            return
        if studio.collection:
            if not messagebox.askyesno("已有合集草稿", "用当前勾选的录播替换现有合集列表？原片和已保存的舞段不变。",
                                       parent=self):
                return
            if studio.item:
                studio._back()
            studio.close_collection(refresh=False)
        studio.start_collection([e.row for e in self._chosen()])
        self.app.select_page("studio")

    def _play(self):
        try:
            os.startfile(self._last_path)
        except OSError as exc:
            self.tip.configure(text=str(exc), fg=ui.RED)

    def _cut(self):
        if self.album:
            self.app.open_editor(Path(self._last_path))

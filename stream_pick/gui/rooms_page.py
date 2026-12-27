"""Two-pane monitor. Snapshots drive the UI, workers own recording state."""
from __future__ import annotations

import queue
import shutil
import threading
import time
import tkinter as tk
from collections import deque
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any

from PIL import Image, ImageTk

from ..app_paths import resource_path
from ..config import normalize_proxy
from ..danmaku import PROVIDERS
from ..web_chat import HOSTS
from ..naming import format_duration, human_size
from ..platforms import platform_info, room_native_id, room_platform
from .artwork import SKIES, glyph, landscape, load_cover, rounded
from .theme import font, ui
from .widgets import ScrollableFrame, chat_switch, open_path, truncate

FILTERS = ("全部", "直播/轮播", "录制中", "未开播", "异常")


def room_status(room):
    if (room.get("dance") or {}).get("tail_remaining") is not None and room.get("is_recording"):
        return "收尾中", ui.YELLOW
    return {
        "connecting": ("连接中", ui.BLUE), "reconnecting": ("断流重连", ui.YELLOW),
        "merging": ("合并中", ui.PURPLE), "recording": ("录制中", ui.RED),
        "live": ("直播中", ui.GREEN), "replay": ("轮播中", ui.PURPLE),
        "offline": ("未开播", ui.MUTED), "error": ("异常", ui.RED),
    }.get(room.get("status"), ("检测中", ui.BLUE))


def platform(room):
    return platform_info(room.get("platform") or room_platform(room["room_id"])).name


def label(parent, text="", color=None, size=10, bold=False, **kw):
    return tk.Label(parent, text=text, bg=parent["bg"], fg=color or ui.TEXT,
                    font=font(size, "bold" if bold else "normal"), bd=0,
                    anchor="w", **kw)


def panel(parent, **kw):
    row = tk.Frame(parent, bg=parent["bg"])
    row.pack(fill="x", **kw)
    return row


class RoomCard:
    """Detail pane for the selected room."""

    def __init__(self, parent, app, data, settings):
        self.app = app
        self.manager = app.manager
        self._pending_action = self._pending_after_id = None
        self._art_key = None
        self.art = landscape(0)
        self.samples = ()
        self.latest = None
        self.outer = tk.Frame(parent, bg=ui.CARD)
        self.outer.bind("<Destroy>", lambda _: self._clear_pending())
        top = panel(self.outer, pady=(0, 18))
        self.primary_btn = ttk.Button(top, command=self._toggle_recording, cursor="hand2")
        self.primary_btn.pack(side="right", padx=(10, 0))
        for name, action in (("房间设置", self._edit), ("录制目录", self._open_folder)):
            ttk.Button(top, text=name[-2:] if top.winfo_fpixels("1i") > 120 else name, command=action, style="Soft.TButton",
                       cursor="hand2").pack(side="right", padx=4)
        self.pin_button = ttk.Button(top, text="打点  F8", style="Soft.TButton", cursor="hand2",
                                     command=self.pin)
        self.name = label(top, size=18, bold=True, width=1)
        self.name.pack(fill="x", pady=(0, 4))
        self.meta = label(top, color=ui.MUTED, size=9, width=1)
        self.meta.pack(fill="x")

        bottom = panel(self.outer, side="bottom", pady=(16, 0))
        tk.Frame(bottom, height=1, bg=ui.BORDER).pack(fill="x", pady=(0, 14))
        self.last_image = label(bottom)
        self.last_image.pack(side="left", padx=(0, 12))
        self.cut = ttk.Button(bottom, text="智能切片", style="Primary.TButton",
                              cursor="hand2", command=self._cut)
        self.cut.pack(side="right")
        self.last_title = label(bottom, "上次录制", bold=True, width=1)
        self.last_title.pack(fill="x")
        self.last_info = label(bottom, color=ui.MUTED, size=9, width=1)
        self.last_info.pack(fill="x", pady=(4, 0))

        detail = panel(self.outer, side="bottom", pady=(18, 4))
        self.graph = tk.Canvas(detail, bg=ui.CARD, bd=0, highlightthickness=0, width=230, height=48)
        self.graph.pack(side="right", padx=(12, 0))
        self.signal = label(detail, size=12, bold=True, width=1)
        self.signal.pack(fill="x")
        self.metrics = label(detail, color=ui.TEXT_SOFT, size=9, width=1)
        self.metrics.pack(fill="x", pady=(6, 0))
        status = panel(self.outer, side="bottom", pady=(9, 0))
        self.chat_var = tk.BooleanVar(master=self.outer)
        self.chat = chat_switch(status, self.chat_var, command=self._toggle_chat)
        if data.get("platform", "huya") in PROVIDERS:
            self.chat.pack(side="right", padx=(12, 0))
        self.web_site = data.get("platform") if data.get("platform") in HOSTS else None
        if self.web_site:
            self.check_chat = ttk.Button(status, text="检查弹幕", style="TinyGhost.TButton",
                                         command=self._check_chat, cursor="hand2")
            self.check_chat.pack(side="right", padx=(6, 0))
        self.note = label(status, color=ui.MUTED, size=9, width=1)
        self.note.pack(fill="x", pady=3)

        self.hero = tk.Canvas(self.outer, bg=ui.CARD, bd=0, highlightthickness=0, width=1, height=1)
        self.hero.pack(fill="both", expand=True)
        self.hero.bind("<Configure>", self._paint)
        self.update(data, settings)

    def pin(self):
        from ..media import clock_text
        try:
            position = self.manager.pin(self.data["room_id"])
            self._pin_tip = f"已打点   {clock_text(position)}    ·    录制完成后可在智能切片中回看"
        except ValueError as exc:
            self._pin_tip = str(exc)
        self._pin_time = time.monotonic()
        self.note.configure(text=self._pin_tip)

    def _check_chat(self):
        name = platform(self.data)
        if not messagebox.askokcancel(
                "检查直播间弹幕",
                f"将用独立的浏览器窗口打开{name}直播间。请确认评论区有新消息，如平台要求登录或验证，请在官网完成。"
                "\n\n浏览器会在本机的拾流专用目录保留登录状态。检查完请关闭这个窗口，录制将继续在后台接收。"
                "其他正在录制的同平台房间会短暂重连，视频不受影响。",
                parent=self.outer):
            return
        try:
            self.manager.web_chat.show(self.web_site, self.data["room_id"],
                                       normalize_proxy(self.manager.get_settings().proxy))
        except (ValueError, RuntimeError) as exc:
            messagebox.showerror("无法检查弹幕", str(exc), parent=self.outer)
            return
        self.note.configure(text="正在打开独立弹幕页")

    def _toggle_chat(self):
        enabled = self.chat_var.get()
        try:
            self.manager.update_room(self.data["room_id"], record_danmaku=enabled)
        except Exception as exc:
            self.chat_var.set(not enabled)
            messagebox.showerror("弹幕设置未保存", str(exc), parent=self.outer)
            return
        if enabled:
            self._pin_tip = ("弹幕开启  ·  录制时使用独立网页" if self.web_site else
                             "弹幕开启    ·    正式录制时保存同名 ASS 字幕")
        else:
            self._pin_tip = "弹幕关闭    ·    已录内容保留"
        self._pin_time = time.monotonic()
        self.note.configure(text=self._pin_tip)
        self.app.request_snapshot()

    def _cut(self):
        if self.latest:
            self.app.open_editor(Path(self.latest["path"]))
        else:
            self.app.open_history()

    def show_latest(self, item):
        self.latest = item
        if item:
            stamp = datetime.fromtimestamp(item["stamp"]/1e9)
            text = f"{stamp:%Y-%m-%d  %H:%M}    ·    {human_size(item['size'])}"
            if item.get("duration"):
                text += "    ·    " + format_duration(item["duration"])
            if item.get("edited"):
                text += "    ·    已标记"
        else:
            text = "暂无已完成的录制，可打开本地视频"
        self.last_title.configure(text="上次录制" if item else "本地录播")
        self.last_info.configure(text=text)
        self.cut.configure(text="智能切片" if item else "打开录播库", compound="left",
                           image=glyph(self.outer, "cut" if item else "studio", ui.ACCENT_TEXT))

    def _paint(self, _event=None):
        c = self.hero
        w, h = c.winfo_width(), c.winfo_height()
        if w < 60 or h < 50:
            return
        key = (w, h, id(self.art))
        if self._art_key != key:
            self._art_key = key
            self.photo = ImageTk.PhotoImage(rounded(self.art, (w, h), 17, shade=True))
            c.delete("all")
            c.create_image(0, 0, anchor="nw", image=self.photo)
            self.mini = ImageTk.PhotoImage(rounded(self.art, (72, 46)))
            self.last_image.configure(image=self.mini)
        c.delete("caption")
        room = self.data
        rec = room.get("recording") or {}
        status, _ = room_status(room)
        duration = format_duration(rec.get("duration") or 0) if rec else ""
        quality = rec.get("quality") or room.get("quality")
        quality = quality if quality and quality != "auto" else "自动画质"
        c.create_oval(20, 23, 29, 32, fill="#ff5069" if room.get("is_recording") else "#d2ddf3",
                      outline="", tags="caption")
        def caption(x, y, text, anchor="w", size=10):
            c.create_text(x, y, text=text, anchor=anchor, fill="#ffffff",
                          font=font(size, "bold"), tags="caption")
        caption(38, 27, f"{status}   {duration}")
        caption(w-20, 27, quality, "e")
        if h > 80:
            limit = max(10, int((w-175) / 9))
            caption(21, h-29, truncate(room.get("title") or room.get("streamer") or "拾流", limit), size=11)
            if rec:
                caption(w-21, h-29, human_size(rec.get("size") or 0), "e")
        ratio = self._compute_progress(rec, self.settings) if rec else None
        if ratio is not None:
            c.create_line(21, h-7, w-21, h-7, fill="#686f83", width=3, tags="caption")
            c.create_line(21, h-7, 21+(w-42)*min(ratio, 1), h-7, fill="#89bdff", width=3, tags="caption")

    def _signals(self):
        room = self.data
        dance = room.get("dance") or {}
        rec = room.get("recording") or {}
        tail = dance.get("tail_remaining")
        checking = room.get("dance_mode") and room.get("is_live") and not room.get("manual_force")
        state, _ = room_status(room)
        title = {"未开播": "等待开播", "录制中": "正在录制直播"}.get(state, state)
        subtitle = "自动录制已开启" if room.get("auto_record") else "自动录制已关闭"
        if room.get("manual_paused"):
            title, subtitle = "已手动暂停", "本场自动录制已暂停，可手动恢复"
        elif room.get("auto_record") and not room.get("in_schedule", True) and not rec:
            title, subtitle = "等待自动录制时段", f"每天 {room['schedule']}    ·    可随时手动开始"
        elif checking:
            title = "已识别持续舞蹈" if dance.get("dancing") else "正在检测舞蹈"
            if not dance.get("running"):
                title = "等待跳舞检测"
            if tail is not None:
                title = "停舞收尾    " + format_duration(tail)
            elif not dance.get("dancing") and dance.get("progress"):
                title += f"    {min(99, int(dance['progress'] * 100))}%"
            subtitle = dance.get("reason") or "等待分析数据"
            if dance.get("connected"):
                subtitle = "综合 {:.0%}      动作 {:.0%}      节拍 {:.0%}".format(
                    dance.get("score", 0), dance.get("pose_score", 0), dance.get("audio_score", 0))
        elif rec:
            subtitle = "本段 " + format_duration(rec.get("segment_duration") or 0)
            subtitle += "     ·     " + ("手动录制" if room.get("manual_force") else "全程录制")
        if room.get("error") and not rec:
            title, subtitle = f"检查失败  ·  连续 {room.get('consecutive_errors') or 1} 次", room["error"]
        self.signal.configure(text=title)
        self.metrics.configure(text=truncate(subtitle, 66), fg=ui.RED if room.get("error") and not rec else ui.TEXT_SOFT)
        graph = self.graph
        graph.delete("all")
        if checking and self.samples:
            for i, value in enumerate(reversed(self.samples)):
                x = 227 - 4*i
                graph.create_line(x, 46, x, 44-42*value, fill=ui.ACCENT, width=2)
        else:
            graph.create_text(228, 22, text="房间 " + room_native_id(room["room_id"], room.get("platform")),
                              fill=ui.MUTED, anchor="e", font=font(9))

    def update(self, data, settings):
        self.data = data
        self.chat_var.set(bool(data.get("record_danmaku")))
        self.settings = settings
        self.name.configure(text=truncate(data.get("streamer") or data["room_id"], 32))
        mode = "仅跳舞" if data.get("dance_mode") else "全程录制"
        policy = "自动" if data.get("auto_record") else "手动"
        if data.get("schedule") and data.get("auto_record"):
            policy += "  " + data["schedule"]
        self.meta.configure(text=f"{platform(data)}  ·  {mode}  ·  {policy}")
        checked = data.get("last_checked")
        check = time.strftime("%H:%M:%S", time.localtime(checked)) if checked else "等待首次检查"
        rec = data.get("recording") or {}
        if rec.get("recording") or data.get("is_recording"):
            self.pin_button.configure(text="打点  F8" + (f' · {rec["pin_count"]}' if rec.get("pin_count") else ""))
            if not self.pin_button.winfo_manager():
                self.pin_button.pack(side="right", padx=4, before=self.name)
        else:
            self.pin_button.pack_forget()
        cdn = rec.get("cdn") or data.get("cdn")
        cdn = cdn if cdn and cdn != "auto" else "自动"
        dance = data.get("dance") or {}
        info = [f"线路 {cdn}", f"检查 {check}"]
        web_note = self.manager.web_chat.sites[self.web_site].status if self.web_site else ""
        if self.web_site and (data.get("record_danmaku") or web_note):
            info.pop()  # Keep the full chat status visible alongside the two controls.
        if data.get("record_danmaku"):
            state = rec.get("chat_status") or ("连接中" if rec else "随录制开启")
            number = rec.get("chat_count", 0)
            info.insert(0, f"弹幕 {state}" + (f" · {number} 条" if number else ""))
        if web_note and not rec.get("chat_status"):
            info.insert(0, web_note)
        if dance.get("tail_remaining") is not None:
            info.append("恢复跳舞将继续写入同一文件")
        elif dance.get("running") and dance.get("reason"):
            info.append(dance["reason"])
        if rec and data.get("dance_mode") and dance.get("tail_remaining") is None:
            info.append("本段 " + format_duration(rec.get("segment_duration") or 0))
        self.note.configure(text=truncate("     ·     ".join(info), 94))
        if time.monotonic() - getattr(self, "_pin_time", -100) < 4:
            self.note.configure(text=self._pin_tip)
        self._paint()
        self._signals()
        alive = bool(data.get("session_alive", data.get("is_recording")))
        self._settle_pending(alive)
        self._update_primary(data.get("status"), data.get("live_status"), alive)

    def _compute_progress(
        self, recording: dict[str, Any], settings: dict[str, Any]
    ) -> float | None:
        ratios: list[float] = []
        try:
            size_limit = int(settings.get("segment_size_mb") or 0)
            minutes_limit = float(settings.get("segment_minutes") or 0)
            size = float(recording.get("size") or 0)
            elapsed = float(recording.get("segment_duration") or 0)
        except (TypeError, ValueError):
            return None
        if size_limit > 0:
            ratios.append(size / (size_limit * 1024 * 1024))
        if minutes_limit > 0:
            ratios.append(elapsed / (minutes_limit * 60))
        if not ratios:
            return None
        return max(ratios)

    def _clear_pending(self) -> None:
        self._pending_action = None
        after_id = self._pending_after_id
        self._pending_after_id = None
        if after_id is not None:
            try:
                self.outer.after_cancel(after_id)
            except tk.TclError:
                pass

    def _settle_pending(self, is_recording: bool) -> None:
        if self._pending_action == "start" and is_recording:
            self._clear_pending()
        elif self._pending_action == "stop" and not is_recording:
            self._clear_pending()

    def _update_primary(self, status: str, live_status: str, is_recording: bool) -> None:
        if self._pending_action is not None:
            return
        can_start = bool(self.data.get("can_start"))
        if is_recording:
            self.primary_btn.configure(
                text="停止录制", style="Stop.TButton", state="normal",
                image=glyph(self.outer, "stop", ui.RED), compound="left"
            )
        elif can_start:
            self.primary_btn.configure(
                text="开始录制", style="Primary.TButton", state="normal",
                image=glyph(self.outer, "record", ui.ACCENT_TEXT), compound="left"
            )
        elif live_status == "replay" and not bool(self.data.get("record_replay")):
            self.primary_btn.configure(
                text="轮播未录制", style="Soft.TButton", state="disabled", image=""
            )
        elif status in ("offline",) or live_status == "offline":
            self.primary_btn.configure(
                text="等待开播", style="Soft.TButton", state="disabled", image=""
            )
        elif status == "checking":
            self.primary_btn.configure(
                text="检测中…", style="Soft.TButton", state="disabled", image=""
            )
        else:
            self.primary_btn.configure(
                text="暂不可录", style="Soft.TButton", state="disabled", image=""
            )

    def _toggle_recording(self) -> None:
        if self._pending_action is not None:
            return
        room_id = str(self.data.get("room_id") or "")
        recording = bool(self.data.get("session_alive", self.data.get("is_recording")))
        pending = "stop" if recording else "start"
        self._pending_action = pending
        self.primary_btn.configure(
            state="disabled", text="正在停止…" if recording else "正在开始…"
        )
        try:
            if recording:
                self.manager.stop_recording(room_id)
            else:
                self.manager.start_recording(room_id)
        except Exception as exc:  # noqa: BLE001
            self._clear_pending()
            self._update_primary(
                str(self.data.get("status") or ""),
                str(self.data.get("live_status") or ""),
                bool(self.data.get("session_alive", self.data.get("is_recording"))),
            )
            messagebox.showerror("操作失败", str(exc), parent=self.outer.winfo_toplevel())
            return
        self._pending_after_id = self.outer.after(1500, self._finish_pending)
        self.app.request_snapshot()

    def _finish_pending(self) -> None:
        self._pending_after_id = None
        self._pending_action = None
        try:
            if not self.outer.winfo_exists():
                return
        except tk.TclError:
            return
        self._update_primary(
            str(self.data.get("status") or ""),
            str(self.data.get("live_status") or ""),
            bool(self.data.get("session_alive", self.data.get("is_recording"))),
        )

    def _open_folder(self) -> None:
        open_path(self.data.get("folder") or "")

    def _edit(self) -> None:
        self.app.open_edit_dialog(str(self.data.get("room_id") or ""))



class RoomsPage(tk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bg=ui.CARD)
        self.app = app
        self.manager = app.manager
        self.selected_id = None
        self.detail = None
        self.rows = {}
        self.rooms = {}
        self.snapshot = {}
        self.samples = {}
        self.reading_times = {}
        self.covers = {}
        self.loading = set()
        self.inbox = queue.SimpleQueue()
        self.checking = False
        self.last_check = 0.
        self.visible = False
        self._build()

    @property
    def latest_path(self):
        if self.detail and self.detail.latest:
            return Path(self.detail.latest["path"])
        return None

    def _build(self):
        rail = tk.Frame(self, width=self.app.rail_width, bg=ui.SURFACE)
        rail.pack(side="left", fill="y")
        rail.pack_propagate(False)
        tk.Frame(self, bg=ui.BORDER, width=1).pack(side="left", fill="y")
        self.main = tk.Frame(self, bg=ui.CARD)
        self.main.pack(fill="both", expand=True, padx=31, pady=(20, 22))
        header = panel(rail, padx=21, pady=(19, 12))
        self.count = label(header, "直播间", bold=True)
        self.count.pack(side="left")
        self.live = label(header, color=ui.MUTED, size=9)
        self.live.pack(side="right")
        search = panel(rail, padx=16, pady=(0, 10))
        self.filter = ttk.Combobox(search, values=FILTERS, state="readonly", width=7, font=font(9))
        self.filter.current(0)
        self.filter.pack(side="right", padx=(6, 0))
        self.filter.bind("<<ComboboxSelected>>", self._sync)
        self.query = tk.StringVar()
        self.search = ttk.Entry(search, width=1, textvariable=self.query, font=font(9))
        self.search.pack(fill="x", expand=True)
        self.prompt = tk.Label(self.search, text="搜索主播或房间号", fg=ui.MUTED, font=font(9))
        self.prompt.configure(bg=ui.FIELD, cursor="xterm")
        self.prompt.bind("<Button-1>", lambda _: self.search.focus_set())
        self.search.bind("<FocusIn>", lambda _: self.prompt.place_forget())
        self.search.bind("<FocusOut>", self._prompt)
        self.search.bind("<Escape>", self._clear)
        self.query.trace_add("write", self._sync)
        self._prompt()

        foot = panel(rail, side="bottom", padx=20, pady=(10, 21))
        actions = panel(foot, pady=(0, 10))
        self.refresh_btn = ttk.Button(actions, text="刷新全部", command=self._refresh, style="Tab.TButton")
        self.refresh_btn.pack(side="left")
        self.stats = label(actions, size=9, color=ui.MUTED)
        self.stats.pack(side="right")
        tk.Frame(foot, height=1, bg=ui.BORDER).pack(fill="x", pady=(0, 11))
        storage = panel(foot)
        label(storage, "录制盘", ui.TEXT_SOFT, 9).pack(side="left")
        self.disk = label(storage, "正在读取…", ui.MUTED, 9)
        self.disk.pack(side="right")
        self.bar = tk.Canvas(foot, height=5, width=1, bd=0, highlightthickness=0, bg=ui.BORDER)
        self.fill = tk.Frame(self.bar, bg=ui.ACCENT)
        self.bar.pack(fill="x", pady=(8, 0))
        self.scroll = ScrollableFrame(rail, bg=ui.SURFACE)
        self.scroll.pack(fill="both", expand=True, padx=(12, 4))
        self.scroll.inner.columnconfigure(0, weight=1)
        self.scroll.canvas.configure(yscrollcommand=self._scrollbar)
        self.empty = tk.Frame(self.main, bg=ui.CARD)
        with Image.open(resource_path("assets/icon.png")) as icon:
            self.icon = ImageTk.PhotoImage(icon.resize((70, 70), Image.Resampling.LANCZOS))
        label(self.empty, image=self.icon).pack()
        self.headline = label(self.empty, size=16, bold=True)
        self.headline.pack(pady=(16, 8))
        self.hint = label(self.empty, color=ui.MUTED)
        self.hint.pack()
        self.cta = ttk.Button(self.empty, style="Primary.TButton")
        self.cta.pack(pady=(22, 0))

    def _scrollbar(self, start, end):
        bar = self.scroll.vbar
        if float(start) <= 0 and float(end) >= 1:
            bar.pack_forget()
        elif not bar.winfo_manager():
            bar.pack(side="right", fill="y", before=self.scroll.canvas)
        bar.set(start, end)

    def _prompt(self, *_):
        if not self.query.get() and self.focus_get() != self.search:
            self.prompt.place(x=9, rely=.5, anchor="w")

    def _clear(self, *_):
        self.filter.current(0)
        self.query.set("")
        self._prompt()

    def _matches(self, room):
        keyword = self.query.get().strip().casefold()
        if keyword and keyword not in " ".join(str(room.get(k) or "") for k in ("streamer", "room_id", "title")).casefold():
            return False
        return (True, room.get("live_status") in ("live", "replay"), room.get("is_recording"),
                room.get("live_status") == "offline", room.get("status") == "error")[self.filter.current()]

    def _refresh(self):
        try:
            self.manager.refresh()
        except Exception as exc:
            messagebox.showerror("刷新失败", str(exc), parent=self)
            return
        self.last_check = 0
        self.refresh_btn.configure(state="disabled", text="刷新中…")
        self.after(1000, lambda: self.refresh_btn.configure(state="normal", text="刷新全部"))
        self.app.request_snapshot()

    def _select(self, key):
        self.selected_id = key
        self._sync()

    def _row(self, key, index):
        if key not in self.rows:
            c = tk.Canvas(self.scroll.inner, height=max(68, int(self.winfo_fpixels(".60i"))),
                          width=1, bg=ui.SURFACE, bd=0, highlightthickness=0, cursor="hand2", takefocus=True)
            for event in ("<Button-1>", "<Return>", "<space>"):
                c.bind(event, lambda _, k=key: self._select(k))
            c.bind("<Configure>", lambda _, k=key: self._paint_row(k))
            c.bind("<FocusIn>", lambda _, k=key: self._select(k))
            c.bind("<Double-Button-1>", lambda _, k=key: self.app.open_edit_dialog(k))
            self.rows[key] = c
        c = self.rows[key]
        if getattr(c, "index", None) != index or not c.winfo_manager():
            c.grid(row=index, column=0, sticky="ew", padx=(0, 8))
            c.index = index
        self._paint_row(key)

    def _art(self, key):
        cached = self.covers.get(key)
        if cached and cached[0] == self.rooms[key].get("cover_url") and cached[1]:
            return cached[1]
        return landscape(sum(map(ord, key)) % len(SKIES))

    def _paint_row(self, key):
        if key not in self.rooms or key not in self.rows:
            return
        c = self.rows[key]
        w, h = c.winfo_width(), c.winfo_height()
        if w < 100:
            return
        selected = key == self.selected_id
        room = self.rooms[key]
        status, color = room_status(room)
        source = self._art(key)
        name = room.get("streamer") or key
        signature = (w, h, selected, status, color, name, id(source), ui.CARD)
        if getattr(c, "signature", None) == signature:
            return
        c.signature = signature
        c.delete("all")
        if selected:
            border = Image.new("RGB", (w, h-4), ui.BORDER)
            bg = rounded(border, border.size, 13)
            inside = rounded(Image.new("RGB", (w-2, h-6), ui.CARD), (w-2, h-6), 12)
            bg.paste(inside, (1, 1), inside)
            c.card = ImageTk.PhotoImage(bg)
            c.create_image(0, 2, anchor="nw", image=c.card)
        c.photo = ImageTk.PhotoImage(rounded(source, (50, 43), 9))
        c.create_image(11, h/2, anchor="w", image=c.photo)
        limit = max(8, int((w-154) / (self.winfo_fpixels("1i")/12)))
        lift = max(10, int(self.winfo_fpixels("0.10i")))
        c.create_text(71, h/2-lift, text=truncate(name, limit), fill=ui.TEXT, font=font(10, "bold"), anchor="w")
        c.create_text(71, h/2+lift+1, text=platform(room), fill=ui.MUTED, font=font(9), anchor="w")
        c.create_text(w-10, h/2, text="• " + status, fill=color, font=font(9), anchor="e")

    def _sync(self, *_):
        visible = [k for k, v in self.rooms.items() if self._matches(v)]
        if self.selected_id not in visible:
            self.selected_id = visible[0] if visible else None
            self.scroll.scroll_to_top()
        key = self.selected_id
        for k in list(self.rows):
            if k not in self.rooms:
                self.rows.pop(k).destroy()
                self.samples.pop(k, None)
                self.reading_times.pop(k, None)
                self.covers.pop(k, None)
            elif k not in visible:
                self.rows[k].grid_remove()
        for index, k in enumerate(visible):
            self._row(k, index)
        if self.detail and self.detail.data["room_id"] != key:
            self.detail.outer.destroy()
            self.detail = None
        if not key:
            filtered = bool(self.rooms)
            self.headline.configure(text="没有匹配的直播间" if filtered else "添加第一个直播间")
            self.hint.configure(text="试试其他房间号或主播名" if filtered else "粘贴直播间链接，选择全程录制或仅在跳舞时录制。")
            self.cta.configure(text="清除筛选" if filtered else "＋  添加直播间",
                               command=self._clear if filtered else self.app.open_add_dialog)
            self.empty.place(relx=.5, rely=.48, anchor="center")
            return
        self.empty.place_forget()
        settings = self.snapshot.get("settings", {})
        if not self.detail:
            self.detail = RoomCard(self.main, self.app, self.rooms[key], settings)
            self.detail.outer.pack(fill="both", expand=True)
            self.detail.show_latest(None)
            self.last_check = 0
        self.detail.art = self._art(key)
        self.detail.samples = self.samples.get(key, ())
        self.detail.update(self.rooms[key], settings)
        self._load_assets([key] + [k for k in visible if k != key])

    def _load_assets(self, keys):
        # Bounded concurrency, no extra stream connection. A failed cover falls back to artwork.
        for key in keys:
            if len(self.loading) >= 2:
                break
            url = self.rooms[key].get("cover_url")
            cached = self.covers.get(key)
            if not url or key in self.loading or (cached and cached[0] == url):
                continue
            self.loading.add(key)
            def fetch(k=key, u=url):
                try:
                    image = load_cover(self.manager, u)
                except Exception:
                    image = None
                self.inbox.put(("cover", k, (u, image)))
            threading.Thread(target=fetch, name="room-cover", daemon=True).start()

    def _background_info(self):
        key = self.selected_id
        if self.checking or time.monotonic() - self.last_check < 10:
            return
        self.checking = True
        self.last_check = time.monotonic()
        def work():
            disk = latest = None
            try:
                root = self.manager.record_root()
                while not root.exists() and root.parent != root:
                    root = root.parent
                disk = shutil.disk_usage(root)
                if key:
                    latest = self.manager.library.latest(key, self.manager.active_paths())
            except (OSError, RuntimeError):
                pass
            finally:
                self.inbox.put(("info", key, (disk, latest)))
        threading.Thread(target=work, daemon=True, name="room-info").start()

    def _receive(self):
        while not self.inbox.empty():
            kind, key, data = self.inbox.get_nowait()
            if kind == "cover":
                self.loading.discard(key)
                if key in self.rooms and self.rooms[key].get("cover_url") == data[0]:
                    self.covers[key] = data
            else:
                self.checking = False
                disk, latest = data
                self.disk.configure(text=f"可用 {human_size(disk.free)}" if disk else "暂不可用")
                self.fill.place(relheight=1, relwidth=disk.used/disk.total if disk and disk.total else 0)
                if self.detail and key == self.selected_id:
                    self.detail.show_latest(latest)
                elif key != self.selected_id:
                    self.last_check = 0

    def apply_snapshot(self, snapshot):
        rooms = snapshot.get("rooms") or []
        counts = snapshot.get("counts") or {}
        stats = snapshot.get("stats") or {}
        if (self.snapshot.get("counts") != counts or self.snapshot.get("stats") != stats
                or self.snapshot.get("record_root") != snapshot.get("record_root")):
            self.last_check = 0
        self.snapshot = snapshot
        self.rooms = {r["room_id"]: r for r in rooms}
        for key, room in self.rooms.items():
            d = room.get("dance") or {}
            if d.get("running") and d.get("connected"):
                stamp = d.get("updated_at")
                if not stamp or self.reading_times.get(key) != stamp:
                    self.samples.setdefault(key, deque(maxlen=57)).append(d.get("score", 0))
                    self.reading_times[key] = stamp
            else:
                self.samples.pop(key, None)
                self.reading_times.pop(key, None)
        if not self.visible:
            return
        self.count.configure(text=f"直播间   {len(rooms)}")
        self.live.configure(text=f"{counts.get('live', 0)} 直播   ·   {counts.get('recording', 0)} 录制中")
        self.stats.configure(text=f"本次 {stats.get('files', 0)} 份  ·  {human_size(stats.get('bytes') or 0)}")
        self._receive()
        self._sync()
        self._background_info()

    def apply_theme(self):
        self._sync()

    def on_show(self):
        self.visible = True
        self.scroll.enable_wheel()
        self.last_check = 0
        self.apply_snapshot(self.snapshot)

    def on_hide(self):
        self.visible = False
        self.scroll.disable_wheel()

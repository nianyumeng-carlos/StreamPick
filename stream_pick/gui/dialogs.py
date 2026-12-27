"""添加直播间 / 编辑直播间 对话框。"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any, Callable

from ..danmaku import PROVIDERS
from ..models import RoomInfo
from ..platforms import platform_info, room_native_id, room_platform
from .theme import ui, FONT_FAMILY, apply_dark_titlebar, font
from .widgets import ScrollableFrame, center_window, chat_switch, open_path, truncate

AUTO_LABEL = "自动选择"
RECORD_MODE_ALWAYS = "全程录制"
RECORD_MODE_DANCE = "仅跳舞时录制"
RECORD_MODE_VALUES = [RECORD_MODE_ALWAYS, RECORD_MODE_DANCE]


def _status_palette(status: str) -> tuple[str, str]:
    if status == "live":
        return "直播中", ui.GREEN
    if status == "replay":
        return "轮播中", ui.PURPLE
    return "未开播", ui.MUTED


class AddRoomDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc, manager: Any) -> None:
        super().__init__(parent)
        self.title("添加直播间")
        self.configure(bg=ui.BG)
        self.resizable(False, False)
        self.transient(parent)
        self.manager = manager
        self.info: RoomInfo | None = None
        self.room: Any = None
        self._busy = False
        self._queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._placeholder = "输入直播间链接或 平台:房间号，例如 douyu:9999"
        self._placeholder_active = True
        self._closed = False
        self._build()
        self.update_idletasks()
        width = min(max(620, self.scroller.inner.winfo_reqwidth()+72), self.winfo_screenwidth()-36)
        height = min(max(700, self.scroller.inner.winfo_reqheight()+self.footer.winfo_reqheight()+50),
                     self.winfo_screenheight()-100)
        center_window(self, parent, width, height)
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Escape>", lambda _e: self._cancel())
        apply_dark_titlebar(self)
        self.grab_set()
        self.after(80, self._tick)
        self.after(120, self.entry.focus_set)

    # ------------------------------------------------------------------ UI
    def _build(self) -> None:
        outer = tk.Frame(self, bg=ui.BG)
        outer.pack(fill="both", expand=True, padx=22, pady=13)
        self.scroller = ScrollableFrame(outer, bg=ui.BG)
        self.bind("<MouseWheel>", self.scroller._on_wheel)
        wrap = self.scroller.inner

        tk.Label(
            wrap, text="添加直播间", bg=ui.BG, fg=ui.TEXT, font=font(17, "bold"), anchor="w"
        ).pack(fill="x")
        tk.Label(
            wrap,
            text="支持虎牙、斗鱼、B站、抖音、TikTok、YouTube、快手、小红书、PandaTV。",
            bg=ui.BG,
            fg=ui.MUTED,
            font=font(9),
            anchor="w",
        ).pack(fill="x", pady=(4, 14))

        row = tk.Frame(wrap, bg=ui.BG)
        row.pack(fill="x")
        self.entry = ttk.Entry(row, font=font(11))
        self.entry.pack(side="left", fill="x", expand=True, ipady=3)
        self.entry.insert(0, self._placeholder)
        self.entry.configure(foreground=ui.MUTED)
        self.entry.bind("<FocusIn>", self._on_focus_in)
        self.entry.bind("<FocusOut>", self._on_focus_out)
        self.entry.bind("<Return>", lambda _e: self._query())
        self.query_button = ttk.Button(
            row, text="查询直播间", style="Accent.TButton", command=self._query
        )
        self.query_button.pack(side="left", padx=(10, 0))

        self.status_label = tk.Label(
            wrap, text="", bg=ui.BG, fg=ui.MUTED, font=font(9), anchor="w", justify="left"
        )
        self.status_label.pack(fill="x", pady=(7, 8))

        # 预览卡片
        preview = tk.Frame(
            wrap, bg=ui.CARD, highlightbackground=ui.BORDER, highlightthickness=1
        )
        preview.pack(fill="x")
        inner = tk.Frame(preview, bg=ui.CARD)
        inner.pack(fill="x", padx=16, pady=14)
        self.name_label = tk.Label(
            inner, text="等待查询", bg=ui.CARD, fg=ui.TEXT, font=font(12, "bold"), anchor="w"
        )
        self.name_label.grid(row=0, column=0, sticky="w")
        self.title_label = tk.Label(
            inner,
            text="查询后在这里预览主播与直播状态",
            bg=ui.CARD,
            fg=ui.TEXT_SOFT,
            font=font(10),
            anchor="w",
            justify="left",
            wraplength=470,
        )
        self.title_label.grid(row=1, column=0, sticky="w", pady=(5, 4))
        self.meta_label = tk.Label(
            inner, text="房间号 —", bg=ui.CARD, fg=ui.MUTED, font=font(9), anchor="w"
        )
        self.meta_label.grid(row=2, column=0, sticky="w")
        self.status_pill = tk.Label(
            inner,
            text="",
            bg=ui.CARD,
            fg=ui.MUTED,
            font=font(9, "bold"),
            padx=8,
            pady=2,
        )
        self.status_pill.grid(row=0, column=1, sticky="ne", padx=(8, 0))
        inner.grid_columnconfigure(0, weight=1)

        # 偏好
        tk.Label(
            wrap, text="录制偏好", bg=ui.BG, fg=ui.TEXT, font=font(11, "bold"), anchor="w"
        ).pack(fill="x", pady=(18, 8))
        options = tk.Frame(
            wrap, bg=ui.CARD, highlightbackground=ui.BORDER, highlightthickness=1
        )
        options.pack(fill="x")
        body = tk.Frame(options, bg=ui.CARD)
        body.pack(fill="x", padx=16, pady=12)

        checks = tk.Frame(body, bg=ui.CARD)
        checks.grid(row=0, column=0, columnspan=3, sticky="w")
        self.auto_var = tk.BooleanVar(value=True)
        self.replay_var = tk.BooleanVar(value=False)
        self.chat_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            checks,
            text="自动监控并录制",
            variable=self.auto_var,
            style="Card.TCheckbutton",
        ).pack(side="left")
        ttk.Checkbutton(
            checks,
            text="录制轮播/重播",
            variable=self.replay_var,
            style="Card.TCheckbutton",
        ).pack(side="left", padx=(22, 0))

        self.chat = chat_switch(checks, self.chat_var, state="disabled")
        self.chat.pack(side="left", padx=(14, 0))

        tk.Label(body, text="录制模式", bg=ui.CARD, fg=ui.TEXT_SOFT, font=font(10)).grid(
            row=1, column=0, sticky="w", pady=(12, 0)
        )
        self.mode_var = tk.StringVar(value=RECORD_MODE_ALWAYS)
        self.mode_combo = ttk.Combobox(
            body,
            textvariable=self.mode_var,
            values=RECORD_MODE_VALUES,
            state="readonly",
            width=24,
        )
        self.mode_combo.grid(row=1, column=1, sticky="w", padx=(14, 0), pady=(12, 0))

        tk.Label(body, text="画质", bg=ui.CARD, fg=ui.TEXT_SOFT, font=font(10)).grid(
            row=2, column=0, sticky="w", pady=(10, 0)
        )
        self.quality_var = tk.StringVar(value=AUTO_LABEL)
        self.quality_combo = ttk.Combobox(
            body,
            textvariable=self.quality_var,
            values=[AUTO_LABEL],
            state="readonly",
            width=24,
        )
        self.quality_combo.grid(row=2, column=1, sticky="w", padx=(14, 0), pady=(10, 0))

        tk.Label(body, text="线路", bg=ui.CARD, fg=ui.TEXT_SOFT, font=font(10)).grid(
            row=3, column=0, sticky="w", pady=(10, 0)
        )
        self.cdn_var = tk.StringVar(value=AUTO_LABEL)
        self.cdn_combo = ttk.Combobox(
            body,
            textvariable=self.cdn_var,
            values=[AUTO_LABEL],
            state="readonly",
            width=24,
        )
        self.cdn_combo.grid(row=3, column=1, sticky="w", padx=(14, 0), pady=(10, 0))
        tk.Label(
            body,
            text="线路保持“自动选择”时，会按线路优先级自动尝试可用 CDN。\n"
            "“仅跳舞时录制”会先用低画质检测动作，确认跳舞后才开始录制。",
            bg=ui.CARD,
            fg=ui.MUTED,
            font=font(9),
            justify="left",
        ).grid(row=4, column=0, columnspan=3, sticky="w", pady=(10, 0))

        # 底部按钮
        self.footer = footer = tk.Frame(outer, bg=ui.BG)
        footer.pack(side="bottom", fill="x", pady=(10, 0))
        self.scroller.pack(fill="both", expand=True)
        self.add_button = ttk.Button(
            footer, text="添加到列表", style="Accent.TButton", command=self._add, state="disabled"
        )
        self.add_button.pack(side="right")
        ttk.Button(footer, text="取消", style="Ghost.TButton", command=self._cancel).pack(
            side="right", padx=(0, 10)
        )

    # ---------------------------------------------------------- placeholder
    def _on_focus_in(self, _event: tk.Event) -> None:
        if self._placeholder_active:
            self.entry.delete(0, "end")
            self.entry.configure(foreground=ui.TEXT)
            self._placeholder_active = False

    def _on_focus_out(self, _event: tk.Event) -> None:
        if not self.entry.get().strip():
            self.entry.insert(0, self._placeholder)
            self.entry.configure(foreground=ui.MUTED)
            self._placeholder_active = True

    def _current_ref(self) -> str:
        text = self.entry.get().strip()
        if self._placeholder_active or text == self._placeholder:
            return ""
        return text

    # ------------------------------------------------------------- querying
    def _set_status(self, text: str, color: str | None = None) -> None:
        self.status_label.configure(text=truncate(text, 110), fg=color or ui.MUTED)

    def _query(self) -> None:
        if self._busy:
            return
        ref = self._current_ref()
        if not ref:
            self._set_status("请输入直播间链接或房间号。", ui.YELLOW)
            self.entry.focus_set()
            return
        self._busy = True
        self.info = None
        self.chat.configure(state="disabled")
        self.chat_var.set(False)
        self.add_button.configure(state="disabled")
        self.query_button.configure(state="disabled")
        self._reset_preview()
        self._set_status("正在查询直播间信息，请稍候…", ui.MUTED)
        self.entry.configure(state="disabled")

        def worker() -> None:
            try:
                info = self.manager.resolve_room(ref)
            except Exception as exc:  # noqa: BLE001
                self._queue.put(("error", exc))
            else:
                self._queue.put(("ok", info))

        threading.Thread(target=worker, name="gui-resolve-room", daemon=True).start()

    def _reset_preview(self) -> None:
        self.name_label.configure(text="等待查询")
        self.title_label.configure(text="查询后在这里预览主播与直播状态")
        self.meta_label.configure(text="房间号 —")
        self.status_pill.configure(text="", bg=ui.CARD, fg=ui.MUTED)

    def _tick(self) -> None:
        if self._closed:
            return
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "ok":
                    self._on_query_ok(payload)
                else:
                    self._on_query_error(payload)
        except queue.Empty:
            pass
        self.after(100, self._tick)

    def _finish_query(self) -> None:
        self._busy = False
        self.query_button.configure(state="normal")
        self.entry.configure(state="normal")

    def _on_query_ok(self, info: RoomInfo) -> None:
        self._finish_query()
        self.info = info
        supported = info.platform in PROVIDERS
        self.chat.configure(state="normal" if supported else "disabled",
                            text="同步录制弹幕" if supported else "暂不支持弹幕")
        if not supported:
            self.chat_var.set(False)
        name = info.streamer or "未知主播"
        status_text, color = _status_palette(info.status)
        platform = platform_info(info.platform)
        native = info.native_id or room_native_id(info.room_id)
        self.name_label.configure(text=truncate(name, 28))
        self.title_label.configure(text=truncate(info.title or "（无标题）", 46))
        self.meta_label.configure(
            text=f"{platform.name} · 房间 {native} · {len(info.lines)} 条线路 · {len(info.qualities)} 种画质"
        )
        self.status_pill.configure(text=status_text, fg=color)

        quality_names: list[str] = []
        for quality in info.qualities:
            if quality.name not in quality_names:
                quality_names.append(quality.name)
        cdn_names: list[str] = []
        for line in info.lines:
            if line.cdn not in cdn_names:
                cdn_names.append(line.cdn)

        self.quality_combo.configure(values=[AUTO_LABEL] + quality_names)
        self.cdn_combo.configure(values=[AUTO_LABEL] + cdn_names)
        settings = self.manager.get_settings()
        preferred_quality = (settings.default_quality or "auto").strip()
        preferred_cdn = (settings.prefer_cdn or "auto").strip()
        self.quality_var.set(
            preferred_quality if preferred_quality in quality_names else AUTO_LABEL
        )
        self.cdn_var.set(preferred_cdn if preferred_cdn in cdn_names else AUTO_LABEL)
        self.add_button.configure(state="normal")

        if info.status == "offline":
            self._set_status("直播间当前未开播，添加后会持续监控，开播时自动录制。", ui.MUTED)
        elif info.status == "replay":
            self._set_status("直播间当前为轮播；如需录制，请勾选“同时录制轮播/重播”。", ui.MUTED)
        elif not info.lines:
            self._set_status("当前为直播状态，但未获取到可用直播流（可能是特殊直播）。", ui.YELLOW)
        else:
            self._set_status("查询成功，请确认录制偏好后添加到列表。", ui.GREEN)

    def _on_query_error(self, exc: BaseException) -> None:
        self._finish_query()
        self.info = None
        self.chat.configure(state="disabled")
        self.chat_var.set(False)
        self._reset_preview()
        self.add_button.configure(state="disabled")
        message = str(exc) or exc.__class__.__name__
        self._set_status(f"查询失败：{message}", ui.RED)

    # ---------------------------------------------------------------- actions
    def _add(self) -> None:
        if self.info is None or self._busy:
            return
        quality = self.quality_var.get()
        quality = "auto" if quality == AUTO_LABEL else quality
        cdn = self.cdn_var.get()
        cdn = "auto" if cdn == AUTO_LABEL else cdn
        try:
            room = self.manager.add_room(
                self.info,
                auto_record=bool(self.auto_var.get()),
                quality=quality,
                cdn=cdn,
                record_replay=bool(self.replay_var.get()),
                record_danmaku=bool(self.chat_var.get()),
                record_mode=(
                    "dance" if self.mode_var.get() == RECORD_MODE_DANCE else "always"
                ),
            )
        except Exception as exc:  # noqa: BLE001
            self._set_status(f"添加失败：{exc}", ui.RED)
            return
        self.room = room
        self._close()

    def _cancel(self) -> None:
        self._close()

    def _close(self) -> None:
        self._closed = True
        try:
            self.grab_release()
        except Exception:  # noqa: BLE001
            pass
        self.destroy()

    def show(self) -> Any:
        self.wait_window(self)
        return self.room


class EditRoomDialog(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Misc,
        manager: Any,
        data: dict[str, Any],
        on_changed: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.title("直播间设置")
        self.configure(bg=ui.BG)
        self.resizable(False, False)
        self.transient(parent)
        self.manager = manager
        self.data = data
        self.room_id = str(data.get("room_id") or "")
        self._on_changed = on_changed
        self._closed = False
        self._build()
        self.update_idletasks()
        width = min(max(620, self.scroller.inner.winfo_reqwidth()+72), self.winfo_screenwidth()-36)
        height = min(self.scroller.inner.winfo_reqheight()+self.footer_height()+48, self.winfo_screenheight()-100)
        center_window(self, parent, width, height)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Escape>", lambda _e: self._close())
        apply_dark_titlebar(self)
        self.grab_set()

    def _build(self) -> None:
        data = self.data
        outer = tk.Frame(self, bg=ui.BG)
        outer.pack(fill="both", expand=True, padx=22, pady=13)
        self.scroller = ScrollableFrame(outer, bg=ui.BG)
        self.bind("<MouseWheel>", self.scroller._on_wheel)
        wrap = self.scroller.inner

        head = tk.Frame(wrap, bg=ui.BG)
        head.pack(fill="x")
        platform = platform_info(room_platform(self.room_id))
        title_box = tk.Frame(head, bg=ui.BG)
        title_box.pack(side="left", fill="x", expand=True)
        tk.Label(
            title_box,
            text=truncate(data.get("streamer") or "未知主播", 28),
            bg=ui.BG,
            fg=ui.TEXT,
            font=font(15, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            title_box,
            text=f"{platform.name} · 房间 {room_native_id(self.room_id)}",
            bg=ui.BG,
            fg=ui.MUTED,
            font=font(9),
            anchor="w",
        ).pack(fill="x", pady=(2, 0))
        tk.Label(
            wrap,
            text=truncate(data.get("title") or "（暂无直播标题）", 48),
            bg=ui.CARD,
            fg=ui.TEXT_SOFT,
            font=font(10),
            anchor="w",
            justify="left",
            padx=12,
            pady=9,
            wraplength=510,
        ).pack(fill="x", pady=(7, 8))

        section = tk.Frame(
            wrap, bg=ui.CARD, highlightbackground=ui.BORDER, highlightthickness=1
        )
        section.pack(fill="x")
        body = tk.Frame(section, bg=ui.CARD)
        body.pack(fill="x", padx=16, pady=12)

        checks = tk.Frame(body, bg=ui.CARD)
        checks.grid(row=0, column=0, columnspan=2, sticky="w")
        self.auto_var = tk.BooleanVar(value=bool(data.get("auto_record", True)))
        self.replay_var = tk.BooleanVar(value=bool(data.get("record_replay", False)))
        ttk.Checkbutton(
            checks, text="自动监控并录制", variable=self.auto_var, style="Card.TCheckbutton"
        ).pack(side="left")
        ttk.Checkbutton(
            checks,
            text="录制轮播/重播",
            variable=self.replay_var,
            style="Card.TCheckbutton",
        ).pack(side="left", padx=(22, 0))

        qualities = [str(item) for item in (data.get("qualities") or []) if item]
        cdns = [str(item) for item in (data.get("cdns") or []) if item]
        current_quality = str(data.get("quality") or "auto")
        current_cdn = str(data.get("cdn") or "auto")
        if current_quality != "auto" and current_quality not in qualities:
            qualities.append(current_quality)
        if current_cdn != "auto" and current_cdn not in cdns:
            cdns.append(current_cdn)

        tk.Label(body, text="录制模式", bg=ui.CARD, fg=ui.TEXT_SOFT, font=font(10)).grid(
            row=1, column=0, sticky="w", pady=(13, 0)
        )
        current_mode = str(data.get("record_mode") or "always")
        self.mode_var = tk.StringVar(
            value=RECORD_MODE_DANCE if current_mode == "dance" else RECORD_MODE_ALWAYS
        )
        self.mode_combo = ttk.Combobox(
            body,
            textvariable=self.mode_var,
            values=RECORD_MODE_VALUES,
            state="readonly",
            width=26,
        )
        self.mode_combo.grid(row=1, column=1, sticky="w", padx=(14, 0), pady=(13, 0))

        tk.Label(body, text="录制画质", bg=ui.CARD, fg=ui.TEXT_SOFT, font=font(10)).grid(
            row=2, column=0, sticky="w", pady=(10, 0)
        )
        self.quality_var = tk.StringVar(
            value=AUTO_LABEL if current_quality == "auto" else current_quality
        )
        self.quality_combo = ttk.Combobox(
            body,
            textvariable=self.quality_var,
            values=[AUTO_LABEL] + qualities,
            state="readonly",
            width=26,
        )
        self.quality_combo.grid(row=2, column=1, sticky="w", padx=(14, 0), pady=(10, 0))

        tk.Label(body, text="首选线路", bg=ui.CARD, fg=ui.TEXT_SOFT, font=font(10)).grid(
            row=3, column=0, sticky="w", pady=(10, 0)
        )
        self.cdn_var = tk.StringVar(value=AUTO_LABEL if current_cdn == "auto" else current_cdn)
        self.cdn_combo = ttk.Combobox(
            body,
            textvariable=self.cdn_var,
            values=[AUTO_LABEL] + cdns,
            state="readonly",
            width=26,
        )
        self.cdn_combo.grid(row=3, column=1, sticky="w", padx=(14, 0), pady=(10, 0))

        if not qualities and not cdns:
            tk.Label(
                body,
                text="提示：直播间当前未开播时暂无画质/线路列表，可先刷新后再编辑。",
                bg=ui.CARD,
                fg=ui.MUTED,
                font=font(9),
                wraplength=500,
                justify="left",
            ).grid(row=4, column=0, columnspan=2, sticky="w", pady=(10, 0))

        room = self.manager.get_room(self.room_id)
        supported = room.platform in PROVIDERS
        self.chat_var = tk.BooleanVar(value=room.record_danmaku and supported)
        self.chat = chat_switch(checks, self.chat_var, text="同步录制弹幕" if supported else "暂不支持弹幕",
                                state="normal" if supported else "disabled")
        self.chat.pack(side="left", padx=(14, 0))
        row = tk.Frame(body, bg=ui.CARD)
        row.grid(row=5, column=0, columnspan=2, sticky="w", pady=(12, 0))
        levels = {"": "跟随全局", "low": "低", "normal": "标准", "high": "高"}
        self.levels = {v: k for k, v in levels.items()}
        self.level = tk.StringVar(value=levels.get(room.dance_sensitivity, "跟随全局"))
        tk.Label(row, text="跳舞灵敏度", bg=ui.CARD, fg=ui.TEXT_SOFT, font=font(9)).pack(side="left")
        ttk.Combobox(row, values=list(self.levels), textvariable=self.level,
                     state="readonly", width=8).pack(side="left", padx=(6, 12))
        self.timers = {}
        for key, label, low, high, default in [
            ("dance_start_seconds", "确认", 2, 60, 0), ("dance_stop_seconds", "收尾", 5, 300, 0),
            ("pre_roll_seconds", "预录", 0, 30, -1),
        ]:
            value = getattr(room, key)
            var = tk.StringVar(value="" if value == default else str(value))
            tk.Label(row, text=label, bg=ui.CARD, fg=ui.TEXT_SOFT, font=font(9)).pack(side="left")
            ttk.Entry(row, textvariable=var, width=5).pack(side="left", padx=(4, 8))
            self.timers[key] = (var, label, low, high, default)
        tk.Label(body, text="单位为秒，留空跟随全局。确认 2–60，收尾 5–300，预录 0–30。",
                 bg=ui.CARD, fg=ui.MUTED, font=font(9)).grid(row=6, column=0, columnspan=2, sticky="w", pady=(6, 0))

        tk.Label(body, text="自动录制时段", bg=ui.CARD, fg=ui.TEXT_SOFT, font=font(10)).grid(
            row=7, column=0, sticky="w", pady=(10, 0))
        self.window = tk.StringVar(value=room.schedule)
        ttk.Entry(body, textvariable=self.window, width=30).grid(
            row=7, column=1, sticky="w", padx=(14, 0), pady=(10, 0))
        tk.Label(body, text="留空全天。例 18:00-02:00，多个时段用逗号隔开。到点结束自动录制。",
                 bg=ui.CARD, fg=ui.MUTED, font=font(9)).grid(
            row=8, column=0, columnspan=2, sticky="w", pady=(4, 0))

        # 保存目录
        folder = str(data.get("folder") or "")
        box = tk.Frame(
            wrap, bg=ui.CARD, highlightbackground=ui.BORDER, highlightthickness=1
        )
        box.pack(fill="x", pady=(8, 0))
        fbody = tk.Frame(box, bg=ui.CARD)
        fbody.pack(fill="x", padx=16, pady=7)
        tk.Label(fbody, text="录制目录", bg=ui.CARD, fg=ui.TEXT_SOFT, font=font(10)).pack(
            anchor="w"
        )
        path_row = tk.Frame(fbody, bg=ui.CARD)
        path_row.pack(fill="x", pady=(5, 0))
        tk.Label(
            path_row,
            text=truncate(folder or "—", 54),
            bg=ui.CARD,
            fg=ui.MUTED,
            font=font(9),
            anchor="w",
        ).pack(side="left", fill="x", expand=True)
        ttk.Button(
            path_row,
            text="打开目录",
            style="TinyGhost.TButton",
            command=lambda: open_path(folder),
        ).pack(side="right")

        self.footer = footer = tk.Frame(outer, bg=ui.BG)
        footer.pack(side="bottom", fill="x", pady=(10, 0))
        ttk.Button(
            footer, text="移除直播间", style="Remove.TButton", command=self._remove
        ).pack(side="left")
        ttk.Button(
            footer, text="保存设置", style="Accent.TButton", command=self._save
        ).pack(side="right")
        ttk.Button(footer, text="取消", style="Ghost.TButton", command=self._close).pack(
            side="right", padx=(0, 10)
        )

        self.status_label = tk.Label(
            outer, text="", bg=ui.BG, fg=ui.MUTED, font=font(9), anchor="w"
        )
        self.status_label.pack(side="bottom", fill="x", pady=(8, 0))
        self.scroller.pack(fill="both", expand=True)

    def footer_height(self):
        return self.footer.winfo_reqheight() + self.status_label.winfo_reqheight()

    def _save(self) -> None:
        quality = self.quality_var.get()
        quality = "auto" if quality == AUTO_LABEL else quality
        cdn = self.cdn_var.get()
        cdn = "auto" if cdn == AUTO_LABEL else cdn
        try:
            detection = {"dance_sensitivity": self.levels[self.level.get()]}
            for key, (var, label, low, high, default) in self.timers.items():
                raw = var.get().strip()
                if raw and (not raw.isdecimal() or not low <= int(raw) <= high):
                    raise ValueError(f"{label}时间应为 {low}–{high} 秒")
                detection[key] = int(raw) if raw else default
            self.manager.update_room(
                self.room_id,
                detection=detection,
                time_window=self.window.get(),
                auto_record=bool(self.auto_var.get()),
                quality=quality,
                cdn=cdn,
                record_replay=bool(self.replay_var.get()),
                record_danmaku=bool(self.chat_var.get()),
                record_mode=(
                    "dance" if self.mode_var.get() == RECORD_MODE_DANCE else "always"
                ),
            )
        except Exception as exc:  # noqa: BLE001
            self.status_label.configure(text=f"保存失败：{exc}", fg=ui.RED)
            return
        if self._on_changed is not None:
            try:
                self._on_changed()
            except Exception:  # noqa: BLE001
                pass
        self._close()

    def _remove(self) -> None:
        name = self.data.get("streamer") or self.room_id
        if not messagebox.askyesno(
            "移除直播间",
            f"确定从列表中移除「{name}」（房间 {self.room_id}）吗？\n"
            "如果正在录制，当前录制会被停止并保存已录内容。",
            parent=self,
        ):
            return
        try:
            self.manager.remove_room(self.room_id)
        except Exception as exc:  # noqa: BLE001
            self.status_label.configure(text=f"移除失败：{exc}", fg=ui.RED)
            return
        if self._on_changed is not None:
            try:
                self._on_changed()
            except Exception:  # noqa: BLE001
                pass
        self._close()

    def _close(self) -> None:
        self._closed = True
        try:
            self.grab_release()
        except Exception:  # noqa: BLE001
            pass
        self.destroy()

    def show(self) -> None:
        self.wait_window(self)


# 避免未使用告警（保留给未来主题切换使用的颜色）
_ = (ui.ACCENT, ui.ACCENT_TEXT, ui.CARD_HOVER, ui.FIELD, ui.SURFACE)

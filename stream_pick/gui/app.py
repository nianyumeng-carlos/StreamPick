"""图形界面主窗口。"""

from __future__ import annotations

import argparse
import ctypes
import logging
import queue
import sqlite3
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any

from .. import APP_DISPLAY_NAME, __version__
from ..app_paths import get_app_dir, default_log_dir, prepare_default_config, resource_path
from ..logging_setup import setup_logging
from ..manager import RecorderManager
from ..naming import human_size
from ..winstartup import migrate_legacy_launch_entry
from .artwork import glyph
from .dialogs import AddRoomDialog, EditRoomDialog
from .logs_page import LogsPage
from .rooms_page import RoomsPage
from .settings_page import SettingsPage
from ..jobs import ExportQueue
from .jobs_page import JobsPage
from .review import ReviewPage
from .studio import Studio
from .theme import (DARK, apply_dark_titlebar, enable_dpi_awareness, font, recolor,
                    set_app_user_model_id, setup_theme, ui)
from .widgets import truncate

log = logging.getLogger("stream_pick")

WINDOW_TITLE = "拾流 StreamPick"
MUTEX_NAME = "Local\\StreamPick.GUI.v1"
RAIL_WIDTH = 296

_SINGLE_INSTANCE_HANDLE: Any = None


# -------------------------------------------------------------- native helpers
def _win_message_box(title: str, message: str, flags: int) -> int:
    if sys.platform != "win32":
        return 0
    try:
        user32 = ctypes.windll.user32
        user32.MessageBoxW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_uint,
        ]
        user32.MessageBoxW.restype = ctypes.c_int
        return int(user32.MessageBoxW(None, message, title, flags))
    except Exception:  # noqa: BLE001
        return 0


def _show_info(message: str, title: str = WINDOW_TITLE) -> None:
    if _win_message_box(title, message, 0x40 | 0x40000 | 0x10000) == 0:
        try:
            print(f"{title}: {message}", file=sys.stderr)
        except Exception:  # noqa: BLE001
            pass


def _show_error(message: str, title: str = WINDOW_TITLE) -> None:
    if _win_message_box(title, message, 0x10 | 0x40000 | 0x10000) == 0:
        try:
            print(f"{title}: {message}", file=sys.stderr)
        except Exception:  # noqa: BLE001
            pass


def _show_yes_no(title: str, message: str) -> bool:
    if sys.platform == "win32":
        result = _win_message_box(title, message, 0x4 | 0x30 | 0x40000 | 0x10000)
        if result:
            return result == 6  # IDYES
    return messagebox.askyesno(title, message)


def _acquire_single_instance(preview=False) -> tuple[bool, Any]:
    if sys.platform != "win32":
        return True, None
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        handle = kernel32.CreateMutexW(None, 0, MUTEX_NAME + (".Preview" if preview else ""))
        last_error = ctypes.get_last_error()
        if not handle:
            return True, None
        if last_error == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            return False, None
        return True, handle
    except Exception:  # noqa: BLE001
        return True, None


def _release_single_instance(handle: Any) -> None:
    if not handle or sys.platform != "win32":
        return
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        kernel32.CloseHandle(handle)
    except Exception:  # noqa: BLE001
        pass


def _focus_existing_window() -> None:
    if sys.platform != "win32":
        return
    try:
        user32 = ctypes.windll.user32
        user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        user32.FindWindowW.restype = ctypes.c_void_p
        hwnd = user32.FindWindowW(None, WINDOW_TITLE)
        if hwnd:
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
    except Exception:  # noqa: BLE001
        pass


def _make_tray_image() -> Any:
    from PIL import Image, ImageDraw

    icon_path = resource_path("assets/icon.png")
    if icon_path.is_file():
        try:
            with Image.open(icon_path) as opened:
                return opened.convert("RGBA").resize((64, 64), Image.LANCZOS)
        except Exception:  # noqa: BLE001
            pass
    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((2, 2, 62, 62), radius=16, fill=(255, 138, 31, 255))
    draw.ellipse((14, 14, 50, 50), fill=(255, 247, 240, 255))
    draw.polygon([(28, 22), (28, 42), (44, 32)], fill=(255, 138, 31, 255))
    return image


class StreamPickApp:
    def __init__(self, root: tk.Tk, config_path: Path, minimized: bool = False, *, preview=False) -> None:
        self.preview = preview
        self.root = root
        self.config_path = Path(config_path)
        self.minimized = bool(minimized)
        self.log_dir = default_log_dir(self.config_path)
        self.log_queue: queue.Queue[tuple[int, str]] = queue.Queue()
        self._event_queue: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue()
        self._tray_queue: queue.Queue[str] = queue.Queue()

        self._quitting = False
        self._shutdown_done = False
        self._force_snapshot = False
        self._tick_after: str | None = None
        self._last_tick_error = 0.0
        self._refresh_review_at = 0.
        self._last_snapshot: dict[str, Any] | None = None
        self._current_page: str | None = None
        self._ffmpeg_ready: bool | None = None
        self._window_hidden = False
        self._titlebar_applied = False
        self._dialog_open = False
        self._tray_hint_shown = False
        self._minimize_to_tray = True
        self._notify_enabled = True
        self.tray: Any = None
        self._tray_thread: threading.Thread | None = None
        self._brand_icon: Any = None
        self._window_icon: Any = None
        self.manager: RecorderManager | None = None

        self._configure_window()
        setup_logging(self.log_dir, ui_sink=self._enqueue_log)
        log.info("启动图形界面（配置：%s）", self.config_path)
        log.info("日志目录：%s", self.log_dir)

        self.manager = RecorderManager(self.config_path, event_hook=self._on_manager_event)
        try:
            settings = self.manager.get_settings()
            self.dark = settings.dark_mode
            setup_theme(root, self.dark)
            self._minimize_to_tray = bool(settings.minimize_to_tray)
            self._notify_enabled = bool(settings.notify)
            try:
                if not self.preview:
                    migrate_legacy_launch_entry(bool(settings.launch_at_startup))
            except Exception:  # noqa: BLE001
                log.exception("迁移旧版开机启动项时出错")

            self._build_ui()
            if not self.preview:
                self._create_tray()
            self.root.protocol("WM_DELETE_WINDOW", self._on_close_requested)
            self._bind_shortcuts()
            self._tick()
            self._finalize_startup()
        except Exception:
            self.shutdown()
            raise

    # ---------------------------------------------------------------- logging
    def _enqueue_log(self, levelno: int, text: str) -> None:
        self.log_queue.put((levelno, text))

    def _on_manager_event(self, kind: str, payload: dict[str, Any]) -> None:
        # 管理器/录制线程中调用：只入队，不能直接碰 Tk。
        self._event_queue.put((kind, dict(payload)))

    # ---------------------------------------------------------------- window
    def _configure_window(self) -> None:
        root = self.root
        root.title(WINDOW_TITLE + (f"  ·  {__version__} 独立预览" if self.preview else ""))
        root.configure(bg=ui.BG)
        scale = max(1., root.winfo_fpixels("1i") / 144)
        width, height = round(1180 * scale), round(760 * scale)
        try:
            screen_w = root.winfo_screenwidth()
            screen_h = root.winfo_screenheight()
            x = max(20, (screen_w - width) // 2)
            y = max(20, (screen_h - height) // 2 - 20)
            root.geometry(f"{width}x{height}+{x}+{y}")
        except Exception:  # noqa: BLE001
            root.geometry(f"{width}x{height}")
        root.minsize(round(1060 * scale), round(680 * scale))

        ico = resource_path("assets/icon.ico")
        if ico.is_file():
            try:
                root.iconbitmap(default=str(ico))
            except Exception:  # noqa: BLE001
                pass
        png = resource_path("assets/icon.png")
        if png.is_file():
            try:
                self._window_icon = tk.PhotoImage(file=str(png))
                root.iconphoto(True, self._window_icon)
            except Exception:  # noqa: BLE001
                pass

    def _bind_shortcuts(self) -> None:
        self.root.bind_all("<Control-Key-4>", lambda _e: self.open_history())
        self.root.bind_all("<Control-Key-5>", lambda _e: self.open_editor())
        self.root.bind_all("<Control-Key-1>", lambda _e: self.select_page("rooms"))
        self.root.bind_all("<Control-Key-2>", lambda _e: self.select_page("settings"))
        self.root.bind_all("<Control-Key-3>", lambda _e: self.select_page("logs"))

        self.root.bind_all("<Control-Key-6>", lambda _e: self.select_page("review"))
        self.root.bind_all("<Control-Key-7>", lambda _e: self.select_page("jobs"))
        self.root.bind_all("<F8>", self._pin)

    def _pin(self, event=None):
        if self.root.grab_current() is not None:
            return
        if self._current_page == "rooms" and self.rooms_page.detail:
            self.rooms_page.detail.pin()
        elif self._current_page == "studio" and self.studio.item:
            self.studio.pin()

    def _finalize_startup(self) -> None:
        if self.minimized and self.tray is not None:
            self.root.withdraw()
            self._window_hidden = True
            log.info("已最小化启动到系统托盘")
        else:
            if self.minimized and self.tray is None:
                log.warning("系统托盘不可用，无法最小化启动，已显示主窗口")
            self.show_window()

    def show_window(self) -> None:
        try:
            self.root.deiconify()
            try:
                self.root.state("normal")
            except tk.TclError:
                pass
            self.root.lift()
            self._window_hidden = False
            if not self._titlebar_applied:
                self.root.update_idletasks()
                apply_dark_titlebar(self.root, self.dark or (self._current_page == "studio" and bool(self.studio.item)))
                self._titlebar_applied = True
                self.root.after(180, self._apply_titlebar)
            self.root.after(40, self._focus_window)
        except tk.TclError:
            pass

    def _apply_titlebar(self) -> None:
        if self._quitting:
            return
        try:
            if self.root.winfo_exists():
                apply_dark_titlebar(self.root, self.dark or (self._current_page == "studio" and bool(self.studio.item)))
        except tk.TclError:
            pass

    def _focus_window(self) -> None:
        if self._quitting:
            return
        try:
            if self.root.winfo_exists() and self.root.winfo_viewable():
                self.root.focus_force()
        except tk.TclError:
            pass

    # ------------------------------------------------------------------- tray
    def _create_tray(self) -> None:
        try:
            import pystray
        except Exception as exc:  # noqa: BLE001
            log.warning("系统托盘不可用（缺少 pystray/Pillow）：%s", exc)
            return
        try:
            image = _make_tray_image()
            menu = pystray.Menu(
                pystray.MenuItem(
                    "显示主窗口",
                    lambda _icon, _item: self._tray_queue.put("show"),
                    default=True,
                ),
                pystray.MenuItem(
                    "开始录制所有直播",
                    lambda _icon, _item: self._tray_queue.put("start_all"),
                ),
                pystray.MenuItem(
                    "停止全部录制",
                    lambda _icon, _item: self._tray_queue.put("stop_all"),
                ),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    "退出",
                    lambda _icon, _item: self._tray_queue.put("quit"),
                ),
            )
            icon = pystray.Icon("StreamPick", image, APP_DISPLAY_NAME, menu)
        except Exception as exc:  # noqa: BLE001
            log.warning("创建系统托盘图标失败：%s", exc)
            return

        self.tray = icon
        self._tray_thread = threading.Thread(
            target=self._run_tray, args=(icon,), name="huya-tray", daemon=True
        )
        self._tray_thread.start()

    def _run_tray(self, icon: Any) -> None:
        try:
            icon.run()
        except Exception as exc:  # noqa: BLE001
            log.warning("系统托盘运行失败：%s", exc)
            self._tray_queue.put("tray_failed")

    def _stop_tray(self) -> None:
        icon = self.tray
        self.tray = None
        if icon is not None:
            try:
                icon.stop()
            except Exception:  # noqa: BLE001
                pass
        thread = self._tray_thread
        self._tray_thread = None
        if thread is not None and thread.is_alive():
            try:
                thread.join(timeout=1.0)
            except Exception:  # noqa: BLE001
                pass

    def _notify(self, title: str, message: str) -> None:
        if not self._notify_enabled:
            return
        tray = self.tray
        if tray is None:
            return
        try:
            tray.notify(message[:220], title[:64])
        except Exception:  # noqa: BLE001
            pass

    # --------------------------------------------------------------- UI build
    def _build_ui(self) -> None:
        self.shell = tk.Frame(self.root, bg=ui.BG)
        self.shell.pack(fill="both", expand=True)

        self.rail_width = max(RAIL_WIDTH, int(self.root.winfo_fpixels("1i") * 2.16))
        self.header = tk.Frame(self.shell, bg=ui.CARD)
        self.header.pack(fill="x")
        self.header_rule = tk.Frame(self.shell, height=1)
        self.header_rule.pack(fill="x")

        self.main_area = tk.Frame(self.shell, bg=ui.BG)
        self.main_area.pack(side="left", fill="both", expand=True)

        self._build_banner()
        self.banner.pack(fill="x")
        self.page_container = tk.Frame(self.main_area, bg=ui.BG)
        self.page_container.pack(fill="both", expand=True)
        self.banner.pack_forget()
        self.page_container.grid_rowconfigure(0, weight=1)
        self.page_container.grid_columnconfigure(0, weight=1)

        self.rooms_page = RoomsPage(self.page_container, self)
        self.settings_page = SettingsPage(self.page_container, self)
        self.logs_page = LogsPage(self.page_container, self)
        self.studio = Studio(self.page_container, self)
        self.exports = ExportQueue(self.manager)
        self.jobs_page = JobsPage(self.page_container, self)
        self.review = ReviewPage(self.page_container, self)
        self.pages = {
            "jobs": self.jobs_page,
            "review": self.review,
            "studio": self.studio,
            "rooms": self.rooms_page,
            "settings": self.settings_page,
            "logs": self.logs_page,
        }
        for page in self.pages.values():
            page.grid(row=0, column=0, sticky="nsew")

        self._current_page = None
        self.select_page("review" if self.preview else "rooms")

    def _toggle_theme(self) -> None:
        try:
            self.manager.set_dark_mode(not self.dark)
        except Exception as exc:
            messagebox.showerror("无法保存外观", str(exc), parent=self.root)
            return
        self.dark = not self.dark
        changes = setup_theme(self.root, self.dark)
        recolor(self.main_area, changes, skip=self.studio.editor)
        self.studio.apply_theme()
        self.rooms_page.apply_theme()
        self.review.apply_theme()
        self.jobs_page.apply_theme()
        self._update_nav_styles()

    def _update_nav_styles(self) -> None:
        from PIL import Image, ImageTk

        editing = self._current_page == "studio" and bool(self.studio.item)
        active = "cut" if editing else self._current_page
        palette = DARK if editing else ui
        bg = "#191a1e" if editing else palette.CARD
        on_rail = active in ("review", "rooms")
        rail = palette.SURFACE if on_rail else bg
        for child in self.header.winfo_children():
            child.destroy()
        self.header.configure(bg=bg)
        self.header_rule.configure(bg="#0e0f11" if editing else palette.BORDER)

        dense = self.root.winfo_fpixels("1i") > 110 or 1 < self.root.winfo_width() < 1150
        brand_width = max(198, int(self.root.winfo_fpixels("1i")*1.78))
        brand = tk.Frame(self.header, width=self.rail_width if on_rail else brand_width,
                         height=54 if editing else 68, bg=rail)
        brand.pack(side="left", fill="y")
        brand.pack_propagate(False)
        icon = resource_path("assets/icon.png")
        if icon.is_file():
            with Image.open(icon) as im:
                edge = 29 if editing else 36
                self._brand_icon = ImageTk.PhotoImage(im.resize((edge, edge), Image.Resampling.LANCZOS))
            tk.Label(brand, image=self._brand_icon, bd=0, bg=rail).pack(side="left", padx=(22, 9))
        tk.Label(brand, text="拾流", fg=palette.TEXT, font=font(13 if editing else 15, "bold"),
                 bg=rail).pack(side="left")
        if not editing or not dense:
            tk.Label(brand, text="2.0 预览" if self.preview else "StreamPick", fg=palette.MUTED,
                     font=font(9), bg=rail).pack(side="left", padx=5)

        nav = tk.Frame(self.header, bg=bg if editing else ui.CARD_ALT)
        nav.pack(side="left", padx=(8 if dense else 18) if on_rail else 0, pady=10)
        for key, title, action in (
            ("rooms", "直播间", lambda: self.select_page("rooms")),
            ("review", "每日回顾", lambda: self.select_page("review")),
            ("studio", "录播库", self.open_history),
            ("cut", "智能切片", self.open_editor),
        ):
            if editing:
                area = tk.Frame(nav, bg="#aa9bff" if key == active else bg)
                area.pack(side="left", padx=3)
                tk.Button(area, text=title, command=action, image=glyph(area, key, palette.TEXT),
                          compound="left", bg="#323037" if key == active else bg,
                          fg=palette.TEXT, activebackground="#393745", activeforeground=palette.TEXT,
                          padx=7 if dense else 14, pady=4, relief="flat", bd=0, font=font(10), cursor="hand2").pack(pady=(0, 2))
            else:
                ttk.Button(nav, text=title, style="Active.TButton" if key == active else "Tab.TButton",
                           cursor="hand2", command=action).pack(side="left", padx=3, pady=3)

        tools = tk.Frame(self.header, bg=bg)
        tools.pack(side="right", padx=8 if dense else 18)
        self.job_link = tk.Button(tools, text=self._job_title(), command=lambda: self.select_page("jobs"),
                                  relief="flat", bd=0, cursor="hand2", bg=bg, activebackground=palette.CARD_ALT,
                                  activeforeground=palette.TEXT, fg=palette.BLUE if active == "jobs" else palette.TEXT_SOFT,
                                  font=font(9, "bold" if active == "jobs" else "normal"), padx=6, pady=6)
        self.job_link.pack(side="left")
        if editing:
            tk.Label(tools, text="本地剪辑", bg=bg, fg=palette.MUTED, font=font(9)).pack(side="left", padx=10)
            ttk.Button(tools, text="打开视频", style="Tool.TButton", command=self.studio._import).pack(side="left")
        else:
            for key, title, fn in (
                ("logs", "日志", lambda: self.select_page("logs")),
                ("settings", "设置", lambda: self.select_page("settings")),
                ("theme", ("浅色" if self.dark else "深色") + ("" if dense else "外观"), self._toggle_theme),
            ):
                tk.Button(tools, text=title, command=fn, relief="flat", bd=0, cursor="hand2",
                          bg=bg, activebackground=palette.CARD_ALT, activeforeground=palette.TEXT,
                          fg=palette.BLUE if active == key else palette.TEXT_SOFT,
                          font=font(9, "bold" if active == key else "normal"), padx=4 if dense else 9, pady=6).pack(side="left")
            if active == "rooms":
                ttk.Button(tools, text="＋ 添加" if dense else "＋  添加直播间", style="Primary.TButton", cursor="hand2",
                           command=self.open_add_dialog).pack(side="left", padx=(4 if dense else 14, 0))
        apply_dark_titlebar(self.root, self.dark or editing)

    def _job_title(self):
        count = self.exports.pending
        return ("任务 •" if self.root.winfo_fpixels("1i") > 120 else f"任务 {count}") if count else "任务"

    def enqueue(self, plans):
        try:
            added = self.exports.enqueue(plans)
        except sqlite3.Error:
            messagebox.showerror("无法加入队列", "队列写入未确认，请检查历史库后重试。", parent=self.root)
            return
        except Exception as exc:
            messagebox.showerror("无法加入队列", str(exc), parent=self.root)
            return
        self.select_page("jobs")
        if not added:
            self.jobs_page.info.configure(text="相同的任务已经在队列中。")
        elif self.exports.jobs:
            key = str(self.exports.jobs[-1].id)
            self.jobs_page.table.selection_set(key)
            self.jobs_page.table.see(key)

    def open_history(self) -> None:
        if self.studio.item:
            self.studio._back()
        elif self.studio.collection and self._current_page == "studio":
            self.studio.close_collection()
        self.select_page("studio")

    def open_editor(self, path: Path | None = None) -> None:
        studio = self.studio
        if studio.busy:
            self.select_page("studio")
            return
        if path is None and self._current_page == "review" and self.review.album:
            path = Path(self.review.album.entries[self.review.index].row["path"])
        if path is None and studio.item:
            self.select_page("studio")
            return
        if path is None and self._current_page == "studio" and studio.collection:
            path = studio.collection.sources[studio.collection.index].path
        if path is None and self._current_page == "studio" and studio.tree.selection():
            studio._selected(studio._open)
            return
        if path is None and self._current_page == "rooms":
            path = self.rooms_page.latest_path
        if path is not None:
            studio._open(path)
        else:
            studio._import()
            if not studio.busy and not studio.item:
                return
        self.select_page("studio")

    def _build_banner(self) -> None:
        self.banner = tk.Frame(
            self.main_area,
            bg=ui.DANGER,
            highlightbackground=ui.RED,
            highlightthickness=1,
        )
        row = tk.Frame(self.banner, bg=ui.DANGER)
        row.pack(fill="x", padx=18, pady=8)
        tk.Label(row, text="●", bg=ui.DANGER, fg=ui.RED, font=font(9)).pack(side="left")
        tk.Label(
            row,
            text="未检测到 FFmpeg，无法开始录制。请安装 FFmpeg，或在设置中指定 ffmpeg.exe 的路径。",
            bg=ui.DANGER,
            fg=ui.RED,
            font=font(9),
            anchor="w",
        ).pack(side="left", fill="x", expand=True, padx=(8, 10))
        ttk.Button(
            row,
            text="前往设置",
            style="TinyGhost.TButton",
            command=lambda: self.select_page("settings"),
        ).pack(side="right")

    # -------------------------------------------------------------- navigation
    def select_page(self, key: str) -> None:
        if key not in getattr(self, "pages", {}):
            return
        if self._current_page == key:
            return
        if self._current_page is not None:
            old = self.pages.get(self._current_page)
            if old is not None:
                try:
                    old.on_hide()
                except Exception:  # noqa: BLE001
                    log.exception("页面隐藏回调失败：%s", self._current_page)
        self._current_page = key
        page = self.pages[key]
        page.tkraise()
        try:
            page.on_show()
        except Exception:  # noqa: BLE001
            log.exception("页面显示回调失败：%s", key)
        self._update_nav_styles()

    # ------------------------------------------------------------ page callbacks
    def request_snapshot(self) -> None:
        if self._quitting:
            return
        self._force_snapshot = True
        if self._tick_after is not None:
            try:
                self.root.after_cancel(self._tick_after)
            except Exception:  # noqa: BLE001
                pass
        try:
            self._tick_after = self.root.after(0, self._tick)
        except tk.TclError:
            self._tick_after = None

    def open_add_dialog(self) -> None:
        if self._quitting or self._dialog_open:
            return
        self._dialog_open = True
        room = None
        try:
            dialog = AddRoomDialog(self.root, self.manager)
            room = dialog.show()
        except Exception as exc:  # noqa: BLE001
            log.exception("打开添加直播间对话框失败")
            messagebox.showerror(APP_DISPLAY_NAME, f"打开添加直播间对话框失败：{exc}", parent=self.root)
        finally:
            self._dialog_open = False
        if room is not None:
            self.request_snapshot()
            self.root.after(800, self.request_snapshot)

    def open_edit_dialog(self, room_id: str) -> None:
        if self._quitting or self._dialog_open:
            return
        snapshot = self._last_snapshot or {}
        data = next(
            (
                room
                for room in snapshot.get("rooms") or []
                if str(room.get("room_id") or "") == str(room_id)
            ),
            None,
        )
        if data is None:
            return
        self._dialog_open = True
        try:
            dialog = EditRoomDialog(
                self.root, self.manager, data, on_changed=self.request_snapshot
            )
            dialog.show()
        except Exception as exc:  # noqa: BLE001
            log.exception("打开直播间设置对话框失败")
            messagebox.showerror(APP_DISPLAY_NAME, f"打开直播间设置失败：{exc}", parent=self.root)
        finally:
            self._dialog_open = False
        self.request_snapshot()

    # ---------------------------------------------------------------- snapshots
    def _tick(self) -> None:
        self._tick_after = None
        if self._quitting:
            return
        try:
            self._process_tray_actions()
            if self._quitting:
                return
            self._drain_events()
            if self._refresh_review_at and time.monotonic() >= self._refresh_review_at and not self.review.loading:
                self._refresh_review_at = 0.
                if self.review.visible:
                    self.review.refresh()
            try:
                self.exports.tick()
            except Exception as exc:
                self.exports.paused = True
                self.exports.error = f"队列保存失败，请检查磁盘空间。{exc}"
            self.jobs_page.refresh()
            if self.job_link["text"] != self._job_title():
                self.job_link.configure(text=self._job_title())
            snapshot = self.manager.snapshot()
            self._apply_snapshot(snapshot)
        except Exception:  # noqa: BLE001
            now = time.monotonic()
            if now - self._last_tick_error > 10.0:
                self._last_tick_error = now
                log.exception("刷新界面快照失败")
        if not self._quitting and self.root.winfo_exists():
            try:
                self._tick_after = self.root.after(400, self._tick)
            except tk.TclError:
                self._tick_after = None

    def _drain_events(self) -> None:
        while True:
            try:
                kind, payload = self._event_queue.get_nowait()
            except queue.Empty:
                break
            except Exception:  # noqa: BLE001
                break
            self._force_snapshot = True
            if self._quitting:
                continue
            if kind == "disk_blocked":
                self._notify("录制暂停", payload["reason"])
            elif kind == "recording_started":
                name = str(payload.get("name") or "主播")
                title = str(payload.get("title") or "未命名直播")
                self._notify("开始录制", f"{name} 开始录制\n{truncate(title, 56)}")
            elif kind == "recording_stopped":
                self._refresh_review_at = time.monotonic() + 1.5
                reason = str(payload.get("reason") or "录制结束")
                if reason == "退出程序":
                    continue
                segments = int(payload.get("segments") or 0)
                if segments <= 0:
                    continue
                name = str(payload.get("name") or "主播")
                total_bytes = float(payload.get("total_bytes") or 0)
                self._notify(
                    "录制结束",
                    f"{name}\n{reason} · {segments} 个分段 · {human_size(total_bytes)}",
                )

    def _apply_snapshot(self, snapshot: dict[str, Any]) -> None:
        if self._quitting:
            return
        self._force_snapshot = False
        self._last_snapshot = snapshot
        settings = snapshot.get("settings") or {}
        self._minimize_to_tray = bool(settings.get("minimize_to_tray", self._minimize_to_tray))
        self._notify_enabled = bool(settings.get("notify", self._notify_enabled))

        try:
            self.rooms_page.apply_snapshot(snapshot)
        except Exception:  # noqa: BLE001
            log.exception("刷新直播间页面失败")
        try:
            self.settings_page.apply_snapshot(snapshot)
        except Exception:  # noqa: BLE001
            log.exception("刷新设置页面失败")

        self._set_ffmpeg_display(bool(snapshot.get("ffmpeg_ready")))

    def _set_ffmpeg_display(self, ready: bool) -> None:
        if ready == self._ffmpeg_ready:
            return
        self._ffmpeg_ready = ready
        if ready:
            self.banner.pack_forget()
        else:
            self.banner.pack(fill="x", before=self.page_container)

    # -------------------------------------------------------------- tray actions
    def _process_tray_actions(self) -> None:
        while True:
            try:
                action = self._tray_queue.get_nowait()
            except queue.Empty:
                break
            except Exception:  # noqa: BLE001
                break
            if action == "show":
                self.show_window()
            elif action == "start_all":
                self._start_all_live()
            elif action == "stop_all":
                self._stop_all()
            elif action == "quit":
                self._request_quit()
                if self._quitting:
                    return
            elif action == "tray_failed":
                failed_icon = self.tray
                self.tray = None
                if failed_icon is not None:
                    try:
                        failed_icon.stop()
                    except Exception:  # noqa: BLE001
                        pass
                if self._window_hidden:
                    self.show_window()

    def _start_all_live(self) -> None:
        try:
            self.manager.start_all_live()
        except Exception as exc:  # noqa: BLE001
            log.warning("开始录制所有直播失败：%s", exc)
        self._force_snapshot = True

    def _stop_all(self) -> None:
        try:
            self.manager.stop_all()
        except Exception as exc:  # noqa: BLE001
            log.warning("停止全部录制失败：%s", exc)
        self._force_snapshot = True

    # ----------------------------------------------------------------- closing
    def _on_close_requested(self) -> None:
        if self._quitting:
            return
        if self._minimize_to_tray and self.tray is not None:
            self._hide_to_tray()
        else:
            self._request_quit()

    def _hide_to_tray(self) -> None:
        try:
            self.root.withdraw()
        except tk.TclError:
            return
        self._window_hidden = True
        if self._notify_enabled and not self._tray_hint_shown:
            self._tray_hint_shown = True
            self._notify(APP_DISPLAY_NAME, "程序已最小化到系统托盘，录制会继续进行。")

    def _request_quit(self) -> None:
        if self._quitting:
            return
        recording = 0
        if self._last_snapshot:
            recording = int((self._last_snapshot.get("counts") or {}).get("sessions") or 0)
        if recording > 0:
            message = (
                f"当前有 {recording} 个直播间正在录制。\n"
                "退出程序将停止录制，并尽量保存已录内容。\n\n确定要退出吗？"
            )
            try:
                visible = bool(self.root.winfo_exists() and self.root.winfo_viewable())
            except tk.TclError:
                visible = False
            if visible:
                confirmed = messagebox.askyesno(
                    f"退出{APP_DISPLAY_NAME}", message, parent=self.root
                )
            else:
                confirmed = _show_yes_no(f"退出{APP_DISPLAY_NAME}", message)
            if not confirmed:
                return
        if self.exports.current and not messagebox.askyesno(
                "正在导出合集", "退出将取消当前导出。等待中的任务会保留，下次可继续。确定退出吗？", parent=self.root):
            return
        if self.studio.busy:
            if not messagebox.askyesno("正在处理视频", "退出将取消当前任务，确定退出吗？", parent=self.root):
                return
            self.studio.cancel.set()
        self._quitting = True
        self._force_snapshot = False
        if self._tick_after is not None:
            try:
                self.root.after_cancel(self._tick_after)
            except Exception:  # noqa: BLE001
                pass
            self._tick_after = None
        self._stop_tray()
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def shutdown(self) -> None:
        if self._shutdown_done:
            return
        self._shutdown_done = True
        self._quitting = True
        if self._tick_after is not None:
            try:
                self.root.after_cancel(self._tick_after)
            except Exception:  # noqa: BLE001
                pass
            self._tick_after = None
        self._stop_tray()
        if hasattr(self, "exports"):
            try:
                self.exports.shutdown()
            except Exception:
                log.exception("保存导出队列时出错")
        if self.manager is not None:
            try:
                self.manager.shutdown()
            except Exception:  # noqa: BLE001
                log.exception("关闭录制管理器时出错")
        log.info("%s已退出", APP_DISPLAY_NAME)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="StreamPick",
        description=f"{APP_DISPLAY_NAME} · 多平台直播自动录制工具（图形界面）",
    )
    parser.add_argument(
        "--config",
        help="配置文件路径（默认：%%APPDATA%%\\StreamPick\\config.json）",
    )
    parser.add_argument(
        "--minimized", action="store_true", help="启动后最小化到系统托盘"
    )
    parser.add_argument("--preview", action="store_true", help="独立配置、不开机自启的本地预览")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    # PyInstaller's windowed bootloader has no standard output.
    options = sys.argv[1:] if argv is None else argv
    if sys.stdout is None and any(arg in ("-h", "--help") for arg in options):
        _show_info(parser.format_help())
        return 0
    args, _unknown = parser.parse_known_args(options)
    if sys.platform == "win32":
        enable_dpi_awareness()
        set_app_user_model_id("StreamPick.GUI")

    global _SINGLE_INSTANCE_HANDLE
    preview = args.preview or Path(sys.executable).stem.casefold() == "streampick-preview"
    allowed, handle = _acquire_single_instance(preview)
    if not allowed:
        if not preview:
            _focus_existing_window()
        _show_info(f"{APP_DISPLAY_NAME}已经在运行中。\n请查看任务栏或系统托盘中的图标。")
        return 0
    _SINGLE_INSTANCE_HANDLE = handle

    if preview:
        config_path, config_note = get_app_dir() / "preview" / "config.json", ""
        config_path.parent.mkdir(parents=True, exist_ok=True)
    else:
        config_path, config_note = prepare_default_config(args.config)

    root = tk.Tk()
    root.withdraw()
    app: StreamPickApp | None = None
    code = 0
    try:
        app = StreamPickApp(root, config_path, minimized=bool(args.minimized), preview=preview)
        if config_note:
            log.info("%s", config_note)
        root.mainloop()
    except Exception as exc:  # noqa: BLE001
        log.exception("图形界面运行失败：%s", exc)
        _show_error(f"{APP_DISPLAY_NAME}运行失败：\n{exc}")
        code = 1
    finally:
        if app is not None:
            try:
                app.shutdown()
            except Exception:  # noqa: BLE001
                log.exception("退出时发生错误")
        try:
            root.destroy()
        except Exception:  # noqa: BLE001
            pass
        _release_single_instance(_SINGLE_INSTANCE_HANDLE)
        _SINGLE_INSTANCE_HANDLE = None
    return code


if __name__ == "__main__":
    raise SystemExit(main())

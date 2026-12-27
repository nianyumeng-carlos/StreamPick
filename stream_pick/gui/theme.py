"""界面配色、ttk 样式与 Windows 外观辅助。"""

from __future__ import annotations

import ctypes
from dataclasses import dataclass
import sys
from typing import Any

FONT_FAMILY = "Microsoft YaHei UI"
MONO_FAMILY = "Cascadia Mono"

@dataclass
class Palette:
    BG: str = "#f7f8fb"
    SURFACE: str = "#eef1f8"
    CARD: str = "#ffffff"
    CARD_ALT: str = "#f1f3f7"
    CARD_HOVER: str = "#e7ebf2"
    BORDER: str = "#e1e5ed"
    BORDER_LIGHT: str = "#cbd2de"
    FIELD: str = "#fafbfe"
    TEXT: str = "#151b2b"
    TEXT_SOFT: str = "#465269"
    MUTED: str = "#67738a"
    ACCENT: str = "#0669ef"
    ACCENT_HOVER: str = "#1879fa"
    ACCENT_DARK: str = "#0859cc"
    ACCENT_TEXT: str = "#fdfdff"
    GREEN: str = "#00816b"
    RED: str = "#d92d48"
    BLUE: str = "#1166d8"
    PURPLE: str = "#7055c4"
    YELLOW: str = "#aa5a00"
    DANGER: str = "#ffedf0"
    SELECTED: str = "#e2eeff"


ui = Palette()
DARK = Palette(
    BG="#111215", SURFACE="#18191e", CARD="#202126", CARD_ALT="#2a2c33",
    CARD_HOVER="#353842", BORDER="#35373f", BORDER_LIGHT="#484d5b", FIELD="#16181e",
    TEXT="#f2f3f7", TEXT_SOFT="#c4c9d5", MUTED="#a0a8bb", ACCENT="#2575ed",
    ACCENT_HOVER="#3183ff", ACCENT_DARK="#1564d7", GREEN="#53cfb4",
    RED="#ff8595", BLUE="#7db6ff", PURPLE="#b5a3ff", YELLOW="#f8bd70",
    DANGER="#48232e", SELECTED="#243b5e",
)


def recolor(widget, changes: dict[str, str], skip=None) -> None:
    """Keep inputs, selections and running tasks intact when switching palettes."""
    if widget is skip:
        return
    options = {}
    for key in ("background", "foreground", "highlightbackground", "highlightcolor",
                "insertbackground", "selectbackground", "activebackground", "activeforeground",
                "selectcolor", "disabledforeground"):
        if key in widget.keys():
            old = str(widget.cget(key))
            if old in changes:
                options[key] = changes[old]
    if options:
        widget.configure(**options)
    if widget.winfo_class() == "Text":
        for name in widget.tag_names():
            old = widget.tag_cget(name, "foreground")
            if old in changes:
                widget.tag_configure(name, foreground=changes[old])
    for child in widget.winfo_children():
        recolor(child, changes, skip)


def font(size: int = 10, weight: str = "normal") -> tuple[str, int, str]:
    return (FONT_FAMILY, size, weight)


def mono(size: int = 9) -> tuple[str, int]:
    return (MONO_FAMILY, size)


def enable_dpi_awareness() -> None:
    """在创建 Tk 之前调用，避免高分屏下界面被系统位图缩放。"""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:  # noqa: BLE001
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:  # noqa: BLE001
            pass


def set_app_user_model_id(app_id: str = "StreamPick.GUI") -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:  # noqa: BLE001
        pass


def apply_dark_titlebar(window: Any, dark: bool | None = None) -> None:
    """尽可能让 Windows 10/11 的标题栏使用深色。不支持时静默忽略。"""
    if sys.platform != "win32":
        return
    try:
        window.update_idletasks()
        user32 = ctypes.windll.user32
        dwmapi = ctypes.windll.dwmapi
        user32.GetParent.argtypes = [ctypes.c_void_p]
        user32.GetParent.restype = ctypes.c_void_p
        child = int(window.winfo_id())
        hwnd = user32.GetParent(child) or child
        dwmapi.DwmSetWindowAttribute.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_void_p,
            ctypes.c_uint,
        ]
        dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
        value = ctypes.c_int(int(ui == DARK if dark is None else dark))
        for attribute in (20, 19):
            dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value))
    except Exception:  # noqa: BLE001
        pass


def setup_theme(root: Any, dark: bool = False) -> dict[str, str]:
    """配置 ttk 控件样式；窗口创建后调用一次。"""
    from tkinter import ttk

    target = DARK if dark else Palette()
    changes = {v: getattr(target, k) for k, v in vars(ui).items()}
    vars(ui).update(vars(target))
    root.configure(bg=ui.BG)
    root.option_add("*TCombobox*Listbox.background", ui.FIELD)
    root.option_add("*TCombobox*Listbox.foreground", ui.TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", ui.ACCENT)
    root.option_add("*TCombobox*Listbox.selectForeground", ui.ACCENT_TEXT)
    root.option_add("*TCombobox*Listbox.font", f"{{{FONT_FAMILY}}} 10")

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:  # noqa: BLE001
        pass

    style.configure(
        ".",
        background=ui.BG,
        foreground=ui.TEXT,
        fieldbackground=ui.FIELD,
        bordercolor=ui.BORDER,
        lightcolor=ui.BORDER,
        darkcolor=ui.BORDER,
        troughcolor=ui.SURFACE,
        font=font(10),
        focuscolor=ui.ACCENT,
    )
    style.configure("TFrame", background=ui.BG)
    style.configure("Card.TFrame", background=ui.CARD)
    style.configure("Surface.TFrame", background=ui.SURFACE)

    # ------------------------------------------------------------- buttons
    style.configure(
        "TButton",
        background=ui.CARD_ALT,
        foreground=ui.TEXT,
        bordercolor=ui.BORDER,
        lightcolor=ui.CARD_ALT,
        darkcolor=ui.CARD_ALT,
        padding=(14, 8),
        relief="flat",
        borderwidth=1,
        font=font(10),
        anchor="center",
    )
    style.map(
        "TButton",
        background=[("disabled", ui.CARD_ALT), ("pressed", ui.BORDER), ("active", ui.CARD_HOVER)],
        foreground=[("disabled", ui.MUTED)],
        bordercolor=[("active", ui.BORDER_LIGHT)],
        lightcolor=[("active", ui.CARD_HOVER)],
        darkcolor=[("active", ui.CARD_HOVER)],
    )

    style.configure(
        "Accent.TButton",
        background=ui.ACCENT,
        foreground=ui.ACCENT_TEXT,
        bordercolor=ui.ACCENT,
        lightcolor=ui.ACCENT,
        darkcolor=ui.ACCENT,
        font=font(10, "bold"),
    )
    style.map(
        "Accent.TButton",
        background=[("disabled", ui.BORDER), ("pressed", ui.ACCENT_DARK), ("active", ui.ACCENT_HOVER)],
        foreground=[("disabled", ui.MUTED)],
        bordercolor=[("active", ui.ACCENT_HOVER), ("pressed", ui.ACCENT_DARK)],
        lightcolor=[("active", ui.ACCENT_HOVER), ("pressed", ui.ACCENT_DARK)],
        darkcolor=[("active", ui.ACCENT_HOVER), ("pressed", ui.ACCENT_DARK)],
    )

    style.configure(
        "Ghost.TButton",
        background=ui.CARD,
        foreground=ui.TEXT_SOFT,
        bordercolor=ui.BORDER,
        lightcolor=ui.CARD,
        darkcolor=ui.CARD,
        padding=(12, 7),
    )
    style.map(
        "Ghost.TButton",
        background=[("pressed", ui.BORDER), ("active", ui.CARD_HOVER)],
        foreground=[("active", ui.TEXT)],
        bordercolor=[("active", ui.BORDER_LIGHT)],
    )

    style.configure(
        "TinyGhost.TButton",
        background=ui.CARD,
        foreground=ui.TEXT_SOFT,
        bordercolor=ui.BORDER,
        padding=(10, 4),
        font=font(9),
    )
    style.map(
        "TinyGhost.TButton",
        background=[("pressed", ui.BORDER), ("active", ui.CARD_HOVER)],
        foreground=[("active", ui.TEXT)],
        bordercolor=[("active", ui.BORDER_LIGHT)],
    )

    style.configure(
        "Danger.TButton",
        background="#D93F4C",
        foreground="#FFFFFF",
        bordercolor="#D93F4C",
        lightcolor="#D93F4C",
        darkcolor="#D93F4C",
        font=font(10, "bold"),
    )
    style.map(
        "Danger.TButton",
        background=[("disabled", "#4A2A2E"), ("pressed", "#B02E3A"), ("active", "#E85562")],
        foreground=[("disabled", "#9B777B")],
        bordercolor=[("active", "#E85562")],
        lightcolor=[("active", "#E85562")],
        darkcolor=[("active", "#E85562")],
    )

    style.configure(
        "Remove.TButton",
        background=ui.DANGER,
        foreground=ui.RED,
        bordercolor=ui.DANGER,
        lightcolor=ui.DANGER,
        darkcolor=ui.DANGER,
        padding=(12, 7),
    )
    style.map(
        "Remove.TButton",
        background=[("active", ui.CARD_HOVER), ("pressed", ui.BORDER)],
        foreground=[("active", ui.RED)],
    )

    style.configure(
        "Link.TButton",
        background=ui.CARD,
        foreground=ui.BLUE,
        bordercolor=ui.CARD,
        lightcolor=ui.CARD,
        darkcolor=ui.CARD,
        padding=(4, 2),
        font=font(9),
    )
    style.map(
        "Link.TButton",
        background=[("active", ui.CARD)],
        foreground=[("active", ui.ACCENT)],
        bordercolor=[("active", ui.CARD)],
    )

    # ----------------------------------------------------------- text input
    style.configure(
        "TEntry",
        fieldbackground=ui.FIELD,
        foreground=ui.TEXT,
        insertcolor=ui.TEXT,
        bordercolor=ui.BORDER,
        lightcolor=ui.BORDER,
        darkcolor=ui.BORDER,
        padding=(9, 7),
    )
    style.map(
        "TEntry",
        fieldbackground=[("disabled", ui.CARD_ALT), ("readonly", ui.CARD_ALT)],
        foreground=[("disabled", ui.MUTED), ("readonly", ui.MUTED)],
        bordercolor=[("focus", ui.ACCENT), ("disabled", ui.BORDER)],
        lightcolor=[("focus", ui.ACCENT)],
        darkcolor=[("focus", ui.ACCENT)],
    )

    style.configure(
        "TCombobox",
        fieldbackground=ui.FIELD,
        background=ui.CARD_ALT,
        foreground=ui.TEXT,
        arrowcolor=ui.TEXT_SOFT,
        bordercolor=ui.BORDER,
        lightcolor=ui.BORDER,
        darkcolor=ui.BORDER,
        padding=(9, 7),
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", ui.FIELD), ("disabled", ui.CARD_ALT)],
        foreground=[("readonly", ui.TEXT), ("disabled", ui.MUTED)],
        background=[("active", ui.CARD_HOVER), ("pressed", ui.CARD_HOVER)],
        arrowcolor=[("active", ui.TEXT)],
        bordercolor=[("focus", ui.ACCENT), ("active", ui.BORDER_LIGHT)],
        lightcolor=[("focus", ui.ACCENT)],
        darkcolor=[("focus", ui.ACCENT)],
    )

    # -------------------------------------------------------- checkbutton
    style.configure(
        "Card.TCheckbutton",
        background=ui.CARD,
        foreground=ui.TEXT,
        padding=(0, 4),
        font=font(10),
    )
    style.map(
        "Card.TCheckbutton",
        background=[("active", ui.CARD)],
        foreground=[("disabled", ui.MUTED)],
        indicatorcolor=[("selected", ui.ACCENT), ("!selected", ui.FIELD)],
    )

    style.configure(
        "Vertical.TScrollbar",
        background=ui.BORDER_LIGHT,
        troughcolor=ui.BG,
        bordercolor=ui.BG,
        arrowcolor=ui.MUTED,
        lightcolor=ui.BORDER_LIGHT,
        darkcolor=ui.BORDER_LIGHT,
        gripcount=0,
        arrowsize=11,
        width=11,
    )
    style.map(
        "Vertical.TScrollbar",
        background=[("active", ui.MUTED), ("pressed", ui.ACCENT)],
    )
    style.configure(
        "TSeparator",
        background=ui.BORDER,
        bordercolor=ui.BORDER,
        lightcolor=ui.BORDER,
        darkcolor=ui.BORDER,
    )

    style.configure("Horizontal.TProgressbar", background=ui.ACCENT, troughcolor=ui.BORDER,
                    lightcolor=ui.ACCENT, darkcolor=ui.ACCENT, borderwidth=0, thickness=5)
    _rounded_buttons(root, style, dark)
    return changes


def _rounded_buttons(root, style, dark):
    """Nine-slice backgrounds keep native ttk focus, state and keyboard handling."""
    from PIL import Image, ImageDraw, ImageTk

    if not hasattr(root, "_button_images"):
        root._button_images = []
    for name, bg, hover, fg, radius in (
        ("Primary", ui.ACCENT, ui.ACCENT_HOVER, ui.ACCENT_TEXT, 17),
        ("Stop", ui.DANGER, "#642e3d" if dark else "#ffdce2", ui.RED, 17),
        ("Soft", ui.CARD_ALT, ui.CARD_HOVER, ui.TEXT_SOFT, 15),
        ("Tab", ui.CARD_ALT, ui.CARD_HOVER, ui.TEXT_SOFT, 9),
        ("Active", ui.CARD, ui.CARD, ui.TEXT, 9),
        ("Tool", "#2a2b31", "#3a3c46", "#e6e6ec", 6),
        ("Export", "#aa9bff", "#c0b5ff", "#181529", 7),
    ):
        element = name + ("Dark" if dark else "Light") + ".surface"
        if element not in style.element_names():
            frames = []
            for color in (bg, hover, ui.CARD_ALT if name != "Tool" else "#202126"):
                d = 2 * radius + 2
                im = Image.new("RGBA", (d*3, d*3))
                ImageDraw.Draw(im).rounded_rectangle((0, 0, d*3-1, d*3-1), radius*3, color)
                frames.append(ImageTk.PhotoImage(im.resize((d, d), Image.Resampling.LANCZOS), master=root))
            root._button_images.extend(frames)
            style.element_create(element, "image", frames[0], ("disabled", frames[2]),
                                 ("active", frames[1]), border=radius, padding=0, sticky="nsew")
        key = name + ".TButton"
        style.layout(key, [(element, {"sticky": "nsew", "children": [
            ("Button.padding", {"sticky": "nsew", "children": [
                ("Button.label", {"sticky": "nsew"})]})]})])
        compact = name in ("Tool", "Tab", "Active")
        surface = {"Tool": "#1c1d21", "Export": "#1c1d21", "Tab": ui.CARD_ALT,
                   "Active": ui.CARD_ALT}.get(name, ui.CARD)
        style.configure(key, width=0, anchor="center", foreground=fg, background=surface,
                        padding=(11, 5) if compact else (16, 8),
                        font=font(9 if compact else 10, "normal" if name in ("Tool", "Tab", "Soft") else "bold"))
        style.map(key, foreground=[("disabled", ui.MUTED), ("!disabled", fg)],
                  background=[("disabled", surface), ("!disabled", surface)])

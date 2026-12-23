"""Shared controls for the recording library and both export views."""
import tkinter as tk
from tkinter import ttk

from ..media import clock_text
from .theme import font, ui


def short_time(seconds):
    text = clock_text(seconds)
    return text[3:] if seconds < 3600 else text


def bar(parent, **kw):
    frame = tk.Frame(parent, bg=parent["background"])
    frame.pack(fill="x", **kw)
    return frame


def label(parent, text="", color=None, size=10, bold=False, **kw):
    return tk.Label(parent, text=text, bg=parent.cget("background"), fg=color or ui.TEXT,
                    font=font(size, "bold" if bold else "normal"), anchor="w", **kw)


def button(parent, text, command, side="left", style="Tab.TButton"):
    btn = ttk.Button(parent, text=text, style=style, cursor="hand2", command=command)
    btn.pack(side=side, padx=(0, 6))
    return btn

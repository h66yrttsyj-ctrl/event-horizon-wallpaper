"""Event Horizon — a small studio for turning a rendered black hole into wallpaper."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import math
import multiprocessing
import os
import queue
import random
import shutil
import signal
import subprocess
import sys
import threading
import winreg
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

import tkinter as tk
from tkinter import filedialog, messagebox
from PIL import Image, ImageDraw, ImageTk

from renderer import BlackHoleRenderer, RenderSettings, render_parallel
from wallpaper import (
    data_dir,
    enable_dpi_awareness,
    get_wallpaper,
    pictures_dir,
    prepare_wallpaper,
    screen_metrics,
    set_wallpaper,
)

APP_NAME = "事件视界"
APP_SUBTITLE = "BLACK HOLE WALLPAPER STUDIO"
VERSION = "1.2"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "EventHorizonWallpaper"

BG = "#07080C"
PANEL = "#0C0E14"
PANEL_2 = "#10131A"
CANVAS_BG = "#04050A"
BORDER = "#1D222D"
BORDER_SOFT = "#151922"
TEXT = "#F1F3F8"
MUTED = "#878D9D"
MUTED_2 = "#5D6372"
ACCENT = "#FF8A3D"
ACCENT_2 = "#FF5A1F"
ACCENT_SOFT = "#FFB27E"
SUCCESS = "#6BE3A4"
DANGER = "#FF6B6B"

FONT_CN = "Microsoft YaHei UI"
FONT_EN = "Segoe UI Variable Text"

SCALE = 1.0


def px(v: float) -> int:
    return max(1, int(round(v * SCALE)))


def resource_path(rel: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / rel


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def rgb_lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def _rgb(color):
    if color is None:
        return None
    if isinstance(color, str):
        s = color.lstrip("#")
        return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))
    if len(color) >= 3:
        return tuple(int(c) for c in color[:3])
    return color


def rounded_image(w, h, radius, fill, outline=None, outline_width=1, gradient=None, ss=3):
    """Anti-aliased rounded rectangle as an RGBA image (supersampled)."""
    fill = _rgb(fill)
    outline = _rgb(outline)
    if gradient is not None:
        gradient = (_rgb(gradient[0]), _rgb(gradient[1]))
    W, H = max(1, w * ss), max(1, h * ss)
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    r = max(0, radius * ss)
    ow = max(0, outline_width * ss)
    if gradient is not None:
        top, bottom = gradient
        for y in range(H):
            t = y / max(1, H - 1)
            c = rgb_lerp(top, bottom, t)
            d.rectangle((0, y, W, y + 1), fill=c + (255,))
        mask = Image.new("L", (W, H), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, W - 1, H - 1), radius=r, fill=255)
        im.putalpha(mask)
        if outline:
            d.rounded_rectangle((ow / 2, ow / 2, W - 1 - ow / 2, H - 1 - ow / 2),
                                radius=r, outline=outline + (255,), width=ow)
    else:
        d.rounded_rectangle((ow / 2, ow / 2, W - 1 - ow / 2, H - 1 - ow / 2),
                            radius=r, fill=fill + (255,) if len(fill) == 3 else fill,
                            outline=outline + (255,) if outline else None, width=ow)
    return im.resize((w, h), Image.Resampling.LANCZOS)


def orb_image(color, size=30):
    S = size * 4
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    cx = cy = S / 2
    for i in range(18, 0, -1):
        t = i / 18
        r = S * 0.46 * t
        a = int(30 * (1 - t) ** 2)
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=color + (a,))
    d.ellipse((S * 0.24, S * 0.24, S * 0.76, S * 0.76), fill=(4, 5, 9, 255))
    d.ellipse((S * 0.24, S * 0.24, S * 0.76, S * 0.76), outline=color + (255,), width=int(S * 0.045))
    # A suggestion of the disk.
    d.arc((S * 0.05, S * 0.35, S * 0.95, S * 0.65), 188, 352, fill=color + (230,), width=int(S * 0.06))
    return im.resize((size, size), Image.Resampling.LANCZOS)


class RoundedButton(tk.Canvas):
    def __init__(self, master, text, command, width, height, kind="primary",
                 font_size=11, bg=None, anchor_text=True):
        bg = bg or master.cget("bg")
        super().__init__(master, width=width, height=height, bg=bg, bd=0,
                         highlightthickness=0, cursor="hand2")
        self._width, self._height = width, height
        self._command = command
        self._enabled = True
        self._kind = kind
        self._text = text
        self._font = (FONT_CN, font_size, "bold" if kind == "primary" else "normal")
        self._photos = {}
        self._hover = False
        self._pressed = False
        self._build_photos()
        self._img = self.create_image(width / 2, height / 2, image=self._photos["normal"])
        self._txt = None
        if anchor_text:
            self._txt = self.create_text(width / 2, height / 2 - px(0.5), text=text,
                                         fill=self._fg(), font=self._font)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)

    def _fg(self):
        if not self._enabled:
            return "#5B5F6B"
        if self._kind == "primary":
            return "#1D0D03"
        if self._kind == "danger":
            return "#FFD7D7"
        return TEXT if self._hover else "#C9CDD7"

    def _build_photos(self):
        w, h, r = self._width, self._height, px(11)
        if self._kind == "primary":
            normal = rounded_image(w, h, r, None, outline="#FFB174", outline_width=1,
                                   gradient=((255, 151, 76), (255, 88, 28)))
            hover = rounded_image(w, h, r, None, outline="#FFD0A8", outline_width=1,
                                  gradient=((255, 171, 102), (255, 104, 42)))
            pressed = rounded_image(w, h, r, None, outline="#FFB174", outline_width=1,
                                    gradient=((255, 128, 52), (235, 72, 18)))
            disabled = rounded_image(w, h, r, (38, 39, 45), "#2A2C33", 1)
        elif self._kind == "danger":
            normal = rounded_image(w, h, r, (49, 22, 24), "#6A3034", 1)
            hover = rounded_image(w, h, r, (62, 27, 29), "#874046", 1)
            pressed = rounded_image(w, h, r, (42, 18, 20), "#6A3034", 1)
            disabled = rounded_image(w, h, r, (32, 28, 30), "#393034", 1)
        else:
            normal = rounded_image(w, h, r, (21, 24, 32), "#2B303C", 1)
            hover = rounded_image(w, h, r, (28, 32, 42), "#3B4252", 1)
            pressed = rounded_image(w, h, r, (18, 21, 28), "#2B303C", 1)
            disabled = rounded_image(w, h, r, (20, 21, 26), "#252830", 1)
        for name, im in (("normal", normal), ("hover", hover), ("pressed", pressed), ("disabled", disabled)):
            self._photos[name] = ImageTk.PhotoImage(im)

    def _apply_state(self):
        if not self._enabled:
            key = "disabled"
        elif self._pressed:
            key = "pressed"
        elif self._hover:
            key = "hover"
        else:
            key = "normal"
        self.itemconfigure(self._img, image=self._photos[key])
        if self._txt is not None:
            self.itemconfigure(self._txt, fill=self._fg())

    def _on_enter(self, _):
        self._hover = True
        if self._enabled:
            self._apply_state()

    def _on_leave(self, _):
        self._hover = False
        self._pressed = False
        self._apply_state()

    def _on_press(self, _):
        if not self._enabled:
            return
        self._pressed = True
        self._apply_state()

    def _on_release(self, e):
        if not self._enabled:
            return
        was_pressed = self._pressed
        self._pressed = False
        self._apply_state()
        if was_pressed and 0 <= e.x <= self._width and 0 <= e.y <= self._height:
            if self._command:
                self._command()

    def set_enabled(self, enabled: bool):
        self._enabled = bool(enabled)
        self.configure(cursor="hand2" if enabled else "arrow")
        self._apply_state()

    def set_text(self, text: str):
        self._text = text
        if self._txt is not None:
            self.itemconfigure(self._txt, text=text)


class ModernSlider(tk.Frame):
    def __init__(self, master, label, lo, hi, value, fmt, command=None,
                 release=None, accent=ACCENT):
        super().__init__(master, bg=PANEL)
        self.lo, self.hi = float(lo), float(hi)
        self.value = float(value)
        self.fmt = fmt
        self.command = command
        self.release = release
        self.accent = accent
        self._dragging = False

        top = tk.Frame(self, bg=PANEL)
        top.pack(fill="x")
        self.name = tk.Label(top, text=label, bg=PANEL, fg="#C6CAD5",
                             font=(FONT_CN, 9), anchor="w")
        self.name.pack(side="left")
        self.val = tk.Label(top, text="", bg=PANEL, fg=ACCENT_SOFT,
                            font=(FONT_EN, 9, "bold"), anchor="e")
        self.val.pack(side="right")

        self.canvas = tk.Canvas(self, height=px(22), bg=PANEL, bd=0,
                                highlightthickness=0, cursor="hand2")
        self.canvas.pack(fill="x", pady=(px(1), 0))
        self.canvas.bind("<Configure>", lambda e: self._draw())
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self._sync_label()

    def _sync_label(self):
        self.val.configure(text=self.fmt(self.value))

    def _x_to_value(self, x):
        w = max(1, self.canvas.winfo_width())
        pad = px(10)
        t = clamp((x - pad) / max(1, w - 2 * pad), 0, 1)
        return self.lo + t * (self.hi - self.lo)

    def set(self, value, notify=False):
        self.value = clamp(float(value), self.lo, self.hi)
        self._sync_label()
        self._draw()
        if notify and self.command:
            self.command(self.value)

    def _press(self, e):
        self._dragging = True
        self.set(self._x_to_value(e.x), notify=True)

    def _drag(self, e):
        if self._dragging:
            self.set(self._x_to_value(e.x), notify=True)

    def _release(self, _):
        if self._dragging:
            self._dragging = False
            if self.release:
                self.release(self.value)

    def _draw(self):
        c = self.canvas
        c.delete("all")
        w = c.winfo_width()
        h = c.winfo_height()
        if w <= 2:
            return
        pad = px(10)
        y = h / 2
        t = (self.value - self.lo) / max(1e-9, self.hi - self.lo)
        x = pad + t * (w - 2 * pad)
        c.create_line(pad, y, w - pad, y, fill="#262B37", width=px(4), capstyle="round")
        if x > pad + 1:
            c.create_line(pad, y, x, y, fill=self.accent, width=px(4), capstyle="round")
        c.create_oval(x - px(8), y - px(8), x + px(8), y + px(8),
                      fill="#2A1A10", outline="")
        c.create_oval(x - px(6), y - px(6), x + px(6), y + px(6),
                      fill=self.accent, outline="#FFD0AC", width=max(1, px(0.7)))
        c.create_oval(x - px(2.2), y - px(2.2), x + px(2.2), y + px(2.2),
                      fill="#FFE1C7", outline="")


class PresetCard(tk.Frame):
    def __init__(self, master, name, title, subtitle, color, command):
        super().__init__(master, bg=PANEL_2, highlightthickness=px(1),
                         highlightbackground=BORDER, cursor="hand2")
        self.name = name
        self.command = command
        self.color = color
        self.selected = False
        self._orb = ImageTk.PhotoImage(orb_image(color, px(26)))
        self.orb = tk.Label(self, image=self._orb, bg=PANEL_2, bd=0)
        self.orb.pack(side="left", padx=(px(10), px(8)))
        text = tk.Frame(self, bg=PANEL_2)
        text.pack(side="left", fill="both", expand=True, pady=px(7))
        self.title = tk.Label(text, text=title, bg=PANEL_2, fg=TEXT,
                              font=(FONT_CN, 9, "bold"), anchor="w")
        self.title.pack(fill="x")
        self.subtitle = tk.Label(text, text=subtitle, bg=PANEL_2, fg=MUTED_2,
                                 font=(FONT_EN, 7), anchor="w")
        self.subtitle.pack(fill="x")
        for w in (self, self.orb, text, self.title, self.subtitle):
            w.bind("<Button-1>", lambda e, n=name: self.command(n))
            w.bind("<Enter>", self._enter)
            w.bind("<Leave>", self._leave)

    def _enter(self, _):
        if not self.selected:
            self.configure(highlightbackground="#343A48", bg="#12151D")
            for w in (self.orb, self.title.master, self.title, self.subtitle):
                w.configure(bg="#12151D")

    def _leave(self, _):
        if not self.selected:
            self.configure(highlightbackground=BORDER, bg=PANEL_2)
            for w in (self.orb, self.title.master, self.title, self.subtitle):
                w.configure(bg=PANEL_2)

    def set_selected(self, selected: bool):
        self.selected = selected
        bg = "#19110B" if selected else PANEL_2
        border = "#7A421F" if selected else BORDER
        self.configure(bg=bg, highlightbackground=border)
        for w in (self.orb, self.title.master, self.title, self.subtitle):
            w.configure(bg=bg)
        self.title.configure(fg="#FFE1C8" if selected else TEXT)
        self.subtitle.configure(fg="#B8764C" if selected else MUTED_2)


class Segmented(tk.Frame):
    def __init__(self, master, items, index, command):
        super().__init__(master, bg=PANEL_2, highlightthickness=px(1),
                         highlightbackground=BORDER)
        self.command = command
        self.index = index
        self.labels = []
        for i, item in enumerate(items):
            lab = tk.Label(self, text=item, bg=PANEL_2, fg=MUTED,
                           font=(FONT_CN, 9), cursor="hand2")
            lab.pack(side="left", fill="both", expand=True, padx=px(1), pady=px(3))
            lab.bind("<Button-1>", lambda e, n=i: self.select(n, True))
            self.labels.append(lab)
        self.select(index, False)

    def select(self, index, notify=True):
        self.index = index
        for i, lab in enumerate(self.labels):
            if i == index:
                lab.configure(bg="#2B1A0E", fg=ACCENT_SOFT)
            else:
                lab.configure(bg=PANEL_2, fg=MUTED)
        if notify and self.command:
            self.command(index)


class PreviewEngine:
    """Single background worker that always renders the newest request."""

    def __init__(self, out_queue: queue.Queue):
        self.q = out_queue
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="preview")
        self.lock = threading.Lock()
        self.current: Optional[threading.Event] = None
        self.renderer: Optional[BlackHoleRenderer] = None
        self.closed = False

    def cancel(self):
        with self.lock:
            if self.current is not None:
                self.current.set()

    def submit(self, settings: RenderSettings, gen: int, kind: str):
        with self.lock:
            if self.current is not None:
                self.current.set()
            ev = threading.Event()
            self.current = ev
        self.executor.submit(self._run, settings, gen, kind, ev)

    def _run(self, settings, gen, kind, ev):
        try:
            if ev.is_set():
                return
            if self.renderer is None:
                self.renderer = BlackHoleRenderer()
            if ev.is_set():
                return

            def progress(frac, msg):
                if not ev.is_set():
                    self.q.put(("progress", gen, kind, float(frac), msg))

            img = self.renderer.render(settings, progress=progress, cancel=ev.is_set)
            if img is not None and not ev.is_set():
                self.q.put(("preview", gen, kind, img))
        except Exception:
            self.q.put(("preview_error", gen, kind, traceback.format_exc()))

    def shutdown(self):
        self.closed = True
        self.cancel()
        self.executor.shutdown(wait=False, cancel_futures=True)


PRESETS = {
    "gold": ("金色余晖", "GOLDEN HOUR", (255, 145, 68), 9200, "gold"),
    "ember": ("熔岩余烬", "EMBER", (255, 92, 36), 6800, "ember"),
    "ice": ("冷冽蓝焰", "BLUE FLAME", (104, 170, 255), 13800, "ice"),
    "violet": ("深空紫晕", "VIOLET", (180, 112, 255), 10800, "violet"),
}


class LiveToggle(tk.Frame):
    """Compact header switch for the interactive WorkerW wallpaper."""

    def __init__(self, master, command, label="动态壁纸"):
        super().__init__(master, bg=BG, cursor="hand2")
        self.command = command
        self.on = False
        self.label = tk.Label(self, text=label, bg=BG, fg=MUTED,
                              font=(FONT_CN, 8), cursor="hand2")
        self.label.pack(side="left", padx=(0, px(7)))
        self.canvas = tk.Canvas(self, width=px(34), height=px(18), bg=BG,
                                bd=0, highlightthickness=0, cursor="hand2")
        self.canvas.pack(side="left")
        for w in (self, self.label, self.canvas):
            w.bind("<Button-1>", self._click)
        self.canvas.bind("<Configure>", lambda e: self._draw())
        self._draw()

    def _click(self, _):
        self.command()

    def set_on(self, on: bool):
        self.on = bool(on)
        self.label.configure(fg="#FFB27E" if on else MUTED)
        self._draw()

    def _draw(self):
        c = self.canvas
        c.delete("all")
        w = max(1, c.winfo_width())
        h = max(1, c.winfo_height())
        track_h = px(15)
        x0, x1 = px(2), w - px(2)
        y0 = (h - track_h) / 2
        y1 = y0 + track_h
        r = track_h / 2
        fill = "#34180A" if self.on else "#20242E"
        outline = "#6F3B1C" if self.on else "#2C313D"
        c.create_oval(x0, y0, x0 + track_h, y1, fill=fill, outline=outline)
        c.create_oval(x1 - track_h, y0, x1, y1, fill=fill, outline=outline)
        c.create_rectangle(x0 + r, y0, x1 - r, y1, fill=fill, outline="")
        c.create_line(x0 + r, y0, x1 - r, y0, fill=outline)
        c.create_line(x0 + r, y1, x1 - r, y1, fill=outline)
        knob_r = px(6)
        kx = (x1 - track_h / 2) if self.on else (x0 + track_h / 2)
        ky = h / 2
        c.create_oval(kx - knob_r, ky - knob_r, kx + knob_r, ky + knob_r,
                      fill=ACCENT if self.on else "#8B91A0", outline="")


class EventHorizonApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.screen_w, self.screen_h, self.screen_x, self.screen_y, self.monitors = screen_metrics()
        self.q: queue.Queue = queue.Queue()
        self.preview_engine = PreviewEngine(self.q)
        self.preview_pil: Optional[Image.Image] = None
        self.preview_photo = None
        self.preview_settings: Optional[RenderSettings] = None
        self.preview_gen = 0
        self.preview_kind = ""
        self.current_shown_gen = -1
        self.draft_after = None
        self.detail_after = None
        self.canvas_after = None
        self.busy = False
        self.busy_mode = ""
        self._placeholder_angle = 0
        self._placeholder_running = False
        self._toast_after = None
        self._progress_active = False
        self._progress_value = 0.0
        self._progress_text = ""
        self._closing = False
        self._last_render_seconds = 0.0

        self.live_on = False
        self.live_enabled = False
        self.restore_live = False
        self.live_proc = None
        self._live_proc_log = None
        self._live_check_after = None
        self._live_starting = False
        self._live_was_running = False
        self.autostart = False
        self._save_after = None
        self._autostart_launch = "--autostart" in sys.argv

        # --- visual state -------------------------------------------------
        self.inclination = 8.0
        self.spin = 0.55
        self.brightness = 1.0
        self.temperature = 9200.0
        self.star_density = 1.0
        self.bloom = 0.85
        self.tint = "gold"
        self.preset = "gold"
        self.quality = 1
        self.seed = 20261129
        self.disk_time = 32.0
        self.azimuth = 0.0

        self._load_settings()
        self._build_window()
        self._build_header()
        self._build_main()
        self._build_status()
        self._set_preset_visual(self.preset, first=True)

        self.autostart = self._read_autostart() is not None
        self.autostart_toggle.set_on(self.autostart)
        if self.autostart:
            self._sync_autostart_command()

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._poll_queue()
        self._animate_placeholder()
        self.root.after(450, lambda: self.start_preview("draft"))
        self.root.after(700, self._refresh_live_state)
        if self._autostart_launch and self.restore_live:
            self.root.after(1800, self._restore_live_on_boot)

    # ------------------------------------------------------------------
    # window shell
    # ------------------------------------------------------------------

    def _build_window(self):
        self.root.title(f"{APP_NAME} · 黑洞壁纸工作室")
        self.root.configure(bg=BG)
        try:
            self.root.iconbitmap(str(resource_path("assets/icon.ico")))
        except Exception:
            pass
        w, h = px(1360), px(820)
        x = max(0, (self.screen_w - w) // 2)
        y = max(0, (self.screen_h - h) // 2 - px(12))
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        self.root.minsize(px(1160), px(740))
        self.root.update_idletasks()
        self._dark_titlebar()

    def _dark_titlebar(self):
        if sys.platform != "win32":
            return
        try:
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            if not hwnd:
                hwnd = self.root.winfo_id()
            dwm = ctypes.windll.dwmapi
            one = ctypes.c_int(1)
            for attr in (20, 19):
                dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(one), ctypes.sizeof(one))
            color = ctypes.c_int(0x00100E0A)
            dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(color), ctypes.sizeof(color))
            corner = ctypes.c_int(2)
            dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(corner), ctypes.sizeof(corner))
        except Exception:
            pass

    def _build_header(self):
        header = tk.Frame(self.root, bg=BG, height=px(82))
        header.pack(fill="x", padx=px(27))
        header.pack_propagate(False)

        logo_im = Image.open(resource_path("assets/icon-1024.png")).resize(
            (px(46), px(46)), Image.Resampling.LANCZOS)
        self.logo_photo = ImageTk.PhotoImage(logo_im)
        logo = tk.Label(header, image=self.logo_photo, bg=BG, bd=0)
        logo.pack(side="left", pady=px(14))

        titles = tk.Frame(header, bg=BG)
        titles.pack(side="left", padx=(px(13), 0), pady=px(14))
        tk.Label(titles, text=APP_NAME, bg=BG, fg=TEXT,
                 font=(FONT_CN, 19, "bold"), anchor="w").pack(fill="x")
        tk.Label(titles, text=APP_SUBTITLE, bg=BG, fg=MUTED_2,
                 font=(FONT_EN, 7), anchor="w").pack(fill="x", pady=(px(1), 0))

        right = tk.Frame(header, bg=BG)
        right.pack(side="right", pady=px(21))
        pill = tk.Frame(right, bg=PANEL_2, highlightthickness=px(1),
                        highlightbackground=BORDER)
        pill.pack(side="right")
        dot = tk.Canvas(pill, width=px(7), height=px(7), bg=PANEL_2,
                        bd=0, highlightthickness=0)
        dot.pack(side="left", padx=(px(11), px(6)), pady=px(8))
        dot.create_oval(px(1), px(1), px(6), px(6), fill=ACCENT, outline="")
        tk.Label(pill, text=f"桌面 {self.screen_w} × {self.screen_h}", bg=PANEL_2,
                 fg="#B7BCC9", font=(FONT_EN, 8), padx=px(10), pady=px(4)).pack(side="left")
        tk.Label(right, text=f"  {self.monitors} 台显示器 · {self._scale_percent()}%",
                 bg=BG, fg=MUTED_2, font=(FONT_EN, 7)).pack(side="right", padx=(0, px(13)))
        self.autostart_toggle = LiveToggle(right, self.toggle_autostart, "开机自启")
        self.autostart_toggle.pack(side="right", padx=(0, px(16)))
        self.live_toggle = LiveToggle(right, self.toggle_live)
        self.live_toggle.pack(side="right", padx=(0, px(16)))

    def _scale_percent(self):
        return int(round(SCALE * 100))

    def _build_main(self):
        self.main = tk.Frame(self.root, bg=BG)
        self.main.pack(fill="both", expand=True, padx=px(27), pady=(0, px(12)))

        self.right = tk.Frame(self.main, bg=BG, width=px(392))
        self.right.pack(side="right", fill="y")
        self.right.pack_propagate(False)

        self.preview_card = tk.Frame(self.main, bg=PANEL, highlightthickness=px(1),
                                     highlightbackground=BORDER)
        self.preview_card.pack(side="left", fill="both", expand=True, padx=(0, px(22)))
        self._build_preview(self.preview_card)
        self._build_controls(self.right)

    def _build_preview(self, parent):
        head = tk.Frame(parent, bg=PANEL, height=px(43))
        head.pack(fill="x", padx=px(16))
        head.pack_propagate(False)
        dot = tk.Canvas(head, width=px(8), height=px(8), bg=PANEL, bd=0, highlightthickness=0)
        dot.pack(side="left", pady=px(18))
        dot.create_oval(px(1), px(1), px(7), px(7), fill=ACCENT, outline="")
        tk.Label(head, text="实时预览", bg=PANEL, fg=TEXT,
                 font=(FONT_CN, 10, "bold")).pack(side="left", padx=(px(8), 0))
        self.preview_badge = tk.Label(head, text="光线追踪", bg="#17110C", fg="#C98B62",
                                      font=(FONT_CN, 7), padx=px(7), pady=px(2))
        self.preview_badge.pack(side="left", padx=(px(10), 0))
        self.preview_kind_label = tk.Label(head, text="等待渲染", bg=PANEL, fg=MUTED_2,
                                           font=(FONT_EN, 7))
        self.preview_kind_label.pack(side="right")

        self.canvas = tk.Canvas(parent, bg=CANVAS_BG, bd=0, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self._on_canvas_configure)

        foot = tk.Frame(parent, bg=PANEL, height=px(33))
        foot.pack(fill="x", padx=px(16))
        foot.pack_propagate(False)
        self.preview_info = tk.Label(foot, text="正在准备第一束光…", bg=PANEL, fg=MUTED,
                                     font=(FONT_CN, 8), anchor="w")
        self.preview_info.pack(side="left", pady=px(9))
        self.preview_size = tk.Label(foot, text="—", bg=PANEL, fg=MUTED_2,
                                     font=(FONT_EN, 8), anchor="e")
        self.preview_size.pack(side="right", pady=px(9))

    def _build_controls(self, parent):
        # Section: presets
        self._section(parent, "外观预设", "选择一种氛围")
        grid = tk.Frame(parent, bg=BG)
        grid.pack(fill="x", pady=(px(2), px(8)))
        grid.grid_columnconfigure(0, weight=1, uniform="preset")
        grid.grid_columnconfigure(1, weight=1, uniform="preset")
        self.preset_cards = {}
        for i, (key, (title, en, color, temp, tint)) in enumerate(PRESETS.items()):
            card = PresetCard(grid, key, title, en, color, self._choose_preset)
            card.grid(row=i // 2, column=i % 2, sticky="nsew",
                      padx=(0, px(6)) if i % 2 == 0 else (px(6), 0),
                      pady=(0, px(6)))
            self.preset_cards[key] = card

        self._divider(parent, pady=px(8))
        self._section(parent, "参数微调", "拖动即时预览")

        self.sl_incl = ModernSlider(parent, "观测倾角", 6, 30, self.inclination,
                                    lambda v: f"{v:.0f}°", self._on_param_live, self._on_param_final)
        self.sl_incl.pack(fill="x", pady=(px(1), px(2)))
        self.sl_bright = ModernSlider(parent, "吸积盘亮度", 0.35, 1.8, self.brightness,
                                      lambda v: f"{v:.2f}×", self._on_param_live, self._on_param_final)
        self.sl_bright.pack(fill="x", pady=(px(1), px(2)))
        self.sl_temp = ModernSlider(parent, "色温", 5000, 16000, self.temperature,
                                    lambda v: f"{int(v):,} K", self._on_param_live, self._on_param_final)
        self.sl_temp.pack(fill="x", pady=(px(1), px(2)))
        self.sl_spin = ModernSlider(parent, "自转速度", 0.0, 0.98, self.spin,
                                    lambda v: f"a = {v:.2f}", self._on_param_live, self._on_param_final)
        self.sl_spin.pack(fill="x", pady=(px(1), px(2)))
        self.sl_bloom = ModernSlider(parent, "光晕强度", 0.0, 1.5, self.bloom,
                                     lambda v: f"{v:.2f}", self._on_param_live, self._on_param_final)
        self.sl_bloom.pack(fill="x", pady=(px(1), px(2)))

        self._divider(parent, pady=px(8))
        self._section(parent, "输出画质", f"匹配桌面 {self.screen_w} × {self.screen_h}")
        self.seg_quality = Segmented(parent, ["快速", "高清", "极致"], self.quality,
                                     self._choose_quality)
        self.seg_quality.pack(fill="x", pady=(px(2), px(5)))
        self.quality_note = tk.Label(parent, text="", bg=BG, fg=MUTED_2,
                                     font=(FONT_CN, 7), anchor="w")
        self.quality_note.pack(fill="x", pady=(0, px(8)))
        self._update_quality_note()

        buttons = tk.Frame(parent, bg=BG)
        buttons.pack(fill="x", side="bottom")
        self.btn_apply = RoundedButton(buttons, "设为桌面壁纸   →", self.apply_wallpaper,
                                       px(392), px(46), "primary", 11, bg=BG)
        self.btn_apply.pack(fill="x")
        row = tk.Frame(buttons, bg=BG)
        row.pack(fill="x", pady=(px(8), 0))
        self.btn_save = RoundedButton(row, "保存图片", self.export_image,
                                      px(190), px(36), "secondary", 9, bg=BG)
        self.btn_save.pack(side="left", fill="x", expand=True, padx=(0, px(5)))
        self.btn_new = RoundedButton(row, "换一个黑洞", self.randomize,
                                     px(190), px(36), "secondary", 9, bg=BG)
        self.btn_new.pack(side="left", fill="x", expand=True, padx=(px(5), 0))
        tk.Label(buttons, text="后台渲染，不占用窗口操作 · 应用后自动保存 PNG",
                 bg=BG, fg=MUTED_2, font=(FONT_CN, 7), anchor="center").pack(
            fill="x", pady=(px(8), 0))

    def _section(self, parent, title, caption=""):
        f = tk.Frame(parent, bg=BG)
        f.pack(fill="x", pady=(px(2), px(3)))
        tk.Label(f, text=title, bg=BG, fg=TEXT, font=(FONT_CN, 10, "bold"),
                 anchor="w").pack(side="left")
        if caption:
            tk.Label(f, text=caption, bg=BG, fg=MUTED_2, font=(FONT_CN, 7),
                     anchor="e").pack(side="right")
        return f

    def _divider(self, parent, pady=8):
        tk.Frame(parent, bg=BORDER_SOFT, height=max(1, px(1))).pack(fill="x", pady=px(pady))

    def _build_status(self):
        line = tk.Frame(self.root, bg="#06070A", height=px(29))
        line.pack(fill="x", side="bottom")
        line.pack_propagate(False)
        tk.Frame(line, bg=BORDER_SOFT, height=1).place(x=0, y=0, relwidth=1)
        self.status_dot = tk.Canvas(line, width=px(8), height=px(8), bg="#06070A",
                                    bd=0, highlightthickness=0)
        self.status_dot.pack(side="left", padx=(px(27), px(6)), pady=px(10))
        self._status_dot_color = MUTED_2
        self.status_dot.create_oval(px(1), px(1), px(7), px(7),
                                    fill=MUTED_2, outline="", tags="dot")
        self.status_label = tk.Label(line, text="就绪", bg="#06070A", fg=MUTED_2,
                                     font=(FONT_CN, 7), anchor="w")
        self.status_label.pack(side="left")
        tk.Label(line, text=f"SCHWARZSCHILD RAY TRACER  ·  v{VERSION}", bg="#06070A",
                 fg="#3A3F4B", font=(FONT_EN, 6)).pack(side="right", padx=px(27))

    # ------------------------------------------------------------------
    # state / settings
    # ------------------------------------------------------------------

    def _load_settings(self):
        p = data_dir() / "settings.json"
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            data = {}
        self.inclination = clamp(float(data.get("inclination", self.inclination)), 6, 30)
        self.spin = clamp(float(data.get("spin", self.spin)), 0.0, 0.98)
        self.brightness = clamp(float(data.get("brightness", self.brightness)), 0.35, 1.8)
        self.temperature = clamp(float(data.get("temperature", self.temperature)), 5000, 16000)
        self.star_density = clamp(float(data.get("star_density", self.star_density)), 0, 2)
        self.bloom = clamp(float(data.get("bloom", self.bloom)), 0, 1.5)
        self.tint = data.get("tint", self.tint)
        if self.tint not in {v[4] for v in PRESETS.values()}:
            self.tint = "gold"
        self.preset = data.get("preset", self.preset)
        if self.preset not in PRESETS:
            self.preset = "gold"
        self.quality = int(clamp(int(data.get("quality", self.quality)), 0, 2))
        self.seed = int(data.get("seed", self.seed))
        self.disk_time = float(data.get("disk_time", self.disk_time))
        self.azimuth = clamp(float(data.get("azimuth", self.azimuth)), -18, 18)
        self.restore_live = bool(data.get("live_enabled", False))
        self.live_enabled = self.restore_live

    def _save_settings(self):
        data = {
            "inclination": self.inclination,
            "spin": self.spin,
            "brightness": self.brightness,
            "temperature": self.temperature,
            "star_density": self.star_density,
            "bloom": self.bloom,
            "tint": self.tint,
            "preset": self.preset,
            "quality": self.quality,
            "seed": self.seed,
            "disk_time": self.disk_time,
            "azimuth": self.azimuth,
            "live_enabled": bool(self.live_enabled),
            "autostart": bool(self.autostart),
        }
        try:
            p = data_dir() / "settings.json"
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, p)
        except Exception:
            pass

    def _schedule_save(self):
        if self._closing:
            return
        if self._save_after is not None:
            try:
                self.root.after_cancel(self._save_after)
            except Exception:
                pass
        self._save_after = self.root.after(350, self._save_now)

    def _save_now(self):
        if self._save_after is not None:
            try:
                self.root.after_cancel(self._save_after)
            except Exception:
                pass
        self._save_after = None
        self._save_settings()

    def _set_preset_visual(self, preset, first=False):
        self.preset = preset if preset in PRESETS else "gold"
        for key, card in self.preset_cards.items():
            card.set_selected(key == self.preset)

    def _choose_preset(self, name):
        if name not in PRESETS:
            return
        title, en, color, temp, tint = PRESETS[name]
        self.tint = tint
        self.temperature = temp
        self.preset = name
        self.sl_temp.set(temp)
        self._set_preset_visual(name)
        self._on_param_final(None)

    def _choose_quality(self, index):
        self.quality = int(index)
        self._update_quality_note()
        self._schedule_save()

    def _update_quality_note(self):
        try:
            factor = (0.55, 0.75, 1.0)[self.quality]
            w = int(self.screen_w * factor)
            h = int(round(w * self.screen_h / self.screen_w))
            if self.quality == 2:
                note = f"原生 1:1 · {w} × {h}  ·  预计 15–30 秒"
            else:
                note = f"渲染 {w} × {h} 后 Lanczos 放大  ·  预计 8–20 秒"
            self.quality_note.configure(text=note)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # rendering preview
    # ------------------------------------------------------------------

    def _on_param_live(self, _value):
        self._read_sliders()
        self._schedule_save()
        self.preview_gen += 1
        if self.draft_after is not None:
            try:
                self.root.after_cancel(self.draft_after)
            except Exception:
                pass
        self.draft_after = self.root.after(260, lambda: self.start_preview("draft"))

    def _on_param_final(self, _value):
        self._read_sliders()
        self._schedule_save()
        self.preview_gen += 1
        if self.draft_after is not None:
            try:
                self.root.after_cancel(self.draft_after)
            except Exception:
                pass
        self.draft_after = self.root.after(120, lambda: self.start_preview("draft"))

    def _read_sliders(self):
        self.inclination = self.sl_incl.value
        self.spin = self.sl_spin.value
        self.brightness = self.sl_bright.value
        self.temperature = self.sl_temp.value
        self.bloom = self.sl_bloom.value
        if self.live_on:
            self._write_live_params()

    def _preview_params(self, kind: str) -> RenderSettings:
        w = 470 if kind == "draft" else 1120
        w = min(w, self.screen_w)
        h = max(200, int(round(w * self.screen_h / self.screen_w)))
        return self._snapshot(w, h)

    def _snapshot(self, w, h) -> RenderSettings:
        return RenderSettings(
            width=int(w), height=int(h), inclination=self.inclination,
            spin=self.spin, brightness=self.brightness, temperature=self.temperature,
            tint=self.tint, star_density=self.star_density, bloom=self.bloom,
            seed=self.seed, time=self.disk_time, azimuth=self.azimuth,
        )

    def start_preview(self, kind="draft", force=False):
        if self.busy or self._closing:
            return
        self.draft_after = None
        if not force and (self.preview_gen == self.current_shown_gen and kind == "draft"):
            return
        settings = self._preview_params(kind)
        self.preview_kind = kind
        self._progress_active = True
        self._progress_value = 0.02
        self._progress_text = "准备渲染…"
        self.preview_kind_label.configure(text="草稿" if kind == "draft" else "精细")
        self.preview_info.configure(text="正在生成预览…")
        self._draw_progress()
        self.preview_engine.submit(settings, self.preview_gen, kind)

    def _poll_queue(self):
        try:
            while True:
                msg = self.q.get_nowait()
                kind = msg[0]
                if kind == "progress":
                    _, gen, pkind, frac, text = msg
                    if gen != self.preview_gen or self.busy:
                        continue
                    self._progress_active = True
                    self._progress_value = float(frac)
                    self._progress_text = text
                    self.preview_info.configure(text=text)
                    self._draw_progress()
                elif kind == "preview":
                    _, gen, pkind, img = msg
                    if gen != self.preview_gen or self.busy:
                        continue
                    self._on_preview_ready(gen, pkind, img)
                elif kind == "preview_error":
                    _, gen, pkind, tb = msg
                    if gen == self.preview_gen:
                        self.set_status("预览渲染失败，请重试", "error")
                        print(tb, file=sys.stderr)
                elif kind == "apply_progress":
                    _, frac, text = msg
                    if self.busy_mode in ("apply", "export"):
                        self._progress_active = True
                        self._progress_value = float(frac)
                        self._progress_text = text
                        self.set_status(text, "busy")
                        self._draw_progress()
                elif kind == "apply_done":
                    _, img, bmp, png = msg
                    self._on_apply_done(img, bmp, png)
                elif kind == "export_done":
                    _, path = msg
                    self._on_export_done(path)
                elif kind == "hq_error":
                    _, tb = msg
                    self._on_hq_error(tb)
        except queue.Empty:
            pass
        if not self._closing:
            self.root.after(32, self._poll_queue)

    def _on_preview_ready(self, gen, kind, img):
        self.preview_pil = img
        self.preview_settings = self._preview_params(kind)
        self.current_shown_gen = gen
        self._progress_active = False
        self._draw_preview()
        self.preview_size.configure(text=f"{img.width} × {img.height}")
        self.preview_info.configure(text="预览已更新 · 拖动滑块继续调整")
        self.preview_kind_label.configure(text="草稿" if kind == "draft" else "精细预览")
        if kind == "draft":
            if self.detail_after is not None:
                try:
                    self.root.after_cancel(self.detail_after)
                except Exception:
                    pass
            self.detail_after = self.root.after(520, self._start_detail)
        self.set_status("预览就绪", "idle")

    def _start_detail(self):
        self.detail_after = None
        if self.busy or self._closing:
            return
        if self.preview_gen != self.current_shown_gen:
            return
        self.start_preview("detail", force=True)

    # ------------------------------------------------------------------
    # canvas drawing
    # ------------------------------------------------------------------

    def _on_canvas_configure(self, _):
        if self.canvas_after is not None:
            try:
                self.root.after_cancel(self.canvas_after)
            except Exception:
                pass
        self.canvas_after = self.root.after(80, self._draw_preview)

    def _draw_preview(self):
        self.canvas_after = None
        c = self.canvas
        c.delete("all")
        w = c.winfo_width()
        h = c.winfo_height()
        if w <= 10 or h <= 10:
            return
        if self.preview_pil is None:
            self._draw_placeholder(w, h)
            if self._progress_active:
                self._draw_progress()
            return

        margin = px(16)
        iw, ih = self.preview_pil.size
        scale = min((w - 2 * margin) / iw, (h - 2 * margin) / ih)
        tw, th = max(1, int(iw * scale)), max(1, int(ih * scale))
        if (tw, th) != (iw, ih):
            im = self.preview_pil.resize((tw, th), Image.Resampling.LANCZOS)
        else:
            im = self.preview_pil
        self.preview_photo = ImageTk.PhotoImage(im)
        x = (w - tw) // 2
        y = (h - th) // 2
        c.create_image(x, y, image=self.preview_photo, anchor="nw")
        c.create_rectangle(x, y, x + tw - 1, y + th - 1, outline="#272C37", width=1)
        # Soft corner ticks.
        tick = px(9)
        for xx, yy, dx, dy in ((x, y, 1, 1), (x + tw, y, -1, 1), (x, y + th, 1, -1), (x + tw, y + th, -1, -1)):
            c.create_line(xx, yy, xx + dx * tick, yy, fill="#4B3524", width=1)
            c.create_line(xx, yy, xx, yy + dy * tick, fill="#4B3524", width=1)
        if self._progress_active:
            self._draw_progress()

    def _draw_placeholder(self, w, h):
        c = self.canvas
        cx, cy = w / 2, h / 2 - px(18)
        radius = min(w, h) * 0.155
        c.create_oval(cx - radius * 1.35, cy - radius * 1.35,
                      cx + radius * 1.35, cy + radius * 1.35,
                      outline="#19141A", width=px(2))
        c.create_arc(cx - radius * 1.35, cy - radius * 1.35,
                     cx + radius * 1.35, cy + radius * 1.35,
                     start=self._placeholder_angle, extent=70,
                     style="arc", outline="#5C351D", width=px(2), tags="ph_anim")
        c.create_oval(cx - radius, cy - radius, cx + radius, cy + radius,
                      fill="#000000", outline="#3A2A20", width=px(1))
        c.create_arc(cx - radius, cy - radius, cx + radius, cy + radius,
                     start=self._placeholder_angle + 150, extent=50,
                     style="arc", outline=ACCENT, width=max(1, px(1.2)), tags="ph_anim")
        c.create_text(cx, cy + radius + px(44), text="正在生成事件视界",
                      fill="#D8D6D2", font=(FONT_CN, 12, "bold"))
        c.create_text(cx, cy + radius + px(68), text="首次渲染通常只需几秒",
                      fill=MUTED_2, font=(FONT_CN, 8))

    def _animate_placeholder(self):
        if self._closing:
            return
        if self.preview_pil is not None:
            return
        self._placeholder_angle = (self._placeholder_angle + 2) % 360
        self.canvas.delete("ph_anim")
        # Redraw only the two arcs.
        c = self.canvas
        w, h = c.winfo_width(), c.winfo_height()
        if w > 10 and h > 10:
            cx, cy = w / 2, h / 2 - px(18)
            radius = min(w, h) * 0.155
            c.create_arc(cx - radius * 1.35, cy - radius * 1.35,
                         cx + radius * 1.35, cy + radius * 1.35,
                         start=self._placeholder_angle, extent=70, style="arc",
                         outline="#5C351D", width=px(2), tags="ph_anim")
            c.create_arc(cx - radius, cy - radius, cx + radius, cy + radius,
                         start=self._placeholder_angle + 150, extent=50, style="arc",
                         outline=ACCENT, width=max(1, px(1.2)), tags="ph_anim")
        self.root.after(55, self._animate_placeholder)

    def _draw_progress(self):
        c = self.canvas
        c.delete("progress")
        if not self._progress_active:
            return
        w, h = c.winfo_width(), c.winfo_height()
        if w <= 10:
            return
        bar_h = px(3)
        y = h - bar_h
        c.create_rectangle(0, y, w, h, fill="#090A0E", outline="", tags="progress")
        c.create_rectangle(0, y, int(w * clamp(self._progress_value, 0, 1)), h,
                           fill=ACCENT, outline="", tags="progress")
        txt = self._progress_text or "渲染中…"
        c.create_text(px(14), h - px(14), anchor="sw", text=txt,
                      fill="#B7B1AA", font=(FONT_CN, 7), tags="progress")
        c.create_text(w - px(14), h - px(14), anchor="se",
                      text=f"{int(self._progress_value * 100)}%",
                      fill="#D6A17A", font=(FONT_EN, 7, "bold"), tags="progress")

    # ------------------------------------------------------------------
    # actions
    # ------------------------------------------------------------------

    def _live_paths(self):
        d = data_dir()
        return d / "live.pid", d / "live_params.json", d / "live.log"

    @staticmethod
    def _pid_alive(pid: int) -> bool:
        if not pid:
            return False
        try:
            h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
            if not h:
                return False
            code = wt.DWORD()
            ok = ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
            ctypes.windll.kernel32.CloseHandle(h)
            return bool(ok) and code.value == 259
        except Exception:
            return False

    def _live_running_pid(self) -> int:
        pid_path, _, _ = self._live_paths()
        try:
            pid = int(pid_path.read_text(encoding="utf-8").strip())
        except Exception:
            return 0
        return pid if self._pid_alive(pid) else 0

    def _write_live_params(self):
        _, params_path, _ = self._live_paths()
        color = PRESETS.get(self.preset, PRESETS["gold"])[2]
        data = {
            "spin": float(self.spin),
            "temperature": float(self.temperature),
            "brightness": float(self.brightness),
            "bloom": float(clamp(self.bloom * 0.78 + 0.16, 0.2, 1.4)),
            "star_density": float(self.star_density),
            "tint": [round(color[0] / 255.0, 4), round(color[1] / 255.0, 4), round(color[2] / 255.0, 4)],
            "updated": time.time(),
        }
        try:
            tmp = params_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, params_path)
        except Exception:
            pass

    def _live_command(self):
        if getattr(sys, "frozen", False):
            return [sys.executable, "--live-wallpaper"]
        exe = Path(sys.executable)
        if exe.name.lower() == "python.exe":
            pyw = exe.with_name("pythonw.exe")
            if pyw.exists():
                exe = pyw
        return [str(exe), str(Path(__file__).resolve()), "--live-wallpaper"]

    def _autostart_command(self) -> str:
        if getattr(sys, "frozen", False):
            return f'"{Path(sys.executable).resolve()}" --autostart'
        exe = Path(sys.executable).resolve()
        if exe.name.lower() == "python.exe":
            pyw = exe.with_name("pythonw.exe")
            if pyw.exists():
                exe = pyw
        return f'"{exe}" "{Path(__file__).resolve()}" --autostart'

    def _read_autostart(self):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
                value, _ = winreg.QueryValueEx(key, RUN_VALUE)
                return str(value)
        except OSError:
            return None

    def _sync_autostart_command(self):
        expected = self._autostart_command()
        current = self._read_autostart()
        if current is None or current == expected:
            return
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, expected)
        except OSError:
            pass

    def toggle_autostart(self):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                if self.autostart:
                    try:
                        winreg.DeleteValue(key, RUN_VALUE)
                    except FileNotFoundError:
                        pass
                else:
                    winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, self._autostart_command())
        except OSError as exc:
            self.set_status("无法写入开机自启项", "error")
            messagebox.showerror("开机自启", f"写入当前用户启动项失败：\n{exc}", parent=self.root)
            return

        self.autostart = not self.autostart
        self.autostart_toggle.set_on(self.autostart)
        self._schedule_save()
        if self.autostart:
            self.set_status("已开启开机自启 · 下次登录会恢复当前设置", "success")
        else:
            self.set_status("已关闭开机自启", "idle")

    def _restore_live_on_boot(self):
        if self._closing:
            return
        if self._live_running_pid():
            self.live_on = True
            self.live_toggle.set_on(True)
            return
        if self.live_enabled and not self.live_on and not self.busy:
            self.start_live()

    def toggle_live(self):
        if self._live_running_pid() or self.live_on:
            self.stop_live()
        else:
            self.start_live()

    def start_live(self):
        if self._live_running_pid():
            self.live_on = True
            self.live_enabled = True
            self.live_toggle.set_on(True)
            self._save_now()
            self.set_status("动态壁纸运行中 · 拖动黑洞旋转视角 · Ctrl+Alt+B 停止", "success")
            return
        self._write_live_params()
        _, _, log_path = self._live_paths()
        try:
            log_f = open(log_path, "a", encoding="utf-8")
            env = os.environ.copy()
            env["EVENTHORIZON_DATA"] = str(data_dir())
            cwd = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
            self.live_proc = subprocess.Popen(
                self._live_command(),
                cwd=str(cwd),
                stdout=log_f,
                stderr=log_f,
                stdin=subprocess.DEVNULL,
                creationflags=0x08000000,
                env=env,
            )
            self._live_proc_log = log_f
            self.live_on = True
            self.live_enabled = True
            self._live_starting = True
            self.live_toggle.set_on(True)
            self._save_now()
            self.set_status("正在启动动态壁纸…", "busy")
            self.root.after(2200, lambda: self._verify_live_start(1))
        except Exception as exc:
            self.live_on = False
            self.live_toggle.set_on(False)
            self.set_status("动态壁纸启动失败", "error")
            messagebox.showerror("动态壁纸", f"无法启动实时渲染进程：\n{exc}", parent=self.root)

    def _verify_live_start(self, attempt=1):
        if self._closing:
            return
        pid = self._live_running_pid()
        if pid:
            self._live_starting = False
            self.live_on = True
            self.live_enabled = True
            self.live_toggle.set_on(True)
            self._save_now()
            self.set_status("动态壁纸运行中 · 拖动黑洞旋转视角 · Ctrl+Alt+B 停止", "success")
            self._show_toast("动态壁纸已启动", "按住桌面上的黑洞拖动，即可改变观察角度")
            return
        still_booting = self.live_proc is not None and self.live_proc.poll() is None
        if still_booting and attempt < 4:
            self.root.after(1800, lambda: self._verify_live_start(attempt + 1))
            return
        self._live_starting = False
        self.live_on = False
        self.live_enabled = False
        self.live_toggle.set_on(False)
        self._save_now()
        self.set_status("动态壁纸启动失败", "error")
        _, _, log_path = self._live_paths()
        detail = ""
        try:
            lines = log_path.read_text(encoding="utf-8", errors="replace").strip().splitlines()
            detail = "\n".join(lines[-3:])
        except Exception:
            pass
        messagebox.showerror(
            "动态壁纸启动失败",
            "未能把实时黑洞挂到桌面 WorkerW 图层。\n\n"
            "请确认显卡驱动支持 OpenGL 3.3，且没有其他软件占用桌面图层。\n"
            + (("\n" + detail) if detail else ""),
            parent=self.root,
        )

    def stop_live(self):
        pid = self._live_running_pid()
        if pid:
            try:
                os.kill(pid, signal.SIGTERM)
            except Exception:
                pass
            time.sleep(0.15)
            if self._pid_alive(pid):
                try:
                    h = ctypes.windll.kernel32.OpenProcess(0x0001, False, pid)
                    if h:
                        ctypes.windll.kernel32.TerminateProcess(h, 0)
                        ctypes.windll.kernel32.CloseHandle(h)
                except Exception:
                    pass
        if self.live_proc is not None:
            try:
                if self.live_proc.poll() is None:
                    self.live_proc.terminate()
            except Exception:
                pass
            self.live_proc = None
        if self._live_proc_log is not None:
            try:
                self._live_proc_log.close()
            except Exception:
                pass
            self._live_proc_log = None
        try:
            self._live_paths()[0].unlink(missing_ok=True)
        except Exception:
            pass
        self.live_on = False
        self.live_enabled = False
        self._live_starting = False
        self.live_toggle.set_on(False)
        self._refresh_static_wallpaper()
        self._save_now()
        self.set_status("动态壁纸已停止", "idle")

    def _refresh_static_wallpaper(self):
        """Force Explorer to repaint the static wallpaper after live stops."""
        try:
            src = Path(get_wallpaper())
            if not src.is_file():
                return
            d = data_dir()
            a = d / "restore-a.bmp"
            dst = (d / "restore-b.bmp") if a.exists() else a
            shutil.copyfile(src, dst)
            set_wallpaper(dst)
        except Exception:
            pass

    def _refresh_live_state(self):
        if self._closing:
            return
        pid = self._live_running_pid()
        if pid:
            if not self.live_on:
                self.live_on = True
                self.live_toggle.set_on(True)
                self.set_status("动态壁纸运行中 · 拖动黑洞旋转视角 · Ctrl+Alt+B 停止", "success")
            self.live_enabled = True
            self._live_was_running = True
        elif self.live_on and not self._live_starting:
            self.live_on = False
            self.live_enabled = False
            self.live_toggle.set_on(False)
            if self._live_was_running:
                self._refresh_static_wallpaper()
                self.set_status("动态壁纸已停止", "idle")
                self._schedule_save()
            self._live_was_running = False
        self._live_check_after = self.root.after(2000, self._refresh_live_state)

    def randomize(self):
        if self.busy:
            return
        self.seed = random.randrange(1, 2_000_000_000)
        self.disk_time = random.uniform(14.0, 58.0)
        self.azimuth = random.uniform(-9.0, 9.0)
        self._on_param_final(None)
        self._schedule_save()
        self.set_status("已生成新的吸积盘结构", "idle")

    def _hq_size(self):
        factor = (0.55, 0.75, 1.0)[self.quality]
        w = int(self.screen_w * factor)
        h = int(round(w * self.screen_h / self.screen_w))
        return max(640, w), max(400, h)

    def apply_wallpaper(self):
        if self.busy:
            return
        if self.live_on or self._live_running_pid():
            self.stop_live()
        self._start_hq("apply")

    def export_image(self):
        if self.busy:
            return
        default_name = time.strftime("event-horizon-%Y%m%d-%H%M%S.png")
        path = filedialog.asksaveasfilename(
            title="保存黑洞壁纸",
            initialdir=str(pictures_dir()),
            initialfile=default_name,
            defaultextension=".png",
            filetypes=[("PNG 图片", "*.png")],
        )
        if not path:
            return
        self._start_hq("export", out_path=path)

    def _start_hq(self, mode, out_path=None):
        if self.busy or self._closing:
            return
        self.busy = True
        self.busy_mode = mode
        self.preview_gen += 1
        self.preview_engine.cancel()
        self._progress_active = True
        self._progress_value = 0.01
        self._progress_text = "启动并行光线追踪…"
        self._draw_progress()
        self.btn_apply.set_enabled(False)
        self.btn_save.set_enabled(False)
        self.btn_new.set_enabled(False)
        self.btn_apply.set_text("正在渲染…" if mode == "apply" else "设为桌面壁纸   →")
        self.set_status("正在并行渲染高画质壁纸…", "busy")
        w, h = self._hq_size()
        settings = self._snapshot(w, h)
        self._hq_start = time.perf_counter()
        self.preview_info.configure(text=f"高画质渲染 {w} × {h}…")

        t = threading.Thread(target=self._hq_job, args=(mode, settings, out_path), daemon=True)
        t.start()

    def _hq_job(self, mode, settings, out_path):
        try:
            def prog(frac, text):
                self.q.put(("apply_progress", float(frac), text))

            try:
                img = render_parallel(settings, workers=min(8, max(2, (os.cpu_count() or 4) - 1)),
                                      progress=prog)
            except Exception:
                # A frozen environment can be finicky about child processes.
                self.q.put(("apply_progress", 0.05, "并行不可用，改用单线程渲染…"))
                r = BlackHoleRenderer()

                def prog2(frac, text):
                    self.q.put(("apply_progress", float(frac) * 0.9, text))

                img = r.render(settings, progress=prog2)
            if img is None:
                raise RuntimeError("渲染被取消")
            if mode == "apply":
                stem = time.strftime("event-horizon-%Y%m%d-%H%M%S")
                bmp, png = prepare_wallpaper(img, stem=stem)
                set_wallpaper(bmp)
                self.q.put(("apply_done", img, str(bmp), str(png) if png else ""))
            else:
                path = Path(out_path)
                path.parent.mkdir(parents=True, exist_ok=True)
                img.save(path, "PNG", optimize=True)
                self.q.put(("export_done", str(path)))
        except Exception:
            self.q.put(("hq_error", traceback.format_exc()))

    def _on_apply_done(self, img, bmp, png):
        self.busy = False
        self.busy_mode = ""
        self._progress_active = False
        self._enable_actions()
        self.preview_pil = img
        self.preview_size.configure(text=f"{img.width} × {img.height}")
        self.preview_info.configure(text="已设为桌面壁纸 · 原图已保存")
        self.current_shown_gen = self.preview_gen
        self._draw_preview()
        self.btn_apply.set_text("设为桌面壁纸   →")
        self.set_status("壁纸已更新，桌面正在刷新…", "success")
        folder = str(pictures_dir())
        self._show_toast("壁纸已更换", "PNG 已保存到 图片\\EventHorizon",
                         action=("打开文件夹", lambda: os.startfile(folder)))
        self._save_settings()
        self.root.after(6000, lambda: self.set_status("就绪", "idle"))

    def _on_export_done(self, path):
        self.busy = False
        self.busy_mode = ""
        self._progress_active = False
        self._enable_actions()
        self.btn_apply.set_text("设为桌面壁纸   →")
        self._draw_progress()
        self.set_status("图片已保存", "success")
        self._show_toast("图片已保存", Path(path).name,
                         action=("打开文件夹", lambda: os.startfile(str(Path(path).parent))))
        self._save_settings()

    def _on_hq_error(self, tb):
        self.busy = False
        self.busy_mode = ""
        self._progress_active = False
        self._enable_actions()
        self.btn_apply.set_text("设为桌面壁纸   →")
        self._draw_progress()
        self.set_status("渲染失败", "error")
        print(tb, file=sys.stderr)
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(250, lambda: self.root.attributes("-topmost", False))
        messagebox.showerror("渲染失败", "生成壁纸时遇到问题。\n\n" + tb.strip().splitlines()[-1],
                             parent=self.root)

    def _enable_actions(self):
        self.btn_apply.set_enabled(True)
        self.btn_save.set_enabled(True)
        self.btn_new.set_enabled(True)

    def _show_toast(self, title, sub, action=None):
        if self._toast_after is not None:
            try:
                self.root.after_cancel(self._toast_after)
            except Exception:
                pass
        old = getattr(self, "toast", None)
        if old is not None:
            try:
                old.destroy()
            except Exception:
                pass
        wrap = tk.Frame(self.preview_card, bg="#101A15", highlightthickness=px(1),
                        highlightbackground="#2D5A43")
        wrap.place(relx=0.5, rely=0.955, anchor="s")
        inner = tk.Frame(wrap, bg="#101A15")
        inner.pack(padx=px(16), pady=px(10))
        mark = tk.Label(inner, text="✓", bg="#101A15", fg=SUCCESS,
                        font=(FONT_EN, 13, "bold"))
        mark.pack(side="left", padx=(0, px(9)))
        txt = tk.Frame(inner, bg="#101A15")
        txt.pack(side="left")
        tk.Label(txt, text=title, bg="#101A15", fg="#E6F6EC",
                 font=(FONT_CN, 9, "bold"), anchor="w").pack(fill="x")
        tk.Label(txt, text=sub, bg="#101A15", fg="#7FA28C",
                 font=(FONT_CN, 7), anchor="w").pack(fill="x")
        if action:
            lab = tk.Label(inner, text=action[0] + "  →", bg="#101A15", fg=SUCCESS,
                           font=(FONT_CN, 7, "bold"), cursor="hand2")
            lab.pack(side="left", padx=(px(20), 0))
            lab.bind("<Button-1>", lambda e: action[1]())
        self.toast = wrap
        wrap.lift()
        self._toast_after = self.root.after(7000, self._hide_toast)

    def _hide_toast(self):
        self._toast_after = None
        if getattr(self, "toast", None) is not None:
            try:
                self.toast.destroy()
            except Exception:
                pass
            self.toast = None

    def set_status(self, text, kind="idle"):
        color = {"idle": MUTED_2, "busy": ACCENT, "success": SUCCESS, "error": DANGER}.get(kind, MUTED_2)
        try:
            self.status_label.configure(text=text, fg=color if kind != "idle" else MUTED_2)
            self.status_dot.itemconfigure("dot", fill=color)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # close
    # ------------------------------------------------------------------

    def on_close(self):
        if self.busy:
            if not messagebox.askyesno("正在渲染", "高画质渲染仍在进行，确定要退出吗？", parent=self.root):
                return
        self._closing = True
        self._save_now()
        try:
            self.preview_engine.shutdown()
        except Exception:
            pass
        self.root.destroy()


def main():
    global SCALE
    enable_dpi_awareness()
    multiprocessing.freeze_support()
    if "--live-wallpaper" in sys.argv:
        try:
            from live_wallpaper import run_live_wallpaper
            sys.exit(run_live_wallpaper())
        except Exception:
            try:
                log = data_dir() / "live.log"
                log.write_text(traceback.format_exc(), encoding="utf-8")
            except Exception:
                pass
            sys.exit(1)
    try:
        dpi = ctypes.windll.user32.GetDpiForSystem()
        dpi_scale = max(1.0, dpi / 96.0)
    except Exception:
        dpi_scale = 1.0
    # The window is designed at 1360x820 logical pixels.  On smaller / highly
    # scaled desktops, shrink the whole UI (fonts included) just enough to fit.
    sw, sh, _, _, _ = screen_metrics()
    logical_w, logical_h = sw / dpi_scale, sh / dpi_scale
    zoom = min(1.0, (logical_w - 60) / 1360.0, (logical_h - 60) / 820.0)
    zoom = max(0.72, zoom)
    SCALE = dpi_scale * zoom

    root = tk.Tk()
    try:
        root.tk.call("tk", "scaling", max(1.0, SCALE * 1.3333))
    except Exception:
        pass
    try:
        app = EventHorizonApp(root)
    except Exception:
        tb = traceback.format_exc()
        print(tb, file=sys.stderr)
        try:
            messagebox.showerror("事件视界 · 启动失败",
                                 "程序启动时遇到问题：\n\n" + tb.strip().splitlines()[-1])
        except Exception:
            pass
        root.destroy()
        return
    root.mainloop()


if __name__ == "__main__":
    main()

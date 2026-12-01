"""Real-time interactive black hole rendered behind the Windows desktop icons.

The window is re-parented into Explorer's WorkerW wallpaper layer, so icons
and normal applications stay above it.  Mouse drags are read globally (the
wallpaper window may sit below the icon list), and Ctrl+Alt+B stops it.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import logging
import math
import os
import signal
import sys
import time
import traceback
from pathlib import Path

import glfw
import moderngl
import numpy as np

from renderer import kerr_isco
from wallpaper import data_dir, enable_dpi_awareness, screen_metrics

LOG = logging.getLogger("eventhorizon.live")

# --- win32 shorthand -------------------------------------------------------
u = ctypes.windll.user32
k32 = ctypes.windll.kernel32
u.SendMessageTimeoutW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, wt.UINT, wt.UINT,
                                  ctypes.POINTER(ctypes.c_size_t)]
u.SendMessageTimeoutW.restype = ctypes.c_size_t
u.GetAsyncKeyState.restype = ctypes.c_short
u.RegisterHotKey.argtypes = [wt.HWND, ctypes.c_int, wt.UINT, wt.UINT]
u.UnregisterHotKey.argtypes = [wt.HWND, ctypes.c_int]

SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SWP_SHOWWINDOW = 0x0040
WH_MOUSE_LL = 14
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
LVM_HITTEST = 0x1012
LVHT_ONITEM = 0x000E
LVHT_NOWHERE = 0x0001
GWL_STYLE = -16
GWL_EXSTYLE = -20
WS_CHILD = 0x40000000
WS_VISIBLE = 0x10000000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WM_HOTKEY = 0x0312
PM_REMOVE = 0x0001
HOTKEY_ID = 0xB001
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
VK_B = 0x42
STILL_ACTIVE = 259


class LVHITTESTINFO(ctypes.Structure):
    _fields_ = [
        ("pt", wt.POINT),
        ("flags", wt.UINT),
        ("iItem", ctypes.c_int),
        ("iSubItem", ctypes.c_int),
        ("iGroup", ctypes.c_int),
        ("iGroupDepth", ctypes.c_int),
    ]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wt.POINT),
        ("mouseData", wt.DWORD),
        ("flags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


MOUSE_HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wt.WPARAM, wt.LPARAM)
u.SetWindowsHookExW.argtypes = [ctypes.c_int, MOUSE_HOOKPROC, wt.HINSTANCE, wt.DWORD]
u.SetWindowsHookExW.restype = ctypes.c_void_p
u.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
u.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wt.WPARAM, wt.LPARAM]
u.CallNextHookEx.restype = ctypes.c_ssize_t
u.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, ctypes.c_void_p]
u.SendMessageW.restype = ctypes.c_ssize_t
u.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
u.GetWindowThreadProcessId.restype = wt.DWORD
k32.OpenProcess.restype = wt.HANDLE
k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
k32.VirtualAllocEx.restype = ctypes.c_void_p
k32.VirtualAllocEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wt.DWORD, wt.DWORD]
k32.VirtualFreeEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wt.DWORD]
k32.WriteProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                                   ctypes.POINTER(ctypes.c_size_t)]
k32.ReadProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                                  ctypes.POINTER(ctypes.c_size_t)]


def _pid_alive(pid: int) -> bool:
    try:
        h = k32.OpenProcess(0x1000, False, int(pid))
        if not h:
            return False
        code = wt.DWORD()
        ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
        k32.CloseHandle(h)
        return bool(ok) and code.value == STILL_ACTIVE
    except Exception:
        return False


def _read_pid(path: Path) -> int:
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except Exception:
        return 0


def _find_workerw() -> int:
    """Return Explorer's wallpaper WorkerW (the layer behind desktop icons)."""
    progman = u.FindWindowW("Progman", None)
    if not progman:
        return 0
    res = ctypes.c_size_t()
    u.SendMessageTimeoutW(progman, 0x052C, 0, 0, 0, 1200, ctypes.byref(res))
    worker = u.FindWindowExW(progman, 0, "WorkerW", None)
    if worker:
        return worker

    # Fallback for Explorer builds where WorkerW is a sibling of Progman.
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def enum_proc(hwnd, _):
        if u.FindWindowExW(hwnd, 0, "SHELLDLL_DefView", None):
            sibling = u.FindWindowExW(hwnd, 0, "WorkerW", None)
            if sibling:
                found.append(sibling)
        return True

    u.EnumWindows(enum_proc, 0)
    return found[0] if found else 0


def _params_path() -> Path:
    return data_dir() / "live_params.json"


def _view_path() -> Path:
    return data_dir() / "live_view.json"


def _pid_path() -> Path:
    return data_dir() / "live.pid"


def _load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


class LiveWallpaper:
    def __init__(self):
        self.params_mtime = 0.0
        self.spin = 0.55
        self.temperature = 9200.0
        self.tint = (1.0, 0.62, 0.28)
        self.brightness = 1.0
        self.star = 1.0
        self.bloom = 0.62
        self.rin = kerr_isco(self.spin)
        self.rout = 11.5
        self.yaw = 0.0
        self.pitch = math.radians(8.0)
        self.dragging = False
        self.prev_lmb = False
        self.hotkey_prev = False
        self.last_cursor = (0, 0)
        self.press_empty = False
        self.suppress_drag = False
        self.lmb_down = False
        self.hook_lmb = False
        self._desktop_lv = 0
        self._mouse_hook = None
        self._mouse_proc = None
        self.running = True
        self.window = None
        self.ctx = None
        self.hwnd = 0
        self.worker = 0

    # -- setup -----------------------------------------------------------
    def _load_params(self, force=False):
        path = _params_path()
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return
        if not force and mtime == self.params_mtime:
            return
        self.params_mtime = mtime
        data = _load_json(path)
        self.spin = _clamp(float(data.get("spin", self.spin)), 0.0, 0.98)
        self.temperature = _clamp(float(data.get("temperature", self.temperature)), 3000.0, 20000.0)
        tint = data.get("tint", self.tint)
        if isinstance(tint, (list, tuple)) and len(tint) >= 3:
            self.tint = tuple(_clamp(float(x), 0.0, 1.0) for x in tint[:3])
        self.brightness = _clamp(float(data.get("brightness", self.brightness)), 0.2, 2.2)
        self.star = _clamp(float(data.get("star_density", self.star)), 0.0, 3.0)
        self.bloom = _clamp(float(data.get("bloom", self.bloom)), 0.0, 1.6)
        self.rin = kerr_isco(self.spin)

    def _load_view(self):
        data = _load_json(_view_path())
        if "yaw" in data:
            self.yaw = float(data["yaw"])
        if "pitch" in data:
            self.pitch = math.radians(_clamp(float(data["pitch"]), 3.0, 35.0))

    def _save_view(self):
        try:
            _view_path().write_text(json.dumps({
                "yaw": self.yaw,
                "pitch": math.degrees(self.pitch),
            }, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    def _setup_gl(self):
        sw, sh, sx, sy, _ = screen_metrics()
        self.screen_w, self.screen_h = sw, sh
        self.screen_x, self.screen_y = sx, sy

        if not glfw.init():
            raise RuntimeError("GLFW 初始化失败")
        glfw.window_hint(glfw.VISIBLE, glfw.FALSE)
        glfw.window_hint(glfw.DECORATED, glfw.FALSE)
        glfw.window_hint(glfw.RESIZABLE, glfw.FALSE)
        glfw.window_hint(glfw.CONTEXT_VERSION_MAJOR, 3)
        glfw.window_hint(glfw.CONTEXT_VERSION_MINOR, 3)
        glfw.window_hint(glfw.OPENGL_PROFILE, glfw.OPENGL_CORE_PROFILE)
        self.window = glfw.create_window(320, 200, "EventHorizonLiveWallpaper", None, None)
        if not self.window:
            raise RuntimeError("无法创建 OpenGL 窗口")
        glfw.make_context_current(self.window)
        glfw.swap_interval(1)
        self.ctx = moderngl.create_context()
        LOG.info("GL: %s / %s", self.ctx.info.get("GL_VERSION"), self.ctx.info.get("GL_RENDERER"))

        self.hwnd = glfw.get_win32_window(self.window)
        worker = _find_workerw()
        if not worker:
            raise RuntimeError("找不到桌面 WorkerW，无法挂载动态壁纸")
        self.worker = worker
        u.SetParent(self.hwnd, worker)
        style = u.GetWindowLongW(self.hwnd, GWL_STYLE)
        u.SetWindowLongW(self.hwnd, GWL_STYLE, (style | WS_CHILD | WS_VISIBLE) & ~0x00C00000)
        ex = u.GetWindowLongW(self.hwnd, GWL_EXSTYLE)
        u.SetWindowLongW(self.hwnd, GWL_EXSTYLE, ex | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
        u.SetWindowPos(self.hwnd, 0, self.screen_x, self.screen_y,
                       self.screen_w, self.screen_h,
                       SWP_NOACTIVATE | SWP_SHOWWINDOW | SWP_FRAMECHANGED)
        glfw.show_window(self.window)
        glfw.set_window_size_callback(self.window, lambda *_: None)

        # Internal resolution; upscaled by the final pass.
        self.rw = min(1600, max(960, int(self.screen_w * 0.58)))
        self.rh = max(540, int(round(self.rw * self.screen_h / self.screen_w)))
        self.bw, self.bh = self.rw // 4, self.rh // 4
        LOG.info("live resolution %sx%s (bloom %sx%s)", self.rw, self.rh, self.bw, self.bh)

        base = Path(__file__).resolve().parent
        if getattr(sys, "_MEIPASS", None):
            base = Path(sys._MEIPASS)
        assets = base / "assets"
        vert = (assets / "live.vert").read_text(encoding="utf-8")
        self.scene_prog = self.ctx.program(
            vertex_shader=vert,
            fragment_shader=(assets / "live.frag").read_text(encoding="utf-8"),
        )
        self.bright_prog = self.ctx.program(
            vertex_shader=vert,
            fragment_shader=(assets / "bloom_bright.frag").read_text(encoding="utf-8"),
        )
        self.blur_prog = self.ctx.program(
            vertex_shader=vert,
            fragment_shader=(assets / "bloom_blur.frag").read_text(encoding="utf-8"),
        )
        self.final_prog = self.ctx.program(
            vertex_shader=vert,
            fragment_shader=(assets / "live_final.frag").read_text(encoding="utf-8"),
        )

        quad = np.array([-1, -1, 1, -1, -1, 1, 1, 1], dtype="f4")
        self.vbo = self.ctx.buffer(quad.tobytes())
        self.vaos = [self.ctx.vertex_array(p, [(self.vbo, "2f", "in_vert")])
                     for p in (self.scene_prog, self.bright_prog, self.blur_prog, self.final_prog)]
        self.vao_scene, self.vao_bright, self.vao_blur, self.vao_final = self.vaos

        def tex(w, h, comps=4, dtype="f4"):
            t = self.ctx.texture((w, h), comps, dtype=dtype)
            t.filter = (moderngl.LINEAR, moderngl.LINEAR)
            t.repeat_x = False
            t.repeat_y = False
            return t

        self.scene_tex = tex(self.rw, self.rh)
        self.scene_fbo = self.ctx.framebuffer(color_attachments=[self.scene_tex])
        self.bloom_a = tex(self.bw, self.bh)
        self.bloom_a_fbo = self.ctx.framebuffer(color_attachments=[self.bloom_a])
        self.bloom_b = tex(self.bw, self.bh)
        self.bloom_b_fbo = self.ctx.framebuffer(color_attachments=[self.bloom_b])

        self.scene_prog["u_res"].value = (float(self.rw), float(self.rh))
        self.scene_prog["u_fov"].value = math.radians(37.0)
        self.scene_prog["u_rout"].value = float(self.rout)
        self.scene_prog["u_doppler"].value = 0.70
        self.scene_prog["u_temp"].value = float(self.temperature)
        self.scene_prog["u_bright"].value = float(self.brightness)
        self.scene_prog["u_spin"].value = float(self.spin)
        self.scene_prog["u_rin"].value = float(self.rin)
        self.scene_prog["u_star"].value = float(self.star)
        self.scene_prog["u_tint"].value = self.tint
        self.bright_prog["u_res"].value = (float(self.bw), float(self.bh))
        self.blur_prog["u_res"].value = (float(self.bw), float(self.bh))
        self.final_prog["u_res"].value = (float(self.screen_w), float(self.screen_h))
        self.final_prog["u_exposure"].value = 0.90
        self.final_prog["u_bloom"].value = float(self.bloom)

    # -- input -----------------------------------------------------------
    def _cursor(self):
        p = wt.POINT()
        u.GetCursorPos(ctypes.byref(p))
        return int(p.x), int(p.y)

    def _desktop_at(self, x, y) -> bool:
        """True only when the pointer is over the desktop, not another app."""
        try:
            pt = wt.POINT(int(x), int(y))
            hwnd = u.WindowFromPoint(pt)
            if not hwnd:
                return True
            if hwnd == self.hwnd:
                return True
            root = u.GetAncestor(hwnd, 2) or hwnd
            buf = ctypes.create_unicode_buffer(128)
            u.GetClassNameW(root, buf, 128)
            if buf.value in ("Progman", "WorkerW", "SHELLDLL_DefView", "SysListView32"):
                return True
            u.GetClassNameW(hwnd, buf, 128)
            return buf.value in ("SHELLDLL_DefView", "SysListView32")
        except Exception:
            return True

    def _find_desktop_listview(self) -> int:
        if self._desktop_lv and u.IsWindow(self._desktop_lv):
            return self._desktop_lv

        progman = u.FindWindowW("Progman", None)
        defview = u.FindWindowExW(progman, 0, "SHELLDLL_DefView", None) if progman else 0
        if not defview:
            found = []

            @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
            def enum_proc(hwnd, _):
                dv = u.FindWindowExW(hwnd, 0, "SHELLDLL_DefView", None)
                if dv:
                    found.append(dv)
                return True

            u.EnumWindows(enum_proc, 0)
            defview = found[0] if found else 0
        if defview:
            self._desktop_lv = u.FindWindowExW(defview, 0, "SysListView32", "FolderView") or 0
        return self._desktop_lv

    def _center_hit(self, x, y) -> bool:
        cx, cy = self.screen_w * 0.5, self.screen_h * 0.5
        radius = min(self.screen_w, self.screen_h) * 0.36
        return (x - cx) ** 2 + (y - cy) ** 2 <= radius * radius

    def _desktop_empty_at(self, x, y) -> bool:
        """True only for empty desktop, not an icon or another application.

        Explorer owns the desktop SysListView32, so LVM_HITTEST needs a struct
        allocated in Explorer's address space; a plain SendMessage pointer
        would point into our process and the hit test would be meaningless.
        """
        if not self._desktop_at(x, y):
            return False
        lv = self._find_desktop_listview()
        if not lv:
            return self._center_hit(x, y)

        pid = wt.DWORD(0)
        u.GetWindowThreadProcessId(lv, ctypes.byref(pid))
        h = k32.OpenProcess(0x0008 | 0x0010 | 0x0020 | 0x0400, False, pid.value)
        if not h:
            return self._center_hit(x, y)

        remote = None
        try:
            size = ctypes.sizeof(LVHITTESTINFO)
            remote = k32.VirtualAllocEx(h, None, size, 0x1000 | 0x2000, 0x04)
            if not remote:
                return self._center_hit(x, y)
            pt = wt.POINT(int(x), int(y))
            u.ScreenToClient(lv, ctypes.byref(pt))
            info = LVHITTESTINFO()
            info.pt = pt
            written = ctypes.c_size_t(0)
            if not k32.WriteProcessMemory(h, remote, ctypes.byref(info), size, ctypes.byref(written)):
                return self._center_hit(x, y)
            u.SendMessageW(lv, LVM_HITTEST, 0, remote)
            if not k32.ReadProcessMemory(h, remote, ctypes.byref(info), size, ctypes.byref(written)):
                return self._center_hit(x, y)
            if info.iItem >= 0 and (info.flags & LVHT_ONITEM):
                return False
            return True
        except Exception:
            return self._center_hit(x, y)
        finally:
            try:
                if remote:
                    k32.VirtualFreeEx(h, remote, 0, 0x8000)
            except Exception:
                pass
            k32.CloseHandle(h)

    def _install_mouse_hook(self):
        """Swallow empty-desktop drags so Explorer's marquee never starts.

        Icon presses are deliberately allowed through, and the physical mouse
        state is still visible to GetAsyncKeyState for the camera drag.
        """
        def proc(n_code, w_param, l_param):
            try:
                if n_code >= 0:
                    if w_param == WM_LBUTTONDOWN:
                        info = ctypes.cast(l_param, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                        empty = self._desktop_empty_at(info.pt.x, info.pt.y)
                        self.press_empty = empty
                        self.hook_lmb = True
                        # Swallow only the DOWN on empty desktop.  Explorer
                        # never gets the gesture that starts its marquee, but
                        # mouse-move messages (and therefore cursor motion)
                        # are left completely untouched.
                        self.suppress_drag = empty
                        if empty:
                            return 1
                    elif w_param == WM_LBUTTONUP:
                        self.hook_lmb = False
                        self.suppress_drag = False
                        self.press_empty = False
            except Exception:
                pass
            return u.CallNextHookEx(0, n_code, w_param, l_param)

        try:
            self._mouse_proc = MOUSE_HOOKPROC(proc)
            # A NULL hMod is valid for a low-level hook whose callback lives
            # in this process; passing a truncated 32-bit module handle fails.
            self._mouse_hook = u.SetWindowsHookExW(WH_MOUSE_LL, self._mouse_proc, 0, 0)
            if not self._mouse_hook:
                LOG.warning("mouse hook unavailable: %s", ctypes.get_last_error())
        except Exception:
            LOG.warning("mouse hook install failed\n%s", traceback.format_exc())
            self._mouse_hook = None

    def _uninstall_mouse_hook(self):
        try:
            if self._mouse_hook:
                u.UnhookWindowsHookEx(self._mouse_hook)
        except Exception:
            pass
        self._mouse_hook = None
        self._mouse_proc = None

    def _update_input(self, dt):
        x, y = self._cursor()
        lmb = bool(self.hook_lmb) if self._mouse_hook else bool(u.GetAsyncKeyState(0x01) & 0x8000)
        cx, cy = self.screen_w * 0.5, self.screen_h * 0.5
        radius = min(self.screen_w, self.screen_h) * 0.36

        if lmb and not self.prev_lmb and not self.dragging:
            allowed = self.press_empty if self._mouse_hook else self._desktop_at(x, y)
            if (x - cx) ** 2 + (y - cy) ** 2 <= radius * radius and allowed:
                self.dragging = True
                self.last_cursor = (x, y)
        if self.dragging:
            if not lmb:
                self.dragging = False
                self._save_view()
            else:
                dx = x - self.last_cursor[0]
                dy = y - self.last_cursor[1]
                self.yaw -= dx * 0.0032
                self.pitch = _clamp(self.pitch + dy * 0.0022, math.radians(3.0), math.radians(35.0))
                self.last_cursor = (x, y)
        else:
            self.yaw += dt * 0.010
        self.prev_lmb = lmb

    def _poll_hotkey(self):
        # RegisterHotKey messages are swallowed by some GLFW event pumps, so
        # poll the physical key state instead.  This works without focus.
        ctrl = bool(u.GetAsyncKeyState(0x11) & 0x8000)
        alt = bool(u.GetAsyncKeyState(0x12) & 0x8000)
        b = bool(u.GetAsyncKeyState(VK_B) & 0x8000)
        combo = ctrl and alt and b
        if combo and not self.hotkey_prev:
            LOG.info("Ctrl+Alt+B received")
            self.running = False
        self.hotkey_prev = combo

    # -- frame -----------------------------------------------------------
    def _render(self, t):
        self.scene_prog["u_time"].value = t
        self.scene_prog["u_yaw"].value = self.yaw
        self.scene_prog["u_pitch"].value = self.pitch
        self.scene_prog["u_spin"].value = self.spin
        self.scene_prog["u_rin"].value = self.rin
        self.scene_prog["u_temp"].value = self.temperature
        self.scene_prog["u_bright"].value = self.brightness
        self.scene_prog["u_star"].value = self.star
        self.scene_prog["u_tint"].value = self.tint
        self.final_prog["u_bloom"].value = self.bloom

        self.scene_fbo.use()
        self.ctx.viewport = (0, 0, self.rw, self.rh)
        self.ctx.clear(0.0, 0.0, 0.0, 1.0)
        self.vao_scene.render(moderngl.TRIANGLE_STRIP)

        self.bloom_a_fbo.use()
        self.ctx.viewport = (0, 0, self.bw, self.bh)
        self.ctx.clear(0.0, 0.0, 0.0, 1.0)
        self.scene_tex.use(0)
        self.bright_prog["u_scene"].value = 0
        self.vao_bright.render(moderngl.TRIANGLE_STRIP)

        self.bloom_b_fbo.use()
        self.ctx.viewport = (0, 0, self.bw, self.bh)
        self.bloom_a.use(0)
        self.blur_prog["u_tex"].value = 0
        self.blur_prog["u_dir"].value = (1.0 / self.bw, 0.0)
        self.vao_blur.render(moderngl.TRIANGLE_STRIP)

        self.bloom_a_fbo.use()
        self.ctx.viewport = (0, 0, self.bw, self.bh)
        self.bloom_b.use(0)
        self.blur_prog["u_tex"].value = 0
        self.blur_prog["u_dir"].value = (0.0, 1.0 / self.bh)
        self.vao_blur.render(moderngl.TRIANGLE_STRIP)

        self.ctx.screen.use()
        self.ctx.viewport = (0, 0, self.screen_w, self.screen_h)
        self.ctx.clear(0.0, 0.0, 0.0, 1.0)
        self.scene_tex.use(0)
        self.bloom_a.use(1)
        self.final_prog["u_scene"].value = 0
        self.final_prog["u_bloom_tex"].value = 1
        self.final_prog["u_time"].value = t
        self.vao_final.render(moderngl.TRIANGLE_STRIP)

    # -- lifecycle -------------------------------------------------------
    def run(self) -> int:
        pid_path = _pid_path()
        old = _read_pid(pid_path)
        if old and old != os.getpid() and _pid_alive(old):
            LOG.info("another live instance is running: %s", old)
            return 0
        self._load_params(force=True)
        self._load_view()
        self._setup_gl()
        self._install_mouse_hook()
        pid_path.write_text(str(os.getpid()), encoding="utf-8")

        t0 = time.perf_counter()
        last = t0
        last_view_save = t0
        try:
            while self.running and not glfw.window_should_close(self.window):
                glfw.poll_events()
                self._poll_hotkey()
                self._load_params()
                now = time.perf_counter()
                dt = min(0.1, now - last)
                last = now
                self._update_input(dt)
                # Persist the camera regularly so an abrupt shutdown also
                # restores the last angle after the next boot.
                if now - last_view_save >= 2.0:
                    self._save_view()
                    last_view_save = now
                self._render(now - t0)
                glfw.swap_buffers(self.window)
        finally:
            self._save_view()
            self._uninstall_mouse_hook()
            try:
                if _read_pid(pid_path) == os.getpid():
                    pid_path.unlink(missing_ok=True)
            except Exception:
                pass
            try:
                if self.worker:
                    u.RedrawWindow(self.worker, None, None, 0x0001 | 0x0004 | 0x0080 | 0x0100)
                progman = u.FindWindowW("Progman", None)
                if progman:
                    u.RedrawWindow(progman, None, None, 0x0001 | 0x0004 | 0x0080 | 0x0100)
            except Exception:
                pass
            # Tearing down a GL context after its window was re-parented can
            # occasionally block inside the driver.  The OS reclaims both on
            # process exit, which is the cleaner failure mode here.
            try:
                logging.shutdown()
            except Exception:
                pass
            os._exit(0)
        return 0


def run_live_wallpaper() -> int:
    log_path = data_dir() / "live.log"
    logging.basicConfig(
        filename=str(log_path), level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s", encoding="utf-8",
    )
    try:
        return LiveWallpaper().run()
    except Exception:
        LOG.error("live wallpaper failed\n%s", traceback.format_exc())
        return 1


if __name__ == "__main__":
    enable_dpi_awareness()
    sys.exit(run_live_wallpaper())

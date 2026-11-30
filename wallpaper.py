"""Windows desktop-wallpaper plumbing (DPI, virtual screen, SPI, registry)."""

from __future__ import annotations

import ctypes
import os
import sys
import tempfile
import winreg
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from typing import Tuple

from PIL import Image

APP_NAME = "EventHorizon"
SPI_SETDESKWALLPAPER = 20
SPI_GETDESKWALLPAPER = 0x0073
SPIF_UPDATEINIFILE = 0x01
SPIF_SENDWININICHANGE = 0x02
SPIF_SENDCHANGE = SPIF_SENDWININICHANGE


def enable_dpi_awareness():
    """Make Tk and the screen metrics agree on the real pixel size."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor v2
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def screen_metrics() -> Tuple[int, int, int, int, int]:
    """Return virtual screen (width, height, left, top, monitor_count)."""
    if sys.platform != "win32":
        return 1920, 1080, 0, 0, 1
    u = ctypes.windll.user32
    enable_dpi_awareness()
    left = u.GetSystemMetrics(76)
    top = u.GetSystemMetrics(77)
    width = u.GetSystemMetrics(78)
    height = u.GetSystemMetrics(79)
    monitors = u.GetSystemMetrics(80) or 1
    if width <= 0 or height <= 0:
        width, height = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
    return int(width), int(height), int(left), int(top), int(monitors)


_DATA_DIR: Path | None = None


def _writable_dir(p: Path) -> Path | None:
    try:
        p.mkdir(parents=True, exist_ok=True)
        probe = p / ".write-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return p
    except Exception:
        return None


def data_dir() -> Path:
    """A writable per-user directory, with fallbacks for locked-down PCs."""
    global _DATA_DIR
    if _DATA_DIR is not None:
        return _DATA_DIR

    candidates: list[Path] = []
    override = os.environ.get("EVENTHORIZON_DATA")
    if override:
        candidates.append(Path(override))
    local = os.environ.get("LOCALAPPDATA")
    roaming = os.environ.get("APPDATA")
    if local:
        candidates.append(Path(local) / APP_NAME)
    if roaming:
        candidates.append(Path(roaming) / APP_NAME)
    candidates.append(Path.home() / "Documents" / APP_NAME)
    candidates.append(Path.home() / APP_NAME)
    candidates.append(Path(tempfile.gettempdir()) / APP_NAME)
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / "EventHorizonData")
    else:
        candidates.append(Path(__file__).resolve().parent / ".data")

    for p in candidates:
        got = _writable_dir(p)
        if got is not None:
            _DATA_DIR = got
            return got
    raise PermissionError("no writable data directory for EventHorizon")


def pictures_dir() -> Path:
    base = Path.home() / "Pictures" / APP_NAME
    try:
        base.mkdir(parents=True, exist_ok=True)
    except OSError:
        base = data_dir()
    return base


def _set_registry_style(span: bool):
    key_path = r"Control Panel\Desktop"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, "WallpaperStyle", 0, winreg.REG_SZ, "22" if span else "10")
        winreg.SetValueEx(key, "TileWallpaper", 0, winreg.REG_SZ, "0")


def _reg_exe_style(span: bool) -> bool:
    """Fallback for locked-down tokens where winreg is denied."""
    import subprocess
    try:
        flags = 0x08000000  # CREATE_NO_WINDOW
        for name, value in (("WallpaperStyle", "22" if span else "10"), ("TileWallpaper", "0")):
            subprocess.run(
                ["reg", "add", r"HKCU\Control Panel\Desktop", "/v", name, "/t", "REG_SZ",
                 "/d", value, "/f"],
                check=True, capture_output=True, creationflags=flags,
            )
        return True
    except Exception:
        return False


def set_wallpaper(path: str | Path) -> None:
    """Apply an image as the desktop wallpaper, filling/spanning the desktop.

    Some hardened tokens deny direct registry writes even though the shell API
    itself is allowed.  Style is therefore best-effort and never blocks the
    actual wallpaper change.
    """
    p = Path(path).resolve()
    if not p.is_file():
        raise FileNotFoundError(str(p))
    width, height, _, _, monitors = screen_metrics()
    span = monitors > 1

    style_ok = False
    try:
        _set_registry_style(span=span)
        style_ok = True
    except Exception:
        style_ok = _reg_exe_style(span=span)

    ok = False
    last_error = None
    for flags in (SPIF_UPDATEINIFILE | SPIF_SENDWININICHANGE, SPIF_UPDATEINIFILE, 0):
        try:
            ctypes.set_last_error(0)
            ok = bool(ctypes.windll.user32.SystemParametersInfoW(
                SPI_SETDESKWALLPAPER, 0, ctypes.c_wchar_p(str(p)), flags))
            if ok:
                break
            last_error = ctypes.WinError()
        except Exception as exc:
            last_error = exc
    if not ok:
        raise last_error or OSError("SystemParametersInfoW failed")


def get_wallpaper() -> str:
    buf = ctypes.create_unicode_buffer(32768)
    ctypes.windll.user32.SystemParametersInfoW(SPI_GETDESKWALLPAPER, len(buf), buf, 0)
    return buf.value


def prepare_wallpaper(
    img: Image.Image,
    *,
    target_size: tuple[int, int] | None = None,
    save_png: bool = True,
    stem: str | None = None,
) -> tuple[Path, Path | None]:
    """Resize for the desktop, save a BMP for Windows and a PNG keepsake.

    Returns (bmp_path, png_path).
    """
    screen_w, screen_h, _, _, _ = screen_metrics()
    tw, th = target_size or (screen_w, screen_h)
    tw, th = max(320, int(tw)), max(200, int(th))
    out = img.convert("RGB")
    if out.size != (tw, th):
        out = out.resize((tw, th), Image.Resampling.LANCZOS)

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    stem = stem or f"event-horizon-{stamp}"
    d = data_dir()
    bmp_path = d / "current-wallpaper.bmp"
    # 24-bit BMP is universally accepted by the shell, including older builds.
    out.save(bmp_path, "BMP")

    png_path = None
    if save_png:
        # The wallpaper itself must never fail just because the keepsake copy
        # could not be written (OneDrive locks, antivirus scans, ...).
        folder = pictures_dir()
        for attempt, target in enumerate((folder, data_dir())):
            candidate = target / f"{stem}.png"
            n = 1
            while candidate.exists():
                candidate = target / f"{stem}-{n}.png"
                n += 1
            try:
                out.save(candidate, "PNG", optimize=True)
                png_path = candidate
                break
            except Exception:
                try:
                    out.save(candidate, "PNG")
                    png_path = candidate
                    break
                except Exception:
                    png_path = None
    return bmp_path, png_path

# Event Horizon · 事件视界

A Windows black-hole wallpaper studio: physically inspired ray-traced stills, a real-time OpenGL dynamic wallpaper behind the desktop icons, and a draggable camera you can grab directly on the desktop.

一个 Windows 黑洞壁纸工作室：CPU 光线追踪静态壁纸 + 挂在桌面图标下方的 OpenGL 实时动态壁纸，并支持直接在桌面上拖动黑洞改变观察角度。

![UI preview](docs/ui-preview.png)

![Live wallpaper](docs/live-preview.png)

## Features

- **Schwarzschild ray tracing** — per-pixel null-geodesic integration, gravitational lensing, photon ring, relativistic Doppler beaming and gravitational redshift.
- **Kerr-inspired spin** — prograde ISCO, Kerr orbital angular velocity, frame-dragging phase and spin-dependent Doppler asymmetry. Slider range `a = 0–0.98`.
- **No ring / spiral artifacts** — the accretion texture uses isotropic Cartesian cloud layers with rigid rotation, not `Ω(r)·t`. It cannot wind up into concentric rings or spiral grooves over time. Only the physical photon ring remains.
- **Real-time dynamic wallpaper** — an OpenGL 3.3 shader is re-parented into Explorer's `WorkerW` layer, below desktop icons. The disk keeps animating and the camera can be dragged.
- **Desktop drag** — hold the left button on empty desktop to orbit the camera. Explorer's rubber-band selection is temporarily suppressed for that gesture without freezing the cursor; icons and normal windows still work.
- **Static wallpaper apply** — render at fast / HD / native resolution, then apply with `SystemParametersInfoW`. A PNG keepsake is saved automatically.
- **High-DPI and multi-monitor aware**, with a dark custom Tkinter UI.
- **Start with Windows** — optional per-user autostart; settings and the dynamic-wallpaper state are restored after login.
- **All local and offline** — no telemetry, no uploads, no network calls at runtime.

## Download

Windows 10/11 64-bit, a GPU/driver with OpenGL 3.3 support.

Get the packaged executable from **[Releases](https://github.com/h66yrttsyj-ctrl/event-horizon-wallpaper/releases/latest)**.

Run `EventHorizon.exe`, choose a preset, then:

- **设为桌面壁纸** — render and apply a high-quality static wallpaper.
- **动态壁纸** (top-right switch) — start the interactive OpenGL layer.
- **`Ctrl + Alt + B`** — stop the dynamic wallpaper at any time.

The dynamic wallpaper runs independently of the studio window. Closing the studio does not stop it; use the hotkey or reopen the app and flip the switch off.

### Start with Windows

Turn on **开机自启** in the top-right header. The app registers a per-user `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` entry (no administrator needed).

On every change the studio writes its settings with a short debounce, so a shutdown or power loss keeps the latest sliders, preset, quality and spin. The live wallpaper also saves its camera angle every two seconds. At the next login Windows starts the app with `--autostart`; the saved sliders are restored and, if the dynamic wallpaper was running before shutdown, it is started again automatically.

## Controls

| Control | What it does |
| --- | --- |
| Inclination | Camera elevation above the disk. Lower values give the iconic edge-on lensing. |
| Spin `a` | 0–0.98. Raises the inner-disk temperature and moves the prograde ISCO inward. |
| Brightness | Disk exposure. |
| Temperature | Inner-disk temperature: 5,000 K (amber) to 16,000 K (blue-white). |
| Bloom | Cinematic highlight diffusion. |

Dragging on the desktop:

- horizontal → orbit azimuth
- vertical → change inclination
- empty desktop only; icons remain clickable and draggable

## Project structure

```text
app.py                 Tkinter studio, preview worker, apply/export, live toggle
renderer.py            CPU Schwarzschild ray tracer + disk model + post-processing
wallpaper.py           Windows screen metrics, BMP/PNG output, SPI wallpaper apply
live_wallpaper.py      OpenGL live wallpaper, WorkerW attach, desktop drag, mouse hook
assets/
  live.frag            real-time black-hole fragment shader
  live_final.frag      bloom composite + ACES tone mapping
  bloom_*.frag         bright-pass / blur passes
  icon.ico             application icon
docs/                  README screenshots
examples/              a 3200×2000 wallpaper
requirements.txt
build.bat
version_info.txt
```

## Build from source

Requires Python 3.10+ 64-bit and a working OpenGL 3.3 driver.

```powershell
pip install -r requirements.txt
python app.py
```

Package a single-file Windows executable:

```powershell
pip install pyinstaller
python -m PyInstaller --noconfirm --clean --onefile --windowed --name EventHorizon ^
  --icon assets\icon.ico --add-data "assets;assets" --version-file version_info.txt ^
  --hidden-import live_wallpaper --collect-all glfw --collect-all moderngl ^
  --collect-all glcontext app.py
```

## Technical notes

- Units: Schwarzschild radius `Rs = 1`, `M = 0.5`; horizon at `r = 1`, photon sphere at `r = 1.5`.
- Rays are advanced with a symplectic integrator; disk crossings are interpolated and shaded with a thin-disk temperature profile.
- The still renderer uses NumPy; the live renderer uses ModernGL + GLFW with an internal render target (1600×1000 class) upscaled to the desktop.
- The live window is attached with `SetParent` to Explorer's wallpaper `WorkerW`. Mouse drag uses a low-level mouse hook: only the DOWN on empty desktop is swallowed, mouse-move messages stay intact so the cursor never freezes.
- The accretion texture is multiple isotropic Cartesian FBM layers rotating rigidly. It deliberately does not use differential `Ω(r)·t` advection, which is what produces ever-finer rings after long runtimes.

## License

MIT. See [LICENSE](LICENSE).

---

Version 1.2 · 2026 · Windows 10/11 x64

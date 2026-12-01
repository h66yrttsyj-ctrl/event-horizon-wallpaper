# Changelog

## 1.2 — 2026-12-01

- Added a **Start with Windows** toggle (per-user `HKCU\...\Run`, no administrator required).
- Settings are now written with a short debounce after every change, not only on graceful close.
- The last live-wallpaper camera angle is persisted every two seconds and on exit.
- When Windows starts the app with `--autostart`, the previous sliders/preset are restored and the dynamic wallpaper is restarted if it was running before shutdown.
- Added a live-state flag to `settings.json`; the startup command is refreshed automatically if the executable is moved.
- Bumped to v1.2.0.

## 1.1 — 2026-11-30

- Added Kerr-inspired black-hole spin (`a = 0–0.98`): prograde ISCO, Kerr orbital angular velocity, frame-dragging phase and spin-dependent Doppler asymmetry.
- Added a real-time OpenGL 3.3 dynamic wallpaper attached to Explorer's `WorkerW` layer.
- Added direct desktop drag to change the live camera azimuth/inclination.
- Disabled Explorer's rubber-band selection while dragging empty desktop, without freezing the cursor; icon clicks/drags still work.
- Replaced differential `Ω(r)·t` disk texture advection with rigidly rotating isotropic Cartesian noise layers, preventing long-run concentric rings and spiral grooves.
- Added `Ctrl+Alt+B` to stop the live wallpaper.
- Improved display scaling and multi-monitor handling.

## 1.0 — 2026-11-29

- Initial release: static Schwarzschild ray tracer, presets, live preview, high-resolution render and Windows wallpaper apply/export.

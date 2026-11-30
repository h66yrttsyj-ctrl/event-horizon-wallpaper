# Changelog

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

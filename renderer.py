"""Physically inspired Schwarzschild black-hole renderer.

The lensing is integrated per pixel with the null-geodesic equation in
Cartesian form (units: Schwarzschild radius = 1, M = 0.5).  A thin,
turbulent accretion disk is sampled whenever a ray crosses the equatorial
plane, with relativistic Doppler beaming and gravitational redshift.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Optional

import numpy as np
from PIL import Image, ImageFilter

TAU = math.pi * 2.0
M_BH = 0.5
RS = 1.0
PHOTON_B = 1.5 * math.sqrt(3.0)  # critical impact parameter, in Rs


@dataclass
class RenderSettings:
    width: int = 1600
    height: int = 1000
    inclination: float = 8.0          # degrees above the disk plane
    fov: float = 37.0                 # vertical field of view, degrees
    camera_distance: float = 23.0     # in Rs
    disk_inner: float = 3.0
    disk_outer: float = 14.0
    spin: float = 0.55                # dimensionless Kerr spin a/M, 0..0.98
    brightness: float = 1.0
    exposure: float = 0.90
    temperature: float = 9200.0       # inner-disk temperature, K
    tint: str = "gold"
    star_density: float = 1.0
    bloom: float = 0.85
    doppler: float = 0.70
    seed: int = 20261129
    time: float = 32.0
    detail: float = 1.0
    azimuth: float = 0.0             # degrees, rotates the bright Doppler side


# --------------------------------------------------------------------------
# Small vector helpers


def _smoothstep(a, b, x):
    t = np.clip((x - a) / (b - a), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _unit(v):
    return v / np.linalg.norm(v, axis=-1, keepdims=True)


def _aces(x):
    # Narkowicz's ACES fit; keeps highlights rolled off and colours stable.
    return np.clip((x * (2.51 * x + 0.03)) / (x * (2.43 * x + 0.59) + 0.14), 0.0, 1.0)


def kerr_isco(spin: float) -> float:
    """Prograde ISCO radius in Schwarzschild-radius units (approximation)."""
    a = float(np.clip(spin, 0.0, 0.999))
    if a < 1e-4:
        return 3.0
    z1 = 1.0 + (1.0 - a * a) ** (1.0 / 3.0) * ((1.0 + a) ** (1.0 / 3.0) + (1.0 - a) ** (1.0 / 3.0))
    z2 = math.sqrt(3.0 * a * a + z1 * z1)
    r_m = 3.0 + z2 - math.sqrt(max(0.0, (3.0 - z1) * (3.0 + z1 + 2.0 * z2)))
    # r_m is in units of M; our length unit is Rs = 2M.
    return float(np.clip(0.5 * r_m, 1.18, 3.0))


def _blackbody_rgb(temp):
    """Approximate sRGB chromaticity of a black body (Tanner Helland fit)."""
    t = np.clip(temp, 1000.0, 40000.0) / 100.0
    r = np.where(t <= 66.0, 255.0, 329.698727446 * np.power(np.maximum(t - 60.0, 1e-3), -0.1332047592))
    g = np.where(
        t <= 66.0,
        99.4708025861 * np.log(np.maximum(t, 1e-3)) - 161.1195681661,
        288.1221695283 * np.power(np.maximum(t - 60.0, 1e-3), -0.0755148492),
    )
    b = np.where(
        t >= 66.0,
        255.0,
        np.where(t <= 19.0, 0.0, 138.5177312231 * np.log(np.maximum(t - 10.0, 1e-3)) - 305.0447927307),
    )
    rgb = np.stack([r, g, b], axis=-1) / 255.0
    rgb = np.clip(rgb, 0.0, 1.0)
    # Normalise the chromaticity so temperature does not change exposure.
    return rgb / np.maximum(np.max(rgb, axis=-1, keepdims=True), 1e-4)


# --------------------------------------------------------------------------
# Procedural sky


class Sky:
    """A nebula / Milky-Way band plus three layers of crisp hash stars."""

    def __init__(self, seed: int = 7):
        self.rng = np.random.default_rng(seed)
        self.nebula = self._make_nebula(1024, 512)
        self.star_palette = self._make_star_palette()

    def _make_nebula(self, w: int, h: int):
        rng = self.rng
        lon = (np.arange(w, dtype=np.float32) + 0.5) / w * TAU - math.pi
        lat = (0.5 - (np.arange(h, dtype=np.float32) + 0.5) / h) * math.pi
        LON, LAT = np.meshgrid(lon, lat)
        cl = np.cos(LAT)
        d = np.stack([cl * np.cos(LON), np.sin(LAT), cl * np.sin(LON)], axis=-1).astype(np.float32)

        # A tilted great-circle band, broken up by several octaves of noise.
        normal = np.array([0.34, 0.82, 0.46], dtype=np.float32)
        normal /= np.linalg.norm(normal)
        band = np.exp(-np.power(np.tensordot(d, normal, axes=(-1, 0)) / 0.235, 2.0))

        n = np.zeros_like(LON, dtype=np.float32)
        for amp, freq, seed_phase in [
            (0.50, 2.0, 0.2), (0.26, 4.3, 1.7), (0.14, 8.1, 3.1),
            (0.075, 15.0, 0.9), (0.04, 27.0, 2.4), (0.022, 49.0, 5.0),
        ]:
            k = rng.normal(size=3).astype(np.float32)
            k /= np.linalg.norm(k)
            k *= freq
            n += amp * np.sin(np.tensordot(d, k, axes=(-1, 0)) + seed_phase)
        n = n / 1.15
        clouds = _smoothstep(-0.55, 0.9, n)
        filaments = _smoothstep(0.15, 1.0, n) ** 3

        # Dust is warm brown, the ionised wisps are steel blue.
        warm = np.array([0.095, 0.052, 0.034], dtype=np.float32)
        cool = np.array([0.028, 0.048, 0.092], dtype=np.float32)
        deep = np.array([0.0020, 0.0030, 0.0060], dtype=np.float32)
        col = deep
        col = col + band[..., None] * (clouds[..., None] * warm * 1.35 + 0.55 * cool)
        col = col + band[..., None] * filaments[..., None] * np.array([0.070, 0.044, 0.034], dtype=np.float32)
        # Faint off-band haze.
        col = col + clouds[..., None] * np.array([0.0042, 0.0060, 0.012], dtype=np.float32)
        return col.astype(np.float32)

    def _make_star_palette(self):
        temps = np.array([2600, 3600, 4800, 6000, 7600, 10000, 16000, 26000], dtype=np.float32)
        cols = _blackbody_rgb(temps)
        weights = np.array([0.35, 0.55, 0.8, 1.0, 1.0, 0.9, 0.75, 0.6], dtype=np.float32)
        return (cols * weights[:, None]).astype(np.float32)

    def sample_nebula(self, d):
        lon = np.arctan2(d[..., 2], d[..., 0])
        lat = np.arcsin(np.clip(d[..., 1], -1.0, 1.0))
        h, w = self.nebula.shape[:2]
        x = (lon / TAU + 0.5) * w - 0.5
        y = (0.5 - lat / math.pi) * h - 0.5
        return _bilinear_wrap(self.nebula, x, y, wrap_x=True)

    @staticmethod
    def _hash(cell):
        x = cell[..., 0].astype(np.uint32) * np.uint32(0x8DA6B343)
        y = cell[..., 1].astype(np.uint32) * np.uint32(0xD8163841)
        z = cell[..., 2].astype(np.uint32) * np.uint32(0xCB1AB31F)
        h = x ^ y ^ z ^ np.uint32(0x9E3779B9)
        h ^= h >> np.uint32(13)
        h *= np.uint32(0x85EBCA6B)
        h ^= h >> np.uint32(16)
        return h

    def sample_stars(self, d, pixel_angle, density=1.0):
        out = np.zeros(d.shape[:-1] + (3,), dtype=np.float32)
        if density <= 0:
            return out
        for scale, prob, weight, seed in [
            (150.0, 0.012, 0.38, 0x1234567),
            (310.0, 0.007, 0.66, 0x7654321),
            (610.0, 0.004, 1.00, 0x3141592),
        ]:
            p = d * scale
            cell = np.floor(p).astype(np.int32)
            h = self._hash(cell) ^ np.uint32(seed)
            u = (h.astype(np.float32) / 4294967295.0)
            present = u < (prob * density)
            if not np.any(present):
                continue
            # Independent random offsets within the cell.
            h2 = h * np.uint32(1664525) + np.uint32(1013904223)
            h2 ^= h2 >> np.uint32(15)
            h3 = h2 * np.uint32(1664525) + np.uint32(1013904223)
            h4 = h3 * np.uint32(1664525) + np.uint32(1013904223)
            rx = (h2 & np.uint32(0xFFFF)).astype(np.float32) / 65535.0
            ry = (h3 & np.uint32(0xFFFF)).astype(np.float32) / 65535.0
            rz = (h4 & np.uint32(0xFFFF)).astype(np.float32) / 65535.0
            sp = np.stack([cell[..., 0] + 0.12 + 0.76 * rx,
                           cell[..., 1] + 0.12 + 0.76 * ry,
                           cell[..., 2] + 0.12 + 0.76 * rz], axis=-1)
            sp = sp / np.maximum(np.linalg.norm(sp, axis=-1, keepdims=True), 1e-6)

            cosang = np.sum(d * sp, axis=-1)
            # chord -> angle, stable for the tiny angles of a star point
            sin_half = np.sqrt(np.maximum(0.0, (1.0 - cosang) * 0.5))
            ang = 2.0 * sin_half
            sigma = max(pixel_angle * 1.05, 1e-6)
            core = np.exp(-0.5 * (ang / sigma) ** 2)
            halo = np.exp(-0.5 * (ang / (sigma * 3.8)) ** 2) * 0.06

            brightness = (0.06 + 1.35 * u ** 8) * weight
            cidx = (h4 >> np.uint32(24)).astype(np.int32) % len(self.star_palette)
            col = self.star_palette[cidx]
            val = ((core + halo) * brightness * present)[..., None]
            out += col * val
        return out


def _box_blur_axis(a, radius, axis):
    if radius <= 0:
        return a
    pad = [(0, 0)] * a.ndim
    pad[axis] = (radius + 1, radius)
    ap = np.pad(a, pad, mode="edge")
    cs = np.cumsum(ap, axis=axis, dtype=np.float32)
    hi = [slice(None)] * a.ndim
    lo = [slice(None)] * a.ndim
    hi[axis] = slice(2 * radius + 1, None)
    lo[axis] = slice(0, -(2 * radius + 1))
    return (cs[tuple(hi)] - cs[tuple(lo)]) / float(2 * radius + 1)


def _blur(a, radius):
    r = max(1, int(round(radius)))
    for _ in range(3):
        a = _box_blur_axis(a, r, 1)
        a = _box_blur_axis(a, r, 0)
    return a


def _resize_float(a, w, h):
    if a.ndim == 2:
        return np.asarray(Image.fromarray(a.astype(np.float32), mode="F").resize((w, h), Image.Resampling.BILINEAR),
                          dtype=np.float32)
    chans = [_resize_float(a[..., i], w, h) for i in range(a.shape[2])]
    return np.stack(chans, axis=-1)


def _bilinear_wrap(tex, x, y, wrap_x=False):
    h, w = tex.shape[:2]
    x0 = np.floor(x).astype(np.int32)
    y0 = np.floor(y).astype(np.int32)
    fx = (x - x0).astype(np.float32)[..., None]
    fy = (y - y0).astype(np.float32)[..., None]
    x1 = x0 + 1
    y1 = y0 + 1
    if wrap_x:
        x0 %= w
        x1 %= w
    else:
        x0 = np.clip(x0, 0, w - 1)
        x1 = np.clip(x1, 0, w - 1)
    y0 = np.clip(y0, 0, h - 1)
    y1 = np.clip(y1, 0, h - 1)
    c00 = tex[y0, x0]
    c10 = tex[y0, x1]
    c01 = tex[y1, x0]
    c11 = tex[y1, x1]
    top = c00 * (1.0 - fx) + c10 * fx
    bot = c01 * (1.0 - fx) + c11 * fx
    return top * (1.0 - fy) + bot * fy


# --------------------------------------------------------------------------
# Accretion disk texture


class DiskTexture:
    def __init__(self, seed: int = 11, size: int = 512):
        rng = np.random.default_rng(seed)
        self.size = size
        self.tex = self._make(size, rng)

    @staticmethod
    def _make(size, rng):
        fy = np.fft.fftfreq(size).astype(np.float32)[:, None]
        fx = np.fft.fftfreq(size).astype(np.float32)[None, :]
        k = np.sqrt(fx * fx + fy * fy)
        k[0, 0] = 1.0

        def layer(slope, seed_phase):
            amp = 1.0 / np.power(k, slope)
            phase = rng.uniform(0.0, TAU, size=(size, size)).astype(np.float32)
            spec = amp * np.exp(1j * phase)
            spec[0, 0] = 0.0
            n = np.real(np.fft.ifft2(spec)).astype(np.float32)
            n -= n.min()
            n /= max(float(n.max()), 1e-6)
            return n

        broad = layer(1.15, 0.0)
        fine = layer(1.65, 1.0)
        wisp = layer(1.85, 2.0)
        detail = 0.55 * (1.0 - np.abs(fine * 2.0 - 1.0)) + 0.45 * (1.0 - np.abs(wisp * 2.0 - 1.0))
        # Sharp bright filaments, smooth dark lanes.
        detail = np.power(np.clip(detail, 0.0, 1.0), 1.6)
        clump = _smoothstep(0.2, 0.85, broad)
        return np.stack([detail, clump, broad], axis=-1).astype(np.float32)

    def sample(self, u, v):
        return _bilinear_wrap(self.tex, u * self.size - 0.5, v * self.size - 0.5, wrap_x=True)


# --------------------------------------------------------------------------
# Renderer


class BlackHoleRenderer:
    def __init__(self):
        self.sky = Sky(seed=20261129)
        self.disk = DiskTexture(seed=20261129)
        self._tint_cache = {}

    def _tint(self, name: str):
        if name in self._tint_cache:
            return self._tint_cache[name]
        tints = {
            "gold":  np.array([1.00, 0.64, 0.30], dtype=np.float32),
            "ember": np.array([1.00, 0.45, 0.17], dtype=np.float32),
            "ice":   np.array([0.52, 0.74, 1.00], dtype=np.float32),
            "violet":np.array([0.78, 0.55, 1.00], dtype=np.float32),
        }
        val = tints.get(name, tints["gold"])
        self._tint_cache[name] = val
        return val

    def render(
        self,
        settings: RenderSettings,
        progress: Optional[Callable[[float, str], None]] = None,
        cancel: Optional[Callable[[], bool]] = None,
    ) -> Image.Image:
        w, h = int(settings.width), int(settings.height)
        out = np.zeros((h, w, 3), dtype=np.float32)
        band_h = max(24, min(128, h))
        rows_done = 0
        for y0 in range(0, h, band_h):
            if cancel is not None and cancel():
                return None
            y1 = min(h, y0 + band_h)
            out[y0:y1] = self._render_band(y0, y1, settings)
            rows_done += y1 - y0
            if progress:
                progress(0.86 * rows_done / h, f"追踪光线  {rows_done}/{h} 行")
            if cancel is not None and cancel():
                return None

        if progress:
            progress(0.89, "合成光晕与色调")
        out = self._postprocess(out, settings)
        if progress:
            progress(1.0, "完成")
        return Image.fromarray(out, mode="RGB")

    # -- one horizontal band ------------------------------------------------

    def _render_band(self, y0: int, y1: int, s: RenderSettings):
        h = s.height
        w = s.width
        n = (y1 - y0) * w
        aspect = w / h
        elev = math.radians(s.inclination)
        az = math.radians(s.azimuth)
        dist = s.camera_distance
        cam = np.array([math.sin(az) * math.cos(elev), math.sin(elev),
                        math.cos(az) * math.cos(elev)], dtype=np.float32) * np.float32(dist)
        forward = -cam / np.linalg.norm(cam)
        right = np.cross(forward, np.array([0.0, 1.0, 0.0], dtype=np.float32))
        right /= np.linalg.norm(right)
        up = np.cross(right, forward)
        up /= np.linalg.norm(up)

        xs = ((np.arange(w, dtype=np.float32) + 0.5) / w * 2.0 - 1.0) * math.tan(math.radians(s.fov) * 0.5) * aspect
        ys = (1.0 - (np.arange(y0, y1, dtype=np.float32) + 0.5) / h * 2.0) * math.tan(math.radians(s.fov) * 0.5)
        X, Y = np.meshgrid(xs, ys)
        dirs = (forward[None, None, :] + X[..., None] * right[None, None, :] + Y[..., None] * up[None, None, :])
        dirs = dirs.reshape(-1, 3)
        dirs /= np.linalg.norm(dirs, axis=1, keepdims=True)
        pixel_angle = 2.0 * math.tan(math.radians(s.fov) * 0.5) / h

        pos = np.broadcast_to(cam, (n, 3)).copy()
        vel = dirs.astype(np.float32)
        hcross = np.cross(pos, vel)
        h2 = np.sum(hcross * hcross, axis=1).astype(np.float32)
        acc = self._accel(pos, h2)

        rgb = np.zeros((n, 3), dtype=np.float32)
        trans = np.ones(n, dtype=np.float32)
        ids = np.arange(n, dtype=np.int32)
        r_in = kerr_isco(s.spin) if s.spin > 0.02 else s.disk_inner
        r_out = s.disk_outer
        rin2 = r_in * r_in
        rout2 = r_out * r_out
        rin_log = math.log(r_out / r_in)
        max_steps = 270

        for step in range(max_steps):
            r2 = np.sum(pos * pos, axis=1)
            r = np.sqrt(np.maximum(r2, 1e-8))
            dt = np.clip(0.074 * r, 0.030, 0.95).astype(np.float32)
            y_old = pos[:, 1].copy()
            drift = vel * dt[:, None] + (0.5 * dt * dt)[:, None] * acc
            pos += drift
            r2_new = np.sum(pos * pos, axis=1)
            y_new = pos[:, 1]

            # ---- disk crossings ------------------------------------------
            cross = y_old * y_new < 0.0
            if np.any(cross):
                idx = np.flatnonzero(cross)
                t = (y_old[idx] / (y_old[idx] - y_new[idx])).astype(np.float32)
                cp = pos[idx] - (1.0 - t)[:, None] * drift[idx]
                cx = cp[:, 0]
                cz = cp[:, 2]
                rc2 = cx * cx + cz * cz
                inside = (rc2 > rin2) & (rc2 < rout2)
                if np.any(inside):
                    ii = idx[inside]
                    rr = np.sqrt(rc2[inside])
                    self._shade_disk(rgb, trans, ids[ii], ii, cx[inside], cz[inside], rr,
                                     vel, s, r_in, r_out, rin_log)

            alive = np.ones(len(pos), dtype=bool)

            # ---- capture / escape ---------------------------------------
            hit_horizon = r2_new < 1.0
            if np.any(hit_horizon):
                alive &= ~hit_horizon

            escape = alive & (r2_new > 70.0 * 70.0)
            if np.any(escape):
                ei = np.flatnonzero(escape)
                d = vel[ei] / np.linalg.norm(vel[ei], axis=1, keepdims=True)
                sky = self.sky.sample_nebula(d)
                sky += self.sky.sample_stars(d, pixel_angle, s.star_density)
                rgb[ids[ei]] += trans[ei, None] * sky
                alive[ei] = False

            low = alive & (trans < 0.015)
            if np.any(low):
                alive[low] = False

            # ---- integrate one more kick ---------------------------------
            new_acc = self._accel(pos, h2)
            vel += (0.5 * dt)[:, None] * (acc + new_acc)
            acc = new_acc

            if not alive.all():
                if not alive.any():
                    break
                pos = pos[alive]
                vel = vel[alive]
                h2 = h2[alive]
                acc = acc[alive]
                trans = trans[alive]
                ids = ids[alive]

        return rgb.reshape(y1 - y0, w, 3)

    @staticmethod
    def _accel(pos, h2):
        r2 = np.sum(pos * pos, axis=1)
        inv_r5 = 1.0 / np.maximum(r2, 1e-8) ** 2.5
        return (-1.5 * h2 * inv_r5)[:, None] * pos

    def _shade_disk(self, rgb, trans, gidx, idx, cx, cz, rr, vel, s, r_in, r_out, rin_log):
        # Texture is sampled in the disk's Cartesian plane, not in (phi, log r).
        # A differential phase there winds up without bound and eventually
        # aliases into concentric rings / spiral grooves.  Two isotropic cloud
        # layers with different *rigid* rotation speeds keep the plasma alive
        # without ever creating coherent rings or spiral arms.
        so = ((int(s.seed) * 2654435761) & 0xFFFF) / 65535.0
        scale = 1.8 / max(r_out, 1e-3)
        rot = s.time * (0.040 + 0.025 * s.spin) + so * TAU
        ca, sa = math.cos(rot), math.sin(rot)
        qx = (cx * ca - cz * sa) * scale + 0.5
        qz = (cx * sa + cz * ca) * scale + 0.5

        rot2 = -s.time * (0.020 + 0.010 * s.spin) + 2.1 + so * TAU
        cb, sb = math.cos(rot2), math.sin(rot2)
        q2x = (cx * cb - cz * sb) * scale * 2.6 + 0.5
        q2z = (cx * sb + cz * cb) * scale * 2.6 + 0.5

        tex = self.disk.sample(qx % 1.0, qz % 1.0)
        tex2 = self.disk.sample(q2x % 1.0, q2z % 1.0)
        fine = self.disk.sample((q2x * 2.3 + 0.13) % 1.0, (q2z * 2.3 + 0.47) % 1.0)
        coarse = self.disk.sample((qx * 0.62 + 0.31) % 1.0, (qz * 0.62 + 0.83) % 1.0)

        # Gentle domain warp from low-frequency clouds; no radial phase term.
        wx = qx + 0.055 * (coarse[:, 1] - 0.5)
        wz = qz + 0.045 * (coarse[:, 2] - 0.5)
        texw = self.disk.sample(wx % 1.0, wz % 1.0)

        detail = np.clip(0.36 * texw[:, 0] + 0.28 * tex2[:, 0]
                         + 0.18 * fine[:, 0] + 0.18 * coarse[:, 0], 0.0, 1.0)
        detail = _smoothstep(0.16, 0.84, detail)
        detail = np.clip(detail ** (1.0 / max(s.detail, 0.2)), 0.0, 1.0)
        clump = 0.62 * texw[:, 1] + 0.38 * coarse[:, 1]
        broad = 0.58 * texw[:, 2] + 0.42 * coarse[:, 2]
        ridge = 1.0 - np.abs(fine[:, 0] * 2.0 - 1.0)
        # Large-scale brightness modulation; still purely Cartesian.
        detail = detail * (0.74 + 0.42 * coarse[:, 1])

        x = r_in / rr
        temp_shape = np.power(x, 0.75) * np.power(np.maximum(1.0 - np.sqrt(x), 0.0), 0.25)
        temp_shape /= 0.488  # peak of the thin-disk profile
        temp = s.temperature * temp_shape * (1.0 + 0.22 * s.spin)

        # Relativistic Doppler + gravitational shift.
        rxz = np.sqrt(cx * cx + cz * cz)
        vdir_x = cz / rxz
        vdir_z = -cx / rxz
        beta = np.sqrt(M_BH / rr) * (1.0 + 0.35 * s.spin * np.power(M_BH / rr, 1.5))
        beta = np.clip(beta, 0.0, 0.78)
        gamma = 1.0 / np.sqrt(np.maximum(1.0 - beta * beta, 1e-4))
        vhat = vel[idx]
        vhat = vhat / np.maximum(np.linalg.norm(vhat, axis=1, keepdims=True), 1e-6)
        ndotv = -(vhat[:, 0] * vdir_x + vhat[:, 2] * vdir_z)
        dop = 1.0 / np.maximum(gamma * (1.0 - beta * ndotv), 0.05)
        grav = np.sqrt(np.maximum(1.0 - RS / rr, 0.0))
        strength = s.doppler
        dop_eff = np.power(dop, strength)
        temp_obs = temp * dop_eff * np.power(grav, strength)
        beam = np.power(dop_eff, 3.0) * np.power(grav, 1.6 * strength)

        # Radial emissivity: hot inner rim, long fading outer disk.
        radial = np.power(x, 1.90)
        radial *= _smoothstep(1.0, 1.28, rr / r_in)
        radial *= 1.0 - _smoothstep(0.66, 1.0, rr / r_out)
        texture_em = (0.045 + 3.05 * detail ** 2.05) * (0.36 + 0.92 * ridge) * (0.42 + 0.85 * clump) * (0.72 + 0.38 * broad)
        intensity = s.brightness * 2.55 * radial * texture_em * beam
        rim = np.exp(-((rr - 1.32 * r_in) / (0.46 * r_in)) ** 2)
        intensity += s.brightness * 1.75 * rim * (0.55 + 0.75 * detail) * beam

        col = _blackbody_rgb(temp_obs)
        tint = self._tint(s.tint)
        col = np.clip(col * tint[None, :], 0.0, 1.0)
        # A touch of saturation in the highlights.
        lum = np.sum(col * np.array([0.2126, 0.7152, 0.0722], dtype=np.float32), axis=1, keepdims=True)
        col = np.clip(lum + (col - lum) * 1.18, 0.0, 1.0)

        alpha = np.clip(0.62 + 0.42 * detail, 0.0, 0.99)
        alpha *= _smoothstep(1.0, 1.12, rr / r_in)
        alpha *= 1.0 - _smoothstep(0.74, 1.0, rr / r_out)
        alpha = alpha * (0.80 + 0.20 * clump)

        contrib = (trans[idx] * alpha)[:, None] * col * intensity[:, None]
        rgb[gidx] += contrib
        trans[idx] *= (1.0 - 0.92 * alpha)

    # -- photographic finishing ------------------------------------------

    def _postprocess(self, img, s: RenderSettings):
        # Bloom: threshold and blur an HDR buffer at quarter resolution.
        if s.bloom > 0:
            h, w = img.shape[:2]
            small = _resize_float(img, max(2, w // 4), max(2, h // 4))
            bright = np.maximum(small - 1.05, 0.0)
            glow = _blur(bright, 2)
            glow = _resize_float(glow, w, h)
            wide = _resize_float(_blur(bright, 5), w, h)
            img = img + (glow * 0.40 + wide * 0.18) * s.bloom

        img = img * s.exposure
        img = _aces(img)

        # Slight cool lift in the shadows, warm highlights.
        lum = np.sum(img * np.array([0.2126, 0.7152, 0.0722], dtype=np.float32), axis=2, keepdims=True)
        shadow = np.clip(1.0 - lum * 3.0, 0.0, 1.0)
        img = img + shadow * np.array([0.0015, 0.0025, 0.0065], dtype=np.float32)

        img = np.power(np.clip(img, 0.0, 1.0), 1.0 / 2.2)

        # Gentle vignette.
        h, w = img.shape[:2]
        yy = (np.arange(h, dtype=np.float32) / h - 0.5) * 2.0
        xx = (np.arange(w, dtype=np.float32) / w - 0.5) * 2.0
        vy, vx = np.meshgrid(yy, xx, indexing="ij")
        vig = 1.0 - 0.26 * np.power(np.clip((vx * vx * 0.72 + vy * vy * 0.9), 0.0, 1.0), 1.35)
        img = img * vig[..., None]

        rng = np.random.default_rng(s.seed + 99)
        img = img + rng.normal(0.0, 0.55 / 255.0, img.shape).astype(np.float32)
        return np.clip(img * 255.0 + 0.5, 0, 255).astype(np.uint8)


_WORKER_RENDERER = None


def _worker_init():
    global _WORKER_RENDERER
    _WORKER_RENDERER = BlackHoleRenderer()


def _worker_strip(args):
    settings, y0, y1 = args
    return y0, _WORKER_RENDERER._render_band(y0, y1, settings)


def render_parallel(
    settings: RenderSettings,
    workers: int = 8,
    progress: Optional[Callable[[float, str], None]] = None,
    cancel: Optional[Callable[[], bool]] = None,
) -> Optional[Image.Image]:
    """Render horizontal strips in worker processes, then bloom/tone-map here."""
    import os
    from concurrent.futures import ProcessPoolExecutor, as_completed

    w, h = int(settings.width), int(settings.height)
    workers = max(1, min(int(workers), os.cpu_count() or 1))
    n_strips = max(8, workers * 4)
    edges = np.linspace(0, h, n_strips + 1).astype(int)
    jobs = [(settings, int(edges[i]), int(edges[i + 1])) for i in range(n_strips) if edges[i + 1] > edges[i]]
    out = np.zeros((h, w, 3), dtype=np.float32)
    done = 0
    try:
        with ProcessPoolExecutor(max_workers=workers, initializer=_worker_init) as ex:
            futures = {ex.submit(_worker_strip, job): job for job in jobs}
            for fut in as_completed(futures):
                if cancel is not None and cancel():
                    for f in futures:
                        f.cancel()
                    return None
                y0, strip = fut.result()
                out[y0:y0 + strip.shape[0]] = strip
                done += strip.shape[0]
                if progress:
                    progress(0.88 * done / h, f"并行追踪光线  {done}/{h} 行")
    except Exception:
        raise

    if cancel is not None and cancel():
        return None
    if progress:
        progress(0.90, "合成光晕与色调")
    renderer = BlackHoleRenderer()
    rgb = renderer._postprocess(out, settings)
    if progress:
        progress(1.0, "完成")
    return Image.fromarray(rgb, mode="RGB")


def render_to_file(path, settings: RenderSettings):
    r = BlackHoleRenderer()
    img = r.render(settings)
    img.save(path)
    return img


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser()
    p.add_argument("--width", type=int, default=800)
    p.add_argument("--height", type=int, default=500)
    p.add_argument("--out", default="preview.png")
    p.add_argument("--incl", type=float, default=8.0)
    p.add_argument("--temp", type=float, default=7600.0)
    p.add_argument("--tint", default="gold")
    p.add_argument("--time", type=float, default=32.0)
    a = p.parse_args()
    st = RenderSettings(width=a.width, height=a.height, inclination=a.incl,
                        temperature=a.temp, tint=a.tint, time=a.time)
    render_to_file(a.out, st)
    print("saved", a.out)

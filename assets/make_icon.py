"""Draw the application icon (a tiny, legible black hole)."""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

HERE = Path(__file__).resolve().parent


def radial_glow(size, color, radius):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    px = img.load()
    cx = cy = size / 2
    for y in range(size):
        for x in range(size):
            d = ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5 / radius
            a = max(0.0, 1.0 - d)
            a = a ** 2.2
            px[x, y] = (color[0], color[1], color[2], int(255 * a))
    return img


def make(size=1024):
    S = size
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = int(S * 0.055)
    d.rounded_rectangle((pad, pad, S - pad, S - pad), radius=int(S * 0.22), fill=(8, 9, 14, 255))

    # Star dust
    import random
    rnd = random.Random(12)
    for _ in range(38):
        x = rnd.uniform(pad + S * 0.04, S - pad - S * 0.04)
        y = rnd.uniform(pad + S * 0.04, S - pad - S * 0.04)
        r = rnd.uniform(0.7, 2.2) * S / 1024
        a = rnd.randint(50, 150)
        d.ellipse((x - r, y - r, x + r, y + r), fill=(210, 225, 255, a))

    cx, cy = S / 2, S / 2
    # Horizontal accretion disk (glow layer)
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    for i in range(26, 0, -1):
        t = i / 26
        rx = S * (0.43 - 0.016 * i)
        ry = S * (0.100 - 0.0024 * i)
        alpha = int(8 + 13 * (1 - t))
        gd.ellipse((cx - rx, cy - ry, cx + rx, cy + ry), outline=(255, 132, 48, alpha), width=int(S * 0.018))
    glow = glow.filter(ImageFilter.GaussianBlur(S * 0.016))
    img.alpha_composite(glow)

    # Crisp disk
    disk = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    dd = ImageDraw.Draw(disk)
    for k in range(8, 0, -1):
        t = k / 8
        rx = S * (0.425 - 0.012 * k)
        ry = S * (0.095 - 0.005 * k)
        col = (255, int(120 + 95 * (1 - t)), int(40 + 90 * (1 - t)), 255)
        dd.ellipse((cx - rx, cy - ry, cx + rx, cy + ry), outline=col, width=int(S * 0.009))
    disk = disk.filter(ImageFilter.GaussianBlur(S * 0.0025))
    img.alpha_composite(disk)

    # Lensed halo
    halo = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    hd = ImageDraw.Draw(halo)
    rr = S * 0.172
    for w, a in [(int(S * 0.030), 45), (int(S * 0.015), 90), (int(S * 0.006), 210)]:
        hd.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), outline=(255, 178, 92, a), width=w)
    halo = halo.filter(ImageFilter.GaussianBlur(S * 0.006))
    img.alpha_composite(halo)

    # Event horizon
    rr = S * 0.138
    d.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), fill=(0, 0, 0, 255))
    d.arc((cx - rr, cy - rr, cx + rr, cy + rr), 188, 352, fill=(255, 196, 116, 240), width=max(1, int(S * 0.0045)))
    return img


if __name__ == "__main__":
    base = make(1024)
    base.save(HERE / "icon-1024.png")
    icon = base.resize((256, 256), Image.Resampling.LANCZOS)
    icon.save(HERE / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("written", HERE / "icon.ico")

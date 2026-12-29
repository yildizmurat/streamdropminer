"""Uygulama, PWA, tarayıcı eklentisi ve Android için mor-yeşil damla ikonları üretir."""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent


def render_icon(size: int) -> Image.Image:
    # Supersampling (4x) ile pürüzsüz kenarlar
    s = max(256, size * 4)
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    px = img.load()
    margin = int(s * 0.06)
    radius = int(s * 0.25)

    # Mor (#9146FF) -> Yeşil (#53FC18) çapraz gradyan
    c1 = (0x91, 0x46, 0xFF)
    c2 = (0x53, 0xFC, 0x18)
    span = max(1, (s - 2 * margin) * 2)
    for y in range(s):
        for x in range(s):
            t = max(0.0, min(1.0, ((x - margin) + (y - margin)) / span))
            px[x, y] = (
                int(c1[0] + (c2[0] - c1[0]) * t),
                int(c1[1] + (c2[1] - c1[1]) * t),
                int(c1[2] + (c2[2] - c1[2]) * t),
                255,
            )

    # Yuvarlatılmış kare maske
    mask = Image.new("L", (s, s), 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle([margin, margin, s - margin, s - margin], radius=radius, fill=255)
    img.putalpha(mask)

    # Ortada koyu damla / drop simgesi
    draw = ImageDraw.Draw(img)
    cx = s / 2.0
    cy = s * 0.62
    r = s * 0.24
    tip_y = s * 0.20

    pts: list[tuple[float, float]] = [(cx, tip_y)]
    steps = 40
    # Sağ eğri (uçtan çemberin sağına)
    for i in range(1, steps + 1):
        t = i / steps
        x = (1 - t) ** 2 * cx + 2 * (1 - t) * t * (cx + r * 0.85) + t**2 * (cx + r)
        y = (1 - t) ** 2 * tip_y + 2 * (1 - t) * t * (cy - r * 0.95) + t**2 * cy
        pts.append((x, y))
    # Alt yarım çember (sağdan sola)
    for i in range(1, steps + 1):
        ang = (i / steps) * math.pi
        pts.append((cx + math.cos(ang) * r, cy + math.sin(ang) * r))
    # Sol eğri (çemberin solundan uca)
    for i in range(1, steps + 1):
        t = i / steps
        x = (1 - t) ** 2 * (cx - r) + 2 * (1 - t) * t * (cx - r * 0.85) + t**2 * cx
        y = (1 - t) ** 2 * cy + 2 * (1 - t) * t * (cy - r * 0.95) + t**2 * tip_y
        pts.append((x, y))

    draw.polygon(pts, fill=(0x0B, 0x0E, 0x14, 255))
    # İç parıltı noktası
    hx, hy, hr = cx - r * 0.34, cy + r * 0.10, r * 0.16
    draw.ellipse([hx - hr, hy - hr, hx + hr, hy + hr], fill=(0x2B, 0x37, 0x52, 220))

    return img.resize((size, size), Image.Resampling.LANCZOS)


def main() -> None:
    targets = {
        ROOT / "assets" / "icon.png": 256,
        ROOT / "dropminer" / "web" / "static" / "icon-192.png": 192,
        ROOT / "dropminer" / "web" / "static" / "icon-512.png": 512,
        ROOT / "extension" / "icons" / "icon16.png": 16,
        ROOT / "extension" / "icons" / "icon32.png": 32,
        ROOT / "extension" / "icons" / "icon48.png": 48,
        ROOT / "extension" / "icons" / "icon128.png": 128,
        ROOT / "android" / "app" / "src" / "main" / "res" / "mipmap-mdpi" / "ic_launcher.png": 48,
        ROOT / "android" / "app" / "src" / "main" / "res" / "mipmap-hdpi" / "ic_launcher.png": 72,
        ROOT / "android" / "app" / "src" / "main" / "res" / "mipmap-xhdpi" / "ic_launcher.png": 96,
        ROOT / "android" / "app" / "src" / "main" / "res" / "mipmap-xxhdpi" / "ic_launcher.png": 144,
        ROOT / "android" / "app" / "src" / "main" / "res" / "mipmap-xxxhdpi" / "ic_launcher.png": 192,
    }
    cache: dict[int, Image.Image] = {}
    for path, sz in targets.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        if sz not in cache:
            cache[sz] = render_icon(sz)
        cache[sz].save(path, format="PNG")

    # Windows .ico
    ico_path = ROOT / "assets" / "icon.ico"
    render_icon(256).save(ico_path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (128, 128), (256, 256)])
    print(f"{len(targets) + 1} ikon üretildi.")


if __name__ == "__main__":
    main()

"""Generate the Harvest app icon programmatically.

Creates a 512x512 PNG with a clean, modern design:
- Dark background with cyan accent
- Stylised grain/wheat mark
- Works as menu bar icon (16x16 template) and app icon (512x512)
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path


# ─── Minimal PNG writer (no Pillow required) ──────────────────────────────────

def _pack_chunk(chunk_type: bytes, data: bytes) -> bytes:
    c = chunk_type + data
    return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)


def _write_png(pixels: list[list[tuple[int, int, int, int]]], path: Path) -> None:
    """Write RGBA pixels as a PNG file without external deps."""
    h = len(pixels)
    w = len(pixels[0])
    raw = b""
    for row in pixels:
        raw += b"\x00"  # filter type: None
        for r, g, b, a in row:
            raw += bytes([r, g, b, a])
    compressed = zlib.compress(raw, 9)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _pack_chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
        + _pack_chunk(b"IDAT", compressed)
        + _pack_chunk(b"IEND", b"")
    )
    path.write_bytes(png)


# ─── Icon drawing ─────────────────────────────────────────────────────────────

def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _circle(cx: float, cy: float, r: float, x: float, y: float) -> float:
    """Distance-based circle with smooth edge (SDF)."""
    d = ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5
    return max(0.0, min(1.0, (r - d + 1.5) / 3.0))


def _rounded_rect(
    x1: float, y1: float, x2: float, y2: float,
    radius: float, px: float, py: float
) -> float:
    """SDF for a rounded rectangle."""
    qx = max(x1 + radius, min(x2 - radius, px))
    qy = max(y1 + radius, min(y2 - radius, py))
    d = ((px - qx) ** 2 + (py - qy) ** 2) ** 0.5 - radius
    # also handle inner region
    inside = (x1 <= px <= x2) and (y1 <= py <= y2)
    raw = -d if inside else d
    return max(0.0, min(1.0, (1.5 - raw) / 3.0))


def generate_icon(size: int = 512, menu_bar: bool = False) -> list[list[tuple[int, int, int, int]]]:
    """Generate icon pixels.

    menu_bar=True → white-on-transparent template (for macOS menu bar).
    menu_bar=False → full colour app icon.
    """
    pixels = []
    s = float(size)

    # Colours
    BG = (14, 14, 18)       # near-black
    CYAN = (0, 220, 200)    # brand cyan
    WHITE = (255, 255, 255)
    ACCENT = (0, 170, 150)  # darker cyan

    for row in range(size):
        line = []
        for col in range(size):
            x = col / s * 100
            y = row / s * 100
            cx, cy = 50.0, 50.0

            if menu_bar:
                # Template image: white shapes on transparent
                alpha = 0
                fill = WHITE

                # Stem — vertical line
                stem = _rounded_rect(47, 40, 53, 85, 3, x, y)
                alpha = max(alpha, stem)

                # Three grain circles (top)
                for gx, gy, gr in [(42, 28, 9), (50, 20, 9), (58, 28, 9)]:
                    g = _circle(gx, gy, gr, x, y)
                    alpha = max(alpha, g)

                # Two leaf bumps
                for lx, ly, lr in [(38, 55, 7), (62, 55, 7)]:
                    leaf = _circle(lx, ly, lr, x, y)
                    alpha = max(alpha, leaf)

                r, g2, b = fill
                a = int(alpha * 255)
                line.append((r, g2, b, a))

            else:
                # Full colour icon
                # Background: dark rounded square
                bg_mask = _rounded_rect(4, 4, 96, 96, 22, x, y)
                # Gradient-ish bg: darker in corner
                grad = 1.0 - 0.3 * (((x - 50) ** 2 + (y - 50) ** 2) ** 0.5) / 70
                bg_r = int(_lerp(BG[0], BG[0] + 8, grad) * bg_mask)
                bg_g = int(_lerp(BG[1], BG[1] + 8, grad) * bg_mask)
                bg_b = int(_lerp(BG[2], BG[2] + 12, grad) * bg_mask)

                # Glow behind icon
                glow = _circle(50, 45, 28, x, y) * 0.25
                glow_r = int(CYAN[0] * glow)
                glow_g = int(CYAN[1] * glow)
                glow_b = int(CYAN[2] * glow)

                # Stem
                stem = _rounded_rect(47, 40, 53, 82, 3, x, y)
                stem_r = int(CYAN[0] * stem)
                stem_g = int(CYAN[1] * stem)
                stem_b = int(CYAN[2] * stem)

                # Grains (3 circles top)
                grain = 0.0
                for gx, gy, gr in [(42, 28, 9.5), (50, 19, 9.5), (58, 28, 9.5)]:
                    grain = max(grain, _circle(gx, gy, gr, x, y))

                grain_r = int(_lerp(CYAN[0], WHITE[0], 0.3) * grain)
                grain_g = int(_lerp(CYAN[1], WHITE[1], 0.3) * grain)
                grain_b = int(_lerp(CYAN[2], WHITE[2], 0.3) * grain)

                # Leaves
                leaf = 0.0
                for lx, ly, lr in [(38, 54, 7.5), (62, 54, 7.5)]:
                    leaf = max(leaf, _circle(lx, ly, lr, x, y))

                leaf_r = int(ACCENT[0] * leaf)
                leaf_g = int(ACCENT[1] * leaf)
                leaf_b = int(ACCENT[2] * leaf)

                # Compose: bg + glow + stem + grains + leaves
                def _add(a: int, b: int) -> int:
                    return min(255, a + b)

                r = _add(_add(_add(_add(bg_r, glow_r), stem_r), grain_r), leaf_r)
                g2 = _add(_add(_add(_add(bg_g, glow_g), stem_g), grain_g), leaf_g)
                b2 = _add(_add(_add(_add(bg_b, glow_b), stem_b), grain_b), leaf_b)
                a = int(bg_mask * 255)

                line.append((r, g2, b2, a))
        pixels.append(line)
    return pixels


def build_icons(out_dir: Path) -> dict[str, Path]:
    """Generate all icon sizes needed for macOS. Returns paths."""
    out_dir.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}

    for size in (16, 32, 64, 128, 256, 512):
        p = out_dir / f"icon_{size}.png"
        pixels = generate_icon(size, menu_bar=False)
        _write_png(pixels, p)
        paths[f"icon_{size}"] = p

    # Menu bar template (16x16 @2x = 32px)
    p16 = out_dir / "icon_16_template.png"
    pixels16 = generate_icon(32, menu_bar=True)
    _write_png(pixels16, p16)
    paths["menu_bar"] = p16

    return paths


if __name__ == "__main__":
    import sys
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("icons")
    paths = build_icons(out)
    for name, path in paths.items():
        print(f"  {name}: {path} ({path.stat().st_size} bytes)")

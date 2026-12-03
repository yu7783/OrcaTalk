"""Minimalist, full-bleed vector-clean icon generator for OrcaTalk (PC, Android legacy mipmaps, PWA)."""

from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageChops, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
ASSETS_ICON_DIR = ROOT / "assets" / "icons"
ANDROID_RES_DIR = ROOT / "android_app" / "app" / "src" / "main" / "res"
FRONTEND_ICON_DIR = ROOT / "frontend" / "icons"

COLOR_TOP_LEFT = (251, 134, 162)   # #FB86A2
COLOR_BOTTOM_RIGHT = (243, 99, 136)  # #F36388


def _eval_cubic(p0: tuple[float, float], p1: tuple[float, float], p2: tuple[float, float], p3: tuple[float, float], steps: int = 40) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for i in range(steps + 1):
        t = i / steps
        u = 1.0 - t
        x = (u**3) * p0[0] + 3 * (u**2) * t * p1[0] + 3 * u * (t**2) * p2[0] + (t**3) * p3[0]
        y = (u**3) * p0[1] + 3 * (u**2) * t * p1[1] + 3 * u * (t**2) * p2[1] + (t**3) * p3[1]
        pts.append((x, y))
    return pts


def _render_diagonal_gradient(size: int) -> Image.Image:
    """Render smooth full-bleed edge-to-edge diagonal OrcaTalk pink gradient."""
    img = Image.new("RGBA", (size, size))
    px = img.load()
    denom = max(1, 2 * (size - 1))
    r0, g0, b0 = COLOR_TOP_LEFT
    r1, g1, b1 = COLOR_BOTTOM_RIGHT
    for y in range(size):
        for x in range(size):
            t = (x + y) / denom
            r = int(round(r0 + (r1 - r0) * t))
            g = int(round(g0 + (g1 - g0) * t))
            b = int(round(b0 + (b1 - b0) * t))
            px[x, y] = (r, g, b, 255)
    return img


def render_minimalist_master(size: int = 1024, oversample: int = 4) -> Image.Image:
    """Render clean 2-color OrcaTalk emblem centered cleanly on full-bleed background."""
    bg = _render_diagonal_gradient(size)

    big = size * oversample
    # Scale coordinates from 108dp adaptive space -> full canvas cleanly (matching 72dp visible viewport proportions)
    # Using a 76-unit visible crop centered at (54, 54) makes legacy icons match adaptive launcher size 1:1.
    def map_pt(u: float, v: float) -> tuple[float, float]:
        s = big / 76.0
        ox = (u - 16.0) * s
        oy = (v - 16.0) * s
        return (ox, oy)

    # Outer white speech bubble mask (rounded rect + smooth bottom-left tail)
    bubble_mask = Image.new("L", (big, big), 0)
    bdraw = ImageDraw.Draw(bubble_mask)
    x0, y0 = map_pt(26.0, 34.0)
    x1, y1 = map_pt(82.0, 68.0)
    rad = 8.0 * (big / 76.0)
    bdraw.rounded_rectangle((x0, y0, x1, y1), radius=rad, fill=255)

    # Smooth bottom-left tail
    tail_poly = [
        map_pt(36.0, 66.0),
        map_pt(49.5, 67.2),
        map_pt(37.6, 76.6),
        map_pt(36.0, 75.5),
    ]
    bdraw.polygon(tail_poly, fill=255)

    # Heart/peach cutout mask inside bubble (exact same curves as ic_launcher_foreground.xml)
    heart_mask = Image.new("L", (big, big), 0)
    hdraw = ImageDraw.Draw(heart_mask)
    c_top = (54.0, 44.8)
    c_left_mid = (44.3, 46.4)
    c_bot = (54.0, 59.8)
    c_right_mid = (63.7, 46.4)
    heart_pts = (
        _eval_cubic(c_top, (51.4, 41.6), (45.8, 42.3), c_left_mid)
        + _eval_cubic(c_left_mid, (42.9, 50.3), (46.2, 55.2), c_bot)
        + _eval_cubic(c_bot, (61.8, 55.2), (65.1, 50.3), c_right_mid)
        + _eval_cubic(c_right_mid, (62.2, 42.3), (56.6, 41.6), c_top)
    )
    hdraw.polygon([map_pt(px_u, py_v) for px_u, py_v in heart_pts], fill=255)

    emblem_mask_big = ImageChops.subtract(bubble_mask, heart_mask)
    emblem_mask = emblem_mask_big.resize((size, size), Image.Resampling.LANCZOS)

    white_layer = Image.new("RGBA", (size, size), (255, 255, 255, 255))
    out = bg.copy()
    out.paste(white_layer, (0, 0), emblem_mask)
    return out


def _squircle_mask(size: int, radius_ratio: float = 0.225) -> Image.Image:
    scale = 4
    big = size * scale
    mask = Image.new("L", (big, big), 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle((0, 0, big - 1, big - 1), radius=int(round(big * radius_ratio)), fill=255)
    return mask.resize((size, size), Image.Resampling.LANCZOS)


def _circle_mask(size: int) -> Image.Image:
    scale = 4
    big = size * scale
    mask = Image.new("L", (big, big), 0)
    draw = ImageDraw.Draw(mask)
    draw.ellipse((0, 0, big - 1, big - 1), fill=255)
    return mask.resize((size, size), Image.Resampling.LANCZOS)


def _apply_mask(src: Image.Image, mask: Image.Image) -> Image.Image:
    resized = src.resize(mask.size, Image.Resampling.LANCZOS).convert("RGBA")
    out = Image.new("RGBA", mask.size, (0, 0, 0, 0))
    out.paste(resized, (0, 0), mask)
    return out


def build_all_icons() -> None:
    ASSETS_ICON_DIR.mkdir(parents=True, exist_ok=True)
    FRONTEND_ICON_DIR.mkdir(parents=True, exist_ok=True)

    master = render_minimalist_master(1024, oversample=4)
    master.save(ASSETS_ICON_DIR / "orcatalk_icon_master.png", "PNG", optimize=True)

    # 1. PC / Windows Desktop icons (squircle without artificial outer rim)
    pc_256 = _apply_mask(master, _squircle_mask(256))
    pc_256.save(ASSETS_ICON_DIR / "orcatalk_icon_256.png", "PNG", optimize=True)

    ico_sizes = [16, 24, 32, 48, 64, 128, 256]
    ico_frames = [_apply_mask(master, _squircle_mask(sz)) for sz in ico_sizes]
    ico_frames[-1].save(
        ASSETS_ICON_DIR / "orcatalk.ico",
        format="ICO",
        sizes=[(sz, sz) for sz in ico_sizes],
        append_images=ico_frames[:-1],
    )

    # 2. Android legacy mipmaps (100% full-bleed square & edge-to-edge circle; remove old raster foregrounds)
    densities = {
        "mdpi": 48,
        "hdpi": 72,
        "xhdpi": 96,
        "xxhdpi": 144,
        "xxxhdpi": 192,
    }
    for dpi, legacy_px in densities.items():
        dpi_dir = ANDROID_RES_DIR / f"mipmap-{dpi}"
        dpi_dir.mkdir(parents=True, exist_ok=True)

        old_fg = dpi_dir / "ic_launcher_foreground.png"
        if old_fg.exists():
            old_fg.unlink()

        full_bleed = master.resize((legacy_px, legacy_px), Image.Resampling.LANCZOS)
        full_bleed.save(dpi_dir / "ic_launcher.png", "PNG", optimize=True)

        rnd = _apply_mask(master, _circle_mask(legacy_px))
        rnd.save(dpi_dir / "ic_launcher_round.png", "PNG", optimize=True)

    # 3. PWA / Web icons (100% full-bleed maskable & squircle favicon)
    pwa_192 = master.resize((192, 192), Image.Resampling.LANCZOS)
    pwa_192.save(FRONTEND_ICON_DIR / "icon-192.png", "PNG", optimize=True)

    pwa_512 = master.resize((512, 512), Image.Resampling.LANCZOS)
    pwa_512.save(FRONTEND_ICON_DIR / "icon-512.png", "PNG", optimize=True)

    apple_180 = master.resize((180, 180), Image.Resampling.LANCZOS)
    apple_180.save(FRONTEND_ICON_DIR / "apple-touch-icon.png", "PNG", optimize=True)

    fav_frames = [_apply_mask(master, _squircle_mask(sz)) for sz in (16, 32, 48)]
    fav_frames[-1].save(
        FRONTEND_ICON_DIR / "favicon.ico",
        format="ICO",
        sizes=[(16, 16), (32, 32), (48, 48)],
        append_images=fav_frames[:-1],
    )
    print("Built all minimalist full-bleed PC, Android, and PWA icons cleanly.")


if __name__ == "__main__":
    build_all_icons()

"""Icon generator for OrcaTalk (PC, Web/PWA, Android).

The emblem is an original design: a speech bubble whose outline is an orca
(dorsal fin on top, bubble tail at the lower left, white eye patch and belly).
The path data below is the single source of truth. Running this script
regenerates every raster icon, the web SVG and the Android vector drawables.

    pip install pillow
    python scripts/build_icons.py
"""

from __future__ import annotations

from pathlib import Path
import re

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
ASSETS_ICON_DIR = ROOT / "assets" / "icons"
ANDROID_RES_DIR = ROOT / "android_app" / "app" / "src" / "main" / "res"
FRONTEND_ICON_DIR = ROOT / "frontend" / "icons"

COLOR_SEA_TOP = "#3DB6C6"
COLOR_SEA_BOTTOM = "#146279"
COLOR_BODY = "#0B2233"
COLOR_WHITE = "#FFFFFF"

# All paths use a 108x108 canvas (Android adaptive icon units, safe zone r=33 around 54,54).
# Only absolute M / L / C / Z commands are used so the PIL renderer below stays tiny.
BODY_PATH = (
    "M26,57 C26,47.5 32.5,40.6 41.5,38.2 C41.2,32.6 38.8,27.8 34.8,24.6 "
    "C43.6,24.8 51.4,29.2 55.4,36.8 C70.6,36.6 82,45.2 82,57 "
    "C82,68.8 70.2,77 55,77 C50.4,77 46.2,76.2 42.4,74.8 "
    "L31.4,81.4 C30,82.2 28.4,81 28.9,79.4 L31.6,70.4 C28,66.8 26,62.2 26,57 Z"
)
EYE_PATCH_PATH = (
    "M57.6,53 C57.8,48.4 63.2,45.2 68.6,46.6 C72.4,47.6 73,51.2 69.8,52.8 "
    "C66,54.6 60.6,56.4 57.6,53 Z"
)
BELLY_PATH = (
    "M81.4,61 C75.4,65 66.4,65.4 58.6,64 C51,62.8 45,66.6 42.4,74.8 "
    "C46.2,76.2 50.4,77 55,77 C68.8,77 79.4,70.6 81.4,61 Z"
)
# Belly inset from the outline, for single-colour silhouettes.
MONO_BELLY_PATH = (
    "M77,65.6 C71.6,67.8 65,68 58.4,66.8 C53.2,65.9 49.2,68 47,72.6 "
    "C49.6,73.2 52.2,73.6 55,73.6 C64.8,73.6 73,70.6 77,65.6 Z"
)

Point = tuple[float, float]


def _parse(path: str) -> list[tuple[str, list[Point]]]:
    out: list[tuple[str, list[Point]]] = []
    for cmd, args in re.findall(r"([MLCZ])([^MLCZ]*)", path):
        nums = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", args)]
        out.append((cmd, list(zip(nums[0::2], nums[1::2]))))
    return out


def _flatten(path: str, steps: int = 48) -> list[Point]:
    pts: list[Point] = []
    for cmd, args in _parse(path):
        if cmd in ("M", "L"):
            pts.extend(args)
        elif cmd == "C":
            for i in range(0, len(args), 3):
                p0, (p1, p2, p3) = pts[-1], args[i : i + 3]
                for s in range(1, steps + 1):
                    t = s / steps
                    u = 1.0 - t
                    pts.append(
                        (
                            u**3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t**3 * p3[0],
                            u**3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t**3 * p3[1],
                        )
                    )
    return pts


def _transform(path: str, scale: float, center: float) -> str:
    parts = []
    for cmd, args in _parse(path):
        coords = " ".join(
            f"{(x - 54.0) * scale + center:.2f},{(y - 53.0) * scale + center:.2f}" for x, y in args
        )
        parts.append(f"{cmd}{coords}")
    return " ".join(parts)


def _rgb(hex_color: str) -> tuple[int, int, int]:
    return tuple(int(hex_color[i : i + 2], 16) for i in (1, 3, 5))  # type: ignore[return-value]


def render_master(size: int = 1024, oversample: int = 4) -> Image.Image:
    """Render the full-bleed master artwork, cropped to Android's visible viewport."""
    # Averaging a vertical and a horizontal ramp gives the diagonal gradient.
    top, bottom = _rgb(COLOR_SEA_TOP), _rgb(COLOR_SEA_BOTTOM)
    ramp = Image.linear_gradient("L").resize((size, size))
    diag = Image.blend(ramp, ramp.transpose(Image.Transpose.ROTATE_90), 0.5)
    img = Image.composite(
        Image.new("RGB", (size, size), bottom), Image.new("RGB", (size, size), top), diag
    ).convert("RGBA")

    big = size * oversample
    view = 76.0
    offset = (108.0 - view) / 2
    for path, color in (
        (BODY_PATH, COLOR_BODY),
        (BELLY_PATH, COLOR_WHITE),
        (EYE_PATCH_PATH, COLOR_WHITE),
    ):
        mask = Image.new("L", (big, big), 0)
        ImageDraw.Draw(mask).polygon(
            [((x - offset) * big / view, (y - offset) * big / view) for x, y in _flatten(path)],
            fill=255,
        )
        img.paste(
            Image.new("RGBA", (size, size), (*_rgb(color), 255)),
            (0, 0),
            mask.resize((size, size), Image.Resampling.LANCZOS),
        )
    return img


def _rounded_mask(size: int, radius_ratio: float) -> Image.Image:
    big = size * 4
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, big - 1, big - 1), radius=round(big * radius_ratio), fill=255
    )
    return mask.resize((size, size), Image.Resampling.LANCZOS)


def _masked(src: Image.Image, size: int, radius_ratio: float) -> Image.Image:
    out = src.resize((size, size), Image.Resampling.LANCZOS)
    out.putalpha(_rounded_mask(size, radius_ratio))
    return out


def _save_ico(master: Image.Image, dest: Path, sizes: list[int]) -> None:
    frames = [_masked(master, sz, 0.225) for sz in sizes]
    frames[-1].save(dest, format="ICO", sizes=[(s, s) for s in sizes], append_images=frames[:-1])


def _write(dest: Path, text: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(text, encoding="utf-8", newline="\n")


def _android_vector(paths: list[tuple[str, str]], *, dp: int, comment: str) -> str:
    body = "\n".join(
        "    <path\n"
        f'        android:fillColor="#FF{color[1:]}"\n'
        '        android:fillType="evenOdd"\n'
        f'        android:pathData="{data}" />'
        for data, color in paths
    )
    return (
        '<vector xmlns:android="http://schemas.android.com/apk/res/android"\n'
        f'    android:width="{dp}dp"\n    android:height="{dp}dp"\n'
        f'    android:viewportWidth="{dp}"\n    android:viewportHeight="{dp}">\n'
        f"    <!-- {comment} Generated by scripts/build_icons.py -->\n"
        f"{body}\n</vector>\n"
    )


def write_vectors() -> None:
    drawable = ANDROID_RES_DIR / "drawable"
    _write(
        FRONTEND_ICON_DIR / "icon.svg",
        f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="16 16 76 76">
  <defs>
    <linearGradient id="sea" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="{COLOR_SEA_TOP}"/>
      <stop offset="1" stop-color="{COLOR_SEA_BOTTOM}"/>
    </linearGradient>
  </defs>
  <rect x="16" y="16" width="76" height="76" fill="url(#sea)"/>
  <path fill="{COLOR_BODY}" d="{BODY_PATH}"/>
  <path fill="{COLOR_WHITE}" d="{BELLY_PATH}"/>
  <path fill="{COLOR_WHITE}" d="{EYE_PATCH_PATH}"/>
</svg>
""",
    )
    _write(
        drawable / "ic_launcher_background.xml",
        f"""<vector xmlns:android="http://schemas.android.com/apk/res/android"
    xmlns:aapt="http://schemas.android.com/aapt"
    android:width="108dp"
    android:height="108dp"
    android:viewportWidth="108"
    android:viewportHeight="108">
    <!-- Generated by scripts/build_icons.py -->
    <path android:pathData="M0,0h108v108h-108z">
        <aapt:attr name="android:fillColor">
            <gradient
                android:endX="92"
                android:endY="92"
                android:startX="16"
                android:startY="16"
                android:type="linear">
                <item
                    android:color="#FF{COLOR_SEA_TOP[1:]}"
                    android:offset="0.0" />
                <item
                    android:color="#FF{COLOR_SEA_BOTTOM[1:]}"
                    android:offset="1.0" />
            </gradient>
        </aapt:attr>
    </path>
</vector>
""",
    )
    _write(
        drawable / "ic_launcher_foreground.xml",
        _android_vector(
            [(BODY_PATH, COLOR_BODY), (BELLY_PATH, COLOR_WHITE), (EYE_PATCH_PATH, COLOR_WHITE)],
            dp=108,
            comment="Orca speech bubble.",
        ),
    )
    mono = f"{BODY_PATH} {EYE_PATCH_PATH} {MONO_BELLY_PATH}"
    _write(
        drawable / "ic_launcher_monochrome.xml",
        _android_vector([(mono, COLOR_WHITE)], dp=108, comment="Themed-icon silhouette."),
    )
    _write(
        drawable / "ic_stat_orcatalk.xml",
        _android_vector(
            [(_transform(mono, 20.0 / 58.0, 12.0), COLOR_WHITE)],
            dp=24,
            comment="Status bar silhouette.",
        ),
    )


def build_all_icons() -> None:
    ASSETS_ICON_DIR.mkdir(parents=True, exist_ok=True)
    FRONTEND_ICON_DIR.mkdir(parents=True, exist_ok=True)
    write_vectors()
    master = render_master()

    # PC / Windows desktop (rounded square)
    _masked(master, 256, 0.225).save(ASSETS_ICON_DIR / "orcatalk_icon_256.png", "PNG", optimize=True)
    _save_ico(master, ASSETS_ICON_DIR / "orcatalk.ico", [16, 24, 32, 48, 64, 128, 256])

    # Android legacy mipmaps
    for dpi, px in {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}.items():
        dpi_dir = ANDROID_RES_DIR / f"mipmap-{dpi}"
        dpi_dir.mkdir(parents=True, exist_ok=True)
        master.resize((px, px), Image.Resampling.LANCZOS).save(
            dpi_dir / "ic_launcher.png", "PNG", optimize=True
        )
        _masked(master, px, 0.5).save(dpi_dir / "ic_launcher_round.png", "PNG", optimize=True)

    # Web / PWA (full bleed, maskable)
    for name, px in (("icon-192.png", 192), ("icon-512.png", 512), ("apple-touch-icon.png", 180)):
        master.resize((px, px), Image.Resampling.LANCZOS).save(
            FRONTEND_ICON_DIR / name, "PNG", optimize=True
        )
    _save_ico(master, FRONTEND_ICON_DIR / "favicon.ico", [16, 32, 48])
    print("Built all OrcaTalk icons.")


if __name__ == "__main__":
    build_all_icons()

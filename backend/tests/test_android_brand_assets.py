"""Pin the Android launcher and splash artwork to the HOMEPOT master icon.

The Android shell previously kept Capacitor's stock splash (a white screen with
a tiny cyan Capacitor mark) and an adaptive-icon background of plain white,
which produced a white ring around the blue HOMEPOT tile on Android 8+
launchers. Both are generated from ``user_app/resources/icon.png``; these tests
keep the density sizes, the centered branded splash and the blue gradient
background from drifting back.
"""

from __future__ import annotations

from pathlib import Path
import re
import struct
from typing import Dict, List, Tuple
import zlib

import pytest

ROOT = Path(__file__).resolve().parents[2]
RES = ROOT / "user_app" / "android" / "app" / "src" / "main" / "res"

SPLASH_SIZES: Dict[str, Tuple[int, int]] = {
    "drawable/splash.png": (480, 320),
    "drawable-land-mdpi/splash.png": (480, 320),
    "drawable-land-hdpi/splash.png": (800, 480),
    "drawable-land-xhdpi/splash.png": (1280, 720),
    "drawable-land-xxhdpi/splash.png": (1600, 960),
    "drawable-land-xxxhdpi/splash.png": (1920, 1280),
    "drawable-port-mdpi/splash.png": (320, 480),
    "drawable-port-hdpi/splash.png": (480, 800),
    "drawable-port-xhdpi/splash.png": (720, 1280),
    "drawable-port-xxhdpi/splash.png": (960, 1600),
    "drawable-port-xxxhdpi/splash.png": (1280, 1920),
}

LAUNCHER_SIZES: Dict[str, int] = {
    "mipmap-mdpi": 48,
    "mipmap-hdpi": 72,
    "mipmap-xhdpi": 96,
    "mipmap-xxhdpi": 144,
    "mipmap-xxxhdpi": 192,
}

FOREGROUND_SIZES: Dict[str, int] = {
    "mipmap-mdpi": 108,
    "mipmap-hdpi": 162,
    "mipmap-xhdpi": 216,
    "mipmap-xxhdpi": 324,
    "mipmap-xxxhdpi": 432,
}


def _png_size(path: Path) -> Tuple[int, int]:
    """Return the PNG width and height from the IHDR chunk."""
    header = path.read_bytes()[16:24]
    width, height = struct.unpack(">II", header)
    return width, height


def _png_rgb(path: Path) -> Tuple[int, int, List[bytearray]]:
    """Decode an 8-bit RGB, non-interlaced PNG into unfiltered scanlines."""
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos = 8
    idat = bytearray()
    width = height = 0
    while pos < len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        chunk_type = data[pos + 4 : pos + 8]
        chunk = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if chunk_type == b"IHDR":
            width, height, depth, color, _, _, interlace = struct.unpack(
                ">IIBBBBB", chunk
            )
            assert (depth, color, interlace) == (8, 2, 0)
        elif chunk_type == b"IDAT":
            idat += chunk
        elif chunk_type == b"IEND":
            break

    raw = zlib.decompress(bytes(idat))
    stride = width * 3
    rows: List[bytearray] = []
    prev = bytearray(stride)
    offset = 0
    for _ in range(height):
        filter_type = raw[offset]
        offset += 1
        row = bytearray(raw[offset : offset + stride])
        offset += stride
        if filter_type == 1:
            for i in range(3, stride):
                row[i] = (row[i] + row[i - 3]) & 0xFF
        elif filter_type == 2:
            for i in range(stride):
                row[i] = (row[i] + prev[i]) & 0xFF
        elif filter_type == 3:
            for i in range(stride):
                left = row[i - 3] if i >= 3 else 0
                row[i] = (row[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif filter_type == 4:
            for i in range(stride):
                left = row[i - 3] if i >= 3 else 0
                up = prev[i]
                up_left = prev[i - 3] if i >= 3 else 0
                estimate = left + up - up_left
                da = abs(estimate - left)
                db = abs(estimate - up)
                dc = abs(estimate - up_left)
                if da <= db and da <= dc:
                    predictor = left
                elif db <= dc:
                    predictor = up
                else:
                    predictor = up_left
                row[i] = (row[i] + predictor) & 0xFF
        elif filter_type != 0:
            raise AssertionError(f"unsupported PNG filter {filter_type}")
        rows.append(row)
        prev = row
    return width, height, rows


@pytest.mark.parametrize(("rel", "size"), sorted(SPLASH_SIZES.items()))
def test_splash_pngs_match_density_sizes(rel: str, size: Tuple[int, int]) -> None:
    """Every port/land density keeps its advertised splash dimensions."""
    assert _png_size(RES / rel) == size


@pytest.mark.parametrize(("directory", "size"), sorted(LAUNCHER_SIZES.items()))
def test_legacy_launcher_png_sizes(directory: str, size: int) -> None:
    """Legacy launcher PNGs stay at the Android mipmap sizes."""
    for name in ("ic_launcher.png", "ic_launcher_round.png"):
        assert _png_size(RES / directory / name) == (size, size)


@pytest.mark.parametrize(("directory", "size"), sorted(FOREGROUND_SIZES.items()))
def test_adaptive_foreground_png_sizes(directory: str, size: int) -> None:
    """Adaptive foreground PNGs stay at 108dp per density."""
    assert _png_size(RES / directory / "ic_launcher_foreground.png") == (
        size,
        size,
    )


def test_splash_shows_centered_homepot_icon_on_white() -> None:
    """The mdpi splash carries the HOMEPOT tile on white, not the stock mark."""
    width, height, rows = _png_rgb(RES / "drawable-port-mdpi" / "splash.png")
    assert (width, height) == (320, 480)

    def pixel(x: int, y: int) -> Tuple[int, int, int]:
        row = rows[y]
        return row[x * 3], row[x * 3 + 1], row[x * 3 + 2]

    for corner in ((0, 0), (width - 1, 0), (0, height - 1), (width - 1, height - 1)):
        assert pixel(*corner) == (255, 255, 255)

    icon_size = round(min(width, height) * 0.28)
    left = (width - icon_size) // 2
    top = (height - icon_size) // 2
    blue_pixels = 0
    for y in range(top, top + icon_size):
        for x in range(left, left + icon_size):
            red, _, blue = pixel(x, y)
            if blue > 150 and red < 80:
                blue_pixels += 1
    # The stock Capacitor mark is tiny (~10% of the short side); the HOMEPOT
    # blue tile fills most of the centered icon box.
    assert blue_pixels > icon_size * icon_size * 0.25

    # Keep a white margin around the icon box.
    assert pixel(left - 1, top + icon_size // 2) == (255, 255, 255)
    assert pixel(left + icon_size, top + icon_size // 2) == (255, 255, 255)


@pytest.mark.parametrize("name", ["ic_launcher.xml", "ic_launcher_round.xml"])
def test_adaptive_icon_wires_brand_background(name: str) -> None:
    """Adaptive icons use the blue background drawable and icon foreground."""
    text = (RES / "mipmap-anydpi-v26" / name).read_text(encoding="utf-8")
    assert re.search(
        r'<background\s+android:drawable="@drawable/ic_launcher_background"\s*/>', text
    )
    assert re.search(
        r'<foreground\s+android:drawable="@mipmap/ic_launcher_foreground"\s*/>', text
    )


def test_adaptive_background_gradient_matches_icon_tile() -> None:
    """The adaptive background continues the icon tile's blue gradient."""
    text = (RES / "drawable" / "ic_launcher_background.xml").read_text(encoding="utf-8")
    assert "<shape" in text
    gradient = re.search(r"<gradient\b([^>]*)/>", text, re.DOTALL)
    assert gradient is not None
    attrs = gradient.group(1)
    assert re.search(r'android:type="linear"', attrs)
    assert re.search(r'android:angle="(?:270|-90)"', attrs)
    assert re.search(r'android:startColor="#0180FF"', attrs, re.IGNORECASE)
    assert re.search(r'android:endColor="#003BC6"', attrs, re.IGNORECASE)
    # The white fallback colour is gone with the white-ring background.
    assert not (RES / "values" / "ic_launcher_background.xml").exists()


def test_unused_capacitor_robot_vector_removed() -> None:
    """The unreferenced stock Android robot foreground vector is gone."""
    assert not (RES / "drawable-v24" / "ic_launcher_foreground.xml").exists()

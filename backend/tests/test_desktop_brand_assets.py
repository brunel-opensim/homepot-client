"""Pin the per-platform desktop brand assets to the versioned resources tree.

Windows and macOS icons live under ``user_app/resources/<platform>/`` next to
the master ``icon.png`` so every operating system has one predictable asset
location. These tests also guard the simplified high-contrast tray glyph that
stays legible at 16px.
"""

from __future__ import annotations

import json
from pathlib import Path
import struct
from typing import Dict, List, Set, Tuple
import zlib

ROOT = Path(__file__).resolve().parents[2]
USER_APP = ROOT / "user_app"
RES = USER_APP / "resources"

ICO_SIZES = {16, 24, 32, 48, 64, 128, 256}
ICNS_REQUIRED = {
    "ic04",
    "ic05",
    "ic07",
    "ic08",
    "ic09",
    "ic10",
    "ic11",
    "ic12",
    "ic13",
    "ic14",
}

Pixel = Tuple[int, int, int, int]


def _png_header(path: Path) -> Tuple[int, int, int, int]:
    """Return width, height, bit depth, and color type from the IHDR chunk."""
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    length = struct.unpack(">I", data[8:12])[0]
    assert data[12:16] == b"IHDR"
    assert length == 13
    width, height, depth, color, _, _, interlace = struct.unpack(
        ">IIBBBBB", data[16:29]
    )
    assert interlace == 0
    return width, height, depth, color


def _png_pixels(path: Path) -> Tuple[int, int, List[List[Pixel]]]:
    """Decode an 8-bit non-interlaced RGB or RGBA PNG into RGBA pixels."""
    width, height, depth, color = _png_header(path)
    assert depth == 8
    channels = {2: 3, 6: 4}[color]
    data = path.read_bytes()
    pos = 8
    idat = bytearray()
    while pos < len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        chunk_type = data[pos + 4 : pos + 8]
        chunk = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if chunk_type == b"IDAT":
            idat += chunk
        elif chunk_type == b"IEND":
            break

    raw = zlib.decompress(bytes(idat))
    stride = width * channels
    rows: List[List[Pixel]] = []
    prev = bytearray(stride)
    offset = 0
    for _ in range(height):
        filter_type = raw[offset]
        offset += 1
        row = bytearray(raw[offset : offset + stride])
        offset += stride
        if filter_type == 1:
            for i in range(channels, stride):
                row[i] = (row[i] + row[i - channels]) & 0xFF
        elif filter_type == 2:
            for i in range(stride):
                row[i] = (row[i] + prev[i]) & 0xFF
        elif filter_type == 3:
            for i in range(stride):
                left = row[i - channels] if i >= channels else 0
                row[i] = (row[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif filter_type == 4:
            for i in range(stride):
                left = row[i - channels] if i >= channels else 0
                up = prev[i]
                up_left = prev[i - channels] if i >= channels else 0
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

        pixels: List[Pixel] = []
        for x in range(width):
            start = x * channels
            if channels == 4:
                pixels.append(
                    (
                        row[start],
                        row[start + 1],
                        row[start + 2],
                        row[start + 3],
                    )
                )
            else:
                pixels.append((row[start], row[start + 1], row[start + 2], 255))
        rows.append(pixels)
        prev = row
    return width, height, rows


def test_package_icons_live_under_resources() -> None:
    """electron-builder points at the per-platform resources directories."""
    package = json.loads((USER_APP / "package.json").read_text(encoding="utf-8"))
    build = package["build"]
    expected = {
        "linux": "resources/icon.png",
        "mac": "resources/macos/icon.icns",
        "win": "resources/windows/icon.ico",
    }
    for platform, relative in expected.items():
        assert build[platform]["icon"] == relative
        assert (USER_APP / relative).is_file()
    # No platform config still points at the legacy build/ directory.
    assert "build/icon" not in json.dumps(build)


def test_master_icon_is_square_rgba_png() -> None:
    """The shared master icon stays a 512px RGBA PNG."""
    assert _png_header(RES / "icon.png") == (512, 512, 8, 6)


def test_windows_ico_contains_standard_sizes() -> None:
    """The Windows icon carries every shell and installer size."""
    data = (RES / "windows" / "icon.ico").read_bytes()
    reserved, image_type, count = struct.unpack("<HHH", data[:6])
    assert (reserved, image_type) == (0, 1)
    sizes: Set[int] = set()
    for index in range(count):
        offset = 6 + index * 16
        width, height, _, _, _, _, size, image_offset = struct.unpack(
            "<BBBBHHII", data[offset : offset + 16]
        )
        sizes.add(width or 256)
        assert (height or 256) == (width or 256)
        assert size > 0
        assert image_offset + size <= len(data)
    assert sizes == ICO_SIZES


def test_macos_icns_contains_retina_representations() -> None:
    """The macOS icon is a valid ICNS container with standard sizes."""
    data = (RES / "macos" / "icon.icns").read_bytes()
    assert data[:4] == b"icns"
    declared = struct.unpack(">I", data[4:8])[0]
    assert declared == len(data)
    pos = 8
    chunks: Dict[str, int] = {}
    while pos < len(data):
        chunk_type = data[pos : pos + 4].decode("latin-1")
        length = struct.unpack(">I", data[pos + 4 : pos + 8])[0]
        assert length >= 8
        assert pos + length <= len(data)
        chunks[chunk_type] = length
        pos += length
    assert pos == len(data)
    assert ICNS_REQUIRED <= set(chunks)
    assert chunks["info"] > 0


def test_macos_master_representation_matches_shared_icon(tmp_path: Path) -> None:
    """The macOS icon carries the same master artwork as Windows and Android."""
    data = (RES / "macos" / "icon.icns").read_bytes()
    pos = 8
    master_png: bytes | None = None
    while pos < len(data):
        chunk_type = data[pos : pos + 4]
        length = struct.unpack(">I", data[pos + 4 : pos + 8])[0]
        if chunk_type == b"ic09":
            master_png = data[pos + 8 : pos + length]
            break
        pos += length
    assert master_png is not None
    extracted = tmp_path / "macos-master.png"
    extracted.write_bytes(master_png)
    assert _png_pixels(extracted) == _png_pixels(RES / "icon.png")


def test_source_desktop_app_uses_platform_master_icon() -> None:
    """Source Electron runs apply the HOMEPOT icon instead of Electron default."""
    main = (USER_APP / "electron" / "main.ts").read_text(encoding="utf-8")
    app_paths = (USER_APP / "electron" / "appPaths.ts").read_text(encoding="utf-8")
    assert "app.dock.setIcon(icon)" in app_paths
    assert "getSourceResourcePath('resources', 'icon.png')" in app_paths
    assert "applySourceAppIcon()" in main
    assert "icon: sourceIcon" in main
    assert "app.setAppUserModelId('com.homepot.agent')" in main


def test_tray_icon_pngs_have_expected_sizes() -> None:
    """The tray uses 16px and 32px (@2x) RGBA PNGs."""
    assert _png_header(USER_APP / "electron" / "tray-icon.png") == (
        16,
        16,
        8,
        6,
    )
    assert _png_header(USER_APP / "electron" / "tray-icon@2x.png") == (
        32,
        32,
        8,
        6,
    )


def test_tray_icon_is_high_contrast_shield_glyph() -> None:
    """Both tray densities show a bright H on a blue shield, not a stock tile."""
    for name in ("tray-icon.png", "tray-icon@2x.png"):
        width, height, rows = _png_pixels(USER_APP / "electron" / name)
        assert (width, height) in {(16, 16), (32, 32)}
        # The glyph is a shield with transparent corners, unlike the square tile.
        for x, y in (
            (0, 0),
            (width - 1, 0),
            (0, height - 1),
            (width - 1, height - 1),
        ):
            assert rows[y][x][3] == 0

        opaque = white = blue = 0
        for row in rows:
            for red, green, blue_value, alpha in row:
                if alpha <= 128:
                    continue
                opaque += 1
                if red > 220 and green > 220 and blue_value > 220:
                    white += 1
                if blue_value > 150 and red < 80:
                    blue += 1
        assert opaque > width * height * 0.35
        assert white >= opaque * 0.15
        assert blue > opaque * 0.50


def test_user_app_has_no_vite_template_leftovers() -> None:
    """Deleted Vite template assets stay out of the packaged web app."""
    for relative in (
        "public/favicon.svg",
        "public/icons.svg",
        "src/App.css",
        "src/assets/hero.png",
        "src/assets/react.svg",
        "src/assets/vite.svg",
    ):
        assert not (USER_APP / relative).exists()
    index_html = (USER_APP / "index.html").read_text(encoding="utf-8")
    assert "favicon.svg" not in index_html

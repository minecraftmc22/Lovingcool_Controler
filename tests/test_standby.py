"""默认待机画面转换:主题 / 图片 / GIF → 屏幕可播放的 MJPEG。"""
from __future__ import annotations

import io

import pytest
from PIL import Image

from app.render.renderer import ThemeRenderer
from app.standby import STANDBY_MAX_BYTES, StandbyError, build_file_mjpeg, build_theme_mjpeg
from app.storage.theme_store import ThemeStore


def _jpeg_frame_count(data: bytes) -> int:
    return data.count(bytes([0xFF, 0xD8]))


def test_file_mjpeg_png_and_gif(png_bytes, gif_bytes):
    png = png_bytes(size=(64, 48))
    data, frames = build_file_mjpeg(png, "a.png", (480, 480))
    assert frames == 1 and data[:2] == bytes([0xFF, 0xD8]) and data[-2:] == bytes([0xFF, 0xD9])
    img = Image.open(io.BytesIO(data))
    assert img.size == (480, 480)
    img.close()

    gif = gif_bytes(size=(40, 40), frames=4)
    data, frames = build_file_mjpeg(gif, "a.gif", (480, 480), max_bytes=STANDBY_MAX_BYTES)
    assert frames >= 2 and _jpeg_frame_count(data) >= 2 and len(data) <= STANDBY_MAX_BYTES
    assert data[:2] == bytes([0xFF, 0xD8]) and data[-2:] == bytes([0xFF, 0xD9])


def test_file_mjpeg_respects_size_budget_and_errors(gif_bytes):
    gif = gif_bytes(size=(200, 200), frames=6)
    data, frames = build_file_mjpeg(gif, "big.gif", (480, 480), max_bytes=12 * 1024)
    assert len(data) <= 12 * 1024 and frames >= 1
    with pytest.raises(StandbyError):
        build_file_mjpeg(b"not an image", "x.bin", (480, 480))
    with pytest.raises(StandbyError):
        build_file_mjpeg(b"", "empty", (480, 480))


def test_theme_mjpeg_snapshot(tmp_path):
    store = ThemeStore(tmp_path / "themes")
    theme = store.get("builtin.clock")
    renderer = ThemeRenderer(None)
    data, frames = build_theme_mjpeg(renderer, theme, (480, 480))
    assert frames == 1 and data[:2] == bytes([0xFF, 0xD8]) and len(data) <= STANDBY_MAX_BYTES
    img = Image.open(io.BytesIO(data))
    assert img.size == (480, 480)
    img.close()

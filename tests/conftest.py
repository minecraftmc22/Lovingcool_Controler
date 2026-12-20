"""测试公共夹具:隔离的数据目录、生成的 PNG / GIF。"""
from __future__ import annotations

import io

import pytest
from PIL import Image


@pytest.fixture(autouse=True)
def _ephemeral_cs2_gsi_port(monkeypatch):
    """加载 cs2_status 插件时不要占用真实的 31990 端口(测试里用系统分配的临时端口)。"""
    monkeypatch.setenv("LLK_CS2_GSI_PORT", "0")


@pytest.fixture
def home(tmp_path, monkeypatch):
    """把应用数据目录指到临时目录(%APPDATA% 不受影响)。"""
    root = tmp_path / "home"
    monkeypatch.setenv("LOVINGCOOL_CONTROLER_HOME", str(root))
    return root


@pytest.fixture
def png_bytes():
    def make(size=(64, 48), color=(200, 30, 30)) -> bytes:
        buf = io.BytesIO()
        Image.new("RGB", size, color).save(buf, "PNG")
        return buf.getvalue()

    return make


@pytest.fixture
def gif_bytes():
    def make(size=(40, 40), frames: int = 3) -> bytes:
        ims = [Image.new("RGB", size, (i * 60, 255 - i * 60, 0)) for i in range(frames)]
        buf = io.BytesIO()
        ims[0].save(buf, "GIF", save_all=True, append_images=ims[1:], duration=100, loop=0)
        return buf.getvalue()

    return make

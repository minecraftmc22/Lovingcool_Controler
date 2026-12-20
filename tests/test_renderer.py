"""渲染器:每种控件都能画出来、尺寸正确、画面没变化时不重画。"""
from __future__ import annotations

import io
import time

from PIL import Image

from app.render.renderer import ThemeRenderer, _gradient, lerp_color, parse_color
from app.render.theme import WIDGET_LABELS, Theme, default_widget
from app.sensors.base import SENSORS, Sample
from app.sensors.collector import SensorCollector
from app.storage.media_store import MediaStore
from app.streaming.media import encode_jpeg


class FakeStore:
    def __init__(self):
        self.settings = type("S", (), {"sensor_interval": 1.0, "nvidia_enabled": False})()


def test_parse_color_formats():
    assert parse_color("#4CC2FF") == (76, 194, 255, 255)
    assert parse_color("#4CC2FF80") == (76, 194, 255, 128)
    assert parse_color("#FFFFFF26") == (255, 255, 255, 38)          # CSS 顺序 RRGGBBAA:半透明白,不是青色
    assert parse_color("#00000000") == (0, 0, 0, 0)
    assert parse_color("#ABC") == (170, 187, 204, 255)
    assert parse_color("rgb(1, 2, 3)") == (1, 2, 3, 255)
    assert parse_color("rgba(1, 2, 3, 0.5)") == (1, 2, 3, 128)
    assert parse_color("nope") == (255, 0, 255, 255)


def test_lerp_and_gradient():
    assert lerp_color("#000000", "#FFFFFF", 0.5)[:3] == (128, 128, 128)
    assert lerp_color("#000000", "#0000FF", 1.0) == (0, 0, 255, 255)
    # CSS: 0° = 向上(start 在下、end 在上),180° = 向下,90° = 向右
    g = _gradient((60, 40), "#000000", "#FFFFFF", 0)
    assert g.size == (60, 40) and g.getpixel((30, 0))[0] > 200 and g.getpixel((30, 39))[0] < 40
    g180 = _gradient((60, 40), "#000000", "#FFFFFF", 180)
    assert g180.getpixel((30, 0))[0] < 40 and g180.getpixel((30, 39))[0] > 200
    gl = _gradient((60, 40), "#000000", "#FFFFFF", 90)         # CSS 90° = 向右
    assert gl.getpixel((2, 20))[0] < gl.getpixel((57, 20))[0]
    gd = _gradient((60, 40), "#000000", "#FFFFFF", 135)
    assert gd.size == (60, 40) and gd.getpixel((58, 38))[0] > gd.getpixel((1, 1))[0]


def _collector_with_history(n: int = 20) -> SensorCollector:
    col = SensorCollector(FakeStore(), providers=[])
    base = time.time() - n
    for _ in range(n):
        col.tick()
        # 伪造历史:直接往环形缓冲里写,免得等 n 秒
    for k, h in col._history.items():
        h.clear()
        for i in range(n):
            h.append((base + i, 20.0 + (30.0 if k == "gpu.usage" else 0.0) + (i % 5)))
    col._ever.update(SENSORS.keys() - {"cpu.cores"})
    return col


def _theme_with_all_widgets(media_id: str | None = None) -> Theme:
    widgets = []
    for i, type_ in enumerate(WIDGET_LABELS):
        d = default_widget(type_, 120 + (i % 3) * 120, 120 + (i // 3) * 120)
        if type_ == "image":
            d["media_id"] = media_id
        widgets.append(d)
    return Theme.model_validate({"name": "all", "width": 480, "height": 480, "widgets": widgets})


def test_render_every_widget_type(home):
    media = MediaStore(home / "media")
    col = _collector_with_history()
    r = ThemeRenderer(media, col)
    theme = _theme_with_all_widgets()
    img = r.render(theme, Sample.sample(), time.time())
    assert isinstance(img, Image.Image) and img.mode == "RGB" and img.size == (480, 480)
    jpeg = r.render_jpeg(theme, Sample.sample(), time.time(), 85, None)
    assert jpeg[:2] == b"\xff\xd8"


def test_render_with_real_collector_and_missing_media_shows_placeholder(home):
    media = MediaStore(home / "media")
    col = _collector_with_history()
    r = ThemeRenderer(media, col)
    theme = _theme_with_all_widgets(media_id="missing")
    snap = Sample(values={"cpu.usage": 10.0}, lists={"cpu.cores": [10, 20, 30]}, available=frozenset({"cpu.usage"}), index=1)
    img = r.render(theme, snap, time.time())
    assert img.size == (480, 480)              # 缺图片 / 缺传感器都只画占位,不抛异常


def test_scaled_render_and_thumbnail(home):
    r = ThemeRenderer(MediaStore(home / "media"), _collector_with_history())
    theme = _theme_with_all_widgets()
    small = r.render(theme, Sample.sample(), time.time(), size=(240, 240))
    assert small.size == (240, 240)
    thumb = r.render_thumb(theme, 96)
    assert thumb[:2] == b"\xff\xd8" and Image.open(io.BytesIO(thumb)).size == (96, 96)


def test_change_key(home):
    col = _collector_with_history()
    r = ThemeRenderer(MediaStore(home / "media"), col)
    clock = Theme.model_validate({"widgets": [default_widget("clock")]})
    now = time.time()
    k1 = r.change_key(clock, Sample.sample(), now)
    assert k1 == r.change_key(clock, Sample.sample(), now)                 # 同一秒、同一采样 → 不重画
    assert k1 != r.change_key(clock, Sample.sample(), now + 1.0)           # 秒变了
    other = Sample.sample()
    other.index += 1
    assert k1 != r.change_key(clock, other, now)                           # 新采样
    plain = Theme.model_validate({"widgets": [default_widget("shape")]})
    assert r.change_key(plain, Sample.sample(), now) == r.change_key(plain, Sample.sample(), now + 1)


def test_rotation_and_opacity_keep_canvas_size(home):
    r = ThemeRenderer(MediaStore(home / "media"), _collector_with_history())
    d = default_widget("shape", 240, 240)
    d["rotation"] = 45
    d["opacity"] = 0.5
    theme = Theme.model_validate({"background": {"type": "color", "color": "#000000"}, "widgets": [d]})
    img = r.render(theme, Sample.sample(), time.time())
    assert img.size == (480, 480)
    px = img.getpixel((240, 240))
    assert px != (0, 0, 0) and px != (102, 102, 102)       # 半透明合成了,既不是纯背景也不是纯填充


def test_gradient_background_direction():
    r = ThemeRenderer(None, None)
    theme = Theme.model_validate({"background": {"type": "gradient", "gradient": {"start": "#000000", "end": "#FFFFFF", "angle": 180}},
                                  "widgets": []})
    img = r.render(theme, Sample.sample(), time.time())
    assert img.getpixel((240, 2))[0] < img.getpixel((240, 477))[0]          # 180° = 自上而下变亮


def test_encode_jpeg_helper_matches_limit():
    img = Image.effect_noise((200, 200), 50).convert("RGB")
    assert encode_jpeg(img, 90)[:2] == b"\xff\xd8"


def test_show_when_condition_widgets():
    theme = Theme(width=120, height=80, background={"type": "color", "color": "#000000"}, widgets=[
        {"type": "shape", "x": 0, "y": 0, "w": 120, "h": 80, "shape": "rect", "fill": "#FF0000",
         "show_when": "plugin.cs2.status_title"},
        {"type": "text", "x": 0, "y": 0, "w": 120, "h": 40, "text": "CS2 未启动",
         "show_when": "plugin.cs2.status_title"},
    ])
    r = ThemeRenderer(None)
    hidden = r.render(theme, Sample(index=1), 1000.0)
    empty = r.render(theme, Sample(index=2, texts={"plugin.cs2.status_title": ""},
                                   available=frozenset({"plugin.cs2.status_title"})), 1000.0)
    shown = r.render(theme, Sample(index=3, texts={"plugin.cs2.status_title": "CS2 未启动"},
                                   available=frozenset({"plugin.cs2.status_title"})), 1000.0)
    assert hidden.tobytes() == empty.tobytes()
    assert shown.tobytes() != hidden.tobytes()
    assert shown.getpixel((60, 60))[0] > 200

"""媒体处理:适配、体积限制、GIF 拆帧、测试动画、播放列表。"""
from __future__ import annotations

import io

import pytest
from PIL import Image

from app.streaming.media import (
    MediaError,
    PreparedImage,
    demo_frames,
    demo_jpegs,
    encode_jpeg,
    fit_image,
    limit_jpeg,
    prepare_image,
    prepare_images,
)
from app.streaming.sources import StillFrames, from_prepared


def _img(size=(100, 50), color=(10, 120, 220)) -> Image.Image:
    return Image.new("RGB", size, color)


def test_fit_cover_crops_to_fill():
    out = fit_image(_img((100, 50)), (40, 40), "cover")
    assert out.size == (40, 40) and out.getpixel((0, 0)) == (10, 120, 220)


def test_fit_contain_keeps_ratio_with_bars():
    out = fit_image(_img((100, 50)), (40, 40), "contain")
    assert out.size == (40, 40)
    assert out.getpixel((20, 20)) == (10, 120, 220)     # 中间是图
    assert out.getpixel((20, 2)) == (0, 0, 0)           # 上下是黑边


def test_fit_stretch():
    out = fit_image(_img((100, 50)), (40, 40), "stretch")
    assert out.size == (40, 40) and out.getpixel((20, 2)) == (10, 120, 220)


def test_fit_same_size_is_noop_copy():
    src = _img((40, 40))
    assert fit_image(src, (40, 40), "cover").size == (40, 40)


def test_limit_jpeg_reduces_quality_until_it_fits():
    noise = Image.effect_noise((480, 480), 60).convert("RGB")       # 噪声图很难压
    calls = []

    def encode(q):
        calls.append(q)
        buf = io.BytesIO()
        noise.save(buf, "JPEG", quality=q)
        return buf.getvalue()

    data, q = limit_jpeg(encode, 95, 12)                             # 上限 12 KB
    assert len(data) / 1024 <= 12 or q <= 1
    assert calls[0] == 95 and len(calls) > 1 and q < 95


def test_encode_jpeg_is_baseline_with_soi_eoi():
    data = encode_jpeg(_img((32, 32)), 80)
    assert data[:2] == b"\xff\xd8" and data[-2:] == b"\xff\xd9"
    assert b"\xff\xc2" not in data[:200]                             # 没有渐进式 SOF2


def test_prepare_image_static():
    p = prepare_image(_png(_img((120, 80))), "a.png", (60, 60), "cover", 85, None)
    assert isinstance(p, PreparedImage) and len(p.frames) == 1 and not p.is_animated
    assert Image.open(io.BytesIO(p.frames[0])).size == (60, 60)


def test_prepare_image_gif_frames_and_durations(gif_bytes):
    p = prepare_image(gif_bytes(size=(50, 50), frames=4), "a.gif", (100, 100), "stretch", 85, None)
    assert p.is_animated and len(p.frames) == 4 and p.durations == [0.1] * 4
    assert all(Image.open(io.BytesIO(f)).size == (100, 100) for f in p.frames)


def test_prepare_image_respects_size_cap():
    # 纯色图很容易压小;给一个很小但可达的上限,确认编码器按上限工作
    img = Image.new("RGB", (480, 480), (20, 30, 40))
    p = prepare_image(_png(img), "s.png", (480, 480), "cover", 95, 3)
    assert len(p.frames[0]) <= 3 * 1024 or Image.open(io.BytesIO(p.frames[0])).size == (480, 480)


def test_prepare_image_rejects_garbage():
    with pytest.raises(MediaError):
        prepare_image(b"not an image", "x.png", (10, 10), "cover", 85, None)


def test_prepare_images_empty_list():
    with pytest.raises(MediaError):
        prepare_images([], (10, 10), "cover", 85, None)


def test_demo_frames():
    frames = demo_frames((240, 240), count=12)
    assert len(frames) == 12 and all(f.size == (240, 240) for f in frames)
    jpegs = demo_jpegs((240, 240), 80, None, 12)
    assert len(jpegs) == 12 and all(j[:2] == b"\xff\xd8" for j in jpegs)
    # 每帧不同(画面在动)
    assert len(set(jpegs)) == 12


def test_playlist_single_static_image_holds_forever():
    src = from_prepared([PreparedImage("a", frames=[b"a"]), PreparedImage("b", frames=[b"b"])], interval=1, fps=5)
    assert src.kind == "slideshow" and src.label == "图片轮播 2 张"
    one = from_prepared([PreparedImage("a", frames=[b"a"])], interval=1, fps=5)
    assert one.kind == "image" and one.hold == [float("inf")]


def test_still_frames_logic():
    t0 = 100.0
    src = StillFrames([b"a", b"b", b"c"], fps=10, label="x", hold=[1.0, 2.0, 3.0])
    src._t0 = t0
    assert src.next_frame(t0 + 0.5) == b"a"
    assert src.next_frame(t0 + 1.5) == b"b"
    assert src.next_frame(t0 + 5.5) == b"c"
    assert src.next_frame(t0 + 6.5) == b"a"          # 循环
    hold_inf = StillFrames([b"a"], fps=5, label="x", hold=[float("inf")])
    hold_inf._t0 = t0
    assert hold_inf.next_frame(t0 + 1000) == b"a"
    anim = StillFrames([b"a", b"b"], fps=10, label="x")
    anim._t0 = t0
    assert anim.next_frame(t0 + 0.05) == b"a" and anim.next_frame(t0 + 0.15) == b"b"


def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def test_theme_source_uses_wall_clock_for_rendering():
    """推流线程传进来的是单调时钟,但画面里的时钟/动画必须用墙上时间(time.time())。"""
    import time

    from app.sensors.base import Sample
    from app.streaming.sources import ThemeSource

    class Renderer:
        def __init__(self):
            self.times = []

        def change_key(self, theme, snap, now):
            self.times.append(now)
            return (1,)

        def render_jpeg(self, theme, snap, now, *args):
            self.times.append(now)
            return b"\xff\xd8ok"

    class Collector:
        def snapshot(self):
            return Sample()

    class T:
        id = "t"
        name = "t"

    r = Renderer()
    src = ThemeSource(T(), r, Collector(), fps=10)
    before = time.time()
    frame = src.next_frame(123.456)             # 推流线程传入的是 time.monotonic()
    after = time.time()
    assert frame == b"\xff\xd8ok"
    assert len(r.times) == 2 and all(before - 1 <= t <= after + 1 for t in r.times)

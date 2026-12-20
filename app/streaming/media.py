"""媒体处理:解码图片 / GIF / 动图,按屏幕尺寸适配,编码成体积受限的基线 JPEG。

limit_jpeg / demo_frames 的做法来自逆向参考实现(MIT):官方 getSizeBt() 是体积超限就把质量 -2 重编,最低到 1。
"""
from __future__ import annotations

import io
import math
from dataclasses import dataclass, field

from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageSequence

MAX_UPLOAD_BYTES = 40 * 1024 * 1024        # 单个上传文件上限
MAX_DECODED_PIXELS = 80_000_000            # 解码后像素上限(防止解压炸弹)
MAX_ANIM_FRAMES = 600                      # 动图最多保留多少帧(超过就等间隔抽帧)
BLACK = (0, 0, 0)


class MediaError(ValueError):
    """文件读不出 / 不是图片 / 尺寸离谱。"""


# --------------------------------------------------------------------------- 编码
def limit_jpeg(encode, quality: int, max_kb: float | None) -> tuple[bytes, int]:
    """复刻 getSizeBt():体积超限就把质量 -2 重编,最低到 1。encode(quality) -> bytes。"""
    while True:
        data = encode(quality)
        if max_kb is None or len(data) / 1024 <= max_kb or quality <= 1:
            return data, quality
        quality = max(1, quality - 2)


def encode_jpeg(img: Image.Image, quality: int = 85, max_kb: float | None = None) -> bytes:
    """基线 JPEG(屏端只验证过基线;Pillow 默认就是基线)。"""
    return limit_jpeg(lambda q: _encode(img, q), quality, max_kb)[0]


def _encode(img: Image.Image, q: int) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=q)
    return buf.getvalue()


# --------------------------------------------------------------------------- 适配
def fit_image(img: Image.Image, size: tuple[int, int], mode: str = "cover", bg=BLACK) -> Image.Image:
    """把 img 铺成 size 大小:cover 等比裁剪填满 / contain 完整显示留边 / stretch 拉伸。返回 RGB。"""
    img = img.convert("RGB")
    w, h = img.size
    W, H = size
    if mode == "stretch" or w == W and h == H:
        return img if img.size == size else img.resize(size, Image.LANCZOS)
    scale = max(W / w, H / h) if mode == "cover" else min(W / w, H / h)
    nw, nh = max(1, round(w * scale)), max(1, round(h * scale))
    img = img.resize((nw, nh), Image.LANCZOS)
    if mode == "cover":
        left, top = (nw - W) // 2, (nh - H) // 2
        return img.crop((left, top, left + W, top + H))
    canvas = Image.new("RGB", size, bg)
    canvas.paste(img, ((W - nw) // 2, (H - nh) // 2))
    return canvas


# --------------------------------------------------------------------------- 解码
def _open(data: bytes, name: str) -> Image.Image:
    if len(data) > MAX_UPLOAD_BYTES:
        raise MediaError(f"{name}:文件超过 {MAX_UPLOAD_BYTES // 1024 // 1024} MB")
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Image.DecompressionBombError as e:
        raise MediaError(f"{name}:图片尺寸过大") from e
    except Exception as e:
        raise MediaError(f"{name}:无法解码({e})") from e
    return img


def iter_frames(img: Image.Image) -> list[tuple[Image.Image, float]]:
    """把(可能的)动图拆成帧:返回 [(RGB 图, 持续秒数)]。静态图返回单帧。"""
    frames: list[tuple[Image.Image, float]] = []
    n = getattr(img, "n_frames", 1)
    if n > 1 and img.width * img.height * min(n, MAX_ANIM_FRAMES) > MAX_DECODED_PIXELS:
        raise MediaError("动图总像素过大,请缩小尺寸或减少帧数")
    total_ms = 0
    raw: list[tuple[Image.Image, int]] = []
    for fr in ImageSequence.Iterator(img):
        duration = fr.info.get("duration") or 100
        raw.append((fr.convert("RGB"), int(duration)))
        total_ms += int(duration)
    # 帧太多就等间隔抽帧,保持总时长不变
    if len(raw) > MAX_ANIM_FRAMES:
        step = math.ceil(len(raw) / MAX_ANIM_FRAMES)
        kept, acc = [], 0
        for i, (im, d) in enumerate(raw):
            acc += d
            if (i + 1) % step == 0 or i == len(raw) - 1:
                kept.append((im, acc))
                acc = 0
        raw = kept
    frames = [(im, d / 1000.0) for im, d in raw]
    return frames


@dataclass
class PreparedImage:
    """一张(或一段)已经编码成设备分辨率 JPEG 的素材。"""

    name: str
    frames: list[bytes] = field(default_factory=list)      # JPEG 字节
    durations: list[float] = field(default_factory=list)   # 每帧持续秒数
    is_animated: bool = False
    width: int = 0
    height: int = 0

    @property
    def total_seconds(self) -> float:
        return sum(self.durations)


def prepare_image(data: bytes, name: str, size: tuple[int, int], fit: str, quality: int,
                  max_kb: float | None) -> PreparedImage:
    img = _open(data, name)
    if img.getexif().get(0x0112, 1) != 1:      # 只给带 EXIF 方向的照片转正;动图转了会丢帧
        img = ImageOps.exif_transpose(img) or img
    frames = iter_frames(img)
    W, H = size
    prepared = PreparedImage(name=name, width=W, height=H, is_animated=len(frames) > 1)
    for im, secs in frames:
        fitted = fit_image(im, size, fit)
        prepared.frames.append(encode_jpeg(fitted, quality, max_kb))
        prepared.durations.append(secs)
    return prepared


def prepare_images(uploads: list[tuple[bytes, str]], size: tuple[int, int], fit: str, quality: int,
                   max_kb: float | None) -> list[PreparedImage]:
    if not uploads:
        raise MediaError("没有选择图片")
    return [prepare_image(data, name, size, fit, quality, max_kb) for data, name in uploads]


# --------------------------------------------------------------------------- 测试动画
def demo_frames(size: tuple[int, int], count: int = 60) -> list[Image.Image]:
    """动画测试卡:顶部方向箭头 + 弹跳小球(一周期横向一圈、纵向两圈)+ 旋转刻度 + 帧计数。
    每帧不同,用来肉眼确认画面在动、方向对不对、流畅度如何。"""
    w, h = size
    s = h / 480.0                                    # 按 480 高做等比缩放
    try:
        small = ImageFont.load_default(size=max(10, int(30 * s)))
    except TypeError:                                # 旧版 Pillow 没有 size 参数
        small = ImageFont.load_default()
    frames = []
    for i in range(count):
        t = i / count
        im = Image.new("RGB", size, (14, 20, 38))
        d = ImageDraw.Draw(im)
        cx = w / 2
        d.polygon([(cx, 24 * s), (cx - 55 * s, 120 * s), (cx - 25 * s, 120 * s), (cx - 25 * s, 165 * s),
                   (cx + 25 * s, 165 * s), (cx + 25 * s, 120 * s), (cx + 55 * s, 120 * s)],
                  fill=(255, 255, 255), outline=(0, 0, 0))
        d.text((cx, 172 * s), "TOP", fill=(255, 255, 255), font=small, anchor="ma", stroke_width=2, stroke_fill=(0, 0, 0))
        bx = cx + (w / 2 - 40 * s) * math.sin(2 * math.pi * t)
        by = 300 * s + 75 * s * math.cos(4 * math.pi * t)     # 只在画面中部活动,避开箭头和计数器
        r = 16 * s
        d.ellipse((bx - r, by - r, bx + r, by + r), fill=(255, 196, 0), outline=(0, 0, 0), width=2)
        a = 2 * math.pi * t - math.pi / 2            # 旋转刻度:一个周期转一圈
        d.line((cx, h - 70 * s, cx + 24 * s * math.cos(a), h - 70 * s + 24 * s * math.sin(a)), fill=(80, 220, 255), width=3)
        d.text((cx, h - 30 * s), f"{i:02d}/{count}", fill=(255, 255, 255), font=small, anchor="ma")
        frames.append(im)
    return frames


def demo_jpegs(size: tuple[int, int], quality: int = 85, max_kb: float | None = None, count: int = 60) -> list[bytes]:
    return [encode_jpeg(im, quality, max_kb) for im in demo_frames(size, count)]

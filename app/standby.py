"""默认待机画面:把主题 / 图片 / GIF 转成屏幕可播放的 MJPEG 动画(仅自定义固件)。"""
from __future__ import annotations

import io

from PIL import Image, ImageOps, UnidentifiedImageError

STANDBY_MAX_BYTES = 280 * 1024          # 避开原厂默认动画占用的 Flash 区域后,可用空间有限


class StandbyError(ValueError):
    """文件无法转换 / 体积超过屏幕可写入的上限。"""


def _encode_rgb(img: Image.Image, quality: int) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality, optimize=False, progressive=False)
    return buf.getvalue()


def _fit_rgba(frame: Image.Image, size: tuple[int, int]) -> Image.Image:
    contained = ImageOps.contain(frame, size, Image.LANCZOS)
    canvas = Image.new("RGBA", size, (0, 0, 0, 255))
    x = (size[0] - contained.width) // 2
    y = (size[1] - contained.height) // 2
    if contained.mode == "RGBA":
        canvas.alpha_composite(contained, (x, y))
    else:
        canvas.paste(contained.convert("RGB"), (x, y))
    return canvas.convert("RGB")


def _pack_frames(frames: list[Image.Image], max_bytes: int) -> tuple[bytes, int]:
    """在体积上限内编码帧序列:先降画质,还超就抽帧。"""
    while True:
        for quality in (85, 75, 65, 55, 45, 35, 25):
            encoded = [_encode_rgb(frame, quality) for frame in frames]
            total = sum(len(x) for x in encoded)
            if total <= max_bytes:
                return b"".join(encoded), len(encoded)
        if len(frames) <= 1:
            break
        frames = frames[::2]
    for quality in (20, 12, 8):
        data = _encode_rgb(frames[0], quality)
        if len(data) <= max_bytes:
            return data, 1
    raise StandbyError(f"内容过大,压缩后仍超过 {max_bytes // 1024} KB 上限")


def build_theme_mjpeg(renderer, theme, size: tuple[int, int], max_bytes: int = STANDBY_MAX_BYTES) -> tuple[bytes, int]:
    """渲染主题当前画面为一张 480×480(或设备分辨率)的静态 JPEG,作为默认画面。"""
    sample, now = renderer._live_sample()
    img = renderer.render(theme, sample, now, size=size).convert("RGB")
    data = _encode_rgb(img, 85)
    if len(data) > max_bytes:
        data = _encode_rgb(img, 70)
    if len(data) > max_bytes:
        raise StandbyError(f"主题画面过大(超过 {max_bytes // 1024} KB)")
    return data, 1


def build_file_mjpeg(raw: bytes, filename: str, size: tuple[int, int],
                     max_bytes: int = STANDBY_MAX_BYTES) -> tuple[bytes, int]:
    """把上传的图片 / GIF 转成 MJPEG 字节流。"""
    if not raw or len(raw) > 20 * 1024 * 1024:
        raise StandbyError("文件为空或超过 20 MB。")
    try:
        im = Image.open(io.BytesIO(raw))
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as e:
        raise StandbyError("无法识别该图片 / GIF 文件。") from e
    try:
        n = getattr(im, "n_frames", 1) or 1
        if n > 40:
            indexes = sorted({round(i * (n - 1) / 39) for i in range(40)})
        else:
            indexes = list(range(n))
        frames = []
        for idx in indexes:
            im.seek(idx)
            frames.append(_fit_rgba(im.convert("RGBA"), size))
    except (OSError, ValueError, Image.DecompressionBombError) as e:
        raise StandbyError(f"读取图片帧失败:{e}") from e
    finally:
        try:
            im.close()
        except Exception:
            pass
    return _pack_frames(frames, max_bytes)

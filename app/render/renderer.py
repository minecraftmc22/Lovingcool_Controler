"""主题渲染器(Pillow)。编辑器预览、主题缩略图、推流用的都是这一份代码 —— 所见即所得。

每个控件先画到自己的透明图层上,再(可选)旋转、按透明度合成到画布;背景可以是纯色 / 渐变 / 图片 / GIF。
"""
from __future__ import annotations

import logging
import math
import time

from PIL import Image, ImageDraw, ImageFilter

from app.render.fonts import FontManager
from app.render.theme import (
    ClockWidget,
    CoresWidget,
    Font,
    ImageWidget,
    LineChartWidget,
    ProgressWidget,
    RingWidget,
    SensorWidget,
    ShapeWidget,
    TextWidget,
    Theme,
)
from app.sensors.base import SENSORS, TEXT_SENSORS, Sample, format_sensor, ratio
from app.streaming.media import fit_image

log = logging.getLogger(__name__)

WEEKDAYS = "一二三四五六日"
SHADOW_PAD = 8


def parse_color(value) -> tuple[int, int, int, int]:
    """'#RRGGBB' / '#RRGGBBAA' / 'rgb(r,g,b)' / 'rgba(r,g,b,a)' → (r, g, b, 0..255)。"""
    if isinstance(value, (tuple, list)):
        if len(value) == 3:
            return int(value[0]), int(value[1]), int(value[2]), 255
        return tuple(int(v) for v in value[:4])
    s = str(value).strip()
    if s.startswith("#"):
        h = s[1:]
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        if len(h) == 6:
            return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 255
        if len(h) == 8:
            return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), int(h[6:8], 16)
    if s.startswith("rgb"):
        parts = s[s.index("(") + 1:s.rindex(")")].split(",")
        nums = [float(p) for p in parts]
        if len(nums) == 3:
            nums.append(1.0)
        a = nums[3]
        return int(nums[0]), int(nums[1]), int(nums[2]), int(round((a if a <= 1 else a / 255) * 255))
    return 255, 0, 255, 255


def lerp_color(c1, c2, t: float) -> tuple[int, int, int, int]:
    a, b = parse_color(c1), parse_color(c2)
    t = max(0.0, min(1.0, t))
    return tuple(int(round(x + (y - x) * t)) for x, y in zip(a, b, strict=True))


def _layer(w: float, h: float, pad: int = 0) -> Image.Image:
    return Image.new("RGBA", (max(1, int(round(w)) + 2 * pad), max(1, int(round(h))) + 2 * pad), (0, 0, 0, 0))


def _gradient(size: tuple[int, int], start: str, end: str, angle: int) -> Image.Image:
    """线性渐变。angle 用 CSS 语义(0 = 向上,顺时针);返回 RGB。"""
    W, H = size
    base = Image.linear_gradient("L")                     # 256×256,上黑下白(方向:自上而下)
    r0, g0, b0, _ = parse_color(start)
    r1, g1, b1, _ = parse_color(end)
    rot = (180 - angle) % 360
    if rot == 0:
        g = base.resize((W, H), Image.BILINEAR)
        lo, hi = 0.0, 1.0
    else:
        S = W + H                                          # 旋转后仍能盖住画布的边长
        g = base.resize((S, S), Image.BILINEAR).rotate(rot, resample=Image.BILINEAR)
        left, top = (S - W) // 2, (S - H) // 2
        g = g.crop((left, top, left + W, top + H))
        lo, hi = top / S, (top + H) / S                    # 裁出来的部分只占整段渐变的中间一段,拉开到 0~255
    span = max(1e-6, hi - lo)

    def lut(a, b):
        return [max(0, min(255, int(round(255 * (i / 255 - lo) / span * (b - a) / 255 + a)))) for i in range(256)]

    return Image.merge("RGB", (g.point(lut(r0, r1)), g.point(lut(g0, g1)), g.point(lut(b0, b1))))


class ThemeRenderer:
    def __init__(self, media=None, collector=None, fonts: FontManager | None = None) -> None:
        self.media = media
        self.collector = collector
        self.fonts = fonts or FontManager()
        self._bg_cache: dict[tuple, Image.Image] = {}
        self._fit_cache: dict[tuple, Image.Image] = {}
        self._anim_state: dict[tuple[str, str], tuple[str, float]] = {}   # (主题 id, 触发键) → (触发文本, 开始时间)
        self._handlers = {
            "text": self._w_text, "clock": self._w_clock, "sensor": self._w_sensor, "progress": self._w_progress,
            "ring": self._w_ring, "linechart": self._w_linechart, "cores": self._w_cores, "image": self._w_image,
            "shape": self._w_shape,
        }

    # ------------------------------------------------------------------ 对外
    def render(self, theme: Theme, sample: Sample | None = None, now: float | None = None,
               size: tuple[int, int] | None = None) -> Image.Image:
        """渲染一帧 RGB 图。size 给了且与主题尺寸不同时,先按主题尺寸画再整体缩放。"""
        now = time.time() if now is None else now
        sample = sample or Sample.sample()
        base = self._background(theme, now).convert("RGBA")
        for w in theme.widgets:
            if not w.visible:
                continue
            show_when = getattr(w, "show_when", "")
            if show_when:
                cond = sample.get_text(show_when) if show_when in sample.available else None
                if not cond:
                    continue
            opacity = w.opacity
            anim = getattr(w, "animate", None)
            if anim is not None and anim.trigger:
                fade = self._anim_opacity(theme, anim, sample, now)
                if fade <= 0.002:
                    continue
                opacity = max(0.0, min(1.0, opacity * fade))
            try:
                layer, dx, dy = self._handlers[w.type](w, sample, now)
            except Exception:
                log.exception("渲染控件 %s(%s)失败", w.type, w.id)
                continue
            if layer is not None:
                _paste(base, layer, w.x + dx, w.y + dy, w.rotation, opacity)
        out = base.convert("RGB")
        if size and (int(size[0]), int(size[1])) != out.size:
            out = out.resize((int(size[0]), int(size[1])), Image.LANCZOS)
        return out

    def render_jpeg(self, theme: Theme, sample: Sample | None = None, now: float | None = None, quality: int = 85,
                    max_kb: float | None = None, size: tuple[int, int] | None = None) -> bytes:
        from app.streaming.media import encode_jpeg

        img = self.render(theme, sample, now, size)
        return encode_jpeg(img, quality, max_kb)

    def render_thumb(self, theme: Theme, px: int = 192) -> bytes:
        """缩略图(JPEG):优先用真实传感器数据;采集器还没跑过就用示例数据。"""
        sample, now = self._live_sample()
        img = self.render(theme, sample, now)
        img = img.copy()
        img.thumbnail((px, px), Image.LANCZOS)
        import io

        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=85)
        return buf.getvalue()

    def change_key(self, theme: Theme, sample: Sample, now: float) -> tuple:
        """画面由什么决定:采样序号、秒数(有时钟控件)、动图当前帧、正在播放的控件动画。key 没变就不用重画。"""
        key = [sample.index]
        if any(w.type == "clock" and w.visible for w in theme.widgets):
            key.append(int(now))
        for media_id in self._animated_media(theme):
            asset = self.media.get(media_id) if self.media else None
            key.append(asset.frame_index(now) if asset else -1)
        # 控件动画:同一个触发键的多个控件共享一次动画;动画进行中每拍都要求重画
        anims: dict[str, float] = {}
        for w in theme.widgets:
            if not w.visible:
                continue
            anim = getattr(w, "animate", None)
            if anim is not None and anim.trigger:
                total = anim.fade_in + anim.hold + anim.fade_out
                anims[anim.trigger] = max(anims.get(anim.trigger, 0.0), total)
        for trigger, total in anims.items():
            value = sample.get_text(trigger) if trigger in sample.available else None
            state_key = (theme.id, trigger)
            if not value:
                self._anim_state.pop(state_key, None)
                key.append(("anim", trigger, None))
                continue
            st = self._anim_state.get(state_key)
            if st is None or st[0] != value:
                st = (value, now)
                self._anim_state[state_key] = st
            elapsed = max(0.0, now - st[1])
            if elapsed >= total:
                key.append(("anim", trigger, value, "done"))
            else:
                key.append(("anim", trigger, value, int(elapsed * 30)))
        return tuple(key)

    def _anim_opacity(self, theme: Theme, anim, sample: Sample, now: float) -> float:
        """文本传感器触发的一次性淡入 → 停留 → 淡出;返回当前可见度 0~1。"""
        trigger = anim.trigger
        value = sample.get_text(trigger) if trigger in sample.available else None
        state_key = (theme.id, trigger)
        if not value:
            self._anim_state.pop(state_key, None)
            return 0.0
        st = self._anim_state.get(state_key)
        if st is None or st[0] != value:
            st = (value, now)
            self._anim_state[state_key] = st
        elapsed = max(0.0, now - st[1])
        if anim.fade_in > 0 and elapsed < anim.fade_in:
            return elapsed / anim.fade_in
        elapsed -= anim.fade_in
        if elapsed < anim.hold:
            return 1.0
        elapsed -= anim.hold
        if anim.fade_out > 0 and elapsed < anim.fade_out:
            return 1.0 - elapsed / anim.fade_out
        return 0.0

    def _live_sample(self) -> tuple[Sample, float]:
        now = time.time()
        if self.collector is not None:
            snap = self.collector.snapshot()
            if snap.index > 0:
                return snap, now
        return Sample.sample(), now

    # ------------------------------------------------------------------ 背景
    def _background(self, theme: Theme, now: float) -> Image.Image:
        bg = theme.background
        size = (theme.width, theme.height)
        if bg.type == "color":
            key = ("color", size, bg.color)
        elif bg.type == "gradient":
            key = ("gradient", size, bg.gradient.start, bg.gradient.end, bg.gradient.angle)
        else:
            asset = self.media.get(bg.media_id) if (bg.media_id and self.media) else None
            if asset is None:
                key = ("color", size, "#000000")
            else:
                return self._fitted(asset, asset.frame_index(now), size, bg.fit, 0).convert("RGB")
        img = self._bg_cache.get(key)
        if img is None:
            if key[0] == "color":
                img = Image.new("RGB", size, parse_color(bg.color)[:3])
            else:
                img = _gradient(size, bg.gradient.start, bg.gradient.end, bg.gradient.angle)
            if len(self._bg_cache) > 32:
                self._bg_cache.clear()
            self._bg_cache[key] = img
        return img.copy()

    def _animated_media(self, theme: Theme) -> list[str]:
        ids = []
        bg = theme.background
        if bg.type == "image" and bg.media_id:
            ids.append(bg.media_id)
        for w in theme.widgets:
            if w.type == "image" and w.visible and w.media_id:
                ids.append(w.media_id)
        return ids

    def _fitted(self, asset, index: int, size: tuple[int, int], fit: str, radius: int) -> Image.Image:
        key = (asset.id, index, size, fit, radius)
        hit = self._fit_cache.get(key)
        if hit is not None:
            return hit
        im = fit_image(asset.frames[index], size, fit).convert("RGBA")
        if radius > 0:
            mask = Image.new("L", size, 0)
            ImageDraw.Draw(mask).rounded_rectangle([0, 0, size[0] - 1, size[1] - 1], min(radius, size[0] / 2, size[1] / 2), fill=255)
            im.putalpha(mask)
        if len(self._fit_cache) > 64:
            self._fit_cache.clear()
        self._fit_cache[key] = im
        return im

    # ------------------------------------------------------------------ 文字工具
    def _font(self, f: Font):
        return self.fonts.font(f.family, f.size, f.weight, f.italic)

    def _text(self, d: ImageDraw.ImageDraw, text: str, f: Font, color, align: str, valign: str, size,
              stroke_width: int = 0, stroke_color=None, line_spacing: float = 1.2, pad: int = 0) -> None:
        font = self._font(f)
        W, H = size
        ax = {"left": "l", "center": "m", "right": "r"}[align]
        ay = {"top": "a", "middle": "m", "bottom": "s"}[valign]
        x = {"left": 0, "center": W / 2, "right": W}[align] + pad
        y = {"top": 0, "middle": H / 2, "bottom": H}[valign] + pad
        spacing = max(0, int(round(font.size * (line_spacing - 1.0))))
        if "\n" in text:
            d.multiline_text((x, y), text, font=font, fill=parse_color(color), anchor=ax + ay, align=align,
                             spacing=spacing, stroke_width=stroke_width,
                             stroke_fill=parse_color(stroke_color) if stroke_width else None)
        else:
            d.text((x, y), text, font=font, fill=parse_color(color), anchor=ax + ay, stroke_width=stroke_width,
                   stroke_fill=parse_color(stroke_color) if stroke_width else None)

    def _with_shadow(self, w: float, h: float, shadow: bool, draw, pad: int = SHADOW_PAD):
        """draw(d, fill_override) 在以 (pad, pad) 为原点的坐标系里画内容。返回 (图层, x 偏移, y 偏移)。"""
        if not shadow:
            layer = _layer(w, h, pad)
            draw(ImageDraw.Draw(layer), None, pad)
            return layer, -pad, -pad
        sh = _layer(w, h, pad)
        draw(ImageDraw.Draw(sh), (0, 0, 0, 150), pad + 2)
        sh = sh.filter(ImageFilter.GaussianBlur(3))
        main = _layer(w, h, pad)
        draw(ImageDraw.Draw(main), None, pad)
        return Image.alpha_composite(sh, main), -pad, -pad

    def _placeholder(self, d: ImageDraw.ImageDraw, size, text: str, color=(255, 255, 255, 160)) -> None:
        W, H = size
        d.rectangle([0, 0, W - 1, H - 1], outline=(255, 255, 255, 90), width=1)
        self._text(d, text, Font(size=max(10, min(20, H // 4))), color, "center", "middle", size)

    # ------------------------------------------------------------------ 控件
    def _w_text(self, w: TextWidget, sample, now):
        def draw(d, fill, pad):
            self._text(d, w.text, w.font, fill or w.color, w.align, w.valign, (round(w.w), round(w.h)),
                       stroke_width=w.stroke_width,
                       stroke_color=w.stroke_color if w.stroke_width else None, line_spacing=w.line_spacing, pad=pad)
        return self._with_shadow(w.w, w.h, w.shadow, draw)

    def _w_clock(self, w: ClockWidget, sample, now):
        lt = time.localtime(now)
        time_text = time.strftime("%H:%M" if w.time_format == "HH:MM" else "%H:%M:%S", lt)
        date_text = _format_date(w.date_format, lt) if w.show_date else ""
        font, dfont = self._font(w.font), self._font(w.date_font)
        gap = max(2, int(font.size * 0.12))
        total = font.size + (gap + dfont.size if date_text else 0)
        top = (w.h - total) / 2
        x = {"left": 0, "center": w.w / 2, "right": w.w}[w.align]
        ax = {"left": "l", "center": "m", "right": "r"}[w.align]

        def draw(d, fill, pad):
            d.text((pad + x, pad + top), time_text, font=font, fill=fill or parse_color(w.color), anchor=ax + "a")
            if date_text:
                d.text((pad + x, pad + top + font.size + gap), date_text, font=dfont,
                       fill=fill or parse_color(w.date_color or w.color), anchor=ax + "a")
        return self._with_shadow(w.w, w.h, w.shadow, draw)

    def _w_sensor(self, w: SensorWidget, sample, now):
        if w.key in TEXT_SENSORS:
            # 文本传感器(插件提供的字符串):直接显示文本,不走数值格式化
            text = sample.get_text(w.key) if w.key in sample.available else None
            if not text:
                text = "--"
        else:
            defn = SENSORS.get(w.key)
            value = sample.get(w.key) if w.key in sample.available else None
            if defn is None or value is None or w.key == "cpu.cores":
                text = "--"
            else:
                text = format_sensor(defn, value, w.unit, w.decimals)
        font, lfont = self._font(w.font), self._font(w.label_font)
        label = w.label
        gap = 4
        total = font.size + (gap + lfont.size if label else 0)
        top = (w.h - total) / 2
        x = {"left": 0, "center": w.w / 2, "right": w.w}[w.align]
        ax = {"left": "l", "center": "m", "right": "r"}[w.align]

        def draw(d, fill, pad):
            if label:
                d.text((pad + x, pad + top), label, font=lfont, fill=fill or parse_color(w.label_color), anchor=ax + "a")
            d.text((pad + x, pad + top + (gap + lfont.size if label else 0)), text, font=font,
                   fill=fill or parse_color(w.color), anchor=ax + "a")
        return self._with_shadow(w.w, w.h, w.shadow, draw)

    def _w_progress(self, w: ProgressWidget, sample, now):
        W, H = max(1, round(w.w)), max(1, round(w.h))
        layer = _layer(W, H)
        d = ImageDraw.Draw(layer)
        defn = SENSORS.get(w.key)
        value = sample.get(w.key) if w.key in sample.available else None
        r = ratio(defn, value) if defn and value is not None else 0.0
        radius = min(w.radius, W / 2, H / 2)
        fg, bg = parse_color(w.fg), parse_color(w.bg)
        d.rounded_rectangle([0, 0, W - 1, H - 1], radius, fill=bg)
        if r > 0:
            if w.orientation == "horizontal":
                fw = max(min(W, 2 * radius + 1), r * W)
                d.rounded_rectangle([0, 0, fw - 1, H - 1], radius, fill=fg)
            else:
                fh = max(min(H, 2 * radius + 1), r * H)
                d.rounded_rectangle([0, H - fh, W - 1, H - 1], radius, fill=fg)
        if w.show_value and defn is not None:
            text = format_sensor(defn, value, None, None)
            self._text(d, text, w.value_font, w.value_color, "center", "middle", (W, H))
        return layer, 0, 0

    def _w_ring(self, w: RingWidget, sample, now):
        W, H = max(1, round(w.w)), max(1, round(w.h))
        layer = _layer(W, H)
        d = ImageDraw.Draw(layer)
        defn = SENSORS.get(w.key)
        value = sample.get(w.key) if w.key in sample.available else None
        r = ratio(defn, value) if defn and value is not None else 0.0
        t = max(1, min(w.thickness, W / 2, H / 2))
        bbox = [t / 2, t / 2, W - t / 2, H - t / 2]
        fg, bg = parse_color(w.fg), parse_color(w.bg)
        if bg[3] > 0:
            d.arc(bbox, w.start_angle, w.start_angle + w.sweep, fill=bg, width=t)
        if r > 0 and fg[3] > 0:
            d.arc(bbox, w.start_angle, w.start_angle + w.sweep * r, fill=fg, width=t)
        if w.show_value and defn is not None:
            text = format_sensor(defn, value, None, None)
            font, lfont = self._font(w.value_font), self._font(w.label_font)
            label = w.label
            gap = 2
            total = font.size + (gap + lfont.size if label else 0)
            top = (H - total) / 2
            if label:
                d.text((W / 2, top), label, font=lfont, fill=parse_color(w.label_color), anchor="ma")
            d.text((W / 2, top + (gap + lfont.size if label else 0)), text, font=font, fill=parse_color(w.color), anchor="ma")
        return layer, 0, 0

    def _w_linechart(self, w: LineChartWidget, sample, now):
        W, H = max(1, round(w.w)), max(1, round(w.h))
        layer = _layer(W, H)
        d = ImageDraw.Draw(layer)
        bg = parse_color(w.bg)
        if bg[3] > 0:
            d.rectangle([0, 0, W - 1, H - 1], fill=bg)
        series = []
        if self.collector is not None:
            for k in w.keys:
                if k in SENSORS and k != "cpu.cores" and self.collector.available(k):
                    series.append((k, self.collector.history(k, w.window, now)))
        if not series:
            self._placeholder(d, (W, H), "--")
            return layer, 0, 0
        if w.y_min is not None and w.y_max is not None and w.y_max > w.y_min:
            lo, hi = float(w.y_min), float(w.y_max)
        else:
            vals = [v for _, h in series for _, v in h]
            lo, hi = (min(vals), max(vals)) if vals else (0.0, 100.0)
            pad = (hi - lo) * 0.15 or 1.0
            lo, hi = lo - pad, hi + pad
            if all(SENSORS[k].percent for k, _ in series):
                lo, hi = max(0.0, lo), min(100.0, hi)
                if hi - lo < 10:
                    lo, hi = 0.0, 100.0
        span = max(1e-6, hi - lo)
        x0 = now - w.window

        def pts(hist):
            return [((t - x0) / w.window * W, H - (v - lo) / span * H) for t, v in hist if t >= x0]

        if w.grid:
            for i in range(1, 4):
                y = H * i / 4
                d.line([(0, y), (W - 1, y)], fill=(255, 255, 255, 36), width=1)
        if w.fill:
            p = pts(series[0][1])
            if len(p) >= 2:
                c = parse_color(w.colors[0] if w.colors else "#4CC2FF")
                d.polygon(p + [(p[-1][0], H), (p[0][0], H)], fill=(c[0], c[1], c[2], max(20, c[3] // 4)))
        for i, (_key, hist) in enumerate(series):
            p = pts(hist)
            color = parse_color(w.colors[i % len(w.colors)] if w.colors else "#4CC2FF")
            if len(p) >= 2:
                d.line(p, fill=color, width=w.line_width, joint="curve")
            elif len(p) == 1:
                d.ellipse([p[0][0] - 2, p[0][1] - 2, p[0][0] + 2, p[0][1] + 2], fill=color)
        return layer, 0, 0

    def _w_cores(self, w: CoresWidget, sample, now):
        W, H = max(1, round(w.w)), max(1, round(w.h))
        layer = _layer(W, H)
        d = ImageDraw.Draw(layer)
        cores = sample.lists.get("cpu.cores") or []
        n = len(cores)
        if n == 0:
            self._placeholder(d, (W, H), "--")
            return layer, 0, 0
        cols = max(1, min(w.columns or math.ceil(math.sqrt(n)), n))
        rows = math.ceil(n / cols)
        label_h = 12 if w.show_labels else 0
        gap = w.gap
        cw = (W - gap * (cols - 1)) / cols
        ch = (H - gap * (rows - 1) - label_h * rows) / rows
        bg = parse_color(w.bg)
        for i, v in enumerate(cores):
            r_, c_ = divmod(i, cols)
            x0 = c_ * (cw + gap)
            y0 = r_ * (ch + gap + label_h)
            rad = max(0, min(3, cw / 2, ch / 2))
            if bg[3] > 0:
                d.rounded_rectangle([x0, y0, x0 + cw - 1, y0 + ch - 1], rad, fill=bg)
            frac = max(0.0, min(1.0, v / 100.0))
            if frac > 0:
                fh = max(1.0, ch * frac)
                d.rounded_rectangle([x0, y0 + ch - fh, x0 + cw - 1, y0 + ch - 1], rad, fill=lerp_color(w.low_color, w.high_color, frac))
            if w.show_labels:
                d.text((x0 + cw / 2, y0 + ch + 1), str(i), font=self._font(Font(size=10)), fill=(255, 255, 255, 170), anchor="ma")
        return layer, 0, 0

    def _w_image(self, w: ImageWidget, sample, now):
        W, H = max(1, round(w.w)), max(1, round(w.h))
        asset = self.media.get(w.media_id) if (w.media_id and self.media) else None
        if asset is None or not asset.frames:
            layer = _layer(W, H)
            self._placeholder(ImageDraw.Draw(layer), (W, H), "无图片")
            return layer, 0, 0
        return self._fitted(asset, asset.frame_index(now), (W, H), w.fit, w.radius), 0, 0

    def _w_shape(self, w: ShapeWidget, sample, now):
        W, H = max(1, round(w.w)), max(1, round(w.h))
        layer = _layer(W, H)
        d = ImageDraw.Draw(layer)
        fill = parse_color(w.fill)
        stroke = parse_color(w.stroke_color)
        sw = w.stroke_width if stroke[3] > 0 else 0
        inset = sw / 2
        box = [inset, inset, W - 1 - inset, H - 1 - inset]
        if w.shape == "line":
            d.rectangle([0, 0, W - 1, H - 1], fill=fill)
        elif w.shape == "circle":
            d.ellipse(box, fill=fill if fill[3] > 0 else None, outline=stroke if sw else None, width=max(1, sw))
        else:
            radius = 0 if w.shape == "rect" else min(w.radius, W / 2, H / 2)
            d.rounded_rectangle(box, radius, fill=fill if fill[3] > 0 else None, outline=stroke if sw else None,
                                width=max(1, sw))
        return layer, 0, 0


def _paste(base: Image.Image, layer: Image.Image, x: float, y: float, rotation: float, opacity: float) -> None:
    """把图层合成到画布:先绕中心旋转(顺时针为正),再按透明度合成;超出画布的部分裁掉。"""
    if rotation % 360:
        cx, cy = x + layer.width / 2, y + layer.height / 2
        layer = layer.rotate(-rotation, resample=Image.BICUBIC, expand=True)
        x, y = cx - layer.width / 2, cy - layer.height / 2
    if opacity < 1:
        alpha = layer.getchannel("A").point(lambda a: int(a * opacity))
        layer.putalpha(alpha)
    x, y = int(round(x)), int(round(y))
    bw, bh = base.size
    lw, lh = layer.size
    left, top = max(0, x), max(0, y)
    right, bottom = min(bw, x + lw), min(bh, y + lh)
    if right <= left or bottom <= top:
        return
    if (left, top, right, bottom) != (x, y, x + lw, y + lh):
        layer = layer.crop((left - x, top - y, right - x, bottom - y))
    base.alpha_composite(layer, dest=(left, top))


def _format_date(fmt: str, lt: time.struct_time) -> str:
    if fmt == "MM-DD":
        return time.strftime("%m-%d", lt)
    if fmt == "YYYY-MM-DD":
        return time.strftime("%Y-%m-%d", lt)
    base = f"{lt.tm_mon}月{lt.tm_mday}日"
    if fmt == "M月D日 周X":
        return f"{base} 周{WEEKDAYS[lt.tm_wday]}"
    return base

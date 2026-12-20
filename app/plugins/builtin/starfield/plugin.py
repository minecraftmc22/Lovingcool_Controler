"""示例插件:星空画面。在「设备控制 → 插件画面」里选择「星空」即可推到屏幕上。

演示插件 API 的 api.add_scene(...):render(ctx) 返回一张 PIL Image(ctx.size 大小的 RGB 图)。
"""
from __future__ import annotations

import math
import random

from PIL import Image, ImageDraw

_rng = random.Random(20261220)
# (归一化 x, 归一化 y, 大小, 漂移速度, 闪烁相位, 颜色)
_STARS = []
_PALETTE = [(255, 255, 255), (200, 225, 255), (255, 240, 200), (170, 200, 255)]
for _ in range(160):
    _STARS.append((
        _rng.random(),
        _rng.random(),
        _rng.uniform(0.6, 1.9),
        _rng.uniform(0.002, 0.012),
        _rng.uniform(0.0, math.tau),
        _PALETTE[_rng.randrange(len(_PALETTE))],
    ))


def render(ctx):
    w, h = ctx.size
    img = Image.new("RGB", (w, h), (4, 7, 20))
    d = ImageDraw.Draw(img)
    t = ctx.now
    scale = h / 480.0
    for x0, y0, size, speed, phase, color in _STARS:
        x = ((x0 + t * speed) % 1.0) * w
        y = ((y0 + t * speed * 0.35) % 1.0) * h
        twinkle = 0.62 + 0.38 * math.sin(t * 1.7 + phase)
        r = max(1.0, size * scale)
        c = (int(color[0] * twinkle), int(color[1] * twinkle), int(color[2] * twinkle))
        d.ellipse((x - r, y - r, x + r, y + r), fill=c)
    return img


def setup(api):
    api.add_scene("starfield", "星空", render, description="缓慢移动、闪烁的星空", fps=15)

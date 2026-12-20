"""帧源:按节拍产出要推给屏幕的 JPEG。推流线程(streamer.StreamWorker)只认这个接口。"""
from __future__ import annotations

import math
import time


class FrameSource:
    kind: str = "static"          # stream.stats.kind
    label: str = ""               # 显示用:在推什么
    fps: float = 5.0              # 目标帧率(节拍)

    def start(self) -> None:
        pass

    def next_frame(self, now: float) -> bytes | None:
        """返回这一拍要发的 JPEG;返回 None 表示沿用上一帧(画面没变)。"""
        raise NotImplementedError

    def stop(self) -> None:
        pass


class StillFrames(FrameSource):
    """预先编码好的 JPEG 帧序列。

    hold=None  → 动画:每拍发下一帧,循环。
    hold=[…]   → 每项按 hold[i] 秒停留(期间按 fps 重发同一帧),全部结束后循环;inf 表示永远停在这张。
                 单张静态图片就是 [inf];多张图片轮播就是各自的间隔;GIF 用 hold=None。
    """

    def __init__(self, frames: list[bytes], fps: float, label: str, kind: str = "images",
                 hold: list[float] | None = None) -> None:
        if not frames:
            raise ValueError("没有可推送的帧")
        self.frames = frames
        self.fps = float(fps)
        self.label = label
        self.kind = kind
        self.hold = hold
        self._t0 = 0.0
        # 一轮的总时长;有一项永远停留(inf)时为 inf
        if hold is None:
            self._cycle = 0.0
        else:
            self._cycle = math.inf if any(math.isinf(h) for h in hold) else float(sum(hold))

    def start(self) -> None:
        self._t0 = time.monotonic()

    def next_frame(self, now: float) -> bytes | None:
        if self.hold is None:
            idx = int((now - self._t0) * self.fps) % len(self.frames)
            return self.frames[idx]
        if math.isinf(self._cycle):
            # 有一项永远停留:算出 elapsed 落在哪一段,之后不再前进
            elapsed = now - self._t0
            acc = 0.0
            for i, h in enumerate(self.hold):
                if elapsed < acc + h or math.isinf(h):
                    return self.frames[i]
                acc += h
            return self.frames[-1]
        elapsed = (now - self._t0) % self._cycle
        acc = 0.0
        for i, h in enumerate(self.hold):
            if elapsed < acc + h:
                return self.frames[i]
            acc += h
        return self.frames[-1]


def from_prepared(items, interval: float, fps: float) -> StillFrames:
    """把编码好的素材排成播放列表:
    单张静态图 → 按 fps 一直重发;多张图 → 每张停留 interval 秒轮播;动图 → 按自身每帧时长播放。"""
    frames: list[bytes] = []
    hold: list[float] = []
    min_dur: float | None = None
    animated = 0
    for it in items:
        if it.is_animated:
            animated += 1
            frames.extend(it.frames)
            hold.extend(it.durations)
            m = min(it.durations) or 0.04
            min_dur = m if min_dur is None else min(min_dur, m)
        else:
            frames.append(it.frames[0])
            hold.append(interval)
    n_static = sum(1 for it in items if not it.is_animated)
    if len(items) == 1 and not animated:
        return StillFrames(frames, fps, f"图片 {items[0].name}", "image", [math.inf])
    if animated and n_static == 0:
        # 节拍至少要跟上动图最短的帧,否则短帧会被跳过
        fps = max(fps, min(60.0, 1.0 / max(min_dur or 0.04, 1 / 60)))
        label = f"GIF {items[0].name}" if len(items) == 1 else f"动图 {animated} 个"
        return StillFrames(frames, fps, label, "gif", hold)
    return StillFrames(frames, fps, f"图片轮播 {len(items)} 张", "slideshow", hold)


class ThemeSource(FrameSource):
    """主题画面:每拍取传感器快照交给渲染器;画面没变化就沿用上一帧(返回 None)。

    size 给了且与主题尺寸不同时,整体缩放到 size(主题与屏幕分辨率不一致的情况)。
    """

    kind = "theme"

    def __init__(self, theme, renderer, collector, fps: float = 10.0, size: tuple[int, int] | None = None) -> None:
        self.theme = theme
        self.renderer = renderer
        self.collector = collector
        self.fps = float(fps)
        self.size = size
        self.label = theme.name
        self._last_key = None
        self._last_jpeg: bytes | None = None

    def start(self) -> None:
        self._last_key = None
        self._last_jpeg = None

    def next_frame(self, now: float) -> bytes | None:
        wall = time.time()          # 画面里的时钟 / 动画用墙上时间;传入的 now(单调时钟)只用于推流节拍
        snap = self.collector.snapshot()
        key = self.renderer.change_key(self.theme, snap, wall)
        if key == self._last_key and self._last_jpeg is not None:
            return None
        self._last_key = key
        self._last_jpeg = self.renderer.render_jpeg(self.theme, snap, wall, 85, None, self.size)
        return self._last_jpeg


class PluginSceneSource(FrameSource):
    """插件画面源:每拍调用插件的 render(ctx),拿到 PIL.Image 或 JPEG 字节后推给屏幕。"""

    kind = "plugin"

    def __init__(self, scene, collector, size: tuple[int, int], fps: float | None = None, quality: int = 85) -> None:
        self.scene = scene
        self.collector = collector
        self.size = (int(size[0]), int(size[1]))
        self.fps = float(fps or scene.fps or 10.0)
        self.quality = int(quality)
        self.label = f"插件:{scene.name}"

    def next_frame(self, now: float) -> bytes | None:
        from app.plugins.api import SceneContext
        from app.streaming.media import encode_jpeg

        ctx = SceneContext(size=self.size, now=time.time(), sample=self.collector.snapshot(),
                           plugin_id=self.scene.plugin_id)
        out = self.scene.render(ctx)
        if out is None:
            return None
        if isinstance(out, (bytes, bytearray)):
            return bytes(out)
        if hasattr(out, "convert") and hasattr(out, "size"):        # PIL.Image
            img = out.convert("RGB") if getattr(out, "mode", "RGB") != "RGB" else out
            if img.size != self.size:
                img = img.resize(self.size)
            return encode_jpeg(img, self.quality, None)
        raise TypeError(f"插件画面 {self.scene.id} 返回了不支持的类型:{type(out).__name__}(需要 PIL.Image 或 bytes)")

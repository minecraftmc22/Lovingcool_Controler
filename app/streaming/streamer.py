"""推流线程:按目标帧率把帧源产出的 JPEG 写给屏幕。

节拍算法沿用参考实现的 _stream():同时最多 1 帧在途、不追帧(串口跟不上时实际帧率自然降下来),
写线程一出错就停。结束时只做官方的 stop(停保活 → 等写完 → FF D9 FF D9),绝不发 restart。
"""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass

from app.core.device import Device
from app.streaming.sources import FrameSource

log = logging.getLogger(__name__)


@dataclass
class StreamStats:
    kind: str = ""
    label: str = ""
    target_fps: float = 0.0
    frames: int = 0
    fps: float = 0.0            # 最近一秒的实际帧率
    kbps: float = 0.0           # 最近一秒的 KB/s
    write_ms: float = 0.0       # 最近一次 WriteFile 耗时
    elapsed: float = 0.0
    active: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


class StreamWorker(threading.Thread):
    def __init__(self, dev: Device, source: FrameSource,
                 on_stats: Callable[[StreamStats], None] | None = None,
                 on_error: Callable[[Exception], None] | None = None,
                 on_done: Callable[[StreamStats], None] | None = None,
                 on_frame: Callable[[bytes], None] | None = None) -> None:
        super().__init__(name="llk-stream", daemon=True)
        self.dev = dev
        self.source = source
        self.stats = StreamStats(kind=source.kind, label=source.label, target_fps=float(source.fps), active=True)
        self._on_stats = on_stats
        self._on_error = on_error
        self._on_done = on_done
        self._on_frame = on_frame
        self._stop = threading.Event()
        self._t0 = 0.0

    @property
    def stopped(self) -> bool:
        return self._stop.is_set()

    def stop(self, timeout: float = 6.0) -> None:
        self._stop.set()
        if self.is_alive() and threading.current_thread() is not self:
            self.join(timeout)

    def run(self) -> None:
        dev, source = self.dev, self.source
        period = 1.0 / max(0.001, float(source.fps))
        self._t0 = next_t = time.monotonic()
        sent = 0
        win_t0, win_frames, win_bytes = self._t0, 0, 0
        last_jpeg: bytes | None = None
        error: Exception | None = None
        try:
            source.start()
            dev.start_live()
            while not self._stop.is_set():
                jpeg = source.next_frame(time.monotonic())
                if jpeg is None:
                    jpeg = last_jpeg
                if jpeg:
                    dev.flush()                       # 上一帧写完再排队下一帧,不积压
                    if dev.tx_error:
                        raise dev.tx_error
                    dev.push_jpeg(jpeg)
                    if self._on_frame:
                        try:
                            self._on_frame(jpeg)      # 实时画面镜像:把刚推给屏幕的这一帧留给预览
                        except Exception:
                            log.debug("on_frame 回调出错", exc_info=True)
                    last_jpeg = jpeg
                    sent += 1
                    self.stats.frames = sent
                    win_frames += 1
                    win_bytes += len(jpeg)
                next_t += period
                pause = next_t - time.monotonic()
                if pause > 0:
                    self._stop.wait(pause)
                else:
                    next_t = time.monotonic()        # 跟不上目标帧率:顺延,不追帧
                now = time.monotonic()
                if now - win_t0 >= 1.0:
                    span = now - win_t0
                    st = self.stats
                    st.frames = sent
                    st.fps = win_frames / span
                    st.kbps = win_bytes / span / 1024
                    st.write_ms = dev.port.write_secs * 1000
                    st.elapsed = now - self._t0
                    win_t0, win_frames, win_bytes = now, 0, 0
                    if self._on_stats:
                        self._on_stats(st)
        except Exception as e:                       # OSError / TimeoutError / 渲染错误
            error = e
            log.warning("推流中断: %s", e)
        finally:
            self.stats.frames = sent
            self.stats.elapsed = time.monotonic() - self._t0
            self.stats.active = False
            try:
                dev.stop_live()
            except Exception as e:                    # 关口 / 结束标记失败:设备多半已经拔掉
                log.warning("停止推流时出错: %s", e)
            try:
                source.stop()
            except Exception:
                log.exception("帧源清理失败")
            if error is not None and self._on_error:
                self._on_error(error)
            if self._on_done:
                self._on_done(self.stats)

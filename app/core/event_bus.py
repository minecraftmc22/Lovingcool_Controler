"""事件总线:把后台线程里的状态变化安全地送到 asyncio(SSE)订阅者。

publish() 可以从任意线程调用;在事件循环线程外调用时经 call_soon_threadsafe 转交。
每个订阅者一个有界队列,满了就丢弃这条事件(宁可少一条状态,也不阻塞串口线程)。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

log = logging.getLogger(__name__)


class EventBus:
    def __init__(self, maxsize: int = 256) -> None:
        self._subs: set[asyncio.Queue] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._maxsize = maxsize

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        """在 lifespan 启动时绑定事件循环;之后 publish 才能跨线程投递。"""
        self._loop = loop

    @property
    def loop(self) -> asyncio.AbstractEventLoop | None:
        return self._loop

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=self._maxsize)
        self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subs.discard(q)

    def publish(self, event: str, data: Any = None) -> None:
        """线程安全。event 是 SSE 的事件名,data 会被 JSON 序列化。"""
        loop = self._loop
        if loop is None or not self._subs:
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            self._offer((event, data))
        else:
            try:
                loop.call_soon_threadsafe(self._offer, (event, data))
            except RuntimeError:
                pass  # 事件循环已经关闭(进程退出中)

    def _offer(self, item: tuple[str, Any]) -> None:
        for q in list(self._subs):
            try:
                q.put_nowait(item)
            except asyncio.QueueFull:
                log.debug("SSE 订阅者太慢,丢弃事件 %s", item[0])

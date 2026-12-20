"""SSE:把设备 / 推流状态变化推给浏览器。"""
from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from app.core.device_manager import DeviceManager
from app.core.event_bus import EventBus
from app.deps import get_bus, get_manager, get_plugins

router = APIRouter(prefix="/api", tags=["events"])

KEEPALIVE = 15.0


def _sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


@router.get("/events")
async def events(request: Request, bus: EventBus = Depends(get_bus), manager: DeviceManager = Depends(get_manager),
                 plugins=Depends(get_plugins)):
    q = bus.subscribe()

    async def gen():
        try:
            # 先把当前状态发一遍,页面不用再各自拉一次
            yield _sse("devices", {"items": manager.list_devices(), "activePort": manager.active_port()})
            yield _sse("device", manager.snapshot())
            yield _sse("plugins", {**plugins.snapshot(), "scenes": plugins.scenes()})
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event, data = await asyncio.wait_for(q.get(), timeout=KEEPALIVE)
                except TimeoutError:
                    yield ": keepalive\n\n"
                    continue
                yield _sse(event, data)
        finally:
            bus.unsubscribe(q)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


async def stream_ticker(manager: DeviceManager, bus: EventBus, interval: float = 1.0) -> None:
    """推流期间每秒推一次统计(实际帧率 / KB/s / 已发帧数)。"""
    while True:
        await asyncio.sleep(interval)
        if manager.streaming:
            bus.publish("stream", manager.stream_stats())

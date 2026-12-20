"""推流:把图片 / GIF / 测试动画推到屏幕上。"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from app.config import PROFILE_INFO, Profile
from app.core.device_manager import DeviceManager, DeviceManagerError
from app.deps import get_manager, get_store
from app.storage.settings_store import SettingsStore
from app.streaming.media import MediaError, demo_jpegs, prepare_images
from app.streaming.sources import StillFrames, from_prepared

router = APIRouter(prefix="/api", tags=["stream"])


async def _call(fn, *args):
    try:
        return await asyncio.to_thread(fn, *args)
    except DeviceManagerError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None


def _device_size(manager: DeviceManager) -> tuple[int, int]:
    size = manager.snapshot().get("size")
    if not size:
        raise HTTPException(status_code=409, detail="设备未连接。")
    return int(size[0]), int(size[1])


def _limits(store: SettingsStore, profile: Profile | None) -> tuple[int, float]:
    s = store.settings
    return s.jpeg_quality, float(PROFILE_INFO[(profile or s.profile).value]["max_kb"])


@router.post("/stream/images")
async def stream_images(
    files: list[UploadFile] = File(...),
    fps: float = Form(..., ge=1, le=60),
    interval: float = Form(..., ge=1, le=120),
    fit: str = Form("cover"),
    profile: Profile | None = Form(None),
    manager: DeviceManager = Depends(get_manager),
    store: SettingsStore = Depends(get_store),
):
    """上传图片 / GIF(可多张)并立即开始显示。"""
    size = _device_size(manager)
    uploads = []
    for f in files:
        uploads.append((await f.read(), f.filename or "image"))

    def build() -> StillFrames:
        quality, max_kb = _limits(store, profile)
        try:
            prepared = prepare_images(uploads, size, fit, quality, max_kb)
        except MediaError as e:
            raise HTTPException(status_code=422, detail=str(e)) from None
        return from_prepared(prepared, interval=interval, fps=fps)

    source = await asyncio.to_thread(build)
    await _call(manager.start_stream, source)
    return manager.snapshot()


class DemoRequest(BaseModel):
    fps: float = Field(default=30, ge=1, le=60)
    profile: Profile | None = None


@router.post("/stream/demo")
async def stream_demo(body: DemoRequest, manager: DeviceManager = Depends(get_manager),
                      store: SettingsStore = Depends(get_store)):
    size = _device_size(manager)
    quality, max_kb = _limits(store, body.profile)
    frames = await asyncio.to_thread(demo_jpegs, size, quality, max_kb)
    source = StillFrames(frames, body.fps, "测试动画", kind="demo")
    await _call(manager.start_stream, source)
    return manager.snapshot()


@router.post("/stream/stop")
async def stop_stream(manager: DeviceManager = Depends(get_manager)):
    await _call(manager.stop_stream)
    return manager.snapshot()


@router.get("/stream")
def stream_info(manager: DeviceManager = Depends(get_manager)):
    return manager.stream_stats()

"""设备:枚举、连接、背光、重启、恢复。"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field

from app.core.device_manager import DeviceManager, DeviceManagerError
from app.deps import get_manager, get_renderer, get_themes
from app.standby import STANDBY_MAX_BYTES, StandbyError, build_file_mjpeg, build_theme_mjpeg

router = APIRouter(prefix="/api", tags=["devices"])


async def _call(fn, *args):
    try:
        return await asyncio.to_thread(fn, *args)
    except DeviceManagerError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None


@router.get("/devices")
def list_devices(manager: DeviceManager = Depends(get_manager)):
    return {"items": manager.list_devices(), "activePort": manager.active_port()}


@router.post("/devices/{port}/connect")
async def connect(port: str, manager: DeviceManager = Depends(get_manager)):
    await _call(manager.connect, port)
    return manager.snapshot()


@router.post("/devices/disconnect")
async def disconnect(manager: DeviceManager = Depends(get_manager)):
    await _call(manager.disconnect)
    return manager.snapshot()


@router.get("/device")
def device(manager: DeviceManager = Depends(get_manager)):
    return manager.snapshot()


class LightRequest(BaseModel):
    value: int = Field(ge=0, le=100)


@router.post("/device/light")
async def set_light(body: LightRequest, manager: DeviceManager = Depends(get_manager)):
    await _call(manager.set_light, body.value)
    return {"value": body.value, "device": manager.snapshot()}


@router.post("/device/info")
async def refresh_info(manager: DeviceManager = Depends(get_manager)):
    await _call(manager.refresh_info)
    return manager.snapshot()


@router.post("/device/restart")
async def restart(manager: DeviceManager = Depends(get_manager)):
    """后台任务:进度通过 SSE 的 device 事件推送。"""
    await _call(manager.restart)
    return {"accepted": True, "device": manager.snapshot()}


class RecoverRequest(BaseModel):
    port: str | None = None


@router.post("/device/recover")
async def recover(body: RecoverRequest | None = None, manager: DeviceManager = Depends(get_manager)):
    try:
        await asyncio.to_thread(manager.recover, body.port if body else None)
    except DeviceManagerError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    return {"accepted": True, "device": manager.snapshot()}


def _custom_device_size(manager: DeviceManager) -> tuple[int, int]:
    snap = manager.snapshot()
    if snap.get("state") != "connected":
        raise HTTPException(status_code=409, detail="设备未连接。")
    if not snap.get("custom_firmware"):
        raise HTTPException(status_code=409, detail="当前屏幕不是 Lovingcool_Controler 自定义固件,不支持设置默认画面。")
    size = snap.get("size") or [480, 480]
    return int(size[0]), int(size[1])


class DefaultThemeRequest(BaseModel):
    theme_id: str


@router.post("/device/default-theme/theme")
async def set_default_theme(body: DefaultThemeRequest, manager: DeviceManager = Depends(get_manager),
                            themes=Depends(get_themes), renderer=Depends(get_renderer)):
    size = _custom_device_size(manager)
    try:
        theme = themes.get(body.theme_id)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"主题不存在:{body.theme_id}") from None
    try:
        data, frames = await asyncio.to_thread(build_theme_mjpeg, renderer, theme, size, STANDBY_MAX_BYTES)
    except StandbyError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    snap = await _call(manager.upload_default_video, data)
    return {"bytes": len(data), "frames": frames, "device": snap}


@router.post("/device/default-theme/file")
async def set_default_theme_file(file: UploadFile = File(...), manager: DeviceManager = Depends(get_manager)):
    size = _custom_device_size(manager)
    raw = await file.read(20 * 1024 * 1024 + 1)
    if len(raw) > 20 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="文件超过 20 MB 上限。")
    try:
        data, frames = await asyncio.to_thread(build_file_mjpeg, raw, file.filename or "", size, STANDBY_MAX_BYTES)
    except StandbyError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    snap = await _call(manager.upload_default_video, data)
    return {"bytes": len(data), "frames": frames, "device": snap}

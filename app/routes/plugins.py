"""插件与在线插件市场。"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field

from app.core.device_manager import DeviceManager, DeviceManagerError
from app.deps import get_collector, get_manager, get_plugins, get_store
from app.fetch_url import FetchError
from app.plugins import PluginError, PluginManager
from app.storage.settings_store import SettingsStore
from app.streaming.sources import PluginSceneSource

router = APIRouter(prefix="/api", tags=["plugins"])

MAX_PLUGIN_ZIP = 8 * 1024 * 1024


async def _call(fn, *args):
    try:
        return await asyncio.to_thread(fn, *args)
    except (PluginError, FetchError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    except DeviceManagerError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None


@router.get("/plugins")
def list_plugins(plugins: PluginManager = Depends(get_plugins), store: SettingsStore = Depends(get_store)):
    snap = plugins.snapshot()
    return {**snap, "scenes": plugins.scenes(), "indexUrl": store.settings.plugin_index_url}


@router.post("/plugins/reload")
async def reload_plugins(plugins: PluginManager = Depends(get_plugins)):
    await asyncio.to_thread(plugins.reload_all)
    snap = plugins.snapshot()
    return {**snap, "scenes": plugins.scenes()}


@router.post("/plugins/{plugin_id}/enable")
async def enable_plugin(plugin_id: str, plugins: PluginManager = Depends(get_plugins)):
    rec = await _call(plugins.enable, plugin_id)
    return {"plugin": rec, "scenes": plugins.scenes()}


@router.post("/plugins/{plugin_id}/disable")
async def disable_plugin(plugin_id: str, plugins: PluginManager = Depends(get_plugins)):
    rec = await _call(plugins.disable, plugin_id)
    return {"plugin": rec, "scenes": plugins.scenes()}


@router.post("/plugins/{plugin_id}/reload")
async def reload_plugin(plugin_id: str, plugins: PluginManager = Depends(get_plugins)):
    rec = await _call(plugins.reload, plugin_id)
    return {"plugin": rec, "scenes": plugins.scenes()}


@router.delete("/plugins/{plugin_id}")
async def uninstall_plugin(plugin_id: str, plugins: PluginManager = Depends(get_plugins)):
    await _call(plugins.uninstall, plugin_id)
    return {"ok": True, "scenes": plugins.scenes()}


@router.post("/plugins/install", status_code=201)
async def install_plugin_zip(file: UploadFile = File(...), plugins: PluginManager = Depends(get_plugins)):
    data = await file.read(MAX_PLUGIN_ZIP + 1)
    if len(data) > MAX_PLUGIN_ZIP:
        raise HTTPException(status_code=413, detail="插件包超过 8 MB 上限。")
    rec = await _call(plugins.install_zip, data)
    return {"plugin": rec, "scenes": plugins.scenes()}


@router.get("/plugins/marketplace")
async def plugin_marketplace(url: str | None = Query(default=None), plugins: PluginManager = Depends(get_plugins)):
    try:
        return await asyncio.to_thread(plugins.marketplace, url)
    except (FetchError, PluginError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


class MarketInstallRequest(BaseModel):
    id: str
    url: str | None = None


@router.post("/plugins/marketplace/install")
async def plugin_marketplace_install(body: MarketInstallRequest, plugins: PluginManager = Depends(get_plugins)):
    rec = await _call(plugins.install_from_market, body.id, body.url)
    return {"plugin": rec, "scenes": plugins.scenes()}


class PluginStreamRequest(BaseModel):
    plugin_id: str
    scene_id: str
    fps: int | None = Field(default=None, ge=1, le=30)


@router.post("/stream/plugin")
async def stream_plugin(body: PluginStreamRequest, manager: DeviceManager = Depends(get_manager),
                        plugins: PluginManager = Depends(get_plugins), collector=Depends(get_collector),
                        store: SettingsStore = Depends(get_store)):
    snap = manager.snapshot()
    if not snap.get("size"):
        raise HTTPException(status_code=409, detail="设备未连接。")
    scene = plugins.get_scene(body.plugin_id, body.scene_id)
    if scene is None:
        raise HTTPException(status_code=404, detail="插件画面不存在(插件可能已被禁用或卸载)。")
    size = tuple(int(v) for v in snap["size"])
    source = PluginSceneSource(scene, collector, size, fps=body.fps or scene.fps, quality=store.settings.jpeg_quality)
    await _call(manager.start_stream, source)
    return manager.snapshot()

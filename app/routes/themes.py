"""主题、媒体、传感器、字体,以及把主题推到屏幕上。"""
from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from app.config import Profile
from app.core.device_manager import DeviceManager, DeviceManagerError
from app.deps import get_collector, get_manager, get_media, get_renderer, get_store, get_themes
from app.render.theme import DEFAULT_FONT, WIDGET_LABELS, Theme, default_widget
from app.streaming.media import MediaError
from app.streaming.sources import ThemeSource

router = APIRouter(prefix="/api", tags=["themes"])

JPEG = "image/jpeg"
NO_STORE = {"Cache-Control": "no-store"}


async def _call(fn, *args):
    try:
        return await asyncio.to_thread(fn, *args)
    except DeviceManagerError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None


def _get_theme(themes, theme_id: str) -> Theme:
    try:
        return themes.get(theme_id)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"主题不存在: {theme_id}") from None


# ------------------------------------------------------------------ 主题
@router.get("/themes")
def list_themes(themes=Depends(get_themes)):
    return {"items": themes.list(), "widgetTypes": [{"type": k, "label": v} for k, v in WIDGET_LABELS.items()]}


class CreateThemeRequest(BaseModel):
    name: str = "未命名主题"
    width: int = Field(default=480, ge=16, le=4096)
    height: int = Field(default=480, ge=16, le=4096)
    base_id: str | None = None       # 以某个主题为底新建
    theme: dict[str, Any] | None = None   # 或直接提交一份完整主题(编辑器里"新建后保存")


@router.post("/themes", status_code=201)
def create_theme(body: CreateThemeRequest | None, themes=Depends(get_themes)):
    body = body or CreateThemeRequest()
    if body.theme is not None:
        try:
            theme = Theme.model_validate(body.theme)
        except Exception as e:
            raise HTTPException(status_code=422, detail=f"主题数据无效:{e}") from None
        return themes.save(theme, force_new=True)
    if body.base_id:
        _get_theme(themes, body.base_id)
    return themes.save(themes.create(body.name, body.width, body.height, body.base_id))


@router.get("/themes/{theme_id}")
def get_theme(theme_id: str, themes=Depends(get_themes)):
    return _get_theme(themes, theme_id)


@router.put("/themes/{theme_id}")
def save_theme(theme_id: str, body: dict[str, Any], themes=Depends(get_themes)):
    """保存。body.id 可以与路径不同(内置主题会被另存为新的用户主题)。"""
    try:
        theme = Theme.model_validate({**body, "id": theme_id})
    except Exception as e:
        raise HTTPException(status_code=422, detail=f"主题数据无效:{e}") from None
    saved = themes.save(theme)
    return saved


@router.delete("/themes/{theme_id}")
def delete_theme(theme_id: str, themes=Depends(get_themes)):
    _get_theme(themes, theme_id)
    try:
        deleted = themes.delete(theme_id)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    return {"deleted": deleted}


class DuplicateRequest(BaseModel):
    name: str | None = None


@router.post("/themes/{theme_id}/duplicate")
def duplicate_theme(theme_id: str, body: DuplicateRequest | None, themes=Depends(get_themes)):
    return themes.duplicate(theme_id, body.name if body else None)


@router.post("/themes/import")
def import_theme(body: dict[str, Any], themes=Depends(get_themes)):
    try:
        return themes.import_dict(body)
    except Exception as e:
        raise HTTPException(status_code=422, detail=f"主题文件无效:{e}") from None


@router.get("/themes/{theme_id}/export")
def export_theme(theme_id: str, themes=Depends(get_themes)):
    theme = _get_theme(themes, theme_id)
    data = json.dumps(themes.export_dict(theme_id), ensure_ascii=False, indent=2)
    return Response(data, media_type="application/json",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{_safe_name(theme.name)}.json"})


@router.get("/themes/{theme_id}/thumb")
def theme_thumb(theme_id: str, px: int = 192, themes=Depends(get_themes), renderer=Depends(get_renderer)):
    theme = _get_theme(themes, theme_id)
    data = renderer.render_thumb(theme, max(32, min(640, px)))
    return Response(data, media_type=JPEG, headers=NO_STORE)


class RenderRequest(BaseModel):
    theme: dict[str, Any]
    px: int | None = Field(default=None, ge=32, le=2048)     # 输出边长(等比缩放),None = 原尺寸
    live: bool = True                                         # true = 用真实传感器数据


@router.post("/themes/render")
async def render_theme(body: RenderRequest, renderer=Depends(get_renderer), collector=Depends(get_collector)):
    """编辑器预览 / 缩略图:返回 JPEG。"""
    try:
        theme = Theme.model_validate(body.theme)
    except Exception as e:
        raise HTTPException(status_code=422, detail=f"主题数据无效:{e}") from None
    if body.live:
        sample, now = renderer._live_sample()
    else:
        import time

        from app.sensors.base import Sample
        sample, now = Sample.sample(), time.time()
    scale = (body.px / max(theme.width, theme.height)) if body.px else 1.0
    size = (max(1, round(theme.width * scale)), max(1, round(theme.height * scale)))
    data = await asyncio.to_thread(renderer.render_jpeg, theme, sample, now, 85, None, size)
    return Response(data, media_type=JPEG, headers=NO_STORE)


@router.get("/widgets/{type_}/default")
def widget_default(type_: str, cx: float = 240, cy: float = 240):
    try:
        return default_widget(type_, cx, cy)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e)) from None


class ThemeStreamRequest(BaseModel):
    theme_id: str
    fps: int | None = Field(default=None, ge=1, le=30)
    profile: Profile | None = None


@router.post("/stream/theme")
async def stream_theme(body: ThemeStreamRequest, manager: DeviceManager = Depends(get_manager),
                       themes=Depends(get_themes), renderer=Depends(get_renderer), collector=Depends(get_collector),
                       store=Depends(get_store)):
    theme = _get_theme(themes, body.theme_id)
    snap = manager.snapshot()
    if not snap.get("size"):
        raise HTTPException(status_code=409, detail="设备未连接。")
    fps = body.fps or store.settings.theme_fps
    # 主题尺寸与屏幕不一致时整体缩放到屏幕分辨率
    size = tuple(int(v) for v in snap["size"])
    source = ThemeSource(theme, renderer, collector, fps, size if size != (theme.width, theme.height) else None)
    await _call(manager.start_stream, source)
    return manager.snapshot()


# ------------------------------------------------------------------ 媒体
@router.post("/media", status_code=201)
async def upload_media(file: UploadFile = File(...), media=Depends(get_media)):
    data = await file.read()
    try:
        return await asyncio.to_thread(media.save, data, file.filename or "image")
    except MediaError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None


@router.get("/media")
def list_media(media=Depends(get_media)):
    return {"items": media.list()}


@router.get("/media/{media_id}")
def media_file(media_id: str, media=Depends(get_media)):
    path = media.file_path(media_id)
    if path is None:
        raise HTTPException(status_code=404, detail="媒体不存在")
    return FileResponse(path)


@router.get("/media/{media_id}/info")
def media_info(media_id: str, media=Depends(get_media)):
    meta = media.meta(media_id)
    if meta is None or media.file_path(media_id) is None:
        raise HTTPException(status_code=404, detail="媒体不存在")
    return meta


@router.get("/media/{media_id}/thumb")
def media_thumb(media_id: str, px: int = 256, media=Depends(get_media)):
    data = media.thumbnail(media_id, max(16, min(1024, px)))
    if data is None:
        raise HTTPException(status_code=404, detail="媒体不存在")
    return Response(data, media_type="image/png", headers={"Cache-Control": "max-age=3600"})


@router.delete("/media/{media_id}")
def delete_media(media_id: str, media=Depends(get_media)):
    return {"deleted": media.delete(media_id)}


# ------------------------------------------------------------------ 传感器 / 字体
@router.get("/sensors")
def list_sensors(collector=Depends(get_collector)):
    return {"items": collector.definitions(), "providers": collector.providers}


@router.get("/fonts")
async def list_fonts(renderer=Depends(get_renderer)):
    families = await asyncio.to_thread(renderer.fonts.families)
    return {"items": families, "default": DEFAULT_FONT, "fallbacks": []}


def _safe_name(name: str) -> str:
    from urllib.parse import quote

    return quote(name or "theme", safe="")

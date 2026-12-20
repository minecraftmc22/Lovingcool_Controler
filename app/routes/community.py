"""主题社区:在线索引浏览 / 缩略图 / 导入,本地分享码与主题文件导入导出。"""
from __future__ import annotations

import asyncio
import json
import re

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ValidationError

from app.community import (
    CommunityError,
    CommunityService,
    build_bundle,
    decode_share_code,
    encode_share_code,
    import_any,
)
from app.deps import get_community, get_media, get_themes
from app.fetch_url import FetchError

router = APIRouter(prefix="/api/community", tags=["community"])

MAX_IMPORT_FILE = 32 * 1024 * 1024


@router.get("")
def community_index(url: str | None = None, svc: CommunityService = Depends(get_community)):
    try:
        return svc.list_index(url)
    except (CommunityError, FetchError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.get("/thumb")
def community_thumb(url: str, id: str, px: int = 192, svc: CommunityService = Depends(get_community)):
    try:
        data = svc.render_thumb(url, id, px)
    except (CommunityError, FetchError, ValidationError) as e:
        raise HTTPException(status_code=404, detail=f"无法生成缩略图:{e}") from None
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "max-age=300"})


class CommunityImportRequest(BaseModel):
    id: str
    url: str | None = None


@router.post("/import")
def community_import(body: CommunityImportRequest, svc: CommunityService = Depends(get_community)):
    try:
        theme = svc.import_entry(body.url, body.id)
    except (CommunityError, FetchError, ValidationError) as e:
        raise HTTPException(status_code=400, detail=f"导入失败:{e}") from None
    return {"ok": True, "theme": theme.model_dump(mode="json")}


class ShareRequest(BaseModel):
    theme_id: str


@router.post("/share")
def share_theme(body: ShareRequest, themes=Depends(get_themes), media=Depends(get_media)):
    try:
        theme = themes.get(body.theme_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="主题不存在。") from None
    try:
        bundle = build_bundle(theme, media)
        code = encode_share_code(bundle)
    except CommunityError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return {"code": code, "bundle": bundle, "filename": _safe_filename(theme.name) + ".llktheme.json"}


class ShareImportRequest(BaseModel):
    code: str | None = None
    bundle: dict | None = None


@router.post("/import-share")
def import_share(body: ShareImportRequest, themes=Depends(get_themes), media=Depends(get_media)):
    try:
        data = body.bundle if body.bundle is not None else decode_share_code(body.code or "")
        theme = import_any(data, themes, media)
    except CommunityError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return {"ok": True, "theme": theme.model_dump(mode="json")}


@router.post("/import-file")
async def import_file(file: UploadFile = File(...), themes=Depends(get_themes), media=Depends(get_media)):
    raw = await file.read(MAX_IMPORT_FILE + 1)
    if len(raw) > MAX_IMPORT_FILE:
        raise HTTPException(status_code=413, detail="文件超过 32 MB 上限。")
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as e:
        raise HTTPException(status_code=400, detail=f"文件不是有效的 JSON:{e}") from None
    try:
        theme = await asyncio.to_thread(import_any, data, themes, media)
    except CommunityError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return {"ok": True, "theme": theme.model_dump(mode="json")}


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", (name or "theme").strip()).strip(". ") or "theme"
    return cleaned[:60]

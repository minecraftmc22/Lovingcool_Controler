"""实时屏幕画面:屏幕本身只收不发(不回传画面),这里返回本程序最近一次推给屏幕的帧。

GET /api/screen/frame          最新帧 JPEG(image/jpeg,带 X-Frame-Seq / X-Frame-At)
GET /api/screen/frame?seq=N    若最新帧序号仍是 N 返回 204(预览轮询用,避免重复下载)
还没有推过流 / 刚换过设备时返回 404。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from app.core.device_manager import DeviceManager
from app.deps import get_manager

router = APIRouter(prefix="/api", tags=["screen"])


@router.get("/screen/frame")
def screen_frame(seq: int | None = Query(default=None), manager: DeviceManager = Depends(get_manager)):
    got = manager.latest_frame()
    if got is None:
        raise HTTPException(status_code=404, detail="暂无屏幕画面(还没有推流过)。")
    data, cur_seq, at = got
    headers = {"X-Frame-Seq": str(cur_seq), "X-Frame-At": f"{at:.3f}", "Cache-Control": "no-store"}
    if seq is not None and seq == cur_seq:
        return Response(status_code=204, headers=headers)
    return Response(data, media_type="image/jpeg", headers=headers)

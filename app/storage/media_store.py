"""媒体库:主题用到的图片 / GIF 存在 %APPDATA%\\Lovingcool_Controler\\media\\,按 id 引用。

文件名 <id>.<ext>,旁边一个 <id>.json 记录原名与尺寸。解码后的帧在内存里按 LRU 缓存。
"""
from __future__ import annotations

import io
import json
import logging
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from app.streaming.media import MAX_UPLOAD_BYTES, MediaError, iter_frames

log = logging.getLogger(__name__)

ALLOWED_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".apng"}


@dataclass
class MediaAsset:
    id: str
    name: str
    path: Path
    frames: list = field(default_factory=list)       # RGB PIL 图
    durations: list[float] = field(default_factory=list)
    t0: float = field(default_factory=time.time)

    @property
    def size(self) -> tuple[int, int]:
        return self.frames[0].size if self.frames else (0, 0)

    @property
    def animated(self) -> bool:
        return len(self.frames) > 1

    def frame_index(self, now: float) -> int:
        if len(self.frames) <= 1:
            return 0
        total = sum(self.durations) or 0.1
        t = (now - self.t0) % total
        acc = 0.0
        for i, d in enumerate(self.durations):
            acc += d
            if t < acc:
                return i
        return len(self.frames) - 1


class MediaStore:
    def __init__(self, root: Path, cache_size: int = 24) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self._cache: OrderedDict[str, MediaAsset] = OrderedDict()
        self._cache_size = cache_size
        self._thumbs: dict[tuple, bytes] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ 写
    def save(self, data: bytes, filename: str) -> dict:
        if len(data) > MAX_UPLOAD_BYTES:
            raise MediaError(f"{filename}:文件超过 {MAX_UPLOAD_BYTES // 1024 // 1024} MB")
        ext = Path(filename).suffix.lower()
        if ext not in ALLOWED_EXTS:
            ext = ".png"
        try:
            probe = Image.open(io.BytesIO(data))
            probe.load()
        except Image.DecompressionBombError as e:
            raise MediaError(f"{filename}:图片尺寸过大") from e
        except Exception as e:
            raise MediaError(f"{filename}:无法解码({e})") from e
        media_id = uuid.uuid4().hex[:16]
        path = self.root / f"{media_id}{ext}"
        path.write_bytes(data)
        meta = {"id": media_id, "name": filename, "width": probe.width, "height": probe.height,
                "frames": int(getattr(probe, "n_frames", 1)), "bytes": len(data), "ext": ext,
                "created_at": time.time()}
        self._write_meta(media_id, meta)
        return meta

    def delete(self, media_id: str) -> bool:
        with self._lock:
            self._cache.pop(media_id, None)
            self._thumbs = {k: v for k, v in self._thumbs.items() if k[0] != media_id}
        removed = False
        for p in self.root.glob(f"{_safe(media_id)}.*"):
            try:
                p.unlink()
                removed = True
            except OSError:
                pass
        return removed

    # ------------------------------------------------------------------ 读
    def meta(self, media_id: str) -> dict | None:
        try:
            return json.loads((self.root / f"{_safe(media_id)}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def file_path(self, media_id: str) -> Path | None:
        base = _safe(media_id)
        for p in self.root.glob(f"{base}.*"):
            if p.suffix.lower() != ".json":
                return p
        return None

    def list(self) -> list[dict]:
        out = []
        for p in sorted(self.root.glob("*.json")):
            try:
                out.append(json.loads(p.read_text(encoding="utf-8")))
            except ValueError:
                continue
        return out

    def get(self, media_id: str) -> MediaAsset | None:
        if not media_id:
            return None
        with self._lock:
            hit = self._cache.get(media_id)
            if hit is not None:
                self._cache.move_to_end(media_id)
                return hit
        path = self.file_path(media_id)
        if path is None:
            return None
        meta = self.meta(media_id) or {"id": media_id, "name": path.name}
        try:
            img = Image.open(path)
            img.load()
            frames = iter_frames(img)
        except Exception as e:
            log.warning("加载媒体 %s 失败: %s", media_id, e)
            return None
        asset = MediaAsset(id=media_id, name=meta.get("name", path.name), path=path,
                           frames=[f for f, _ in frames], durations=[d for _, d in frames])
        with self._lock:
            self._cache[media_id] = asset
            self._cache.move_to_end(media_id)
            while len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)
        return asset

    def thumbnail(self, media_id: str, px: int = 256) -> bytes | None:
        key = (media_id, px)
        if key in self._thumbs:
            return self._thumbs[key]
        asset = self.get(media_id)
        if asset is None or not asset.frames:
            return None
        im = asset.frames[0].copy()
        im.thumbnail((px, px), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "PNG")
        data = buf.getvalue()
        if len(self._thumbs) > 200:
            self._thumbs.clear()
        self._thumbs[key] = data
        return data

    # ------------------------------------------------------------------ 内部
    def _write_meta(self, media_id: str, meta: dict) -> None:
        (self.root / f"{media_id}.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


def _safe(media_id: str) -> str:
    """id 只允许十六进制,避免路径穿越。"""
    cleaned = "".join(c for c in media_id if c.isalnum())
    if cleaned != media_id or not cleaned:
        raise MediaError("非法的媒体 id")
    return cleaned

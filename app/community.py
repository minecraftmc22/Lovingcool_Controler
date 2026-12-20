"""主题社区:在线索引(浏览 / 缩略图 / 导入)与本地分享(主题包 + 分享码)。"""
from __future__ import annotations

import base64
import binascii
import copy
import json
import logging
import threading
import time
import zlib
from collections import OrderedDict
from urllib.parse import quote

from pydantic import ValidationError

from app.fetch_url import FetchError, fetch_json, resolve_url
from app.render.theme import Theme
from app.storage.media_store import MediaStore
from app.storage.settings_store import SettingsStore
from app.storage.theme_store import ThemeStore
from app.streaming.media import MediaError

log = logging.getLogger(__name__)

BUNDLE_FORMAT = "llk-theme-bundle"
SHARE_PREFIX = "LLK1:"
MAX_BUNDLE_MEDIA_BYTES = 25 * 1024 * 1024
MAX_DECOMPRESSED_BYTES = 48 * 1024 * 1024
MAX_SHARE_CODE_CHARS = 12_000_000
ENTRY_CACHE_TTL = 20.0
THUMB_CACHE_SIZE = 80


class CommunityError(Exception):
    """给用户看的社区错误。"""


# --------------------------------------------------------------------------- 本地分享:主题包与分享码
def media_ids_in_theme(data: dict) -> list[str]:
    """主题里引用到的素材 id(背景图 + 图片控件),按出现顺序去重。"""
    ids: list[str] = []

    def add(mid):
        if isinstance(mid, str) and mid and mid not in ids:
            ids.append(mid)

    bg = data.get("background")
    if isinstance(bg, dict) and bg.get("type") == "image":
        add(bg.get("media_id"))
    for w in data.get("widgets") or []:
        if isinstance(w, dict) and w.get("type") == "image":
            add(w.get("media_id"))
    return ids


def build_bundle(theme: Theme, media: MediaStore) -> dict:
    """把一个主题连同它用到的图片打成一个自包含的 JSON 包(可保存为文件或压成分享码)。"""
    data = theme.model_dump(mode="json")
    data["builtin"] = False
    assets = []
    total = 0
    for mid in media_ids_in_theme(data):
        try:
            path = media.file_path(mid)
        except MediaError:
            path = None
        if path is None:
            continue
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        total += len(raw)
        if total > MAX_BUNDLE_MEDIA_BYTES:
            raise CommunityError("主题用到的图片总大小超过 25 MB,请先压缩图片或删除部分图片再分享。")
        meta = media.meta(mid) or {}
        assets.append({"id": mid, "name": meta.get("name") or path.name,
                       "data": base64.b64encode(raw).decode("ascii")})
    return {"format": BUNDLE_FORMAT, "version": 1, "app": "Lovingcool_Controler", "theme": data, "media": assets}


def encode_share_code(bundle: dict) -> str:
    raw = json.dumps(bundle, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return SHARE_PREFIX + base64.urlsafe_b64encode(zlib.compress(raw, 9)).decode("ascii")


def decode_share_code(code: str) -> dict:
    text = str(code or "").strip()
    if text.startswith(SHARE_PREFIX):
        text = text[len(SHARE_PREFIX):]
    if not text:
        raise CommunityError("分享码是空的。")
    if len(text) > MAX_SHARE_CODE_CHARS:
        raise CommunityError("分享码太长,请改用主题文件导入。")
    payload = text.encode("ascii", "ignore")
    payload += b"=" * (-len(payload) % 4)
    try:
        packed = base64.urlsafe_b64decode(payload)
    except (binascii.Error, ValueError):
        raise CommunityError("分享码无法解析(内容不完整或不是本程序生成的)。") from None
    try:
        decomp = zlib.decompressobj()
        raw = decomp.decompress(packed, MAX_DECOMPRESSED_BYTES + 1)
    except zlib.error:
        raise CommunityError("分享码无法解析(内容损坏或不是本程序生成的)。") from None
    if len(raw) > MAX_DECOMPRESSED_BYTES or decomp.unconsumed_tail:
        raise CommunityError("分享码解压后的数据过大。")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise CommunityError("分享码里的内容不是有效的主题数据。") from None
    if not isinstance(data, dict):
        raise CommunityError("分享码里的内容不是有效的主题数据。")
    return data


def import_any(data, themes: ThemeStore, media: MediaStore) -> Theme:
    """导入一份主题数据:主题包(bundle,含素材)或原样的主题 JSON。总是另存为一个新主题。"""
    if not isinstance(data, dict):
        raise CommunityError("主题数据必须是一个 JSON 对象。")
    if isinstance(data.get("theme"), dict) and ("media" in data or "format" in data):
        return _import_bundle(data, themes, media)
    return _import_bare(data, themes)


def _import_bare(data: dict, themes: ThemeStore) -> Theme:
    theme_data = copy.deepcopy(data)
    theme_data.pop("builtin", None)
    try:
        theme = Theme.model_validate(theme_data)
    except ValidationError as e:
        raise CommunityError(f"主题数据无效:{_first_error(e)}") from None
    theme.builtin = False
    if not theme.name.strip():
        theme.name = "导入的主题"
    return themes.save(theme, force_new=True)


def _import_bundle(bundle: dict, themes: ThemeStore, media: MediaStore) -> Theme:
    fmt = bundle.get("format")
    if fmt not in (None, BUNDLE_FORMAT):
        raise CommunityError(f"不支持的主题包格式:{fmt}")
    version = bundle.get("version", 1)
    if version != 1:
        raise CommunityError(f"不支持的主题包版本:{version}")
    theme_data = bundle.get("theme")
    if not isinstance(theme_data, dict):
        raise CommunityError("主题包缺少 theme 数据。")
    items = bundle.get("media") or []
    if not isinstance(items, list):
        raise CommunityError("主题包的 media 字段无效。")
    mapping: dict[str, str] = {}
    total = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        old_id = str(item.get("id") or "")
        name = str(item.get("name") or "image.png")
        encoded = item.get("data")
        if not old_id or not isinstance(encoded, str):
            continue
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            raise CommunityError(f"主题包里的素材「{name}」不是有效的 base64 数据。") from None
        total += len(raw)
        if total > MAX_BUNDLE_MEDIA_BYTES:
            raise CommunityError("主题包里的素材总大小超过 25 MB 上限。")
        try:
            meta = media.save(raw, name)
        except MediaError as e:
            raise CommunityError(f"主题包里的素材「{name}」无法导入:{e}") from None
        mapping[old_id] = meta["id"]
    data = copy.deepcopy(theme_data)
    bg = data.get("background")
    if isinstance(bg, dict) and bg.get("type") == "image":
        mid = bg.get("media_id")
        if mid:
            bg["media_id"] = mapping.get(mid)
    for w in data.get("widgets") or []:
        if isinstance(w, dict) and w.get("type") == "image":
            mid = w.get("media_id")
            if mid:
                w["media_id"] = mapping.get(mid)
    data.pop("builtin", None)
    try:
        theme = Theme.model_validate(data)
    except ValidationError as e:
        raise CommunityError(f"主题包里的主题数据无效:{_first_error(e)}") from None
    theme.builtin = False
    if not theme.name.strip():
        theme.name = "导入的主题"
    return themes.save(theme, force_new=True)


def _first_error(e: ValidationError) -> str:
    err = e.errors()[0] if e.errors() else {}
    loc = ".".join(str(x) for x in err.get("loc", ())) or "?"
    return f"{loc}: {err.get('msg', '格式错误')}"


# --------------------------------------------------------------------------- 在线社区
class CommunityService:
    def __init__(self, store: SettingsStore, themes: ThemeStore, media: MediaStore, renderer) -> None:
        self._store = store
        self._themes = themes
        self._media = media
        self._renderer = renderer
        self._lock = threading.Lock()
        self._entries_cache: dict[str, tuple[float, list[dict]]] = {}
        self._thumb_cache: OrderedDict[tuple[str, str, int], bytes] = OrderedDict()

    def _raw_entries(self, override: str | None) -> tuple[str, list[dict]]:
        url = (override or self._store.settings.community_index_url or "").strip()
        if not url:
            return "", []
        with self._lock:
            hit = self._entries_cache.get(url)
        if hit and time.time() - hit[0] < ENTRY_CACHE_TTL:
            return url, hit[1]
        data = fetch_json(url)
        raw = data.get("themes") if isinstance(data, dict) else data
        if not isinstance(raw, list):
            raise CommunityError('社区索引格式错误:需要 {"themes": [...]} 或数组。')
        entries: list[dict] = []
        seen: set[str] = set()
        for i, item in enumerate(raw):
            if not isinstance(item, dict):
                continue
            eid = str(item.get("id") or f"theme-{i}").strip()
            if not eid or eid in seen:
                continue
            theme_inline = item.get("theme") if isinstance(item.get("theme"), dict) else None
            remote = item.get("url")
            if theme_inline is None and not remote:
                continue
            seen.add(eid)
            thumb = item.get("thumb")
            thumb_resolved = resolve_url(str(thumb), url) if thumb else None
            if thumb_resolved and not thumb_resolved.lower().startswith(("http://", "https://")):
                thumb_resolved = None                      # 本地缩略图浏览器打不开,改用服务端渲染
            tags = item.get("tags") if isinstance(item.get("tags"), list) else []
            base = theme_inline or {}
            entries.append({
                "id": eid,
                "name": str(item.get("name") or base.get("name") or eid),
                "author": str(item.get("author") or ""),
                "description": str(item.get("description") or ""),
                "tags": [str(t) for t in tags][:8],
                "width": item.get("width") or base.get("width"),
                "height": item.get("height") or base.get("height"),
                "thumbUrl": thumb_resolved,
                "theme": theme_inline,
                "url": resolve_url(str(remote), url) if remote else None,
            })
        with self._lock:
            self._entries_cache[url] = (time.time(), entries)
        return url, entries

    def list_index(self, override: str | None = None) -> dict:
        url, entries = self._raw_entries(override)
        if not url:
            return {"url": "", "configured": False, "items": []}
        items = []
        for e in entries:
            thumb = e["thumbUrl"] or f"/api/community/thumb?url={quote(url, safe='')}&id={quote(e['id'], safe='')}"
            items.append({
                "id": e["id"], "name": e["name"], "author": e["author"], "description": e["description"],
                "tags": e["tags"], "width": e["width"], "height": e["height"],
                "thumbUrl": thumb, "hasInline": e["theme"] is not None, "url": e["url"] or "",
            })
        return {"url": url, "configured": True, "items": items}

    def _find(self, override: str | None, entry_id: str) -> tuple[str, dict]:
        url, entries = self._raw_entries(override)
        if not url:
            raise CommunityError("还没有配置在线主题社区索引地址。")
        e = next((x for x in entries if x["id"] == entry_id), None)
        if e is None:
            raise CommunityError(f"社区里找不到主题「{entry_id}」。")
        return url, e

    def _load_entry_theme(self, e: dict) -> dict:
        if e["theme"] is not None:
            return e["theme"]
        data = fetch_json(e["url"])
        if isinstance(data, dict) and isinstance(data.get("theme"), dict):
            return data["theme"]
        if not isinstance(data, dict):
            raise CommunityError("远程主题文件格式无效。")
        return data

    def import_entry(self, override: str | None, entry_id: str) -> Theme:
        _, e = self._find(override, entry_id)
        if e["theme"] is not None:
            data = e["theme"]
        else:
            data = fetch_json(e["url"])
        return import_any(data, self._themes, self._media)

    def render_thumb(self, override: str | None, entry_id: str, px: int = 192) -> bytes:
        px = max(32, min(640, int(px)))
        url, e = self._find(override, entry_id)
        key = (url, entry_id, px)
        with self._lock:
            hit = self._thumb_cache.get(key)
            if hit is not None:
                self._thumb_cache.move_to_end(key)
                return hit
        theme = Theme.model_validate(self._load_entry_theme(e))
        data = self._renderer.render_thumb(theme, px)
        with self._lock:
            self._thumb_cache[key] = data
            if len(self._thumb_cache) > THUMB_CACHE_SIZE:
                self._thumb_cache.popitem(last=False)
        return data


__all__ = ["CommunityError", "CommunityService", "FetchError", "build_bundle", "decode_share_code",
           "encode_share_code", "import_any", "media_ids_in_theme"]

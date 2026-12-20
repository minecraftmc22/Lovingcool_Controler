"""字体:枚举系统字体,按(字体族, 字号, 字重, 斜体)取 FreeTypeFont,带缓存。

扫描结果落盘缓存(%APPDATA%\\Lovingcool_Controler\\fonts-cache.json),按文件的 mtime/大小判断是否需要重扫。
"""
from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path

from PIL import ImageFont

from app.config import data_dir

log = logging.getLogger(__name__)

FALLBACKS = ["Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", "Arial", "Noto Sans CJK SC", "DejaVu Sans"]
FONT_EXTS = {".ttf", ".otf", ".ttc"}
SCAN_SIZES = 20


def font_dirs() -> list[Path]:
    dirs = []
    win = os.environ.get("WINDIR", r"C:\Windows")
    dirs.append(Path(win) / "Fonts")
    local = os.environ.get("LOCALAPPDATA")
    if local:
        dirs.append(Path(local) / "Microsoft" / "Windows" / "Fonts")
    home = Path.home()
    dirs.append(home / ".fonts")
    dirs.append(home / ".local" / "share" / "fonts")
    return [d for d in dirs if d.is_dir()]


class FontManager:
    def __init__(self, cache_path: Path | None = None) -> None:
        self._cache_path = cache_path if cache_path is not None else data_dir() / "fonts-cache.json"
        self._index: dict[str, list[tuple[str, str, int]]] | None = None      # family -> [(style, path, ttc index)]
        self._scan_lock = threading.Lock()
        self._fonts: dict[tuple, ImageFont.FreeTypeFont] = {}
        self._variable: dict[tuple, bytes | None] = {}

    # ------------------------------------------------------------------ 对外
    def font(self, family: str, size: int, weight: int = 400, italic: bool = False) -> ImageFont.FreeTypeFont:
        size = max(1, int(size))
        key = (family, size, weight, italic)
        hit = self._fonts.get(key)
        if hit is not None:
            return hit
        for fam in self._candidates(family):
            entry = self._pick(fam, weight, italic)
            if entry is None:
                continue
            style, path, index = entry
            try:
                font = ImageFont.truetype(str(path), size, index=index)
            except OSError as e:
                log.debug("加载字体 %s 失败: %s", path, e)
                continue
            if weight >= 600 and not _has_bold(style):
                _apply_variable_weight(font, path, index, weight)
            self._fonts[key] = font
            return font
        # 一个系统字体都没有(非 Windows / 极简环境):退回 Pillow 默认字体
        font = _default(size)
        self._fonts[key] = font
        return font

    def families(self) -> list[dict]:
        """[{family, styles:[...]}],按名称排序。"""
        idx = self._ensure_index()
        return [{"family": fam, "styles": sorted({e[0] for e in entries})}
                for fam, entries in sorted(idx.items(), key=lambda kv: kv[0].lower())]

    # ------------------------------------------------------------------ 内部
    def _candidates(self, family: str) -> list[str]:
        idx = self._ensure_index()
        out = []
        if family in idx:
            out.append(family)
        # "Segoe UI Variable" 这类族名在系统里可能带后缀
        for fam in idx:
            if family and fam.lower().startswith(family.lower()) and fam != family:
                out.append(fam)
        for fam in FALLBACKS:
            if fam in idx and fam not in out:
                out.append(fam)
        return out

    def _pick(self, family: str, weight: int, italic: bool) -> tuple[str, str, int] | None:
        entries = self._ensure_index().get(family)
        if not entries:
            return None
        return min(entries, key=lambda e: _style_score(e[0], weight, italic))

    def _ensure_index(self) -> dict[str, list[tuple[str, str, int]]]:
        if self._index is not None:
            return self._index
        with self._scan_lock:
            if self._index is not None:
                return self._index
            files = []
            for d in font_dirs():
                try:
                    for p in sorted(d.iterdir()):
                        if p.suffix.lower() in FONT_EXTS and p.is_file():
                            files.append(p)
                except OSError:
                    continue
            stamp = {str(p): [p.stat().st_mtime_ns, p.stat().st_size] for p in files}
            cached = self._read_cache()
            if cached and cached.get("stamp") == stamp:
                self._index = _index_from_cache(cached["entries"])
                return self._index
            index: dict[str, list[tuple[str, str, int]]] = {}
            entries = []
            for p in files:
                for style, family, i in _probe(p):
                    index.setdefault(family, []).append((style, str(p), i))
                    entries.append([family, style, str(p), i])
            self._index = index
            self._write_cache({"stamp": stamp, "entries": entries})
            return index

    def _read_cache(self) -> dict | None:
        try:
            return json.loads(self._cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _write_cache(self, data: dict) -> None:
        try:
            self._cache_path.parent.mkdir(parents=True, exist_ok=True)
            self._cache_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass


def _index_from_cache(entries) -> dict[str, list[tuple[str, str, int]]]:
    index: dict[str, list[tuple[str, str, int]]] = {}
    for family, style, path, i in entries:
        index.setdefault(family, []).append((style, path, int(i)))
    return index


def _probe(path: Path) -> list[tuple[str, str, int]]:
    """探一个字体文件(可能是 ttc 合集)里有哪些 (style, family)。"""
    out = []
    for i in range(32):
        try:
            f = ImageFont.truetype(str(path), SCAN_SIZES, index=i)
            family, style = f.getname()
        except OSError:
            break
        except Exception:
            continue
        out.append((style, family, i))
        if path.suffix.lower() != ".ttc":
            break
    return out


def _has_bold(style: str) -> bool:
    s = style.lower()
    return "bold" in s or "semi" in s or "demi" in s or "black" in s or "heavy" in s


def _style_score(style: str, weight: int, italic: bool) -> int:
    s = style.lower()
    bold = "bold" in s or "black" in s or "heavy" in s
    semi = "semi" in s or "demi" in s
    light = "light" in s or "thin" in s or "extra" in s
    ital = "italic" in s or "oblique" in s
    score = 0
    if weight >= 700:
        score += 0 if bold else (2 if semi else (6 if light else 4))
    elif weight >= 600:
        score += 0 if semi else (1 if bold else (6 if light else 4))
    else:
        score += 0 if not (bold or semi) else 4
    score += 0 if ital == italic else 3
    return score


def _apply_variable_weight(font, path: str, index: int, weight: int) -> None:
    """可变字体(如 Segoe UI Variable / Bahnschrift)没有单独的粗体文件,直接设置命名实例。"""
    key = (path, index)
    if key not in _VAR_TRIED:
        try:
            names = [n for n in font.get_variation_names() if n]
        except Exception:
            names = []
        _VAR_TRIED[key] = names
    names = _VAR_TRIED[key]
    want = b"bold" if weight >= 700 else (b"semibold" if weight >= 600 else b"")
    if not want:
        return
    for n in names:
        low = n.lower()
        if want in low and (b"italic" not in low):
            try:
                font.set_variation_by_name(n)
            except Exception:
                pass
            return


_VAR_TRIED: dict[tuple, list] = {}


def _default(size: int) -> ImageFont.ImageFont:
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # 旧版 Pillow
        return ImageFont.load_default()

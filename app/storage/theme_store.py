"""主题存储:内置主题(app/presets/*.json,只读) + 用户主题(%APPDATA%\\Lovingcool_Controler\\themes\\*.json)。"""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

from app.render.theme import Theme, new_id

log = logging.getLogger(__name__)

PRESETS_DIR = Path(__file__).resolve().parent.parent / "presets"
BUILTIN_PREFIX = "builtin."


class ThemeStore:
    def __init__(self, root: Path, presets_dir: Path | None = None) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.presets_dir = presets_dir if presets_dir is not None else PRESETS_DIR
        self._presets = self._load_presets()
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ 读
    def list(self) -> list[dict]:
        """摘要列表:内置在前,用户主题按更新时间倒序。"""
        out = []
        for t in self._presets.values():
            out.append(_summary(t))
        user = []
        for p in self.root.glob("*.json"):
            try:
                user.append(Theme.model_validate_json(p.read_text(encoding="utf-8")))
            except Exception as e:
                log.warning("主题文件 %s 无法解析: %s", p.name, e)
        user.sort(key=lambda t: t.updated_at, reverse=True)
        out.extend(_summary(t) for t in user)
        return out

    def get(self, theme_id: str) -> Theme:
        with self._lock:
            if theme_id in self._presets:
                return self._presets[theme_id].model_copy(deep=True)
            path = self._path(theme_id)
            if path is None or not path.exists():
                raise KeyError(theme_id)
            theme = Theme.model_validate_json(path.read_text(encoding="utf-8"))
            if theme.builtin:
                theme.builtin = False
            return theme

    def exists(self, theme_id: str) -> bool:
        return theme_id in self._presets or (self._path(theme_id) is not None and self._path(theme_id).exists())

    # ------------------------------------------------------------------ 写
    def save(self, theme: Theme, *, force_new: bool = False) -> Theme:
        """保存用户主题。内置主题只读:保存内置主题时自动另存为一个新的用户主题。"""
        with self._lock:
            if force_new or theme.builtin or theme.id in self._presets or theme.id.startswith(BUILTIN_PREFIX):
                theme.id = new_id()
            theme.builtin = False
            theme.updated_at = time.time()
            path = self.root / f"{theme.id}.json"
            path.write_text(theme.model_dump_json(indent=2), encoding="utf-8")
        return theme

    def delete(self, theme_id: str) -> bool:
        with self._lock:
            if theme_id in self._presets:
                raise ValueError("内置主题不能删除")
            path = self._path(theme_id)
            if path is None or not path.exists():
                return False
            path.unlink()
            return True

    def create(self, name: str = "未命名主题", width: int = 480, height: int = 480, base_id: str | None = None) -> Theme:
        if base_id:
            theme = self.get(base_id).model_copy(deep=True)
            theme.name = name
        else:
            theme = Theme(name=name)
        theme.id = new_id()
        theme.builtin = False
        theme.width, theme.height = width, height
        theme.updated_at = time.time()
        return theme

    def duplicate(self, theme_id: str, name: str | None = None) -> Theme:
        src = self.get(theme_id)
        src.id = new_id()
        src.builtin = False
        src.name = name or f"{src.name} 副本"
        return self.save(src)

    def import_dict(self, data: dict) -> Theme:
        theme = Theme.model_validate(data)
        theme.id = new_id()
        theme.builtin = False
        return self.save(theme)

    def export_dict(self, theme_id: str) -> dict:
        theme = self.get(theme_id)
        return theme.model_dump(mode="json")

    # ------------------------------------------------------------------ 内部
    def _path(self, theme_id: str) -> Path | None:
        if not theme_id or not all(c.isalnum() or c in "._-" for c in theme_id) or theme_id.startswith(BUILTIN_PREFIX):
            return None
        return self.root / f"{theme_id}.json"

    def _load_presets(self) -> dict[str, Theme]:
        out: dict[str, Theme] = {}
        if not self.presets_dir.is_dir():
            return out
        for p in sorted(self.presets_dir.glob("*.json")):
            try:
                t = Theme.model_validate_json(p.read_text(encoding="utf-8"))
            except Exception as e:
                log.warning("内置主题 %s 无法解析: %s", p.name, e)
                continue
            t.id = f"{BUILTIN_PREFIX}{p.stem}"
            t.builtin = True
            out[t.id] = t
        return out


def _summary(t: Theme) -> dict:
    return {"id": t.id, "name": t.name, "width": t.width, "height": t.height, "builtin": t.builtin,
            "updated_at": t.updated_at, "widgets": len(t.widgets),
            "thumbUrl": f"/api/themes/{t.id}/thumb?v={int(t.updated_at)}"}

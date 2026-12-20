"""设置的 JSON 持久化(%APPDATA%\\Lovingcool_Controler\\settings.json),写入是原子的。"""
from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.config import Settings, data_dir

log = logging.getLogger(__name__)


class SettingsStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or data_dir() / "settings.json"
        self._lock = threading.Lock()
        self._settings = self._read_file()

    @property
    def settings(self) -> Settings:
        with self._lock:
            return self._settings.model_copy(deep=True)

    def update(self, patch: dict[str, Any]) -> Settings:
        """合并补丁并落盘;任何字段非法都整体拒绝(抛 ValueError),不会写入半截设置。"""
        with self._lock:
            try:
                merged = Settings.model_validate({**self._settings.model_dump(), **patch})
            except ValidationError as e:
                raise ValueError(_format_error(e)) from None
            self._settings = merged
            self._write_file(merged)
        return merged.model_copy(deep=True)

    def reset(self) -> Settings:
        with self._lock:
            self._settings = Settings()
            self._write_file(self._settings)
        return self._settings.model_copy(deep=True)

    # -- 文件
    def _read_file(self) -> Settings:
        raw: dict[str, Any] = {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as e:
            log.warning("设置文件 %s 读取失败,先用默认值: %s", self.path, e)
        if not isinstance(raw, dict):
            return Settings()
        # 逐字段兜底:单个坏字段回退默认值,不让一处损坏拖垮整个应用
        clean: dict[str, Any] = {}
        for name in Settings.model_fields:
            if name not in raw:
                continue
            try:
                clean[name] = _validate_field(name, raw[name])
            except Exception:
                log.warning("设置项 %s=%r 非法,已回退默认值", name, raw[name])
        try:
            return Settings.model_validate(clean)
        except ValidationError:
            return Settings()

    def _write_file(self, settings: Settings) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(settings.model_dump(mode="json"), ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)


def _validate_field(name: str, value: Any) -> Any:
    probe = Settings.model_validate({name: value})
    return getattr(probe, name)


def _format_error(e: ValidationError) -> str:
    parts = []
    for err in e.errors():
        loc = ".".join(str(x) for x in err.get("loc", ())) or "?"
        parts.append(f"{loc}: {err.get('msg')}")
    return "; ".join(parts)

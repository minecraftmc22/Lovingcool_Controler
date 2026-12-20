"""插件管理器:扫描内置与用户插件目录、加载 / 卸载、启用 / 禁用、zip 安装、在线插件市场。"""
from __future__ import annotations

import importlib.util
import io
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import threading
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from app.fetch_url import FetchError, fetch_bytes, fetch_json, resolve_url
from app.plugins.api import API_VERSION, PluginAPI, SceneDef
from app.sensors.base import SENSORS, TEXT_SENSORS, SensorDef, TextSensorDef
from app.storage.settings_store import SettingsStore

log = logging.getLogger(__name__)

ID_RE = re.compile(r"^[a-z0-9][a-z0-9_\-]{0,40}$")
SCENE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-]{0,40}$")
MAX_ZIP_BYTES = 8 * 1024 * 1024
MAX_UNZIPPED_BYTES = 20 * 1024 * 1024
MAX_ZIP_FILES = 500


class PluginError(Exception):
    """给用户看的插件错误。"""


@dataclass
class PluginRecord:
    id: str
    manifest: dict
    dir: Path
    source: str                              # "builtin" | "user"
    enabled: bool = True
    loaded: bool = False
    error: str | None = None
    sensors: list[str] = field(default_factory=list)
    text_sensors: list[str] = field(default_factory=list)
    scenes: list[str] = field(default_factory=list)
    api: PluginAPI | None = None
    module_name: str | None = None


class PluginManager:
    def __init__(self, user_dir: Path, builtin_dir: Path, store: SettingsStore, bus=None,
                 data_root: Path | None = None) -> None:
        self.user_dir = Path(user_dir)
        self.builtin_dir = Path(builtin_dir)
        self.store = store
        self.data_root = Path(data_root) if data_root is not None else self.user_dir.parent / "plugin_data"
        self._bus = bus
        self._lock = threading.RLock()
        self._records: dict[str, PluginRecord] = {}
        self._scenes: dict[tuple[str, str], SceneDef] = {}
        self._sensor_owner: dict[str, str] = {}
        self._text_sensor_owner: dict[str, str] = {}
        self._module_seq = 0

    # ------------------------------------------------------------------ 加载 / 卸载
    def load_all(self) -> None:
        """(重新)扫描两个插件目录,加载所有已启用的插件。可在运行中随时调用以拾取手动放进目录的插件。"""
        with self._lock:
            for rec in self._records.values():
                self._unload_one(rec)
            self._records.clear()
            self._scenes.clear()
            self._sensor_owner = {}
            self._text_sensor_owner = {}
            disabled = set(self.store.settings.disabled_plugins)
            for rec in self._discover():
                rec.enabled = rec.id not in disabled
                self._records[rec.id] = rec
                if rec.enabled and rec.error is None:
                    self._load_one(rec)
            self._publish()

    def reload_all(self) -> None:
        self.load_all()

    def unload_all(self) -> None:
        with self._lock:
            for rec in self._records.values():
                self._unload_one(rec)
            self._records.clear()
            self._scenes.clear()
            self._sensor_owner = {}
            self._text_sensor_owner = {}

    def enable(self, plugin_id: str) -> dict:
        with self._lock:
            rec = self._require(plugin_id)
            self._set_disabled(plugin_id, False)
            rec.enabled = True
            if not rec.loaded:
                self._load_one(rec)
            self._publish()
            return self._record_dict(rec)

    def disable(self, plugin_id: str) -> dict:
        with self._lock:
            rec = self._require(plugin_id)
            self._set_disabled(plugin_id, True)
            rec.enabled = False
            self._unload_one(rec)
            rec.error = None
            self._publish()
            return self._record_dict(rec)

    def reload(self, plugin_id: str) -> dict:
        with self._lock:
            rec = self._require(plugin_id)
            if not rec.enabled:
                raise PluginError("插件已禁用,请先启用再重载。")
            self._unload_one(rec)
            self._load_one(rec)
            self._publish()
            return self._record_dict(rec)

    def uninstall(self, plugin_id: str) -> None:
        with self._lock:
            rec = self._require(plugin_id)
            if rec.source != "user":
                raise PluginError("内置插件不能卸载,可以禁用它。")
            self._unload_one(rec)
            self._set_disabled(plugin_id, False)
            self._records.pop(plugin_id, None)
            shutil.rmtree(rec.dir, ignore_errors=True)
            self._publish()

    # ------------------------------------------------------------------ 查询
    def snapshot(self) -> dict:
        with self._lock:
            items = [self._record_dict(r) for r in sorted(self._records.values(),
                                                          key=lambda r: (r.source != "builtin", r.id.lower()))]
            return {"items": items, "dirs": {"user": str(self.user_dir), "builtin": str(self.builtin_dir)}}

    def scenes(self) -> list[dict]:
        with self._lock:
            return [self._scene_dict(d) for d in self._scenes.values()]

    def get_scene(self, plugin_id: str, scene_id: str) -> SceneDef | None:
        with self._lock:
            return self._scenes.get((plugin_id, scene_id))

    def sensor_samplers(self) -> list[tuple[str, object]]:
        """当前已加载插件注册的数值传感器:(键, sample 函数)。采样线程每轮调用。"""
        with self._lock:
            out = []
            for rec in self._records.values():
                if rec.loaded and rec.api is not None:
                    for s in rec.api.sensors:
                        if self._sensor_owner.get(s.key) == rec.id:
                            out.append((s.key, s.sample))
            return out

    def text_sensor_samplers(self) -> list[tuple[str, object]]:
        """当前已加载插件注册的文本传感器:(键, sample 函数, 返回字符串或 None)。"""
        with self._lock:
            out = []
            for rec in self._records.values():
                if rec.loaded and rec.api is not None:
                    for s in rec.api.text_sensors:
                        if self._text_sensor_owner.get(s.key) == rec.id:
                            out.append((s.key, s.sample))
            return out

    # ------------------------------------------------------------------ 在线市场
    def marketplace(self, index_url: str | None = None) -> dict:
        url, entries = self._market_entries(index_url)
        with self._lock:
            records = dict(self._records)
        for e in entries:
            rec = records.get(e["id"])
            e["installed"] = rec is not None
            e["installedVersion"] = rec.manifest.get("version") if rec else None
            e["source"] = rec.source if rec else None
            e["updateAvailable"] = bool(rec and _version_newer(e["version"], rec.manifest.get("version", "0")))
        return {"url": url, "configured": True, "items": entries}

    def install_from_market(self, plugin_id: str, index_url: str | None = None) -> dict:
        _, entries = self._market_entries(index_url)
        entry = next((e for e in entries if e["id"] == plugin_id), None)
        if entry is None:
            raise PluginError(f"插件市场里没有 id 为「{plugin_id}」的插件。")
        data = fetch_bytes(entry["download"], max_bytes=MAX_ZIP_BYTES)
        return self.install_zip(data)

    # ------------------------------------------------------------------ zip 安装
    def install_zip(self, data: bytes, *, enable: bool = True) -> dict:
        """安装一个插件 zip(plugin.json 在 zip 根目录或唯一的顶层目录里)。返回插件信息(可能带加载错误)。"""
        manifest, files = _read_plugin_zip(data)
        pid = manifest["id"]
        with self._lock:
            self.user_dir.mkdir(parents=True, exist_ok=True)
            tmp = Path(tempfile.mkdtemp(prefix=".install-", dir=self.user_dir))
            try:
                for name, content in files.items():
                    target = tmp / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(content)
                target_dir = self.user_dir / pid
                existing = self._records.get(pid)
                if existing is not None:
                    self._unload_one(existing)
                    self._records.pop(pid, None)
                if target_dir.exists():
                    shutil.rmtree(target_dir)
                os.replace(tmp, target_dir)
            except BaseException:
                shutil.rmtree(tmp, ignore_errors=True)
                raise
            rec = PluginRecord(id=pid, manifest=manifest, dir=target_dir, source="user")
            self._records[pid] = rec
            if enable:
                self._set_disabled(pid, False)
                rec.enabled = True
                self._load_one(rec)
            self._publish()
            return self._record_dict(rec)

    # ------------------------------------------------------------------ 内部:发现与加载
    def _discover(self) -> list[PluginRecord]:
        records: dict[str, PluginRecord] = {}
        for source, root in (("builtin", self.builtin_dir), ("user", self.user_dir)):
            if not root.is_dir():
                continue
            for d in sorted(root.iterdir()):
                if not d.is_dir() or d.name.startswith("."):
                    continue
                try:
                    rec = self._discover_one(d, source)
                except Exception as e:              # 单目录出错不影响其它插件
                    log.warning("扫描插件目录 %s 失败: %s", d, e)
                    continue
                if rec is not None:
                    records[rec.id] = rec            # 用户目录后扫,同 id 覆盖内置
        return list(records.values())

    def _discover_one(self, d: Path, source: str) -> PluginRecord | None:
        mpath = d / "plugin.json"
        if not mpath.is_file():
            return None
        fallback = d.name if ID_RE.match(d.name) else None
        try:
            raw = json.loads(mpath.read_text(encoding="utf-8-sig"))
            manifest = self._validate_manifest(raw, fallback_id=fallback)
        except (OSError, ValueError, PluginError) as e:
            if fallback is None:
                log.warning("插件目录 %s 无效: %s", d, e)
                return None
            return PluginRecord(id=fallback, manifest={"id": fallback, "name": fallback, "version": "?"},
                                dir=d, source=source, error=f"plugin.json 无效:{e}")
        return PluginRecord(id=manifest["id"], manifest=manifest, dir=d, source=source)

    def _validate_manifest(self, raw, *, fallback_id: str | None) -> dict:
        return _validate_manifest(raw, fallback_id=fallback_id)

    def _load_one(self, rec: PluginRecord) -> None:
        try:
            manifest = self._validate_manifest(rec.manifest, fallback_id=rec.id)
        except PluginError as e:
            rec.error, rec.loaded = str(e), False
            return
        rec.manifest = manifest
        entry = rec.dir / manifest["entry"]
        if not entry.is_file():
            rec.error, rec.loaded = f"找不到入口文件 {manifest['entry']}", False
            return
        self._module_seq += 1
        mod_name = f"llk_plugin_{rec.id.replace('-', '_')}_{self._module_seq}"
        spec = importlib.util.spec_from_file_location(mod_name, entry)
        if spec is None or spec.loader is None:
            rec.error, rec.loaded = f"无法加载入口文件 {manifest['entry']}", False
            return
        module = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = module
        api = PluginAPI(rec.id, rec.dir, self.data_root / rec.id)
        try:
            self.data_root.joinpath(rec.id).mkdir(parents=True, exist_ok=True)
            sys.path.insert(0, str(rec.dir))
            try:
                spec.loader.exec_module(module)
            finally:
                try:
                    sys.path.remove(str(rec.dir))
                except ValueError:
                    pass
            setup = getattr(module, "setup", None) or getattr(module, "register", None)
            if not callable(setup):
                raise PluginError("入口文件需要定义 setup(api) 函数")
            setup(api)
            self._commit(rec, api, mod_name)
            rec.loaded, rec.error = True, None
            log.info("已加载插件 %s %s", rec.id, manifest["version"])
        except Exception as e:
            log.warning("加载插件 %s 失败: %s", rec.id, e)
            self._run_unload_hooks(api)
            sys.modules.pop(mod_name, None)
            rec.api = None
            rec.module_name = None
            rec.sensors = []
            rec.text_sensors = []
            rec.scenes = []
            rec.loaded = False
            rec.error = str(e) if isinstance(e, PluginError) else f"{type(e).__name__}: {e}"

    def _commit(self, rec: PluginRecord, api: PluginAPI, mod_name: str) -> None:
        seen: set[str] = set()
        for s in api.sensors:
            if s.key in SENSORS or s.key in TEXT_SENSORS or s.key in seen:
                raise PluginError(f"传感器键冲突:「{s.key}」已经存在")
            seen.add(s.key)
        for s in api.text_sensors:
            if s.key in SENSORS or s.key in TEXT_SENSORS or s.key in seen:
                raise PluginError(f"传感器键冲突:「{s.key}」已经存在")
            seen.add(s.key)
        for sid in api.scenes:
            if not SCENE_ID_RE.match(sid):
                raise PluginError(f"画面源 id「{sid}」无效(只能用字母、数字、下划线和连字符)")
        name = rec.manifest.get("name") or rec.id
        for s in api.sensors:
            SENSORS[s.key] = SensorDef(s.key, s.label, s.unit, s.group, minimum=s.minimum, maximum=s.maximum,
                                       percent=s.percent, decimals=s.decimals, auto_unit=s.auto_unit)
            self._sensor_owner[s.key] = rec.id
            rec.sensors.append(s.key)
        for s in api.text_sensors:
            TEXT_SENSORS[s.key] = TextSensorDef(s.key, s.label, s.group)
            self._text_sensor_owner[s.key] = rec.id
            rec.text_sensors.append(s.key)
        for sid, scene in api.scenes.items():
            scene.plugin_id, scene.plugin_name = rec.id, name
            self._scenes[(rec.id, sid)] = scene
            rec.scenes.append(sid)
        rec.api, rec.module_name = api, mod_name

    def _unload_one(self, rec: PluginRecord) -> None:
        if rec.api is not None:
            self._run_unload_hooks(rec.api)
        for key in rec.sensors:
            if self._sensor_owner.get(key) == rec.id:
                SENSORS.pop(key, None)
                self._sensor_owner.pop(key, None)
        for key in rec.text_sensors:
            if self._text_sensor_owner.get(key) == rec.id:
                TEXT_SENSORS.pop(key, None)
                self._text_sensor_owner.pop(key, None)
        for sid in rec.scenes:
            self._scenes.pop((rec.id, sid), None)
        mod = rec.module_name
        if mod:
            for name in [n for n in sys.modules if n == mod or n.startswith(mod + ".")]:
                sys.modules.pop(name, None)
        rec.api = None
        rec.module_name = None
        rec.sensors = []
        rec.text_sensors = []
        rec.scenes = []
        rec.loaded = False

    @staticmethod
    def _run_unload_hooks(api: PluginAPI) -> None:
        for fn in api.unload_hooks:
            try:
                fn()
            except Exception:
                log.exception("插件 %s 的卸载回调出错", api.plugin_id)

    # ------------------------------------------------------------------ 内部:杂项
    def _require(self, plugin_id: str) -> PluginRecord:
        rec = self._records.get(plugin_id)
        if rec is None:
            raise PluginError(f"没有找到插件「{plugin_id}」")
        return rec

    def _set_disabled(self, plugin_id: str, disabled: bool) -> None:
        current = list(self.store.settings.disabled_plugins)
        if disabled and plugin_id not in current:
            current.append(plugin_id)
        elif not disabled and plugin_id in current:
            current.remove(plugin_id)
        else:
            return
        self.store.update({"disabled_plugins": current})

    def _market_entries(self, index_url: str | None) -> tuple[str, list[dict]]:
        url = (index_url or self.store.settings.plugin_index_url or "").strip()
        if not url:
            raise FetchError("还没有配置在线插件索引地址。")
        data = fetch_json(url)
        items = data.get("plugins") if isinstance(data, dict) else data if isinstance(data, list) else None
        if not isinstance(items, list):
            raise FetchError('插件索引格式错误:需要 {"plugins": [...]} 或数组')
        out = []
        for raw in items:
            if not isinstance(raw, dict):
                continue
            pid = str(raw.get("id") or "").strip()
            download = raw.get("download")
            if not ID_RE.match(pid) or not download:
                continue
            out.append({
                "id": pid, "name": str(raw.get("name") or pid), "version": str(raw.get("version") or "0.0.0"),
                "description": str(raw.get("description") or ""), "author": str(raw.get("author") or ""),
                "homepage": str(raw.get("homepage") or ""),
                "download": resolve_url(str(download), url),
            })
        return url, out

    def _record_dict(self, rec: PluginRecord) -> dict:
        m = rec.manifest
        scenes = []
        for sid in rec.scenes:
            d = self._scenes.get((rec.id, sid))
            if d is not None:
                scenes.append(self._scene_dict(d))
        sensors = []
        if rec.api is not None:
            sensors = [{"key": s.key, "label": s.label, "unit": s.unit, "group": s.group, "kind": "number"}
                       for s in rec.api.sensors]
            sensors += [{"key": s.key, "label": s.label, "unit": "", "group": s.group, "kind": "text"}
                        for s in rec.api.text_sensors]
        return {
            "id": rec.id, "name": m.get("name") or rec.id, "version": m.get("version") or "0.0.0",
            "description": m.get("description") or "", "author": m.get("author") or "",
            "homepage": m.get("homepage") or "", "usage": m.get("usage") or "",
            "source": rec.source, "builtin": rec.source == "builtin",
            "enabled": rec.enabled, "loaded": rec.loaded, "error": rec.error,
            "sensors": sensors, "scenes": scenes,
        }

    @staticmethod
    def _scene_dict(d: SceneDef) -> dict:
        return {"plugin_id": d.plugin_id, "plugin_name": d.plugin_name, "id": d.id, "name": d.name,
                "description": d.description, "fps": d.fps}

    def _publish(self) -> None:
        if self._bus is not None:
            try:
                snap = self.snapshot()
                snap["scenes"] = self.scenes()
                self._bus.publish("plugins", snap)
            except Exception:
                log.debug("发布插件事件失败", exc_info=True)


def _version_newer(a: str, b: str) -> bool:
    def tup(v):
        return tuple(int(n) for n in re.findall(r"\d+", str(v))[:4])
    return tup(a) > tup(b)


def _read_plugin_zip(data: bytes) -> tuple[dict, dict[str, bytes]]:
    """校验插件 zip,返回 (manifest, {相对路径: 内容})。拒绝路径穿越、符号链接和过大的包。"""
    if len(data) > MAX_ZIP_BYTES:
        raise PluginError(f"插件包超过 {MAX_ZIP_BYTES // 1024 // 1024} MB 上限。")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise PluginError("不是有效的 zip 文件。") from None
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_FILES:
            raise PluginError(f"zip 里文件太多(上限 {MAX_ZIP_FILES} 个)。")
        names: dict[str, zipfile.ZipInfo] = {}
        total = 0
        for info in infos:
            name = info.filename.replace("\\", "/")
            if name.endswith("/"):
                continue
            parts = PurePosixPath(name).parts
            if not parts or name.startswith("/") or ".." in parts or ":" in parts[0]:
                raise PluginError(f"zip 内含非法路径:{name}")
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise PluginError(f"zip 内含符号链接:{name}")
            total += info.file_size
            if total > MAX_UNZIPPED_BYTES:
                raise PluginError(f"解压后体积超过 {MAX_UNZIPPED_BYTES // 1024 // 1024} MB 上限。")
            names[name] = info
        prefix = ""
        if "plugin.json" not in names:
            roots = {PurePosixPath(n).parts[0] for n in names}
            if len(roots) == 1:
                only = next(iter(roots))
                if any(len(PurePosixPath(n).parts) > 1 for n in names):
                    prefix = only + "/"
        rel = {n[len(prefix):]: info for n, info in names.items()}
        if "plugin.json" not in rel:
            raise PluginError("插件包里没有 plugin.json。")
        try:
            raw = json.loads(zf.read(rel["plugin.json"]).decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError) as e:
            raise PluginError(f"plugin.json 无法解析:{e}") from None
        folder = PurePosixPath(next(iter(rel))).parts[0] if prefix else ""
        manifest = _validate_manifest(raw, fallback_id=folder or None)
        entry = manifest["entry"]
        if entry not in rel:
            raise PluginError(f"找不到入口文件:{entry}")
        files: dict[str, bytes] = {}
        for name, info in rel.items():
            files[name] = zf.read(info)
        return manifest, files


def _validate_manifest(raw, *, fallback_id: str | None) -> dict:
    """校验并规范化 plugin.json(目录发现与 zip 安装共用)。"""
    if not isinstance(raw, dict):
        raise PluginError("plugin.json 必须是一个 JSON 对象")
    pid = str(raw.get("id") or fallback_id or "").strip()
    if not ID_RE.match(pid):
        raise PluginError("id 只能用小写字母、数字、下划线和连字符(以字母或数字开头,最长 41 个字符)")
    api_version = raw.get("api_version", API_VERSION)
    try:
        api_version = int(api_version)
    except (TypeError, ValueError):
        raise PluginError("api_version 必须是整数") from None
    if api_version != API_VERSION:
        raise PluginError(f"插件 API 版本 {api_version} 不受支持(本程序支持 {API_VERSION})")
    entry = str(raw.get("entry") or "plugin.py").strip()
    parts = PurePosixPath(entry.replace("\\", "/")).parts
    if not parts or entry.startswith("/") or ".." in parts or ":" in parts[0]:
        raise PluginError("entry 必须是插件目录内的相对路径")
    return {
        "id": pid,
        "name": str(raw.get("name") or pid),
        "version": str(raw.get("version") or "0.0.0"),
        "description": str(raw.get("description") or ""),
        "author": str(raw.get("author") or ""),
        "homepage": str(raw.get("homepage") or ""),
        "usage": str(raw.get("usage") or ""),
        "entry": entry.replace("\\", "/"),
        "api_version": api_version,
    }

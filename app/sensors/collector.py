"""采样线程:按设置里的间隔轮询各提供者,维护"当前快照"和每个传感器的历史(折线图用)。"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from typing import Protocol

from app.sensors.base import SENSORS, TEXT_SENSORS, Sample
from app.storage.settings_store import SettingsStore

log = logging.getLogger(__name__)

HISTORY_MAX = 1200          # 1 Hz 下约 20 分钟


class Provider(Protocol):
    name: str

    def sample(self) -> tuple[dict[str, float], dict[str, list[float]]]: ...


class SensorCollector:
    def __init__(self, store: SettingsStore, providers: list[Provider] | None = None, plugin_manager=None) -> None:
        self._store = store
        self._plugin_manager = plugin_manager
        if providers is None:
            from app.sensors.nvml_provider import NvmlProvider
            from app.sensors.psutil_provider import PsutilProvider
            providers = [PsutilProvider(), NvmlProvider()]
        self._providers = providers
        self._lock = threading.Lock()
        self._current = Sample()
        self._index = 0
        self._ever: set[str] = set()      # 至少读到过一次的键(判断传感器是否可用)
        self._history: dict[str, deque] = {k: deque(maxlen=HISTORY_MAX) for k in SENSORS if k != "cpu.cores"}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def providers(self) -> list[str]:
        return [p.name for p in self._providers]

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="llk-sensors", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while True:
            interval = max(0.2, float(self._store.settings.sensor_interval))
            try:
                self.tick()
            except Exception:
                log.exception("传感器采样出错")
            if self._stop.wait(interval):
                return

    def tick(self) -> Sample:
        """采一轮。providers 里按设置跳过 NVIDIA。"""
        enabled_nvidia = self._store.settings.nvidia_enabled
        values: dict[str, float] = {}
        lists: dict[str, list[float]] = {}
        texts: dict[str, str] = {}
        available: set[str] = set()
        for p in self._providers:
            if p.name == "nvidia" and not enabled_nvidia:
                continue
            try:
                vals, cols = p.sample()
            except Exception as e:
                log.debug("提供者 %s 采样失败: %s", p.name, e)
                continue
            values.update(vals)
            lists.update(cols)
            available.update(vals)
            available.update(cols)
        # 插件注册的传感器:每次采样时向插件管理器要最新的 sample 函数(插件可随时启停)
        if self._plugin_manager is not None:
            try:
                samplers = self._plugin_manager.sensor_samplers()
            except Exception as e:
                log.debug("读取插件传感器失败: %s", e)
                samplers = []
            for key, fn in samplers:
                try:
                    v = fn()
                    if v is None:
                        continue
                    values[key] = float(v)
                    available.add(key)
                except Exception as e:
                    log.debug("插件传感器 %s 采样失败: %s", key, e)
            try:
                text_samplers = self._plugin_manager.text_sensor_samplers()
            except Exception as e:
                log.debug("读取插件文本传感器失败: %s", e)
                text_samplers = []
            for key, fn in text_samplers:
                try:
                    v = fn()
                    if v is None:
                        continue
                    texts[key] = str(v)
                    available.add(key)
                except Exception as e:
                    log.debug("插件文本传感器 %s 采样失败: %s", key, e)
        now = time.time()
        with self._lock:
            self._index += 1
            self._current = Sample(t=now, index=self._index, values=values, lists=lists, texts=texts,
                                   available=frozenset(available))
            for k, v in values.items():
                if k == "cpu.cores":
                    continue
                if k not in self._history:           # 插件新注册的传感器:补上历史队列
                    self._history[k] = deque(maxlen=HISTORY_MAX)
                self._history[k].append((now, v))
            self._ever.update(available)
        return self._current

    def snapshot(self) -> Sample:
        with self._lock:
            return self._current

    def history(self, key: str, window: float, now: float | None = None) -> list[tuple[float, float]]:
        """最近 window 秒的 (时间, 数值)。"""
        if key not in self._history:
            return []
        now = time.time() if now is None else now
        with self._lock:
            return [(t, v) for t, v in self._history[key] if t >= now - window]

    def available(self, key: str) -> bool:
        return key in self._ever

    def definitions(self) -> list[dict]:
        cur = self.snapshot()
        out = []
        for d in SENSORS.values():
            out.append({
                "key": d.key, "label": d.label, "unit": d.unit, "group": d.group, "percent": d.percent,
                "minimum": d.minimum, "maximum": d.maximum, "decimals": d.decimals, "autoUnit": d.auto_unit,
                "available": d.key in self._ever, "kind": "number",
                "value": cur.values.get(d.key) if d.key != "cpu.cores" else cur.lists.get("cpu.cores"),
            })
        for d in TEXT_SENSORS.values():
            out.append({
                "key": d.key, "label": d.label, "unit": "", "group": d.group, "percent": False,
                "minimum": 0, "maximum": 1, "decimals": 0, "autoUnit": False,
                "available": d.key in self._ever, "kind": "text", "value": cur.texts.get(d.key),
            })
        return out

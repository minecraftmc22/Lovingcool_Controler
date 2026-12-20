"""psutil 提供者:CPU / 内存 / 系统盘 / 网速 / 电池。不需要管理员权限。

cpu_percent(interval=None) 靠与上一次调用的差值计算,所以第一次调用只用来"打底"。
"""
from __future__ import annotations

import os
import time

import psutil


class PsutilProvider:
    name = "psutil"

    def __init__(self) -> None:
        self._disk_path = (os.environ.get("SystemDrive") or "C:") + os.sep
        self._net = psutil.net_io_counters()
        self._t = time.monotonic()
        self._primed = False
        self._core_count = psutil.cpu_count(logical=True) or 1

    def sample(self) -> tuple[dict[str, float], dict[str, list[float]]]:
        values: dict[str, float] = {}
        lists: dict[str, list[float]] = {}
        try:
            cores = psutil.cpu_percent(percpu=True)
            if cores:
                values["cpu.usage"] = sum(cores) / len(cores)
                lists["cpu.cores"] = [float(c) for c in cores]
        except Exception:
            pass
        try:
            freq = psutil.cpu_freq()
            if freq and freq.current:
                values["cpu.freq"] = float(freq.current)
        except Exception:
            pass
        try:
            temps = psutil.sensors_temperatures()
            for name in ("coretemp", "k10temp", "cpu_thermal", "cpu-thermal", "acpitz"):
                if temps.get(name):
                    values["cpu.temp"] = float(temps[name][0].current)
                    break
        except Exception:
            pass
        try:
            vm = psutil.virtual_memory()
            values["mem.percent"] = float(vm.percent)
            values["mem.used"] = vm.used / 2 ** 30
            values["mem.total"] = vm.total / 2 ** 30
            sw = psutil.swap_memory()
            values["swap.percent"] = float(sw.percent)
        except Exception:
            pass
        try:
            du = psutil.disk_usage(self._disk_path)
            values["disk.percent"] = float(du.percent)
            values["disk.used"] = du.used / 2 ** 30
            values["disk.total"] = du.total / 2 ** 30
        except Exception:
            pass
        try:
            net = psutil.net_io_counters()
            now = time.monotonic()
            dt = now - self._t
            if dt > 0:
                values["net.down"] = max(0.0, (net.bytes_recv - self._net.bytes_recv) / dt)
                values["net.up"] = max(0.0, (net.bytes_sent - self._net.bytes_sent) / dt)
            self._net, self._t = net, now
        except Exception:
            pass
        try:
            bat = psutil.sensors_battery()
            if bat is not None:
                values["battery.percent"] = float(bat.percent)
        except (AttributeError, OSError):
            pass
        return values, lists

    @property
    def core_count(self) -> int:
        return self._core_count

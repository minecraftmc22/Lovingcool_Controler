"""NVIDIA 显卡提供者(可选):通过 NVML(nvidia-ml-py)读占用 / 温度 / 显存 / 风扇 / 功耗 / 频率。

没有 NVIDIA 显卡或驱动时,所有接口都安静地报告"不可用",不影响其它功能。
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)

try:
    import pynvml as nvml
except Exception:  # pragma: no cover - 没装 / 平台不支持
    nvml = None


def nvml_available() -> bool:
    if nvml is None:
        return False
    try:
        nvml.nvmlInit()
        count = nvml.nvmlDeviceGetCount()
        nvml.nvmlShutdown()
        return count > 0
    except Exception:
        return False


class NvmlProvider:
    name = "nvidia"

    def __init__(self) -> None:
        self._handle = None
        self._failed = False

    def _open(self):
        if self._handle is None and not self._failed:
            try:
                nvml.nvmlInit()
                self._handle = nvml.nvmlDeviceGetHandleByIndex(0)
            except Exception as e:
                self._failed = True
                log.info("NVIDIA NVML 不可用: %s", e)
        return self._handle

    def sample(self) -> tuple[dict[str, float], dict[str, list[float]]]:
        values: dict[str, float] = {}
        h = self._open()
        if h is None:
            return values, {}
        try:
            util = nvml.nvmlDeviceGetUtilizationRates(h)
            values["gpu.usage"] = float(util.gpu)
            values["gpu.temp"] = float(nvml.nvmlDeviceGetTemperature(h, nvml.NVML_TEMPERATURE_GPU))
            mem = nvml.nvmlDeviceGetMemoryInfo(h)
            values["gpu.vram"] = mem.used / 2 ** 30
            values["gpu.vram_total"] = mem.total / 2 ** 30
        except Exception as e:
            log.debug("读取 NVIDIA 传感器失败: %s", e)
            return values, {}
        for key, fn in (("gpu.fan", lambda: nvml.nvmlDeviceGetFanSpeed(h)),
                        ("gpu.power", lambda: nvml.nvmlDeviceGetPowerUsage(h) / 1000.0),
                        ("gpu.clock", lambda: nvml.nvmlDeviceGetClockInfo(h, nvml.NVML_CLOCK_GRAPHICS))):
            try:
                values[key] = float(fn())
            except Exception:
                pass
        return values, {}

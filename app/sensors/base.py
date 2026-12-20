"""传感器定义与通用数据结构。各提供者(psutil / NVIDIA)只负责产出 {key: 数值}。"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class SensorDef:
    key: str
    label: str
    unit: str          # 为空表示"自动单位"(网速按 B/s 存,显示时换算)
    group: str         # cpu / mem / disk / net / gpu / battery
    minimum: float = 0.0
    maximum: float = 100.0
    percent: bool = False
    decimals: int = 0
    auto_unit: bool = False


SENSORS: dict[str, SensorDef] = {d.key: d for d in [
    SensorDef("cpu.usage", "CPU 占用", "%", "cpu", percent=True),
    SensorDef("cpu.cores", "各核心占用", "%", "cpu", percent=True),
    SensorDef("cpu.freq", "CPU 频率", "MHz", "cpu", minimum=0, maximum=6000),
    SensorDef("cpu.temp", "CPU 温度", "°C", "cpu", minimum=0, maximum=120),
    SensorDef("mem.percent", "内存占用", "%", "mem", percent=True),
    SensorDef("mem.used", "已用内存", "GB", "mem", minimum=0, maximum=128, decimals=1),
    SensorDef("mem.total", "内存总量", "GB", "mem", minimum=0, maximum=256, decimals=1),
    SensorDef("swap.percent", "虚拟内存占用", "%", "mem", percent=True),
    SensorDef("disk.percent", "系统盘占用", "%", "disk", percent=True),
    SensorDef("disk.used", "系统盘已用", "GB", "disk", minimum=0, maximum=16384, decimals=1),
    SensorDef("disk.total", "系统盘容量", "GB", "disk", minimum=0, maximum=16384, decimals=1),
    SensorDef("net.down", "下载速度", "", "net", auto_unit=True),
    SensorDef("net.up", "上传速度", "", "net", auto_unit=True),
    SensorDef("battery.percent", "电池电量", "%", "battery", percent=True),
    SensorDef("gpu.usage", "显卡占用", "%", "gpu", percent=True),
    SensorDef("gpu.temp", "显卡温度", "°C", "gpu", minimum=0, maximum=120),
    SensorDef("gpu.vram", "显存已用", "GB", "gpu", minimum=0, maximum=64, decimals=1),
    SensorDef("gpu.vram_total", "显存总量", "GB", "gpu", minimum=0, maximum=64, decimals=1),
    SensorDef("gpu.fan", "显卡风扇", "%", "gpu", percent=True),
    SensorDef("gpu.power", "显卡功耗", "W", "gpu", minimum=0, maximum=800, decimals=1),
    SensorDef("gpu.clock", "显卡核心频率", "MHz", "gpu", minimum=0, maximum=4000),
]}

GROUPS: list[tuple[str, str]] = [("cpu", "处理器"), ("mem", "内存"), ("gpu", "显卡"), ("disk", "磁盘"),
                                 ("net", "网络"), ("battery", "电池")]


@dataclass(frozen=True)
class TextSensorDef:
    """文本传感器(插件注册的字符串值,如地图名 / MVP 玩家 / 原因);只能用于「传感器数值」控件。"""

    key: str
    label: str
    group: str = "plugin"


TEXT_SENSORS: dict[str, TextSensorDef] = {}


@dataclass
class Sample:
    """一次采样的结果。values 是标量,lists 是列表型(各核心占用),texts 是文本传感器,available 是这一轮真有读数的键。"""

    t: float = 0.0
    index: int = 0
    values: dict[str, float] = field(default_factory=dict)
    lists: dict[str, list[float]] = field(default_factory=dict)
    texts: dict[str, str] = field(default_factory=dict)
    available: frozenset = frozenset()

    def get(self, key: str, default=None):
        return self.values.get(key, default)

    def get_text(self, key: str, default=None):
        return self.texts.get(key, default)

    @classmethod
    def sample(cls) -> Sample:
        """给缩略图 / 非实时预览用的假数据:让画面看起来有意义。"""
        import time
        return cls(t=time.time(), index=1,
                   values={"cpu.usage": 37.0, "cpu.freq": 4200.0, "cpu.temp": 52.0, "mem.percent": 58.0,
                           "mem.used": 18.6, "mem.total": 32.0, "swap.percent": 12.0, "disk.percent": 61.0,
                           "disk.used": 610.0, "disk.total": 1000.0, "net.down": 2_450_000.0, "net.up": 310_000.0,
                           "battery.percent": 88.0, "gpu.usage": 44.0, "gpu.temp": 61.0, "gpu.vram": 4.2,
                           "gpu.vram_total": 12.0, "gpu.fan": 38.0, "gpu.power": 120.5, "gpu.clock": 2100.0},
                   lists={"cpu.cores": [22, 48, 91, 35, 60, 18, 74, 41, 30, 55, 83, 27, 66, 44, 12, 39]},
                   available=frozenset(SENSORS))


def format_sensor(defn: SensorDef, value, unit: str | None = None, decimals: int | None = None) -> str:
    """数值 → 画面上的文字。unit 为空串表示不带单位,None 表示用定义里的单位。"""
    if value is None:
        return "--"
    if defn.auto_unit:
        text, u = _auto_speed(float(value))
    else:
        d = defn.decimals if decimals is None else decimals
        text = f"{float(value):.{d}f}"
        u = defn.unit
    if unit is None:
        return f"{text}{u}" if u else text
    return f"{text}{unit}" if unit else text


def _auto_speed(bps: float) -> tuple[str, str]:
    for factor, u in ((1024 ** 3, "GB/s"), (1024 ** 2, "MB/s"), (1024, "KB/s")):
        if bps >= factor:
            return f"{bps / factor:.1f}", u
    return f"{bps:.0f}", "B/s"


def ratio(defn: SensorDef, value) -> float:
    """把数值折算成 0~1(进度条 / 环形仪表 / 折线图用)。"""
    if value is None:
        return 0.0
    span = defn.maximum - defn.minimum
    if span <= 0:
        return 0.0
    return max(0.0, min(1.0, (float(value) - defn.minimum) / span))

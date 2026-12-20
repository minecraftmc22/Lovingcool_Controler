"""插件 API v1:插件模块定义 setup(api),用下面的方法注册传感器、画面源和卸载回调。

示例:

    def setup(api):
        api.add_sensor("plugin.uptime", "系统运行时间", sample=lambda: 12.5, unit="小时",
                       minimum=0, maximum=1000, decimals=1)

        def render(ctx):            # ctx.size=(宽,高)  ctx.now=时间戳  ctx.sample=传感器快照
            from PIL import Image
            return Image.new("RGB", ctx.size, (10, 20, 40))

        api.add_scene("solid", "纯色画面", render, description="一块深蓝色", fps=5)
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

API_VERSION = 1


@dataclass
class SceneContext:
    """传给画面源 render(ctx) 的上下文。"""

    size: tuple[int, int]                 # 屏幕分辨率
    now: float                            # 当前时间(time.time())
    sample: object                        # 传感器快照(app.sensors.base.Sample)
    plugin_id: str = ""


@dataclass
class SceneDef:
    id: str
    name: str
    description: str
    fps: float
    render: Callable[[SceneContext], object]     # 返回 PIL.Image 或 JPEG bytes
    plugin_id: str = ""
    plugin_name: str = ""


@dataclass
class SensorRegistration:
    key: str
    label: str
    sample: Callable[[], float | None]
    unit: str = ""
    group: str = "plugin"
    minimum: float = 0.0
    maximum: float = 100.0
    percent: bool = False
    decimals: int = 0
    auto_unit: bool = False


@dataclass
class TextSensorRegistration:
    """文本传感器:sample() 返回字符串或 None。在主题里用「传感器数值」控件显示(不支持进度条/仪表/图表)。"""

    key: str
    label: str
    sample: Callable[[], str | None]
    group: str = "plugin"


class PluginAPI:
    """每个插件在加载时拿到一个实例。注册在 setup(api) 返回后由 PluginManager 统一生效。"""

    def __init__(self, plugin_id: str, plugin_dir: Path, data_dir: Path) -> None:
        self.plugin_id = plugin_id
        self.plugin_dir = plugin_dir
        self.data_dir = data_dir                      # 插件可写自己的数据文件到这里(%APPDATA%\Lovingcool_Controler\plugin_data\<id>)
        self.sensors: list[SensorRegistration] = []
        self.text_sensors: list[TextSensorRegistration] = []
        self.scenes: dict[str, SceneDef] = {}
        self.unload_hooks: list[Callable[[], None]] = []

    def add_text_sensor(self, key: str, label: str, sample: Callable[[], str | None], *, group: str = "plugin") -> None:
        """注册一个文本传感器。sample() 返回字符串或 None(不可用 / 暂无数据);键同样建议以 `plugin.` 开头。"""
        if not isinstance(key, str) or not key.strip():
            raise ValueError("add_text_sensor: key 不能为空")
        if not callable(sample):
            raise ValueError("add_text_sensor: sample 必须是函数")
        self.text_sensors.append(TextSensorRegistration(key.strip(), str(label or key), sample, group=group))

    def add_sensor(self, key: str, label: str, sample: Callable[[], float | None], *, unit: str = "",
                   group: str = "plugin", minimum: float = 0.0, maximum: float = 100.0, percent: bool = False,
                   decimals: int = 0, auto_unit: bool = False) -> None:
        """注册一个传感器。传感器键建议以 `plugin.` 开头,避免和内置的冲突;sample() 返回数值或 None(不可用)。"""
        if not isinstance(key, str) or not key.strip():
            raise ValueError("add_sensor: key 不能为空")
        if not callable(sample):
            raise ValueError("add_sensor: sample 必须是函数")
        self.sensors.append(SensorRegistration(key.strip(), str(label or key), sample, unit=unit, group=group,
                                               minimum=float(minimum), maximum=float(maximum), percent=bool(percent),
                                               decimals=int(decimals), auto_unit=bool(auto_unit)))

    def add_scene(self, scene_id: str, name: str, render: Callable[[SceneContext], object], *,
                  description: str = "", fps: float = 10.0) -> None:
        """注册一个插件画面源。render(ctx) 返回 PIL.Image 或 JPEG bytes(返回 None 表示这一拍跳过)。"""
        if not isinstance(scene_id, str) or not scene_id.strip():
            raise ValueError("add_scene: id 不能为空")
        if not callable(render):
            raise ValueError("add_scene: render 必须是函数")
        sid = scene_id.strip()
        self.scenes[sid] = SceneDef(id=sid, name=str(name or sid), description=str(description),
                                    fps=max(1.0, min(60.0, float(fps))), render=render, plugin_id=self.plugin_id)

    def on_unload(self, fn: Callable[[], None]) -> None:
        """注册卸载回调(禁用 / 重载 / 退出时调用)。"""
        if callable(fn):
            self.unload_hooks.append(fn)

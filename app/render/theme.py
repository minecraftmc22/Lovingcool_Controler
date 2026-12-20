"""主题模型:一棵绝对定位的控件树,坐标用设备像素。JSON 读写由 pydantic 负责。"""
from __future__ import annotations

import time
import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

DEFAULT_FONT = "Microsoft YaHei UI"


def new_id() -> str:
    return uuid.uuid4().hex[:10]


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Font(_Base):
    family: str = DEFAULT_FONT
    size: int = Field(default=24, ge=6, le=400)
    weight: int = Field(default=400, ge=100, le=900)     # 400 常规 / 600 半粗 / 700 粗
    italic: bool = False


class Gradient(_Base):
    start: str = "#1B2A4A"
    end: str = "#0B1020"
    angle: int = Field(default=135, ge=0, le=360)       # CSS 语义:0 = 向上,顺时针


class Background(_Base):
    type: Literal["color", "gradient", "image"] = "color"
    color: str = "#0B1020"
    gradient: Gradient = Field(default_factory=Gradient)
    media_id: str | None = None                          # type=image 时的素材
    fit: Literal["cover", "contain", "stretch"] = "cover"


class Animate(_Base):
    """控件动画:文本传感器 trigger 变为非空(或内容变化)时,控件淡入 → 停留 → 淡出,其余时间隐藏。"""

    trigger: str = ""                                       # 文本传感器键(如 plugin.cs2.mvp_name);空 = 不启用
    fade_in: float = Field(default=0.6, ge=0.0, le=30.0)   # 淡入秒数
    hold: float = Field(default=4.0, ge=0.0, le=120.0)     # 完全显示停留秒数
    fade_out: float = Field(default=0.8, ge=0.0, le=30.0)  # 淡出秒数


class WidgetBase(_Base):
    id: str = Field(default_factory=new_id)
    name: str = ""
    x: float = 0
    y: float = 0
    w: float = 100
    h: float = 40
    rotation: float = Field(default=0, ge=-360, le=360)  # 顺时针为正
    opacity: float = Field(default=1.0, ge=0, le=1)
    visible: bool = True
    locked: bool = False
    animate: Animate | None = None
    show_when: str = ""                                     # 可选:文本传感器键;该键有非空文本时才显示此控件


Align = Literal["left", "center", "right"]
VAlign = Literal["top", "middle", "bottom"]


class TextWidget(WidgetBase):
    type: Literal["text"] = "text"
    text: str = "文本"
    font: Font = Field(default_factory=lambda: Font(size=22))
    color: str = "#FFFFFF"
    align: Align = "left"
    valign: VAlign = "top"
    stroke_width: int = Field(default=0, ge=0, le=12)
    stroke_color: str = "#000000"
    shadow: bool = False
    line_spacing: float = Field(default=1.2, ge=0.8, le=3.0)


class ClockWidget(WidgetBase):
    type: Literal["clock"] = "clock"
    time_format: Literal["HH:MM", "HH:MM:SS"] = "HH:MM"
    show_date: bool = True
    date_format: Literal["MM-DD", "YYYY-MM-DD", "M月D日", "M月D日 周X"] = "M月D日 周X"
    font: Font = Field(default_factory=lambda: Font(size=56, weight=600))
    date_font: Font = Field(default_factory=lambda: Font(size=16))
    color: str = "#FFFFFF"
    date_color: str | None = None
    align: Align = "center"
    shadow: bool = False


class SensorWidget(WidgetBase):
    type: Literal["sensor"] = "sensor"
    key: str = "cpu.usage"
    decimals: int | None = Field(default=None, ge=0, le=4)   # None = 按传感器定义
    unit: str | None = None                                   # None = 按定义;"" = 不带单位
    font: Font = Field(default_factory=lambda: Font(size=32, weight=600))
    color: str = "#FFFFFF"
    align: Align = "center"
    label: str = ""                                           # 数值上方的小标题;留空则不显示
    label_font: Font = Field(default_factory=lambda: Font(size=12))
    label_color: str = "#B0B8C8"
    shadow: bool = False


class ProgressWidget(WidgetBase):
    type: Literal["progress"] = "progress"
    key: str = "mem.percent"
    orientation: Literal["horizontal", "vertical"] = "horizontal"
    fg: str = "#4CC2FF"
    bg: str = "#FFFFFF33"
    radius: int = Field(default=4, ge=0, le=200)
    show_value: bool = False
    value_font: Font = Field(default_factory=lambda: Font(size=14))
    value_color: str = "#FFFFFF"


class RingWidget(WidgetBase):
    type: Literal["ring"] = "ring"
    key: str = "cpu.usage"
    fg: str = "#4CC2FF"
    bg: str = "#FFFFFF33"
    thickness: int = Field(default=12, ge=1, le=200)
    start_angle: int = Field(default=-90, ge=-360, le=360)
    sweep: int = Field(default=360, ge=15, le=360)
    show_value: bool = True
    value_font: Font = Field(default_factory=lambda: Font(size=28, weight=600))
    color: str = "#FFFFFF"
    label: str = ""
    label_font: Font = Field(default_factory=lambda: Font(size=12))
    label_color: str = "#B0B8C8"


class LineChartWidget(WidgetBase):
    type: Literal["linechart"] = "linechart"
    keys: list[str] = Field(default_factory=lambda: ["cpu.usage"])
    window: int = Field(default=60, ge=5, le=600)             # 时间窗口(秒)
    colors: list[str] = Field(default_factory=lambda: ["#4CC2FF", "#FFB900", "#FF6B6B", "#6CCB5F"])
    fill: bool = False
    grid: bool = True
    line_width: int = Field(default=2, ge=1, le=12)
    y_min: float | None = None
    y_max: float | None = None
    bg: str = "#00000000"


class CoresWidget(WidgetBase):
    type: Literal["cores"] = "cores"
    columns: int = Field(default=0, ge=0, le=32)              # 0 = 自动
    low_color: str = "#4CC2FF"
    high_color: str = "#FF6B6B"
    bg: str = "#FFFFFF33"
    show_labels: bool = False
    gap: int = Field(default=4, ge=0, le=40)


class ImageWidget(WidgetBase):
    type: Literal["image"] = "image"
    media_id: str | None = None
    fit: Literal["cover", "contain", "stretch"] = "cover"
    radius: int = Field(default=0, ge=0, le=400)


class ShapeWidget(WidgetBase):
    type: Literal["shape"] = "shape"
    shape: Literal["rect", "rounded", "circle", "line"] = "rounded"
    fill: str = "#FFFFFF66"
    stroke_color: str = "#00000000"
    stroke_width: int = Field(default=0, ge=0, le=40)
    radius: int = Field(default=12, ge=0, le=400)


Widget = Annotated[
    TextWidget | ClockWidget | SensorWidget | ProgressWidget | RingWidget | LineChartWidget | CoresWidget | ImageWidget | ShapeWidget,
    Field(discriminator="type"),
]
WIDGET_ADAPTER: TypeAdapter = TypeAdapter(Widget)


class Theme(_Base):
    id: str = Field(default_factory=new_id)
    name: str = "未命名主题"
    width: int = Field(default=480, ge=16, le=4096)
    height: int = Field(default=480, ge=16, le=4096)
    background: Background = Field(default_factory=Background)
    widgets: list[Widget] = Field(default_factory=list)
    builtin: bool = False
    updated_at: float = Field(default_factory=time.time)


# --------------------------------------------------------------------------- 编辑器用:控件类型与默认值
WIDGET_LABELS: dict[str, str] = {
    "text": "文本", "clock": "时间", "sensor": "传感器数值", "progress": "进度条", "ring": "环形仪表",
    "linechart": "折线图", "cores": "多核占用", "image": "图片 / GIF", "shape": "形状",
}


def default_widget(type_: str, cx: float = 240, cy: float = 240) -> dict:
    """新建控件时的默认属性dict(居中放在 cx, cy)。"""
    specs: dict[str, dict] = {
        "text": dict(w=140, h=40, text="文本"),
        "clock": dict(w=300, h=110),
        "sensor": dict(w=150, h=70, key="cpu.usage", label="CPU"),
        "progress": dict(w=220, h=14, key="mem.percent"),
        "ring": dict(w=140, h=140, key="cpu.usage", label="CPU"),
        "linechart": dict(w=260, h=120, keys=["cpu.usage"]),
        "cores": dict(w=260, h=160),
        "image": dict(w=160, h=160),
        "shape": dict(w=200, h=120),
    }
    spec = specs.get(type_)
    if spec is None:
        raise ValueError(f"未知控件类型: {type_}")
    spec = dict(spec)
    w, h = spec.pop("w"), spec.pop("h")
    data = {"type": type_, "name": WIDGET_LABELS.get(type_, type_), "x": round(cx - w / 2), "y": round(cy - h / 2),
            "w": w, "h": h}
    data.update(spec)
    model = WIDGET_ADAPTER.validate_python(data)
    return model.model_dump(mode="json")

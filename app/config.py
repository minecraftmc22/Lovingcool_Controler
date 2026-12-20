"""应用设置的数据模型。持久化见 storage/settings_store.py。"""
from __future__ import annotations

import os
import sys
from enum import Enum
from pathlib import Path

from pydantic import BaseModel, Field


class ThemeMode(str, Enum):
    light = "light"
    dark = "dark"
    auto = "auto"


class Profile(str, Enum):
    """渲染档位 —— 对应官方 region "" 的三档:单帧体积上限 / 抓帧率。"""

    highPerformance = "highPerformance"
    balanced = "balanced"
    highQuality = "highQuality"


class FitMode(str, Enum):
    """图片铺到屏幕上的方式。"""

    cover = "cover"          # 等比放大裁剪填满
    contain = "contain"      # 完整显示,留黑边
    stretch = "stretch"      # 拉伸到全屏


PROFILE_INFO: dict[str, dict] = {
    "highPerformance": {"label": "高性能", "max_kb": 30, "fps": 25},
    "balanced": {"label": "均衡", "max_kb": 60, "fps": 30},
    "highQuality": {"label": "高画质", "max_kb": 80, "fps": 60},
}

ACCENTS: list[tuple[str, str]] = [
    ("blue", "#0078D4"),      # Windows 蓝(默认)
    ("purple", "#8764B8"),
    ("magenta", "#B146C2"),
    ("red", "#C42B1C"),
    ("orange", "#CA5010"),
    ("gold", "#FFB900"),
    ("green", "#107C10"),
    ("teal", "#0099BC"),
    ("gray", "#767676"),
]


class Settings(BaseModel):
    # 外观
    theme_mode: ThemeMode = ThemeMode.auto
    accent: str = "#0078D4"

    # 设备
    auto_connect: bool = False            # 检测到屏幕后自动连接
    apply_light_on_connect: bool = False  # 连接后把背光设为 light_on_connect
    light_on_connect: int = Field(default=90, ge=0, le=100)
    auto_reconnect: bool = False          # 断开后自动重连
    last_port: str | None = None          # 上次连接的 COM 口(自动重连时优先)

    # 画面与推流
    profile: Profile = Profile.balanced
    jpeg_quality: int = Field(default=85, ge=40, le=100)
    static_fps: int = Field(default=5, ge=1, le=60)             # 静态图片的重发帧率
    slideshow_interval: float = Field(default=5.0, ge=1.0, le=120.0)  # 轮播间隔(秒)
    theme_fps: int = Field(default=10, ge=1, le=30)             # 主题画面渲染帧率
    fit_mode: FitMode = FitMode.cover

    # 传感器
    sensor_interval: float = Field(default=1.0, ge=0.5, le=5.0)
    nvidia_enabled: bool = True

    # 扩展:在线索引与插件开关
    plugin_index_url: str = ""            # 在线插件市场的索引(JSON)地址;空 = 未配置
    community_index_url: str = ""         # 在线主题社区的索引(JSON)地址;空 = 未配置
    disabled_plugins: list[str] = Field(default_factory=list)

    # 服务
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)


def data_dir() -> Path:
    """应用数据目录: %APPDATA%\\Lovingcool_Controler。环境变量 LOVINGCOOL_CONTROLER_HOME 可覆盖(测试用)。"""
    env = os.environ.get("LOVINGCOOL_CONTROLER_HOME") or os.environ.get("LLK_USB_HOME")
    if env:
        return Path(env)
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    new = Path(base) / "Lovingcool_Controler"
    old = Path(base) / "llk_usb"
    if not new.exists() and old.exists():
        try:
            import shutil
            shutil.copytree(old, new)
        except OSError:
            pass
    return new

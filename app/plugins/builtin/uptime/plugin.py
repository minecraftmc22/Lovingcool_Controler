"""示例插件:系统运行时间传感器。在主题编辑器里添加「传感器数值」控件后,选择「系统运行时间」。"""
from __future__ import annotations

import time

import psutil


def _uptime_hours():
    return (time.time() - psutil.boot_time()) / 3600.0


def setup(api):
    api.add_sensor(
        "plugin.uptime",
        "系统运行时间",
        _uptime_hours,
        unit="小时",
        group="plugin",
        minimum=0,
        maximum=1000,
        decimals=1,
    )

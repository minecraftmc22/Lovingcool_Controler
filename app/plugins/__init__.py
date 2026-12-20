"""插件系统:Python 插件(传感器 / 画面源),可从本地目录或在线市场安装。"""
from app.plugins.api import API_VERSION, PluginAPI, SceneContext, SceneDef, SensorRegistration, TextSensorRegistration
from app.plugins.manager import PluginError, PluginManager

__all__ = ["API_VERSION", "PluginAPI", "PluginError", "PluginManager", "SceneContext", "SceneDef",
           "SensorRegistration", "TextSensorRegistration"]

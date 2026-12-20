"""FastAPI 依赖:各个单例都挂在 app.state 上,测试时用 dependency_overrides 替换。"""
from __future__ import annotations

from fastapi import Request

from app.core.device_manager import DeviceManager
from app.core.event_bus import EventBus
from app.storage.settings_store import SettingsStore


def get_store(request: Request) -> SettingsStore:
    return request.app.state.store


def get_bus(request: Request) -> EventBus:
    return request.app.state.bus


def get_manager(request: Request) -> DeviceManager:
    return request.app.state.manager


def get_collector(request: Request):
    return request.app.state.collector


def get_themes(request: Request):
    return request.app.state.themes


def get_media(request: Request):
    return request.app.state.media


def get_renderer(request: Request):
    return request.app.state.renderer


def get_plugins(request: Request):
    return request.app.state.plugins


def get_community(request: Request):
    return request.app.state.community

"""应用工厂:create_app() 组装状态单例、路由、静态文件与生命周期。"""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.community import CommunityService
from app.config import data_dir
from app.core.device_manager import DeviceManager
from app.core.event_bus import EventBus
from app.plugins import PluginManager
from app.render.renderer import ThemeRenderer
from app.sensors.collector import SensorCollector
from app.storage.media_store import MediaStore
from app.storage.settings_store import SettingsStore
from app.storage.theme_store import ThemeStore

log = logging.getLogger("Lovingcool_Controler")
BASE_DIR = Path(__file__).resolve().parent


class NoCacheStaticFiles(StaticFiles):
    """静态文件每次都向服务端重新校验(ETag / Last-Modified),避免更新代码后浏览器还用旧 JS/CSS。"""

    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


def create_app(store: SettingsStore | None = None, *, data_root: Path | None = None) -> FastAPI:
    from app.routes import community, devices, events, pages, plugins, screen, settings, stream, themes

    store = store or SettingsStore()
    root = data_root or data_dir()
    bus = EventBus()
    manager = DeviceManager(store, bus)
    plugin_manager = PluginManager(root / "plugins", BASE_DIR / "plugins" / "builtin", store, bus,
                                   data_root=root / "plugin_data")
    collector = SensorCollector(store, plugin_manager=plugin_manager)
    themes_store = ThemeStore(root / "themes")
    media = MediaStore(root / "media")
    renderer = ThemeRenderer(media, collector)
    community_service = CommunityService(store, themes_store, media, renderer)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        bus.bind(asyncio.get_running_loop())
        plugin_manager.load_all()
        manager.start()
        collector.start()
        ticker = asyncio.create_task(events.stream_ticker(manager, bus))
        try:
            yield
        finally:
            ticker.cancel()
            collector.stop()
            plugin_manager.unload_all()
            # 退出:只做 stop(FF D9 FF D9)并关串口,绝不发 restart
            await asyncio.to_thread(manager.shutdown)

    app = FastAPI(title="Lovingcool_Controler", version=__version__, description="LOVINGCOOL MONITOR 串口屏控制程序",
                  docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None, lifespan=lifespan)
    app.state.store = store
    app.state.bus = bus
    app.state.manager = manager
    app.state.collector = collector
    app.state.themes = themes_store
    app.state.media = media
    app.state.renderer = renderer
    app.state.plugins = plugin_manager
    app.state.community = community_service

    app.include_router(pages.router)
    app.include_router(devices.router)
    app.include_router(stream.router)
    app.include_router(screen.router)
    app.include_router(themes.router)
    app.include_router(plugins.router)
    app.include_router(community.router)
    app.include_router(settings.router)
    app.include_router(events.router)
    app.mount("/static", NoCacheStaticFiles(directory=str(BASE_DIR / "static")), name="static")
    return app


app = create_app()

"""页面:设备 / 设备控制 / 设置 / 主题编辑器。"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app import __app_name__, __author__, __version__
from app.config import PROFILE_INFO

router = APIRouter(include_in_schema=False)

templates = Jinja2Templates(directory=str(Path(__file__).resolve().parent.parent / "templates"))
templates.env.globals["app_version"] = __version__
templates.env.globals["app_name"] = __app_name__
templates.env.globals["app_author"] = __author__


def page_context(request: Request, page: str, **extra) -> dict:
    store = request.app.state.store
    ctx = {
        "page": page,
        "settings": store.settings.model_dump(mode="json"),
        "profile_info": PROFILE_INFO,
    }
    ctx.update(extra)
    return ctx


def render(request: Request, name: str, ctx: dict) -> HTMLResponse:
    return templates.TemplateResponse(request, name, ctx)


@router.get("/", response_class=HTMLResponse)
def devices_page(request: Request):
    return render(request, "devices.html", page_context(request, "devices"))


@router.get("/control", response_class=HTMLResponse)
def control_page(request: Request):
    return render(request, "control.html", page_context(request, "control"))


@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request):
    return render(request, "settings.html", page_context(request, "settings"))


@router.get("/editor", response_class=HTMLResponse)
def editor_page(request: Request):
    return render(request, "editor.html", page_context(request, "editor"))


@router.get("/plugins", response_class=HTMLResponse)
def plugins_page(request: Request):
    return render(request, "plugins.html", page_context(request, "plugins"))


@router.get("/community", response_class=HTMLResponse)
def community_page(request: Request):
    return render(request, "community.html", page_context(request, "community"))


@router.get("/about", response_class=HTMLResponse)
def about_page(request: Request):
    return render(request, "about.html", page_context(request, "about"))

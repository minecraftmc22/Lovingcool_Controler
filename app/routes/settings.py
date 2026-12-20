"""设置:读写。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException

from app import __version__
from app.config import ACCENTS, PROFILE_INFO, Settings
from app.deps import get_store
from app.storage.settings_store import SettingsStore

router = APIRouter(prefix="/api", tags=["settings"])


def settings_payload(store: SettingsStore) -> dict:
    return {"settings": store.settings.model_dump(mode="json"), "meta": _meta()}


def _meta() -> dict[str, Any]:
    try:
        from app.sensors.nvml_provider import nvml_available
        nvidia = nvml_available()
    except Exception:
        nvidia = False
    return {
        "profiles": PROFILE_INFO,
        "accents": [{"id": k, "color": v} for k, v in ACCENTS],
        "defaults": Settings().model_dump(mode="json"),
        "version": __version__,
        "nvidia": nvidia,
    }


@router.get("/settings")
def get_settings(store: SettingsStore = Depends(get_store)):
    return settings_payload(store)


@router.put("/settings")
def put_settings(body: dict[str, Any] = Body(...), store: SettingsStore = Depends(get_store)):
    try:
        merged = store.update(body)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    return {"settings": merged.model_dump(mode="json")}

"""主题模型与主题存储。"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.render.theme import WIDGET_ADAPTER, WIDGET_LABELS, Theme, default_widget
from app.storage.theme_store import ThemeStore


def test_default_widget_for_every_type():
    for type_ in WIDGET_LABELS:
        data = default_widget(type_, 240, 240)
        w = WIDGET_ADAPTER.validate_python(data)
        assert w.type == type_ and w.w > 0 and w.h > 0 and w.id
        # 默认落在 (240, 240) 的中心
        assert data["x"] == round(240 - data["w"] / 2) and data["y"] == round(240 - data["h"] / 2)


def test_default_widget_unknown_type():
    with pytest.raises(ValueError):
        default_widget("nope")


def test_theme_rejects_unknown_fields_and_bad_discriminator():
    with pytest.raises(ValidationError):
        Theme.model_validate({"widgets": [{"type": "text", "text": "x", "nope": 1}]})
    with pytest.raises(ValidationError):
        Theme.model_validate({"widgets": [{"type": "hologram", "x": 0, "y": 0, "w": 1, "h": 1}]})
    with pytest.raises(ValidationError):
        Theme.model_validate({"width": 0})


def test_theme_roundtrip_keeps_widget_subclasses():
    theme = Theme(name="t", widgets=[default_widget("ring"), default_widget("text", 10, 10)])
    again = Theme.model_validate_json(theme.model_dump_json())
    assert again.name == "t" and len(again.widgets) == 2
    assert again.widgets[0].type == "ring" and hasattr(again.widgets[0], "thickness")
    assert again.widgets[1].type == "text" and hasattr(again.widgets[1], "text")


def test_presets_load_and_are_valid(tmp_path):
    store = ThemeStore(tmp_path / "themes")
    ids = [t["id"] for t in store.list()]
    assert "builtin.hardware_monitor" in ids and "builtin.clock" in ids and "builtin.cs2" in ids
    hw = store.get("builtin.hardware_monitor")
    assert hw.builtin and (hw.width, hw.height) == (480, 480) and len(hw.widgets) >= 8
    assert {w.type for w in hw.widgets} >= {"clock", "ring", "sensor", "cores", "progress"}
    cs2 = store.get("builtin.cs2")
    assert cs2.name == "CS2 对局" and (cs2.width, cs2.height) == (480, 480)
    assert {w.type for w in cs2.widgets} >= {"shape", "text", "sensor", "progress"}


def test_user_theme_crud(tmp_path):
    store = ThemeStore(tmp_path / "themes")
    created = store.create("我的", 480, 480)
    created.widgets = [WIDGET_ADAPTER.validate_python(default_widget("clock"))]
    saved = store.save(created)
    assert not saved.builtin and saved.id == created.id and store.exists(saved.id)
    assert any(t["id"] == saved.id and t["name"] == "我的" for t in store.list())

    got = store.get(saved.id)
    got.name = "改名"
    store.save(got)
    assert store.get(saved.id).name == "改名"

    dup = store.duplicate(saved.id)
    assert dup.id != saved.id and dup.name == "改名 副本" and len(dup.widgets) == 1

    exported = store.export_dict(saved.id)
    imported = store.import_dict(exported)
    assert imported.id not in {saved.id} and imported.name == "改名" and not imported.builtin

    assert store.delete(dup.id) is True
    assert not store.exists(dup.id)
    assert store.delete(dup.id) is False
    with pytest.raises(KeyError):
        store.get("missing")


def test_builtin_is_read_only_and_saving_copies_it(tmp_path):
    store = ThemeStore(tmp_path / "themes")
    with pytest.raises(ValueError):
        store.delete("builtin.clock")
    builtin = store.get("builtin.clock")
    builtin.name = "改过的内置"
    saved = store.save(builtin)
    assert saved.id != "builtin.clock" and not saved.id.startswith("builtin.") and not saved.builtin
    assert store.get("builtin.clock").name == "极简时钟"        # 内置原样未动
    assert store.get(saved.id).name == "改过的内置"


def test_list_survives_corrupt_file(tmp_path):
    store = ThemeStore(tmp_path / "themes")
    (tmp_path / "themes" / "bad.json").write_text("{not json", encoding="utf-8")
    assert any(t["id"] == "builtin.clock" for t in store.list())

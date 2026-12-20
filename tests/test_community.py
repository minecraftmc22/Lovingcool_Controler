"""主题社区:分享码 / 主题包导入导出、在线索引、缩略图与 API。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.community import (
    BUNDLE_FORMAT,
    CommunityError,
    CommunityService,
    build_bundle,
    decode_share_code,
    encode_share_code,
    import_any,
)
from app.main import create_app
from app.render.renderer import ThemeRenderer
from app.storage.media_store import MediaStore
from app.storage.settings_store import SettingsStore
from app.storage.theme_store import ThemeStore


@pytest.fixture
def world(home):
    themes = ThemeStore(home / "themes")
    media = MediaStore(home / "media")
    return themes, media


def _theme_with_image(media: MediaStore, png: bytes) -> dict:
    meta = media.save(png, "pic.png")
    return {
        "name": "分享测试", "width": 480, "height": 480,
        "background": {"type": "image", "media_id": meta["id"], "fit": "cover"},
        "widgets": [
            {"type": "image", "x": 10, "y": 10, "w": 120, "h": 120, "media_id": meta["id"]},
            {"type": "text", "x": 20, "y": 200, "w": 200, "h": 40, "text": "你好"},
        ],
    }


def test_bundle_share_code_roundtrip(world, png_bytes):
    themes, media = world
    from app.render.theme import Theme

    theme = themes.save(Theme.model_validate(_theme_with_image(media, png_bytes())))
    bundle = build_bundle(theme, media)
    assert bundle["format"] == BUNDLE_FORMAT and bundle["version"] == 1
    assert bundle["theme"]["name"] == "分享测试" and len(bundle["media"]) == 1
    assert bundle["media"][0]["name"] == "pic.png"

    code = encode_share_code(bundle)
    assert code.startswith("LLK1:")
    decoded = decode_share_code(code)
    assert decoded == bundle
    assert decode_share_code(code[len("LLK1:"):]) == bundle          # 不带前缀也认


def test_import_bundle_remaps_media_and_creates_new_theme(world, home, png_bytes):
    themes, media = world
    from app.render.theme import Theme

    theme = themes.save(Theme.model_validate(_theme_with_image(media, png_bytes())))
    bundle = decode_share_code(encode_share_code(build_bundle(theme, media)))

    themes2 = ThemeStore(home / "themes2")
    media2 = MediaStore(home / "media2")
    saved = import_any(bundle, themes2, media2)
    assert saved.id != theme.id and saved.name == "分享测试" and not saved.builtin
    assert saved.background.media_id != theme.background.media_id
    assert saved.widgets[0].media_id == saved.background.media_id
    assert media2.file_path(saved.background.media_id) is not None
    assert media2.file_path(saved.background.media_id).read_bytes() == png_bytes()
    assert themes2.get(saved.id).width == 480
    # 再导入一次:又是一个新主题、新素材
    saved2 = import_any(bundle, themes2, media2)
    assert saved2.id != saved.id and saved2.background.media_id != saved.background.media_id


def test_import_bundle_with_missing_media_sets_none(world):
    themes, media = world
    bundle = {"format": BUNDLE_FORMAT, "version": 1, "media": [],
              "theme": {"name": "无图", "width": 480, "height": 480,
                        "background": {"type": "image", "media_id": "missing"},
                        "widgets": [{"type": "image", "x": 0, "y": 0, "w": 10, "h": 10, "media_id": "missing"}]}}
    saved = import_any(bundle, themes, media)
    assert saved.background.media_id is None and saved.widgets[0].media_id is None


def test_import_bare_theme_and_errors(world):
    themes, media = world
    theme_dict = {"name": "裸主题", "width": 480, "height": 480, "widgets": []}
    saved = import_any(theme_dict, themes, media)
    assert saved.id and saved.name == "裸主题" and not saved.builtin
    with pytest.raises(CommunityError):
        import_any({"width": 0}, themes, media)
    with pytest.raises(CommunityError):
        import_any({"format": "other", "theme": {}, "media": []}, themes, media)
    with pytest.raises(CommunityError):
        import_any({"format": BUNDLE_FORMAT, "version": 9, "theme": {}, "media": []}, themes, media)
    with pytest.raises(CommunityError):
        decode_share_code("LLK1:not-valid-base64!!")
    with pytest.raises(CommunityError):
        decode_share_code("")


def _write_remote(index_dir: Path, png_bytes) -> Path:
    themes = ThemeStore(index_dir / "themes_tmp")
    media = MediaStore(index_dir / "media_tmp")
    from app.render.theme import Theme

    theme = themes.save(Theme.model_validate(_theme_with_image(media, png_bytes)))
    bundle = build_bundle(theme, media)
    (index_dir / "themes").mkdir()
    (index_dir / "themes" / "remote.llktheme.json").write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
    index = {"themes": [
        {"id": "inline1", "name": "内嵌时钟", "author": "alice", "description": "内嵌主题示例", "tags": ["时钟", "极简"],
         "width": 480, "height": 480,
         "theme": {"name": "内嵌时钟", "width": 480, "height": 480, "widgets": []}},
        {"id": "remote1", "name": "远程主题", "author": "bob", "url": "themes/remote.llktheme.json",
         "thumb": "https://example.com/thumb.jpg"},
    ]}
    path = index_dir / "index.json"
    path.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    return path


def test_community_service_index_import_and_thumb(home, png_bytes, tmp_path):
    index_path = _write_remote(tmp_path / "site", png_bytes())
    themes = ThemeStore(home / "themes")
    media = MediaStore(home / "media")
    store = SettingsStore(home / "settings.json")
    renderer = ThemeRenderer(media)
    svc = CommunityService(store, themes, media, renderer)

    assert svc.list_index()["configured"] is False

    listing = svc.list_index(str(index_path))
    assert listing["configured"] and listing["url"] == str(index_path)
    items = {i["id"]: i for i in listing["items"]}
    assert set(items) == {"inline1", "remote1"}
    assert items["inline1"]["name"] == "内嵌时钟" and items["inline1"]["author"] == "alice"
    assert items["inline1"]["tags"] == ["时钟", "极简"]
    assert items["inline1"]["thumbUrl"].startswith("/api/community/thumb?")
    assert items["remote1"]["thumbUrl"] == "https://example.com/thumb.jpg"
    assert items["inline1"]["hasInline"] is True and items["remote1"]["hasInline"] is False

    saved_inline = svc.import_entry(str(index_path), "inline1")
    assert saved_inline.name == "内嵌时钟" and themes.exists(saved_inline.id)
    saved_remote = svc.import_entry(str(index_path), "remote1")
    assert saved_remote.name == "分享测试"
    assert media.file_path(saved_remote.background.media_id) is not None       # 远程主题包里的图片也导入了

    thumb = svc.render_thumb(str(index_path), "inline1", 96)
    assert thumb[:2] == b"\xff\xd8"
    import io

    from PIL import Image
    assert Image.open(io.BytesIO(thumb)).size == (96, 96)

    with pytest.raises(CommunityError):
        svc.import_entry(str(index_path), "nope")
    from app.fetch_url import FetchError
    with pytest.raises((CommunityError, FetchError)):
        svc.list_index(str(tmp_path / "missing.json"))


def test_community_api(home, png_bytes, tmp_path):
    index_path = _write_remote(tmp_path / "site", png_bytes())
    store = SettingsStore(home / "settings.json")
    app = create_app(store, data_root=home)
    client = TestClient(app)

    r = client.get("/api/community")
    assert r.status_code == 200 and r.json()["configured"] is False

    assert client.put("/api/settings", json={"community_index_url": str(index_path)}).status_code == 200
    r = client.get("/api/community")
    assert r.status_code == 200 and len(r.json()["items"]) == 2
    assert client.get(f"/api/community?url={index_path}").json()["configured"] is True
    assert client.get("/api/community?url=C:/definitely/missing.json").status_code == 400

    r = client.get("/api/community/thumb", params={"url": str(index_path), "id": "inline1", "px": 64})
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content[:2] == b"\xff\xd8"
    assert client.get("/api/community/thumb", params={"url": str(index_path), "id": "nope"}).status_code == 404

    r = client.post("/api/community/import", json={"id": "remote1", "url": str(index_path)})
    assert r.status_code == 200 and r.json()["ok"] and r.json()["theme"]["name"] == "分享测试"
    imported_id = r.json()["theme"]["id"]

    # 分享 → 分享码 → 导入
    r = client.post("/api/community/share", json={"theme_id": imported_id})
    assert r.status_code == 200
    code, bundle = r.json()["code"], r.json()["bundle"]
    assert code.startswith("LLK1:") and bundle["format"] == BUNDLE_FORMAT and r.json()["filename"].endswith(".llktheme.json")
    r = client.post("/api/community/import-share", json={"code": code})
    assert r.status_code == 200 and r.json()["theme"]["id"] != imported_id
    r = client.post("/api/community/import-share", json={"bundle": bundle})
    assert r.status_code == 200
    assert client.post("/api/community/import-share", json={"code": "LLK1:bad"}).status_code == 400
    assert client.post("/api/community/import-share", json={}).status_code == 400
    assert client.post("/api/community/share", json={"theme_id": "missing"}).status_code == 404

    # 文件导入
    r = client.post("/api/community/import-file", files={"file": ("my.llktheme.json", json.dumps(bundle).encode("utf-8"), "application/json")})
    assert r.status_code == 200 and r.json()["theme"]["name"] == "分享测试"
    r = client.post("/api/community/import-file", files={"file": ("bad.json", b"not json", "application/json")})
    assert r.status_code == 400
    r = client.post("/api/community/import-file", files={"file": ("bad.json", b'{"width": 0}', "application/json")})
    assert r.status_code == 400

    themes = app.state.themes
    assert len([t for t in themes.list() if not t["builtin"]]) == 4     # remote1 + code + bundle + file
    assert all(t["thumbUrl"] for t in themes.list())

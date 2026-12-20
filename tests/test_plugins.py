"""插件系统:内置插件加载、传感器 / 画面源、启停、zip 安装与在线市场。"""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from app.plugins import PluginError, PluginManager
from app.plugins.api import SceneContext
from app.sensors.base import SENSORS, Sample
from app.sensors.collector import SensorCollector
from app.storage.settings_store import SettingsStore

BUILTIN = Path(__file__).resolve().parent.parent / "app" / "plugins" / "builtin"


class FakeStore:
    def __init__(self):
        self.settings = type("S", (), {"sensor_interval": 1.0, "nvidia_enabled": False})()


@pytest.fixture
def pm(home):
    store = SettingsStore(home / "settings.json")
    manager = PluginManager(home / "plugins", BUILTIN, store, None, data_root=home / "plugin_data")
    yield manager, store
    manager.unload_all()


def _make_zip(files: dict[str, str | bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


PLUGIN_JSON = {"id": "testplug", "name": "测试插件", "version": "1.0.0", "api_version": 1,
               "entry": "plugin.py", "description": "单元测试用", "author": "tester",
               "usage": "这是测试插件的使用说明\n第二行"}
PLUGIN_PY = """
def setup(api):
    api.add_sensor("plugin.testval", "测试值", lambda: 7.0, unit="个", minimum=0, maximum=10, decimals=0)
    def render(ctx):
        from PIL import Image
        return Image.new("RGB", ctx.size, (1, 2, 3))
    api.add_scene("solid", "纯色", render, description="测试画面", fps=5)
"""


def test_load_all_builtin_plugins(pm):
    manager, _ = pm
    manager.load_all()
    snap = manager.snapshot()
    by_id = {p["id"]: p for p in snap["items"]}
    assert {"starfield", "uptime"} <= set(by_id)
    assert by_id["starfield"]["builtin"] and by_id["starfield"]["loaded"] and by_id["starfield"]["enabled"]
    assert by_id["starfield"]["source"] == "builtin"
    assert [s["id"] for s in by_id["starfield"]["scenes"]] == ["starfield"]
    assert by_id["uptime"]["sensors"][0]["key"] == "plugin.uptime"
    assert "plugin.uptime" in SENSORS
    scenes = manager.scenes()
    assert any(s["plugin_id"] == "starfield" and s["name"] == "星空" and s["fps"] == 15 for s in scenes)
    dirs = snap["dirs"]
    assert dirs["builtin"] == str(BUILTIN) and dirs["user"].endswith("plugins")


def test_plugin_scene_renders_image(pm):
    manager, _ = pm
    manager.load_all()
    scene = manager.get_scene("starfield", "starfield")
    assert scene is not None
    a = scene.render(SceneContext(size=(96, 64), now=1000.0, sample=Sample.sample(), plugin_id="starfield"))
    b = scene.render(SceneContext(size=(96, 64), now=1001.5, sample=Sample.sample(), plugin_id="starfield"))
    assert isinstance(a, Image.Image) and a.size == (96, 64) and a.mode == "RGB"
    assert a.tobytes() != b.tobytes()                       # 星星在动
    assert manager.get_scene("starfield", "nope") is None


def test_plugin_sensor_flows_through_collector(pm):
    manager, _ = pm
    manager.load_all()
    collector = SensorCollector(FakeStore(), providers=[], plugin_manager=manager)
    snap = collector.tick()
    assert "plugin.uptime" in snap.values and snap.values["plugin.uptime"] > 0
    assert "plugin.uptime" in snap.available
    assert collector.available("plugin.uptime")
    assert any(d["key"] == "plugin.uptime" and d["available"] for d in collector.definitions())
    manager.unload_all()
    assert "plugin.uptime" not in SENSORS
    assert "plugin.uptime" not in collector.tick().values


def test_disable_enable_reload(pm):
    manager, store = pm
    manager.load_all()
    manager.disable("uptime")
    assert "plugin.uptime" not in SENSORS
    assert "uptime" in store.settings.disabled_plugins
    rec = next(p for p in manager.snapshot()["items"] if p["id"] == "uptime")
    assert rec["enabled"] is False and rec["loaded"] is False
    manager.enable("uptime")
    assert "plugin.uptime" in SENSORS and "uptime" not in store.settings.disabled_plugins
    manager.disable("starfield")
    assert all(s["plugin_id"] != "starfield" for s in manager.scenes())
    manager.enable("starfield")
    assert any(s["plugin_id"] == "starfield" for s in manager.scenes())
    assert manager.reload("uptime")["loaded"] is True
    manager.disable("uptime")
    with pytest.raises(PluginError):
        manager.reload("uptime")
    with pytest.raises(PluginError):
        manager.enable("missing")


def test_disabled_state_persists_across_load_all(pm):
    manager, store = pm
    manager.load_all()
    manager.disable("uptime")
    manager.load_all()
    rec = next(p for p in manager.snapshot()["items"] if p["id"] == "uptime")
    assert rec["enabled"] is False and rec["loaded"] is False and "plugin.uptime" not in SENSORS
    manager.enable("uptime")


def test_builtin_cannot_be_uninstalled(pm):
    manager, _ = pm
    manager.load_all()
    with pytest.raises(PluginError):
        manager.uninstall("starfield")


def test_install_zip_enable_and_uninstall(pm, home):
    manager, _ = pm
    manager.load_all()
    data = _make_zip({"plugin.json": json.dumps(PLUGIN_JSON), "plugin.py": PLUGIN_PY})
    rec = manager.install_zip(data)
    assert rec["id"] == "testplug" and rec["source"] == "user" and rec["loaded"] and rec["enabled"]
    assert rec["error"] is None and rec["usage"] == "这是测试插件的使用说明\n第二行"
    assert (home / "plugins" / "testplug" / "plugin.py").is_file()
    assert SENSORS["plugin.testval"].label == "测试值"
    scene = manager.get_scene("testplug", "solid")
    assert scene is not None and scene.fps == 5
    assert scene.render(SceneContext(size=(30, 20), now=0, sample=Sample.sample())).size == (30, 20)
    # 重复安装(更新)覆盖旧目录
    updated = dict(PLUGIN_JSON, version="1.1.0")
    rec = manager.install_zip(_make_zip({"plugin.json": json.dumps(updated), "plugin.py": PLUGIN_PY}))
    assert rec["version"] == "1.1.0" and rec["loaded"]
    manager.uninstall("testplug")
    assert not (home / "plugins" / "testplug").exists()
    assert "plugin.testval" not in SENSORS and manager.get_scene("testplug", "solid") is None
    assert all(p["id"] != "testplug" for p in manager.snapshot()["items"])


def test_install_zip_with_top_level_folder(pm):
    manager, _ = pm
    files = {
        "myplug/plugin.json": json.dumps(dict(PLUGIN_JSON, id="myplug")),
        "myplug/plugin.py": PLUGIN_PY,
    }
    rec = manager.install_zip(_make_zip(files))
    assert rec["id"] == "myplug" and rec["loaded"]
    manager.uninstall("myplug")


def test_install_zip_rejects_bad_packages(pm):
    manager, _ = pm
    manifest = json.dumps(PLUGIN_JSON)
    with pytest.raises(PluginError):
        manager.install_zip(b"not a zip")
    with pytest.raises(PluginError):
        manager.install_zip(_make_zip({"plugin.py": PLUGIN_PY}))                     # 没有 plugin.json
    with pytest.raises(PluginError):
        manager.install_zip(_make_zip({"../evil.txt": "x", "plugin.json": manifest, "plugin.py": PLUGIN_PY}))
    with pytest.raises(PluginError):
        manager.install_zip(_make_zip({"plugin.json": json.dumps(dict(PLUGIN_JSON, api_version=99)), "plugin.py": PLUGIN_PY}))
    with pytest.raises(PluginError):
        manager.install_zip(_make_zip({"plugin.json": manifest}))                    # 缺入口文件
    with pytest.raises(PluginError):
        manager.install_zip(_make_zip({"plugin.json": json.dumps(dict(PLUGIN_JSON, id="Bad ID!")), "plugin.py": PLUGIN_PY}))


def test_install_zip_load_error_is_reported_not_raised(pm):
    manager, _ = pm
    broken = "def setup(api):\n    raise RuntimeError('boom')\n"
    rec = manager.install_zip(_make_zip({"plugin.json": json.dumps(PLUGIN_JSON), "plugin.py": broken}))
    assert rec["loaded"] is False and "boom" in rec["error"]
    # 已安装但未加载;可以重载
    again = manager.reload("testplug")
    assert again["loaded"] is False and "boom" in again["error"]
    manager.uninstall("testplug")


def test_duplicate_sensor_key_rejected(pm):
    manager, _ = pm
    manager.load_all()                                         # uptime 已占用 plugin.uptime
    dup = dict(PLUGIN_JSON, id="dup")
    code = "def setup(api):\n    api.add_sensor('plugin.uptime', '重复', lambda: 1.0)\n"
    rec = manager.install_zip(_make_zip({"plugin.json": json.dumps(dup), "plugin.py": code}))
    assert rec["loaded"] is False and "冲突" in rec["error"]
    manager.uninstall("dup")


def test_marketplace_and_install_from_market(pm, tmp_path):
    manager, _ = pm
    market = tmp_path / "market"
    market.mkdir()
    (market / "testplug.zip").write_bytes(_make_zip({"plugin.json": json.dumps(PLUGIN_JSON), "plugin.py": PLUGIN_PY}))
    index = {"plugins": [{"id": "testplug", "name": "测试插件", "version": "1.0.0", "description": "desc",
                          "author": "tester", "download": "testplug.zip"}]}
    index_path = market / "index.json"
    index_path.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")

    listing = manager.marketplace(str(index_path))
    assert listing["configured"] and listing["url"] == str(index_path)
    item = listing["items"][0]
    assert item["id"] == "testplug" and item["installed"] is False and item["updateAvailable"] is False
    assert Path(item["download"]) == (market / "testplug.zip").resolve()

    rec = manager.install_from_market("testplug", str(index_path))
    assert rec["loaded"] and rec["source"] == "user"
    listing = manager.marketplace(str(index_path))
    assert listing["items"][0]["installed"] is True and listing["items"][0]["updateAvailable"] is False

    # 发布新版本 → 显示可更新
    index["plugins"][0]["version"] = "2.0.0"
    index_path.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    listing = manager.marketplace(str(index_path))
    assert listing["items"][0]["installedVersion"] == "1.0.0" and listing["items"][0]["updateAvailable"] is True

    with pytest.raises(PluginError):
        manager.install_from_market("nope", str(index_path))
    from app.fetch_url import FetchError
    with pytest.raises(FetchError):
        manager.install_from_market("testplug", str(tmp_path / "missing.json"))
    manager.uninstall("testplug")


def test_marketplace_requires_url(pm):
    from app.fetch_url import FetchError

    manager, _ = pm
    with pytest.raises(FetchError):
        manager.marketplace("")


def test_plugins_api_and_plugin_stream(home, tmp_path):
    from fastapi.testclient import TestClient

    from app.main import create_app

    store = SettingsStore(home / "settings.json")
    app = create_app(store, data_root=home)
    manager = app.state.plugins
    manager.load_all()
    try:
        client = TestClient(app)
        r = client.get("/api/plugins")
        assert r.status_code == 200
        data = r.json()
        ids = [p["id"] for p in data["items"]]
        assert "starfield" in ids and "uptime" in ids
        assert any(s["plugin_id"] == "starfield" and s["name"] == "星空" for s in data["scenes"])
        assert data["dirs"]["user"].endswith("plugins")

        r = client.post("/api/plugins/uptime/disable")
        assert r.status_code == 200 and r.json()["plugin"]["enabled"] is False
        assert any(p["id"] == "uptime" and not p["enabled"] and not p["loaded"] for p in client.get("/api/plugins").json()["items"])
        r = client.post("/api/plugins/uptime/enable")
        assert r.status_code == 200 and r.json()["plugin"]["loaded"] is True
        r = client.post("/api/plugins/uptime/reload")
        assert r.status_code == 200 and r.json()["plugin"]["loaded"] is True
        assert client.post("/api/plugins/nope/enable").status_code == 400
        assert client.delete("/api/plugins/starfield").status_code == 400           # 内置不可卸载

        z = _make_zip({"plugin.json": json.dumps(PLUGIN_JSON), "plugin.py": PLUGIN_PY})
        r = client.post("/api/plugins/install", files={"file": ("p.zip", z, "application/zip")})
        assert r.status_code == 201 and r.json()["plugin"]["loaded"] is True
        assert client.post("/api/plugins/install", files={"file": ("b.zip", b"nope", "application/zip")}).status_code == 400

        market = tmp_path / "market"
        market.mkdir()
        (market / "testplug.zip").write_bytes(z)
        index = market / "index.json"
        index.write_text(json.dumps({"plugins": [{"id": "testplug", "name": "测试插件", "version": "1.0.0",
                                                  "download": "testplug.zip"}]}, ensure_ascii=False), encoding="utf-8")
        r = client.get("/api/plugins/marketplace")
        assert r.status_code == 400 and "索引" in r.json()["detail"]
        r = client.get("/api/plugins/marketplace", params={"url": str(index)})
        assert r.status_code == 200 and r.json()["items"][0]["id"] == "testplug"
        assert r.json()["items"][0]["installed"] is True and r.json()["items"][0]["source"] == "user"
        r = client.post("/api/plugins/marketplace/install", json={"id": "testplug", "url": str(index)})
        assert r.status_code == 200 and r.json()["plugin"]["loaded"] is True
        assert client.post("/api/plugins/marketplace/install", json={"id": "nope", "url": str(index)}).status_code == 400

        # 未连接 → 409
        assert client.post("/api/stream/plugin", json={"plugin_id": "testplug", "scene_id": "solid"}).status_code == 409

        class FakeMgr:
            source = None

            def snapshot(self):
                return {"size": [480, 480]}

            def start_stream(self, source):
                self.source = source
                return self.snapshot()

        fake = FakeMgr()
        app.state.manager = fake
        r = client.post("/api/stream/plugin", json={"plugin_id": "testplug", "scene_id": "solid"})
        assert r.status_code == 200 and fake.source.kind == "plugin"
        assert fake.source.label == "插件:纯色" and fake.source.fps == 5
        frame = fake.source.next_frame(123.0)
        assert frame[:2] == b"\xff\xd8"
        assert client.post("/api/stream/plugin", json={"plugin_id": "testplug", "scene_id": "nope"}).status_code == 404

        assert client.delete("/api/plugins/testplug").status_code == 200
        assert client.post("/api/stream/plugin", json={"plugin_id": "testplug", "scene_id": "solid"}).status_code == 404
    finally:
        manager.unload_all()

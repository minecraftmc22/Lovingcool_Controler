"""传感器采集与 API(用假管理器/假采集器),不碰真实串口。"""
from __future__ import annotations

import time

from fastapi.testclient import TestClient

from app.core.device_manager import DeviceManagerError
from app.main import create_app
from app.sensors.base import SENSORS, Sample, format_sensor, ratio
from app.sensors.collector import SensorCollector
from app.storage.settings_store import SettingsStore


class FakeStore:
    def __init__(self, interval=1.0, nvidia=True):
        self.settings = type("S", (), {"sensor_interval": interval, "nvidia_enabled": nvidia})()


class FakeProvider:
    def __init__(self, name, values=None, lists=None):
        self.name = name
        self.values = values or {}
        self.lists = lists or {}
        self.calls = 0

    def sample(self):
        self.calls += 1
        return dict(self.values), dict(self.lists)


def test_collector_merges_providers_and_history():
    a = FakeProvider("psutil", {"cpu.usage": 30.0}, {"cpu.cores": [10.0, 20.0]})
    b = FakeProvider("nvidia", {"gpu.usage": 55.0})
    col = SensorCollector(FakeStore(), providers=[a, b])
    snap = col.tick()
    assert snap.get("cpu.usage") == 30.0 and snap.get("gpu.usage") == 55.0
    assert snap.lists["cpu.cores"] == [10.0, 20.0]
    assert "cpu.usage" in snap.available and "gpu.usage" in snap.available
    hist = col.history("cpu.usage", 60, now=time.time() + 1)
    assert len(hist) == 1 and hist[0][1] == 30.0
    assert col.available("gpu.usage") and not col.available("gpu.temp")
    defs = {d["key"]: d for d in col.definitions()}
    assert defs["cpu.usage"]["available"] is True and defs["gpu.temp"]["available"] is False


def test_collector_skips_nvidia_when_disabled():
    a = FakeProvider("psutil", {"cpu.usage": 10.0})
    b = FakeProvider("nvidia", {"gpu.usage": 99.0})
    col = SensorCollector(FakeStore(nvidia=False), providers=[a, b])
    snap = col.tick()
    assert snap.get("gpu.usage") is None and b.calls == 0 and snap.get("cpu.usage") == 10.0


def test_collector_survives_provider_exception():
    class Boom:
        name = "boom"

        def sample(self):
            raise RuntimeError("x")

    col = SensorCollector(FakeStore(), providers=[Boom(), FakeProvider("psutil", {"cpu.usage": 5.0})])
    assert col.tick().get("cpu.usage") == 5.0


def test_collector_real_psutil_without_nvidia(home):
    store = SettingsStore()
    store.update({"nvidia_enabled": False})
    col = SensorCollector(store)
    col.tick()
    time.sleep(0.05)
    snap = col.tick()
    assert "cpu.usage" in snap.values and "mem.percent" in snap.values and 0 <= snap.values["mem.percent"] <= 100
    assert "disk.percent" in snap.values and "mem.total" in snap.values
    assert col.available("cpu.usage") and col.available("mem.percent")


def test_sensor_definitions_and_format():
    d = SENSORS["cpu.usage"]
    assert format_sensor(d, 42.6) == "43%"
    assert format_sensor(d, None) == "--"
    assert format_sensor(SENSORS["mem.used"], 12.34) == "12.3GB"
    assert format_sensor(SENSORS["net.down"], 2_500_000) == "2.4MB/s"
    assert format_sensor(SENSORS["net.down"], 900) == "900B/s"
    assert format_sensor(d, 42.6, "", 2) == "42.60"
    assert ratio(d, 120) == 1.0 and ratio(d, 50) == 0.5


def test_sample_has_values_for_all_sensors():
    s = Sample.sample()
    for key in SENSORS:
        got = s.lists.get(key) if key == "cpu.cores" else s.values.get(key)
        assert got is not None, key


class FakeManager:
    """给 API 测试用的假 DeviceManager:所有操作用内存状态模拟。"""

    def __init__(self):
        self._state = "disconnected"
        self._port = None
        self._info = None
        self._light = None
        self._stream = None
        self.frame = None          # (jpeg, seq, at) 实时屏幕画面镜像
        self.last_default_upload = None   # 自定义固件默认画面 MJPEG
        self._job = None
        self._detail = ""
        self._error = None

    def start(self):
        pass

    def shutdown(self):
        pass

    def list_devices(self):
        return [{"port": "COM10", "vid": "33C3", "pid": "7791", "instance": "USB\\VID_33C3&PID_7791\\X",
                 "kernelDevice": "\\Device\\USBSER000", "active": self._port == "COM10",
                 "state": self._state if self._port else "disconnected"}]

    def active_port(self):
        return self._port

    @property
    def streaming(self):
        return self._stream is not None

    def stream_stats(self):
        if self._stream is None:
            return {"kind": "", "label": "", "target_fps": 0, "frames": 0, "fps": 0, "kbps": 0, "write_ms": 0, "elapsed": 0, "active": False}
        return self._stream

    def snapshot(self):
        return {"state": self._state, "detail": self._detail, "error": self._error, "busy": self._job,
                "port": self._port, "vid": "33C3", "pid": "7791", "instance": "USB\\VID_33C3&PID_7791\\X",
                "info": self._info,
                "custom_firmware": bool(self._info and self._info.get("i_path") == "llk_usb"),
                "fw": 4.5 if self._info else None, "size": [480, 480] if self._info else None,
                "light": self._light, "streaming": self._stream is not None, "stream": self.stream_stats(),
                "frame": ({"seq": self.frame[1], "at": self.frame[2], "bytes": len(self.frame[0])}
                          if self.frame else {"seq": 0, "at": 0.0, "bytes": 0})}

    def connect(self, port=None):
        if port is None:
            raise DeviceManagerError("没有检测到在线的屏幕。")
        if port == "COM99":
            self._state, self._error = "error", "打开串口被拒绝:COM 口被其它程序占用。"
            raise DeviceManagerError(self._error)
        self._port = port
        self._state = "connected"
        self._info = {"model": "TXW818-ST7701S-4.0inch", "version": "4.5", "width": 480, "height": 480,
                      "uid": "045868142D47", "brightness": 100, "diplay_on": True, "i_path": ""}
        self._light = 100
        return self._info

    def disconnect(self):
        self._port = None
        self._state = "disconnected"
        self._info = None

    def set_light(self, value):
        if self._state != "connected":
            raise DeviceManagerError("设备未连接。")
        self._light = value
        return value

    def refresh_info(self):
        return self._info

    def restart(self):
        if self._state != "connected":
            raise DeviceManagerError("设备未连接。")
        self._job = "restart"

    def recover(self, port=None):
        self._job = "recover"

    def start_stream(self, source):
        if self._state != "connected":
            raise DeviceManagerError("设备未连接。")
        self._stream = {"kind": source.kind, "label": source.label, "target_fps": source.fps, "frames": 0,
                        "fps": 0, "kbps": 0, "write_ms": 0, "elapsed": 0, "active": True}
        return self.snapshot()

    def stop_stream(self):
        self._stream = None

    def latest_frame(self):
        return self.frame

    def upload_default_video(self, data):
        if self._state != "connected":
            raise DeviceManagerError("设备未连接。")
        if not self.snapshot().get("custom_firmware"):
            raise DeviceManagerError("当前屏幕不是 llk_usb 自定义固件,不支持设置默认画面。")
        self.last_default_upload = bytes(data)
        return self.snapshot()


def make_client(home):
    store = SettingsStore()
    app = create_app(store, data_root=home)
    fake = FakeManager()
    app.state.manager = fake
    return TestClient(app), fake, app


def test_pages_render(home):
    client, _, _ = make_client(home)
    for path, marker in [("/", "设备"), ("/control", "设备控制"), ("/settings", "设置"), ("/editor", "编辑主题"),
                         ("/plugins", "插件"), ("/community", "主题社区"), ("/about", "关于")]:
        r = client.get(path)
        assert r.status_code == 200 and marker in r.text
        assert "tokens.css" in r.text and "winui.css" in r.text
    about = client.get("/about").text
    assert "Lovingcool_Controler" in about and "Minecraftmc22" in about and "Lovingcool_Custom_Firmware" in about


def test_settings_api_roundtrip_and_validation(home):
    client, _, _ = make_client(home)
    r = client.get("/api/settings")
    assert r.status_code == 200
    data = r.json()
    assert data["settings"]["theme_mode"] in ("light", "dark", "auto") and data["meta"]["profiles"]["balanced"]["max_kb"] == 60
    assert "defaults" in data["meta"] and len(data["meta"]["accents"]) >= 5

    r = client.put("/api/settings", json={"theme_mode": "dark", "accent": "#107C10", "profile": "highQuality"})
    assert r.status_code == 200 and r.json()["settings"]["profile"] == "highQuality"
    assert SettingsStore().settings.theme_mode.value == "dark"

    assert client.put("/api/settings", json={"jpeg_quality": 999}).status_code == 422
    assert client.put("/api/settings", json={"theme_mode": "neon"}).status_code == 422
    assert client.put("/api/settings", json={"static_fps": 0}).status_code == 422
    assert SettingsStore().settings.jpeg_quality == 85        # 非法请求没有写入


def test_device_api_flow(home):
    client, fake, _ = make_client(home)
    assert client.get("/api/device").json()["state"] == "disconnected"
    assert client.get("/api/devices").json()["items"][0]["port"] == "COM10"

    r = client.post("/api/device/light", json={"value": 50})
    assert r.status_code == 409 and "未连接" in r.json()["detail"]

    r = client.post("/api/devices/COM99/connect")
    assert r.status_code == 409 and "占用" in r.json()["detail"]

    r = client.post("/api/devices/COM10/connect")
    assert r.status_code == 200 and r.json()["state"] == "connected" and r.json()["info"]["model"].startswith("TXW818")

    r = client.post("/api/device/light", json={"value": 40})
    assert r.status_code == 200 and r.json()["value"] == 40 and r.json()["device"]["light"] == 40
    assert client.post("/api/device/light", json={"value": 101}).status_code == 422

    r = client.post("/api/device/restart")
    assert r.status_code == 200 and r.json()["accepted"] and fake.snapshot()["busy"] == "restart"
    r = client.post("/api/device/recover", json={})
    assert r.status_code == 200 and fake.snapshot()["busy"] == "recover"

    r = client.post("/api/devices/disconnect")
    assert r.status_code == 200 and r.json()["state"] == "disconnected"


def test_default_theme_only_for_custom_firmware(home, gif_bytes):
    client, fake, _ = make_client(home)
    client.post("/api/devices/COM10/connect")

    # 官方固件(custom_firmware=false):接口拒绝,控制页也不应显示卡片
    r = client.post("/api/device/default-theme/theme", json={"theme_id": "builtin.clock"})
    assert r.status_code == 409 and "自定义固件" in r.json()["detail"]
    assert fake.last_default_upload is None

    fake._info["i_path"] = "llk_usb"
    assert fake.snapshot()["custom_firmware"] is True

    r = client.post("/api/device/default-theme/theme", json={"theme_id": "builtin.clock"})
    assert r.status_code == 200
    body = r.json()
    assert body["frames"] == 1 and body["bytes"] > 1000
    assert fake.last_default_upload[:2] == bytes([0xFF, 0xD8]) and fake.last_default_upload[-2:] == bytes([0xFF, 0xD9])
    assert body["device"]["state"] == "connected" and body["device"]["custom_firmware"] is True

    r = client.post("/api/device/default-theme/theme", json={"theme_id": "nope"})
    assert r.status_code == 404

    gif = gif_bytes(frames=3)
    r = client.post("/api/device/default-theme/file", files={"file": ("a.gif", gif, "image/gif")})
    assert r.status_code == 200
    body = r.json()
    assert body["frames"] >= 2 and fake.last_default_upload.count(bytes([0xFF, 0xD8])) >= 2

    r = client.post("/api/device/default-theme/file", files={"file": ("bad.bin", b"not an image", "application/octet-stream")})
    assert r.status_code == 422 and "无法识别" in r.json()["detail"]


def test_theme_api_crud_render_and_thumb(home):
    client, _, _ = make_client(home)
    list_ = client.get("/api/themes").json()
    ids = [t["id"] for t in list_["items"]]
    assert "builtin.hardware_monitor" in ids and len(list_["widgetTypes"]) == 9

    r = client.get("/api/themes/builtin.clock")
    assert r.status_code == 200 and r.json()["builtin"] is True
    assert client.get("/api/themes/nope").status_code == 404

    r = client.post("/api/themes", json={"name": "测试主题", "width": 480, "height": 480})
    assert r.status_code == 201
    new = r.json()
    assert new["name"] == "测试主题" and not new["builtin"] and new["id"] not in ids

    r = client.get("/api/widgets/ring/default?cx=100&cy=100")
    assert r.status_code == 200 and r.json()["type"] == "ring"
    assert client.get("/api/widgets/nope/default").status_code == 404

    body = client.get(f"/api/themes/{new['id']}").json()
    body["widgets"] = [client.get("/api/widgets/clock/default").json()]
    r = client.put(f"/api/themes/{new['id']}", json=body)
    assert r.status_code == 200 and len(r.json()["widgets"]) == 1

    r = client.post("/api/themes/render", json={"theme": body, "px": 120})
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content[:2] == b"\xff\xd8"
    import io

    from PIL import Image
    assert Image.open(io.BytesIO(r.content)).size == (120, 120)

    r = client.get(f"/api/themes/{new['id']}/thumb?px=96")
    assert r.status_code == 200 and r.content[:2] == b"\xff\xd8"

    r = client.get(f"/api/themes/{new['id']}/export")
    assert r.status_code == 200 and r.json()["name"] == "测试主题"

    r = client.post("/api/themes/import", json=r.json())
    assert r.status_code == 200 and r.json()["id"] != new["id"]

    r = client.post(f"/api/themes/{new['id']}/duplicate", json={"name": "副本"})
    assert r.status_code == 200 and r.json()["name"] == "副本"

    assert client.delete(f"/api/themes/{new['id']}").json()["deleted"] is True
    assert client.delete("/api/themes/builtin.clock").status_code == 409

    # 通过完整主题创建(POST /api/themes {theme})
    r = client.post("/api/themes", json={"theme": {**body, "id": "whatever", "name": "直接创建"}})
    assert r.status_code == 201 and r.json()["id"] != "whatever" and r.json()["name"] == "直接创建"


def test_stream_api(home, png_bytes, gif_bytes):
    client, fake, _ = make_client(home)
    png = png_bytes((300, 200))
    # 未连接 → 409
    r = client.post("/api/stream/images", files=[("files", ("a.png", png, "image/png"))], data={"fps": "5", "interval": "3"})
    assert r.status_code == 409

    client.post("/api/devices/COM10/connect")
    r = client.post("/api/stream/images", files=[("files", ("a.png", png, "image/png"))], data={"fps": "5", "interval": "3", "fit": "cover", "profile": "balanced"})
    assert r.status_code == 200 and r.json()["streaming"] is True
    assert r.json()["stream"]["kind"] == "image" and r.json()["stream"]["label"].endswith("a.png")

    r = client.post("/api/stream/demo", json={"fps": 30, "profile": "highQuality"})
    assert r.status_code == 200 and r.json()["stream"]["kind"] == "demo" and r.json()["stream"]["target_fps"] == 30

    r = client.post("/api/stream/images", files=[("files", ("a.gif", gif_bytes(), "image/gif"))], data={"fps": "5", "interval": "3", "fit": "stretch", "profile": "balanced"})
    assert r.status_code == 200 and r.json()["stream"]["kind"] == "gif"

    r = client.post("/api/stream/images", files=[("files", ("a.png", png, "image/png")), ("files", ("b.png", png, "image/png"))], data={"fps": "5", "interval": "3", "fit": "contain", "profile": "balanced"})
    assert r.status_code == 200 and r.json()["stream"]["kind"] == "slideshow"

    r = client.post("/api/stream/images", files=[("files", ("x.png", b"garbage", "image/png"))], data={"fps": "5", "interval": "3"})
    assert r.status_code == 422

    r = client.post("/api/stream/theme", json={"theme_id": "builtin.hardware_monitor"})
    assert r.status_code == 200 and r.json()["stream"]["kind"] == "theme" and r.json()["stream"]["label"] == "硬件监控"
    assert client.post("/api/stream/theme", json={"theme_id": "nope"}).status_code == 404

    r = client.post("/api/stream/stop")
    assert r.status_code == 200 and r.json()["streaming"] is False
    assert client.get("/api/stream").json()["active"] is False


def test_media_api(home, png_bytes, gif_bytes):
    client, _, _ = make_client(home)
    r = client.post("/api/media", files={"file": ("pic.png", png_bytes(), "image/png")})
    assert r.status_code == 201
    meta = r.json()
    assert meta["name"] == "pic.png" and meta["width"] == 64 and meta["height"] == 48
    assert client.get(f"/api/media/{meta['id']}/info").json()["id"] == meta["id"]
    assert client.get(f"/api/media/{meta['id']}").content[:8] == b"\x89PNG\r\n\x1a\n"
    r = client.get(f"/api/media/{meta['id']}/thumb?px=32")
    assert r.status_code == 200 and r.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert any(m["id"] == meta["id"] for m in client.get("/api/media").json()["items"])
    assert client.post("/api/media", files={"file": ("bad.png", b"not image", "image/png")}).status_code == 422
    assert client.delete(f"/api/media/{meta['id']}").json()["deleted"] is True
    assert client.get(f"/api/media/{meta['id']}").status_code == 404
    assert client.get("/api/media/..%2F..%2Fetc/info").status_code == 404


def test_sensors_and_fonts_api(home):
    client, _, _ = make_client(home)
    r = client.get("/api/sensors")
    assert r.status_code == 200 and len(r.json()["items"]) == len(SENSORS)
    assert r.json()["items"][0]["key"] and "providers" in r.json()
    r = client.get("/api/fonts")
    assert r.status_code == 200 and r.json()["default"] == "Microsoft YaHei UI"


def test_screen_frame_api(home):
    client, fake, _ = make_client(home)
    # 还没推过流 → 404
    r = client.get("/api/screen/frame")
    assert r.status_code == 404 and "画面" in r.json()["detail"]

    jpeg = bytes([0xFF, 0xD8]) + b"hello-frame" + bytes([0xFF, 0xD9])
    fake.frame = (jpeg, 3, 123.5)
    r = client.get("/api/screen/frame")
    assert r.status_code == 200 and r.content == jpeg
    assert r.headers["content-type"] == "image/jpeg"
    assert r.headers["x-frame-seq"] == "3" and r.headers["x-frame-at"] == "123.500"
    assert "no-store" in r.headers["cache-control"]
    # 序号没变 → 204(预览轮询不重复下载)
    r = client.get("/api/screen/frame", params={"seq": 3})
    assert r.status_code == 204 and r.content == b"" and r.headers["x-frame-seq"] == "3"
    # 序号变了 → 重新下载
    r = client.get("/api/screen/frame", params={"seq": 2})
    assert r.status_code == 200 and r.content == jpeg

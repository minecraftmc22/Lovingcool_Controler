"""DeviceManager 与推流线程:用假的 Device / 假串口,不碰真实硬件。"""
from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

import app.core.device_manager as dm
from app.core.device_manager import DeviceManager, DeviceManagerError, DeviceState
from app.core.event_bus import EventBus
from app.storage.settings_store import SettingsStore
from app.streaming.sources import FrameSource
from app.streaming.streamer import StreamWorker

INFO = {"uid": "U1", "model": "TXW818-ST7701S-4.0inch", "version": "4.5", "width": 480, "height": 480,
        "brightness": 100, "diplay_on": True}


class FakePort:
    write_secs = 0.001
    is_open = True


class FakeDevice:
    instances: list[FakeDevice] = []
    fail_connect = False
    extra_info: dict = {}

    def __init__(self, port, baud=None, dtr=True, rts=True):
        self.port = FakePort()
        self.port_name = port
        self.info = {}
        self.fw = 0.0
        self.size = (480, 480)
        self.live = False
        self.tx_error = None
        self.bytes_sent = 0
        self.jpegs: list[bytes] = []
        self.ops: list[str] = []
        self.closed = False
        self.uploaded: bytes | None = None
        FakeDevice.instances.append(self)

    def connect(self, light=None, tune=True, timeout=12.0, progress=None):
        if progress:
            progress("握手(第 1 次)")
        if FakeDevice.fail_connect:
            raise TimeoutError("no reply")
        if light is not None:
            self.set_light(light)
        self.info = {**INFO, **FakeDevice.extra_info}
        self.fw = 4.5
        return self.info

    def set_light(self, value):
        self.ops.append(f"light:{value}")

    def get_info(self):
        return self.info

    def start_live(self):
        self.live = True
        self.ops.append("start_live")

    def push_jpeg(self, jpeg):
        self.jpegs.append(jpeg)

    def flush(self):
        pass

    def stop_live(self):
        self.live = False
        self.ops.append("stop_live")

    def stop_keepalive(self):
        pass

    def restart(self):
        self.ops.append("restart")

    def wait_reboot(self, timeout=20.0):
        self.ops.append("wait_reboot")
        self.closed = True
        return 1.5

    def upload_standby_video(self, data, timeout=8.0):
        self.uploaded = bytes(data)
        self.ops.append(f"standby:{len(data)}")
        return len(data)

    def close(self):
        self.closed = True


class CounterSource(FrameSource):
    kind = "demo"
    label = "测试源"

    def __init__(self, fps=200.0):
        self.fps = fps
        self.sent = 0

    def next_frame(self, now):
        self.sent += 1
        return b"\xff\xd8" + bytes([self.sent % 256]) + b"\xff\xd9"


@pytest.fixture
def fake_world(monkeypatch):
    FakeDevice.instances = []
    FakeDevice.fail_connect = False
    FakeDevice.extra_info = {}
    ports = [{"port": "COM10", "vid": "33C3", "pid": "7791", "instance": "USB\\VID_33C3&PID_7791\\X",
              "kernelDevice": "\\Device\\USBSER000"}]
    monkeypatch.setattr(dm, "Device", FakeDevice)
    monkeypatch.setattr(dm, "find_ports", lambda: list(ports))
    return ports


def make_manager(tmp_path):
    store = SettingsStore(tmp_path / "settings.json")
    return DeviceManager(store, EventBus()), store


def test_connect_snapshot_and_disconnect(fake_world, tmp_path):
    m, store = make_manager(tmp_path)
    assert m.state == DeviceState.DISCONNECTED
    assert m.list_devices()[0]["port"] == "COM10"
    info = m.connect("COM10")
    assert info["model"].startswith("TXW818")
    snap = m.snapshot()
    assert snap["state"] == "connected" and snap["port"] == "COM10" and snap["size"] == [480, 480]
    assert snap["light"] == 100 and m.list_devices()[0]["active"] is True
    assert store.settings.last_port == "COM10"
    m.disconnect()
    assert m.state == DeviceState.DISCONNECTED and m.snapshot()["info"] is None
    assert FakeDevice.instances[-1].closed


def test_connect_applies_light_setting(fake_world, tmp_path):
    m, store = make_manager(tmp_path)
    store.update({"apply_light_on_connect": True, "light_on_connect": 60})
    m.connect("COM10")
    assert FakeDevice.instances[-1].ops == ["light:60"]


def test_set_light_requires_connection(fake_world, tmp_path):
    m, _ = make_manager(tmp_path)
    with pytest.raises(DeviceManagerError):
        m.set_light(50)
    m.connect("COM10")
    assert m.set_light(150) == 100 and m.snapshot()["light"] == 100
    assert m.set_light(30) == 30


def test_connect_failure_enters_error_state(fake_world, tmp_path):
    FakeDevice.fail_connect = True
    m, _ = make_manager(tmp_path)
    with pytest.raises(DeviceManagerError):
        m.connect("COM10")
    assert m.state == DeviceState.ERROR and m.snapshot()["error"]


def test_stream_start_stats_and_stop(fake_world, tmp_path):
    m, _ = make_manager(tmp_path)
    m.connect("COM10")
    src = CounterSource()
    m.start_stream(src)
    assert m.streaming and m.snapshot()["streaming"]
    time.sleep(0.25)
    stats = m.stream_stats()
    assert stats["active"] and stats["kind"] == "demo" and stats["frames"] > 0
    dev = FakeDevice.instances[-1]
    frame = m.latest_frame()
    assert frame is not None and frame[0][:2] == bytes([0xFF, 0xD8]) and len(frame[0]) == len(dev.jpegs[-1])
    assert frame[0] == dev.jpegs[-1] and frame[1] >= 1 and frame[2] > 0
    snap = m.snapshot()
    assert snap["frame"]["seq"] == frame[1] and snap["frame"]["bytes"] == len(frame[0])
    m.stop_stream()
    assert not m.streaming and dev.live is False
    assert dev.jpegs and dev.ops[-1] == "stop_live"
    assert m.stream_stats()["active"] is False
    assert m.latest_frame() == frame                       # 停流后保留最后一帧(屏幕也是一样)
    m.disconnect()
    assert m.latest_frame() is None                        # 断开后清掉
    assert m.snapshot()["frame"] == {"seq": 0, "at": 0.0, "bytes": 0}


def test_stream_worker_counts_and_finishes():
    dev = FakeDevice("COM10")
    dev.info = dict(INFO)
    src = CounterSource(fps=500)
    done = threading.Event()
    box = {}
    frames = []
    w = StreamWorker(dev, src, on_frame=frames.append,
                     on_done=lambda st: (box.setdefault("stats", st), done.set()))
    w.start()
    time.sleep(0.15)
    w.stop()
    assert done.is_set() and box["stats"].frames > 0 and not box["stats"].active
    assert dev.ops[0] == "start_live" and dev.ops[-1] == "stop_live"
    assert len(frames) == len(dev.jpegs) and frames and frames[0][:2] == bytes([0xFF, 0xD8])


def test_restart_flow_reconnects_after_wait(fake_world, tmp_path):
    m, _ = make_manager(tmp_path)
    m.connect("COM10")
    first = FakeDevice.instances[-1]
    m.restart()
    assert m.busy == "restart"
    deadline = time.time() + 3
    while m.busy and time.time() < deadline:
        time.sleep(0.02)
    assert m.busy is None
    assert m.state == DeviceState.CONNECTED
    assert "restart" in first.ops and "wait_reboot" in first.ops and first.closed
    assert len(FakeDevice.instances) == 2                                 # 重连时新建了 Device
    assert m.snapshot()["port"] == "COM10"


def test_restart_requires_connection(fake_world, tmp_path):
    m, _ = make_manager(tmp_path)
    with pytest.raises(DeviceManagerError):
        m.restart()


def test_poll_detects_unplug(fake_world, tmp_path):
    m, store = make_manager(tmp_path)
    m.connect("COM10")
    fake_world.clear()
    m._poll_once()
    assert m.state == DeviceState.DISCONNECTED and m.active_port() is None
    assert store.settings.auto_reconnect is False


def test_recover_job_runs_pnputil(fake_world, tmp_path, monkeypatch):
    m, _ = make_manager(tmp_path)
    calls = {}

    def fake_run(cmd, **kw):
        calls["cmd"] = cmd
        return SimpleNamespace(returncode=0, stdout="成功", stderr="")

    monkeypatch.setattr(dm.subprocess, "run", fake_run)
    monkeypatch.setattr(dm, "wait_reboot", lambda port, timeout=20.0: 1.0)
    m.recover()
    deadline = time.time() + 3
    while m.busy and time.time() < deadline:
        time.sleep(0.02)
    assert calls["cmd"][:2] == ["pnputil", "/Restart-device"]
    assert m.state == DeviceState.CONNECTED and m.busy is None


def test_custom_firmware_detection_and_upload_default_video(fake_world, tmp_path):
    m, _ = make_manager(tmp_path)
    m.connect("COM10")
    assert m.snapshot()["custom_firmware"] is False
    with pytest.raises(DeviceManagerError):
        m.upload_default_video(bytes([0xFF, 0xD8]) + b"test" + bytes([0xFF, 0xD9]))

    FakeDevice.extra_info = {"i_path": "llk_usb"}
    dev = FakeDevice.instances[-1]
    dev.info["i_path"] = "llk_usb"                 # 已连接设备也回报标记
    assert m.snapshot()["custom_firmware"] is True
    payload = (bytes([0xFF, 0xD8]) + b"test" + bytes([0xFF, 0xD9])) * 1000
    snap = m.upload_default_video(payload)
    assert dev.uploaded == payload and any(o.startswith("standby:") for o in dev.ops)
    assert dev.closed and snap["state"] == "connected"
    assert len(FakeDevice.instances) == 2           # 写完后重连
    assert snap["custom_firmware"] is True

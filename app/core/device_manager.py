"""设备管理器:同一时刻只保持一块屏的连接;负责状态机、后台任务(重启 / 恢复)、推流起停和热插拔轮询。

所有耗时的串口操作都在线程里做,并经同一把操作锁串行;HTTP 层用 asyncio.to_thread 调用这里的阻塞方法。
状态变化通过 EventBus 发布 "device" / "devices" / "stream" / "log" 事件,SSE 再推给浏览器。

关于 restart(0x01)的两条铁律(真机踩出来的,见 _reverse/docs/02_串口屏协议.md §6):
  1. 只有用户点了按钮才发,程序自己绝不发;退出只做 stop(FF D9 FF D9)再关口。
  2. 收到 0x01 的应答后立刻关串口,等 COM 口消失再出现(约 12 秒)并留几秒余量,期间不占着串口。
"""
from __future__ import annotations

import logging
import subprocess
import threading
import time
from enum import Enum
from typing import Any

from app.core.device import Device, is_custom_firmware
from app.core.discovery import find_ports, wait_reboot
from app.core.event_bus import EventBus
from app.storage.settings_store import SettingsStore
from app.streaming.sources import FrameSource
from app.streaming.streamer import StreamStats, StreamWorker

log = logging.getLogger(__name__)


class DeviceState(str, Enum):
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    RESTARTING = "restarting"
    RECOVERING = "recovering"
    ERROR = "error"


class DeviceManagerError(Exception):
    """给用户看的错误说明。"""


def describe_error(e: Exception) -> str:
    if isinstance(e, DeviceManagerError):
        return str(e)
    if isinstance(e, OSError) and e.errno == 5:
        return "打开串口被拒绝:COM 口被其它程序占用。请先退出托盘里运行的官方 LOVINGCOOL MONITOR 程序。"
    if isinstance(e, TimeoutError):
        return (f"{e}。常见原因:屏刚重启过还没缓过来(等 30 秒再试);"
                "一直无应答请用「恢复设备」(需要管理员)或拔插 USB 线。")
    return str(e) or e.__class__.__name__


class DeviceManager:
    POLL_INTERVAL = 2.0

    def __init__(self, store: SettingsStore, bus: EventBus) -> None:
        self._store = store
        self._bus = bus
        self._dev: Device | None = None
        self._meta: dict | None = None           # 当前设备的端口 / VID / PID / 实例
        self._state = DeviceState.DISCONNECTED
        self._detail = ""                        # 状态的补充文字(连接中第几次 / 重启进行到哪一步)
        self._last_error: str | None = None
        self._light: int | None = None           # 最近一次设置的背光值(连接时取自设备信息)
        self._op_lock = threading.RLock()
        self._worker: StreamWorker | None = None
        self._ports: list[dict] = []
        self._job: str | None = None             # 正在运行的后台任务名(restart / recover)
        self._want_reconnect = False
        self._poll_stop = threading.Event()
        self._poll_thread: threading.Thread | None = None
        # 实时屏幕画面镜像:最近一次真正推给屏幕的 JPEG(线程安全)
        self._frame_lock = threading.Lock()
        self._last_frame: bytes | None = None
        self._last_frame_at = 0.0
        self._frame_seq = 0

    # ------------------------------------------------------------------ 生命周期
    def start(self) -> None:
        if self._poll_thread is None:
            self._poll_thread = threading.Thread(target=self._poll_loop, name="llk-poll", daemon=True)
            self._poll_thread.start()

    def shutdown(self) -> None:
        self._poll_stop.set()
        with self._op_lock:
            self._stop_stream_locked()
            if self._dev is not None:
                self._close(self._dev)
                self._dev = None
            self._state = DeviceState.DISCONNECTED

    # ------------------------------------------------------------------ 查询
    @property
    def state(self) -> DeviceState:
        return self._state

    @property
    def busy(self) -> str | None:
        return self._job

    @property
    def streaming(self) -> bool:
        return self._worker is not None

    def active_port(self) -> str | None:
        return self._meta["port"] if self._meta else None

    def list_devices(self) -> list[dict]:
        """当前在线的屏幕;active 标出正在连接 / 已连接的那块。"""
        self._ports = find_ports()
        active = self.active_port()
        out = []
        for p in self._ports:
            is_active = bool(active) and p["port"].upper() == active.upper()
            out.append({**p, "active": is_active,
                        "state": self._state.value if is_active else DeviceState.DISCONNECTED.value})
        return out

    def stream_stats(self) -> dict:
        if self._worker is not None:
            return self._worker.stats.to_dict()
        return StreamStats().to_dict()

    def latest_frame(self) -> tuple[bytes, int, float] | None:
        """最近一次推给屏幕的 JPEG:(bytes, seq, 时间)。从没推过 / 换过设备后为 None。"""
        with self._frame_lock:
            if self._last_frame is None:
                return None
            return self._last_frame, self._frame_seq, self._last_frame_at

    def _on_frame(self, jpeg: bytes) -> None:
        with self._frame_lock:
            if jpeg is self._last_frame or jpeg == self._last_frame:
                return                    # 画面没变,不刷新序号(预览也就不必重新下载)
            self._last_frame = jpeg
            self._last_frame_at = time.time()
            self._frame_seq += 1

    def _clear_frame(self) -> None:
        with self._frame_lock:
            self._last_frame = None
            self._last_frame_at = 0.0
            self._frame_seq = 0

    def snapshot(self) -> dict:
        with self._op_lock:
            dev, meta = self._dev, self._meta
            with self._frame_lock:
                frame_info = {"seq": self._frame_seq, "at": self._last_frame_at,
                              "bytes": len(self._last_frame) if self._last_frame is not None else 0}
            return {
                "state": self._state.value,
                "detail": self._detail,
                "error": self._last_error,
                "busy": self._job,
                "port": meta["port"] if meta else None,
                "vid": meta["vid"] if meta else None,
                "pid": meta["pid"] if meta else None,
                "instance": meta["instance"] if meta else None,
                "info": dict(dev.info) if dev and dev.info else None,
                "custom_firmware": is_custom_firmware(dev.info) if dev and dev.info else False,
                "fw": dev.fw if dev else None,
                "size": list(dev.size) if dev and dev.info else None,
                "light": self._light,
                "streaming": self._worker is not None,
                "stream": self.stream_stats(),
                "frame": frame_info,
            }

    # ------------------------------------------------------------------ 连接
    def connect(self, port: str | None = None) -> dict:
        with self._op_lock:
            self._require_idle()
            if self._dev is not None:
                if port and self._meta and port.upper() == self.active_port().upper():
                    return dict(self._dev.info)
                self._disconnect_locked()
            if port is None:
                ports = find_ports()
                if not ports:
                    raise DeviceManagerError("没有检测到在线的屏幕。检查 USB 线;若刚重启或拔插过,再等一会儿。")
                if len(ports) > 1:
                    raise DeviceManagerError("检测到多块屏幕,请选择要连接的 COM 口。")
                port = ports[0]["port"]
            return self._connect_locked(port)

    def disconnect(self) -> None:
        with self._op_lock:
            self._require_idle()
            self._disconnect_locked()

    def set_light(self, value: int) -> int:
        with self._op_lock:
            dev = self._require_connected()
            value = max(0, min(100, int(value)))
            dev.set_light(value)
            self._light = value
            self._publish_device()
            return value

    def refresh_info(self) -> dict:
        with self._op_lock:
            dev = self._require_connected()
            if self._worker is not None:
                raise DeviceManagerError("推流期间不能重新读取设备信息,请先停止推流。")
            info = dev.get_info()
            self._light = _info_light(info, self._light)
            self._publish_device()
            return dict(info)

    def upload_default_video(self, data: bytes) -> dict:
        """自定义固件:把 MJPEG 动画写入屏幕 Flash 作为默认待机画面,等待固件重启并重连。"""
        with self._op_lock:
            self._require_idle()
            dev = self._require_connected()
            if not is_custom_firmware(dev.info):
                raise DeviceManagerError("当前屏幕不是 Lovingcool_Controler 自定义固件,不支持设置默认画面。")
            if not data or len(data) > 512 * 1024:
                raise DeviceManagerError("默认画面数据大小不合法(最多 512 KB)。")
            port = self.active_port()
            self._stop_stream_locked()
            self._clear_frame()
            self._state = DeviceState.CONNECTING
            self._detail = "正在写入屏幕默认画面,请勿断开 USB"
            self._publish_device()
            self._publish("log", {"level": "info", "message": f"开始写入屏幕默认画面({len(data)} 字节)"})
            try:
                dev.upload_standby_video(data)
            except Exception as e:
                text = describe_error(e)
                self._close(dev)
                self._dev = None
                self._state = DeviceState.ERROR
                self._detail = ""
                self._last_error = text
                self._publish_device()
                raise DeviceManagerError(text) from e
            self._close(dev)                          # 立刻关串口;固件约 0.5 秒后重启
            self._dev = None
            self._detail = "屏幕正在重启,等待重新连接"
            self._publish_device()
            time.sleep(1.0)
            deadline = time.monotonic() + 20.0
            present = False
            while time.monotonic() < deadline:
                if any(p["port"].upper() == port.upper() for p in find_ports()):
                    present = True
                    break
                time.sleep(0.3)
            if not present:
                self._state = DeviceState.DISCONNECTED
                self._detail = ""
                self._last_error = "屏幕重启后没有重新出现,请检查 USB 线或拔插后重试。"
                self._meta = None
                self._publish_device()
                raise DeviceManagerError(self._last_error)
            info = self._connect_locked(port)
            self._publish("log", {"level": "info",
                                  "message": f"默认画面已写入屏幕,重新连接成功(固件 {info.get('version')})"})
            return self.snapshot()

    # ------------------------------------------------------------------ 后台任务
    def restart(self) -> None:
        """用户点了「重启屏幕」:后台执行 stop → 0x01 → 立刻关串口 → 等重新枚举 → 重连。"""
        with self._op_lock:
            self._require_idle()
            self._require_connected()
            self._start_job("restart")

    def recover(self, port: str | None = None) -> None:
        """屏"端口在但不应答"时的恢复手段:pnputil /Restart-device(需要管理员)→ 等端口回来 → 握手。"""
        with self._op_lock:
            self._require_idle()
            if port is None:
                meta = self._meta
                if meta is None:
                    ports = find_ports()
                    if not ports:
                        raise DeviceManagerError("没有检测到在线的屏幕。若设备管理器里也没有这个 COM 口,请拔插 USB 线。")
                    meta = ports[0]
                port = meta["port"]
            self._recover_port = port
            self._start_job("recover")

    def _start_job(self, name: str) -> None:
        self._job = name
        self._last_error = None
        self._publish_device()
        threading.Thread(target=self._job_wrapper, args=(name,), name=f"llk-{name}", daemon=True).start()

    def _job_wrapper(self, name: str) -> None:
        try:
            with self._op_lock:
                getattr(self, f"_job_{name}")()
        except Exception as e:
            log.exception("后台任务 %s 失败", name)
            text = describe_error(e)
            self._state = DeviceState.ERROR
            self._detail = ""
            self._last_error = text
            self._publish("log", {"level": "error", "message": text})
        finally:
            with self._op_lock:
                self._job = None
            self._publish_device()

    def _job_restart(self) -> None:
        dev, port = self._require_connected(), self.active_port()
        self._stop_stream_locked()
        self._clear_frame()                          # 屏要重启,旧画面不再作数
        self._state = DeviceState.RESTARTING
        self._detail = "正在发送重启命令"
        self._publish_device()
        try:
            dev.restart()
        except (OSError, TimeoutError, RuntimeError) as e:
            # 没等到应答也照下面的流程走:关键是别在屏重启时占着串口
            log.warning("重启命令没有得到应答: %s", e)
        self._detail = "正在等待屏幕重新出现(约 12 秒)"
        self._publish_device()
        elapsed = dev.wait_reboot(timeout=20.0)      # 内部先关串口,只读注册表等端口消失再出现
        self._dev = None
        self._detail = "屏幕已回来,正在重新连接"
        self._publish_device()
        info = self._connect_locked(port)
        self._publish("log", {"level": "info",
                              "message": f"屏幕已重启并重新连接(用时 {elapsed:.0f} 秒),固件 {info.get('version')}"})

    def _job_recover(self) -> None:
        port = self._recover_port
        self._stop_stream_locked()
        self._clear_frame()
        if self._dev is not None:
            self._close(self._dev)
            self._dev = None
        meta = next((p for p in find_ports() if p["port"].upper() == port.upper()), None)
        if meta is None:
            raise DeviceManagerError(f"没有找到 {port}。若设备管理器里也没有这个 COM 口,请拔插 USB 线。")
        self._state = DeviceState.RECOVERING
        self._detail = "正在重启即插即用设备(需要管理员权限)"
        self._publish_device()
        r = subprocess.run(["pnputil", "/Restart-device", meta["instance"]],
                           capture_output=True, text=True, errors="replace", timeout=30)
        out = (r.stdout + r.stderr).strip()
        if r.returncode != 0 or not ("成功" in out or "success" in out.lower()):
            raise DeviceManagerError("pnputil 没有成功:" + (out or f"返回 {r.returncode}")
                                     + "\n请以管理员身份重新运行本程序,或拔插 USB 线。")
        self._detail = "正在等待屏幕重新出现"
        self._publish_device()
        wait_reboot(port, timeout=30.0)
        info = self._connect_locked(port)
        self._publish("log", {"level": "info", "message": f"设备已恢复应答,固件 {info.get('version')}"})

    # ------------------------------------------------------------------ 推流
    def start_stream(self, source: FrameSource) -> dict:
        with self._op_lock:
            self._require_idle()
            dev = self._require_connected()
            self._stop_stream_locked()
            worker = StreamWorker(dev, source, on_error=self._on_stream_error, on_done=self._on_stream_done,
                                  on_frame=self._on_frame)
            self._worker = worker
            worker.start()
            self._publish("log", {"level": "info", "message": f"开始推流:{source.label}"})
            return self.snapshot()

    def stop_stream(self) -> None:
        with self._op_lock:
            self._stop_stream_locked()
            self._publish_device()

    def _stop_stream_locked(self) -> None:
        worker, self._worker = self._worker, None
        if worker is not None:
            worker.stop()
            self._publish("stream", self.stream_stats())

    def _on_stream_error(self, e: Exception) -> None:
        self._publish("log", {"level": "error", "message": f"推流中断:{describe_error(e)}"})

    def _on_stream_done(self, stats: StreamStats) -> None:
        with self._op_lock:
            if self._worker is not None and self._worker.stats is stats:
                self._worker = None
        self._publish("stream", stats.to_dict())
        self._publish_device()

    # ------------------------------------------------------------------ 轮询
    def _poll_loop(self) -> None:
        while True:
            try:
                self._poll_once()
            except Exception:
                log.exception("设备轮询出错")
            if self._poll_stop.wait(self.POLL_INTERVAL):
                return

    def _poll_once(self) -> None:
        ports = find_ports()
        changed = [p["port"] for p in ports] != [p["port"] for p in self._ports]
        self._ports = ports
        meta = self._meta
        with self._op_lock:
            if meta and self._job is None and self._state == DeviceState.CONNECTED:
                if not any(p["port"].upper() == meta["port"].upper() for p in ports):
                    self._on_unplug()
        if changed:
            self._publish("devices", {"items": self.list_devices()})
        self._maybe_auto_connect(ports)

    def _on_unplug(self) -> None:
        log.warning("屏幕 %s 已断开", self.active_port())
        self._stop_stream_locked()
        self._clear_frame()
        if self._dev is not None:
            self._close(self._dev)
            self._dev = None
        self._meta = None
        self._state = DeviceState.DISCONNECTED
        self._detail = ""
        self._last_error = None
        self._want_reconnect = self._store.settings.auto_reconnect
        self._publish("log", {"level": "warning", "message": "屏幕已断开"})
        self._publish_device()

    def _maybe_auto_connect(self, ports: list[dict]) -> None:
        if self._job is not None or self._state != DeviceState.DISCONNECTED or not ports:
            return
        settings = self._store.settings
        if not (settings.auto_connect or self._want_reconnect):
            return
        port = None
        if settings.last_port and any(p["port"].upper() == settings.last_port.upper() for p in ports):
            port = settings.last_port
        elif len(ports) == 1:
            port = ports[0]["port"]
        if port is None:
            return
        self._want_reconnect = False
        self._state = DeviceState.CONNECTING
        self._detail = "自动连接中"
        self._publish_device()

        def job():
            try:
                self.connect(port)
            except Exception as e:
                log.info("自动连接 %s 失败: %s", port, e)
                with self._op_lock:
                    if self._state == DeviceState.CONNECTING:
                        self._state = DeviceState.ERROR
                        self._detail = ""
                        self._last_error = describe_error(e)
                self._publish_device()

        threading.Thread(target=job, name="llk-autoconnect", daemon=True).start()

    # ------------------------------------------------------------------ 内部
    def _connect_locked(self, port: str) -> dict:
        meta = next((p for p in find_ports() if p["port"].upper() == port.upper()), None)
        if meta is None:
            raise DeviceManagerError(f"没有找到在线的屏幕 {port}。若刚重启或拔插过,再等一会儿。")
        self._clear_frame()                          # 新的一次连接:旧的预览帧不再作数
        self._state = DeviceState.CONNECTING
        self._detail = f"正在连接 {port}"
        self._last_error = None
        self._publish_device()
        dev = Device(port)
        settings = self._store.settings
        light = settings.light_on_connect if settings.apply_light_on_connect else None
        try:
            info = dev.connect(light=light, timeout=12.0,
                               progress=lambda text: self._set_detail(f"正在连接 {port},{text}"))
        except Exception as e:
            self._close(dev)
            text = describe_error(e)
            self._state = DeviceState.ERROR
            self._detail = ""
            self._last_error = text
            self._publish_device()
            raise DeviceManagerError(text) from e
        self._dev, self._meta = dev, meta
        self._light = _info_light(info, None)
        self._state = DeviceState.CONNECTED
        self._detail = ""
        self._store.update({"last_port": port})
        self._publish("log", {"level": "info",
                              "message": f"已连接 {port}:{info.get('model')} 固件 {info.get('version')} "
                                         f"{info.get('width')}×{info.get('height')}"})
        self._publish_device()
        return dict(info)

    def _disconnect_locked(self) -> None:
        self._stop_stream_locked()
        self._clear_frame()
        if self._dev is not None:
            self._close(self._dev)
            self._dev = None
        port = self.active_port()
        self._meta = None
        self._light = None
        self._state = DeviceState.DISCONNECTED
        self._detail = ""
        self._last_error = None
        if port:
            self._publish("log", {"level": "info", "message": f"已断开 {port}"})
        self._publish_device()

    def _require_idle(self) -> None:
        if self._job is not None:
            raise DeviceManagerError("设备正在执行其它操作,请稍候。")

    def _require_connected(self) -> Device:
        if self._dev is None or self._state != DeviceState.CONNECTED:
            raise DeviceManagerError("设备未连接。")
        return self._dev

    @staticmethod
    def _close(dev: Device) -> None:
        try:
            dev.close()
        except Exception as e:
            log.warning("关闭串口出错: %s", e)

    def _set_detail(self, text: str) -> None:
        if text != self._detail:
            self._detail = text
            self._publish_device()

    # ------------------------------------------------------------------ 事件
    def _publish(self, event: str, data: Any) -> None:
        self._bus.publish(event, data)

    def _publish_device(self) -> None:
        self._bus.publish("device", self.snapshot())


def _info_light(info: dict | None, fallback: int | None) -> int | None:
    try:
        return int(info["brightness"]) if info and info.get("brightness") is not None else fallback
    except (TypeError, ValueError):
        return fallback

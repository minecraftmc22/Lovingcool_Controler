# SPDX-License-Identifier: MIT
"""一块串口屏:连接序列、命令收发、实时推流、停止、重启。

移植自逆向参考实现(`_reverse/reference/lcmonitor.py`,MIT),已在真机(TXW818-ST7701S-4.0inch,固件 4.5)上验证。

线程模型:所有写入都走同一个发送线程,保证一帧图像不会被保活帧从中间切开;读在调用方线程里按需进行。
"""
from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable

from app.core.protocol import (
    FRAME_END,
    STATUS_TEXT,
    STREAM_RESET,
    Cmd,
    FrameParser,
    FwGates,
    ProtocolError,
    frame,
    interpret,
    live_frame,
)
from app.core.serial_port import SerialPort

log = logging.getLogger(__name__)

BAUD = 2_000_000                      # serialport.js: baudRate 0x1E8480(USB CDC 下只是名义值)
CUSTOM_FW_MARKER = "llk_usb"          # 自定义固件在 getDeviceInfo.i_path 里回报的标记
CUSTOM_STANDBY_CMD = 0x12             # 自定义固件:写入 Flash 待机/开机 MJPEG 动画


def is_custom_firmware(info: dict | None) -> bool:
    """getDeviceInfo 的 i_path 等于自定义固件标记时,认为是 llk_usb 自定义固件。"""
    return str((info or {}).get("i_path") or "") == CUSTOM_FW_MARKER


class Device:
    def __init__(self, port: str, baud: int = BAUD, dtr: bool = True, rts: bool = True) -> None:
        self.port = SerialPort(port, baud, dtr, rts)
        self.info: dict = {}
        self.gates = FwGates(0.0)
        self._rx = FrameParser()
        self._tx: queue.Queue = queue.Queue()
        self._tx_lock = threading.Lock()
        self._tx_thread = threading.Thread(target=self._tx_loop, name="llk-tx", daemon=True)
        self._ka_stop = threading.Event()
        self._ka_thread = None
        self._live = False
        self.bytes_sent = 0
        self.tx_error: OSError | None = None    # 写线程遇到的第一个错误(设备被拔掉等)

    # -- 版本门槛(与官方 JS 的 deviceInfo.version >= x.y 判断一致)
    @property
    def fw(self) -> float:
        return self.gates.version

    @property
    def size(self) -> tuple[int, int]:
        return int(self.info.get("width", 480)), int(self.info.get("height", 480))

    @property
    def port_name(self) -> str:
        return self.port.port

    @property
    def live(self) -> bool:
        return self._live

    # -- 生命周期
    def open(self) -> None:
        if not self.port.is_open:
            self.port.open()
        if not self._tx_thread.is_alive():       # Thread 对象不能重复 start,每次新建
            self._tx_thread = threading.Thread(target=self._tx_loop, name="llk-tx", daemon=True)
            self._tx_thread.start()

    def close(self) -> None:
        self.stop_keepalive()
        if self._tx_thread.is_alive():
            self._tx.put(None)
            self._tx_thread.join(3)
        self.port.close()
        self._live = False

    def _reset(self) -> None:
        """关掉端口并清空发送状态,以便重新 connect()(屏重启 / 被拔插之后)。"""
        self.close()
        with self._tx.mutex:
            self._tx.queue.clear()
        self._tx.unfinished_tasks = 0
        self._rx.reset()
        self.tx_error = None

    # -- 发送:所有写入都走一个线程,保证一帧图像不会被保活帧从中间切开
    def _tx_loop(self):
        while True:
            data = self._tx.get()
            try:
                if data is None:
                    return
                if self.tx_error is not None:
                    continue        # 已经出错,后续数据直接丢弃,避免越积越多
                with self._tx_lock:
                    self.port.write(data)
                    self.bytes_sent += len(data)
            except OSError as e:
                self.tx_error = self.tx_error or e
                log.warning("串口写入失败: %s", e)
            finally:
                self._tx.task_done()

    def send_async(self, data: bytes) -> None:
        if self._tx_thread.is_alive():
            self._tx.put(data)
        else:
            self._write_now(data)        # 写线程没启动(未 open)时退化为同步写

    def flush(self) -> None:
        """阻塞到队列里 pending 的数据全部写完。"""
        if self._tx_thread.is_alive():
            self._tx.join()

    def send_sync(self, data: bytes) -> None:
        self.flush()
        self._write_now(data)

    def _write_now(self, data: bytes) -> None:
        with self._tx_lock:
            self.port.write(data)
            self.bytes_sent += len(data)

    # -- 接收
    def _read_frame(self, timeout: float, cmd: int | None = None):
        """等一帧应答。给了 cmd 就只认这个命令码的应答,其它命令码的是之前 wait=False 发出去、没人读的旧应答,丢掉。"""
        deadline = time.monotonic() + timeout
        while True:
            got = self._rx.pop()
            if got:
                if cmd is None or got[0] == cmd:
                    return got
                continue
            left = deadline - time.monotonic()
            if left <= 0:
                return None
            chunk = self.port.read(min(left, 0.05))
            if chunk:
                self._rx.feed(chunk)

    def command(self, cmd: int, payload: bytes = b"", wait: bool = True, timeout: float = 3.0):
        """发一条命令帧。wait=True 时等应答并返回 0/错误码/JSON;否则返回 None。

        保活(0x11)、背光这些是 wait=False 发的,屏的应答没人读;发下一条命令时读到它们不算错,按命令码跳过。"""
        self._rx.reset()
        self.port.purge_rx()
        self.send_sync(frame(cmd, payload))
        if not wait:
            return None
        got = self._read_frame(timeout, cmd)
        if got is None:
            raise TimeoutError(f"命令 0x{cmd:02X} 在 {timeout * 1000:.0f} ms 内没有应答")
        rcmd, rpayload = got
        return interpret(rpayload)

    def command_ok(self, cmd: int, payload: bytes = b"", timeout: float = 3.0) -> None:
        """发命令并要求应答为 OK(状态 0),否则抛 ProtocolError。"""
        res = self.command(cmd, payload, timeout=timeout)
        if isinstance(res, dict):
            raise ProtocolError(f"命令 0x{cmd:02X} 的应答不是状态码: {res!r}")
        if res != 0:
            text = STATUS_TEXT.get(res, "未知错误")
            raise ProtocolError(f"命令 0x{cmd:02X} 失败:{text}({res})")

    # -- 官方程序连接后的初始化序列(util/deviceList.js connectDevice + _baseClass/device.js connect)
    def connect(self, light: int | None = None, tune: bool = True, timeout: float = 12.0,
                progress: Callable[[str], None] | None = None) -> dict:
        """打开端口并走官方的初始化序列,返回 getDeviceInfo 的 data。

        握手失败(端口打不开 / 无应答)时关掉重来,直到 timeout 用尽。
        官方日志里 55 次握手有 14 次第一次失败(刚关端口就重连、或设备刚插回),隔几秒重试都成功,所以默认给 12 秒。
        刚发过 restart 的话,请先等 wait_reboot() 返回再调用。
        """
        deadline = time.monotonic() + timeout
        attempt = 0
        while True:
            attempt += 1
            if progress:
                progress(f"握手(第 {attempt} 次)")
            try:
                self.open()
                time.sleep(0.5)                           # deviceClear 前 wait(500)
                self.send_async(FRAME_END)
                self.send_async(STREAM_RESET)
                time.sleep(0.2)                           # wait(200) 再查信息
                res = self.command(Cmd.GET_INFO)
                if not isinstance(res, dict):
                    raise ProtocolError(f"getDeviceInfo 应答异常: {res!r}")
                self.info = res.get("data", res)
                self.gates = FwGates.parse(self.info.get("version"))
                break
            except (OSError, TimeoutError, ProtocolError, ValueError) as e:
                self._reset()
                if isinstance(e, OSError) and e.errno == 5:
                    raise       # COM 口被别的程序占着:重试没有意义,直接告诉用户
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"屏在 {timeout:.0f} 秒内没有完成握手({e})") from e
                time.sleep(1.0)
        if tune:
            if self.gates.supports_stop_marker:
                self.command_ok(Cmd.MOTION_TIMEOUT, bytes([0, 10]))
            if self.gates.supports_rt_play_timeout:
                self.command(Cmd.RT_PLAY_TIMEOUT, bytes([10]), wait=False)
        if light is not None:
            self.set_light(light)
        return self.info

    def get_info(self) -> dict:
        """重新读设备信息。推流期间官方从不这么做(未验证),调用方应避免在推流时调用。"""
        res = self.command(Cmd.GET_INFO)
        if not isinstance(res, dict):
            raise ProtocolError(f"getDeviceInfo 应答异常: {res!r}")
        self.info = res.get("data", res)
        self.gates = FwGates.parse(self.info.get("version"))
        return self.info

    def set_light(self, value: int) -> None:
        self.command(Cmd.SET_LIGHT, bytes([max(0, min(100, value))]), wait=False)

    # -- 实时推流
    def start_live(self, keepalive: float = 1.5) -> None:
        self.send_sync(frame(Cmd.ENTER_LIVE))
        self._live = True
        self._ka_stop.clear()
        self._ka_thread = threading.Thread(target=self._keepalive_loop, args=(keepalive,), daemon=True)
        self._ka_thread.start()

    def _keepalive_loop(self, interval: float) -> None:
        # 官方 keepSending():进入实时模式 2s 后开始,每 1500ms 发一次 0x11
        if self._ka_stop.wait(2.0):
            return
        while True:
            self.send_async(frame(Cmd.ENTER_LIVE))
            if self._ka_stop.wait(interval):
                return

    def stop_keepalive(self) -> None:
        self._ka_stop.set()
        if self._ka_thread:
            self._ka_thread.join(2)
            self._ka_thread = None

    def push_jpeg(self, jpeg: bytes) -> None:
        """入队一帧图像;fw > 2.8 带 u32 长度前缀和 u16 校验,否则裸 JPEG。"""
        self.send_async(live_frame(jpeg) if self.gates.live_frame_wrapped else bytes(jpeg))

    def stop_live(self) -> None:
        """官方 'stop' = 停保活 + 等待发完 + (fw >= 2.8) 发 FF D9 FF D9。不发 restart,屏不会重启。"""
        self._live = False
        self.stop_keepalive()
        try:
            self.flush()
            if self.gates.supports_stop_marker:
                self.send_sync(FRAME_END)
        except OSError as e:
            log.warning("停止推流时串口出错(设备已断开?): %s", e)

    def upload_standby_video(self, data: bytes, timeout: float = 8.0) -> int:
        """自定义固件专有:把 MJPEG 动画写进屏幕 Flash(0x12),完成后固件会自行重启。

        调用前必须已停止推流;返回后调用方应立刻关闭串口(固件约 0.5 秒后复位)。
        """
        if not data:
            raise ValueError("待写入的动画内容为空")
        self._rx.reset()
        self.port.purge_rx()
        self.send_sync(frame(CUSTOM_STANDBY_CMD, len(data).to_bytes(4, "little")))
        got = self._read_frame(3.0, CUSTOM_STANDBY_CMD)
        if got is None:
            raise TimeoutError("屏幕没有接受写入默认画面的指令")
        res = interpret(got[1])
        if res != 0:
            text = STATUS_TEXT.get(res, "未知错误") if isinstance(res, int) else str(res)
            raise ProtocolError(f"写入默认画面失败:{text}({res})")
        time.sleep(0.05)                      # 等固件进入 Download File 状态
        for offset in range(0, len(data), 4096):
            self.send_sync(data[offset:offset + 4096])
            time.sleep(0.003)
        got = self._read_frame(timeout, CUSTOM_STANDBY_CMD)
        if got is None:
            raise TimeoutError("写入默认画面后没有收到屏幕的完成应答")
        res = interpret(got[1])
        if res != 0:
            text = STATUS_TEXT.get(res, "未知错误") if isinstance(res, int) else str(res)
            raise ProtocolError(f"写入默认画面失败:{text}({res})")
        return len(data)

    def restart(self) -> None:
        """发重启命令(0x01,等应答)。慎用:屏会真的重启并重新枚举 USB(推流状态下)。
        发完必须立刻调用 wait_reboot():它先关串口再等屏重新枚举,返回之前不要再打开这个串口。"""
        self._live = False
        self.stop_keepalive()
        self.command_ok(Cmd.RESTART)

    def wait_reboot(self, present=None, timeout: float = 20.0, settle: float = 3.0) -> float:
        """restart 之后调用:先关掉串口(别在屏重启时占着它),再等屏重新枚举完。返回耗时(秒)。
        COM 口没回来会抛 TimeoutError。"""
        from app.core.discovery import wait_reboot as _wait

        port = self.port.port
        self.close()
        return _wait(port, present=present, timeout=timeout, settle=settle)

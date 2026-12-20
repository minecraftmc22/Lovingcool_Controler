# SPDX-License-Identifier: MIT
"""55AA 命令帧 / 实时图像帧的编解码。

移植自逆向参考实现(`_reverse/reference/lcmonitor.py`,MIT,已用官方日志里 84 个真机应答帧逐字节验证,
并在真机上跑通)。协议细节见 `_reverse/docs/02_串口屏协议.md`。
"""
from __future__ import annotations

import json
from dataclasses import dataclass


class Cmd:
    """命令码 = 55AA 帧的第 5 个字节。"""

    RESTART = 0x01            # 重启(退出实时模式后恢复)          等应答
    SET_LIGHT = 0x03          # 背光, payload=[0..100]             不等应答
    GET_INFO = 0x06           # 读设备信息, 应答为 JSON            等应答
    OTA_BEGIN = 0x0C          # 固件升级起始(危险, 本程序不实现)
    ENTER_LIVE = 0x11         # 进入/保活实时推流模式              不等应答
    MOTION_BEFORE_OFF = 0x14  # 息屏前动作, payload=[a, b]
    MOTION_TIMEOUT = 0x15     # 无操作超时, payload=[a, b]         等应答  (fw >= 2.8)
    SET_REGION = 0x20         # 写 region 字符串(utf8)
    CLOSE = 0x21              # 关闭实时模式                       等应答  (fw >= 3.1)
    SET_SERIAL = 0x23         # 写序列号(生产用,本程序不实现)
    SET_MOTOR = 0x25          # 电机开/关, payload=[1|2]
    RT_PLAY_TIMEOUT = 0x26    # 实时播放超时秒数, payload=[n]      不等应答 (fw >= 4.1)


STATUS_TEXT = {               # DeviceConstant.receivedCode: 应答 payload 为单字节时
    0x00: "OK",
    0x01: "操作失败",
    0x02: "内存不足",
    0x03: "内部存储已满",
    0x04: "SD卡存储已满",
    0x05: "文件不存在",
    0x06: "文件打开失败",
    0x07: "文件写入失败",
}

SYNC = b"\x55\xAA"
FRAME_OVERHEAD = 7            # 55 AA + len(2) + cmd(1) + sum(2)
FRAME_END = b"\xFF\xD9\xFF\xD9"      # 两个 JPEG EOI:让固件丢弃/结束当前这帧图像
STREAM_RESET = b"\x00\x00\x00\x00"   # 官方程序紧接着发的 4 个 0


class ProtocolError(RuntimeError):
    """设备应答了一个错误码 / 内容不符合协议。"""


def frame(cmd: int, payload: bytes = b"") -> bytes:
    """命令帧: 55 AA | u16le(len = len(payload)+7) | cmd | payload | u16le(sum16 of all previous bytes)。

    len 不含 cmd 本身 —— 源码是 value.length + 7,value 是不含命令码的 payload;
    真机应答 55AA 08 00 15 00 1C 01(1 字节 payload, len=8)也印证了这一点。
    """
    body = bytes([cmd & 0xFF]) + bytes(payload)
    head = SYNC + (len(payload) + FRAME_OVERHEAD).to_bytes(2, "little") + body
    return head + (sum(head) & 0xFFFF).to_bytes(2, "little")


def live_frame(jpeg: bytes) -> bytes:
    """实时图像帧(fw > 2.8): u32le(jpeg_len) | jpeg | u16le(sum16 of len+jpeg)。fw <= 2.8 时直接发 jpeg。"""
    body = len(jpeg).to_bytes(4, "little") + bytes(jpeg)
    return body + (sum(body) & 0xFFFF).to_bytes(2, "little")


class FrameParser:
    """从串口字节流里切出完整的 55AA 应答帧(可任意分片)。"""

    def __init__(self) -> None:
        self.buf = bytearray()

    def reset(self) -> None:
        self.buf.clear()

    def feed(self, data: bytes) -> None:
        self.buf += data

    def pop(self):
        """返回 (cmd, payload);还没有完整帧则返回 None。"""
        while True:
            i = self.buf.find(SYNC)
            if i < 0:
                # 末尾那个字节可能恰好是被切开的 0x55,留着
                if len(self.buf) > 1:
                    del self.buf[:-1]
                return None
            if i:
                del self.buf[:i]
            if len(self.buf) < FRAME_OVERHEAD:
                return None
            total = int.from_bytes(self.buf[2:4], "little")
            if total < FRAME_OVERHEAD:
                del self.buf[0]          # 假同步头
                continue
            if len(self.buf) < total:
                return None
            raw = bytes(self.buf[:total])
            if (sum(raw[:-2]) & 0xFFFF) != int.from_bytes(raw[-2:], "little"):
                del self.buf[0]          # 校验不过,丢一个字节重新找同步头
                continue
            del self.buf[:total]
            return raw[4], raw[5:-2]


def interpret(payload: bytes):
    """应答 payload -> 0(OK)/1..7(错误码)/dict(JSON)。"""
    if not payload:
        return 0
    if payload[:1] == b"{":
        return json.loads(payload.decode("utf-8"))
    return payload[0]


@dataclass(frozen=True)
class FwGates:
    """按固件版本决定的行为差异(官方是拿字符串和数字直接比较的,这里只认能转成数字的版本串)。"""

    version: float

    @classmethod
    def parse(cls, version) -> FwGates:
        try:
            return cls(float(version))
        except (TypeError, ValueError):
            return cls(0.0)

    @property
    def live_frame_wrapped(self) -> bool:      # version > 2.8:图像帧带 u32 长度前缀和 u16 校验
        return self.version > 2.8

    @property
    def supports_stop_marker(self) -> bool:    # version >= 2.8:stop 时发 FF D9 FF D9;允许 setMotionTimeout
        return self.version >= 2.8

    @property
    def supports_close(self) -> bool:          # version >= 3.1:支持 close(0x21)
        return self.version >= 3.1

    @property
    def supports_rt_play_timeout(self) -> bool:  # version >= 4.1:支持 setRealTimePlayTimeout(0x26)
        return self.version >= 4.1

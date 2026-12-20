"""协议编解码:用真机抓包帧(_reverse/reference/captured 的副本)验证。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.protocol import Cmd, FrameParser, FwGates, frame, interpret, live_frame

DATA = Path(__file__).parent / "data"


def load(name: str) -> bytes:
    return bytes.fromhex((DATA / name).read_text(encoding="ascii").strip())


def test_request_vectors():
    """与参考实现 selftest 相同的字节向量。"""
    assert frame(Cmd.GET_INFO).hex(" ") == "55 aa 07 00 06 0c 01"
    assert frame(Cmd.SET_LIGHT, bytes([90])).hex(" ") == "55 aa 08 00 03 5a 64 01"
    assert frame(Cmd.ENTER_LIVE).hex(" ") == "55 aa 07 00 11 17 01"
    assert frame(Cmd.MOTION_TIMEOUT, bytes([0, 10])).hex(" ") == "55 aa 09 00 15 00 0a 27 01"
    assert frame(Cmd.RESTART).hex(" ") == "55 aa 07 00 01 07 01"
    assert frame(Cmd.SET_REGION, b"").hex(" ") == "55 aa 07 00 20 26 01"


def test_len_is_payload_plus_7_not_counting_cmd():
    """len 不含 cmd 本身:1 字节 payload → len = 8 = 整帧长度。"""
    raw = frame(Cmd.SET_LIGHT, bytes([1]))
    assert int.from_bytes(raw[2:4], "little") == 8 == len(raw)


def test_decode_real_devinfo_reply():
    raw = load("devinfo_resp.hex")
    parser = FrameParser()
    parser.feed(raw)
    cmd, payload = parser.pop()
    obj = interpret(payload)
    assert cmd == 0x06 and obj["cmd"] == "info"
    data = obj["data"]
    assert (data["model"], data["width"], data["height"], data["version"]) == ("TXW818-ST7701S-4.0inch", 480, 480, "4.5")
    # 解码后再编码,逐字节一致
    assert frame(cmd, json.dumps(obj, separators=(",", ":")).encode()) == raw
    assert parser.pop() is None


def test_decode_status_reply():
    parser = FrameParser()
    parser.feed(load("setmotion_resp.hex"))
    cmd, payload = parser.pop()
    assert cmd == Cmd.MOTION_TIMEOUT and interpret(payload) == 0


@pytest.mark.parametrize("chunk", [1, 2, 3, 7, 16, 64, 1000])
def test_fragmented_with_leading_noise(chunk):
    raw = load("devinfo_resp.hex")
    parser = FrameParser()
    for i in range(0, len(raw), chunk):
        if i == 0:
            parser.feed(b"\x00\x11")
        parser.feed(raw[i:i + chunk])
    assert parser.pop() == (0x06, raw[5:-2])


def test_partial_then_completed():
    raw = load("devinfo_resp.hex")
    parser = FrameParser()
    parser.feed(raw[:20])
    assert parser.pop() is None
    parser.feed(raw[20:])
    assert parser.pop() == (0x06, raw[5:-2])


def test_concatenated_frames():
    raw, raw2 = load("devinfo_resp.hex"), load("setmotion_resp.hex")
    parser = FrameParser()
    parser.feed(raw2 + raw)
    assert parser.pop() == (0x15, b"\x00")
    assert parser.pop() == (0x06, raw[5:-2])


def test_bad_checksum_is_skipped():
    raw2 = load("setmotion_resp.hex")
    broken = raw2[:-1] + bytes([raw2[-1] ^ 0xFF])
    parser = FrameParser()
    parser.feed(broken + raw2)
    assert parser.pop() == (0x15, b"\x00")


def test_false_sync_header():
    parser = FrameParser()
    parser.feed(b"\x55\xaa\x02\x00" + load("setmotion_resp.hex"))
    assert parser.pop() == (0x15, b"\x00")


def test_live_frame_layout():
    jpeg = b"\xff\xd8" + bytes(range(256)) * 4 + b"\xff\xd9"
    lf = live_frame(jpeg)
    assert lf[:4] == len(jpeg).to_bytes(4, "little")
    assert lf[4:4 + len(jpeg)] == jpeg
    assert lf[-2:] == (sum(lf[:-2]) & 0xFFFF).to_bytes(2, "little")


def test_interpret():
    assert interpret(b"") == 0
    assert interpret(b"\x07") == 7
    assert interpret(b'{"a": 1}') == {"a": 1}


def test_fw_gates():
    g = FwGates.parse("4.5")
    assert g.live_frame_wrapped and g.supports_close and g.supports_rt_play_timeout and g.supports_stop_marker
    old = FwGates.parse("2.8")
    assert not old.live_frame_wrapped and old.supports_stop_marker and not old.supports_close
    assert not FwGates.parse("Ver1.0").supports_stop_marker
    assert FwGates.parse(None).version == 0.0

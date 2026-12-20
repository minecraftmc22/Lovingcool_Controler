# SPDX-License-Identifier: MIT
"""设备发现:当前在线、且 VID/PID 在白名单里的 COM 口。只读注册表,不需要管理员。

移植自逆向参考实现(`_reverse/reference/lcmonitor.py`,MIT)。
"""
from __future__ import annotations

import re
import sys
import time

# 本品牌(LOVINGCOOL_MONITOR_INTERNAL)的 vidWhiteList / pidWhiteList;
# 其它品牌 build 协议相同,还认 33C3:7792~7820、125F:7603 等,见 appConstant.js 的 allVidWhiteList。
VID_PID_WHITELIST = {("33C3", "7788"), ("33C3", "7791")}


def find_ports(whitelist: set[tuple[str, str]] | None = None) -> list[dict]:
    """当前在线、且 VID/PID 在白名单里的 COM 口。

    在线端口取自 HKLM\\HARDWARE\\DEVICEMAP\\SERIALCOMM;端口 → VID/PID 取自 HKLM\\SYSTEM\\CurrentControlSet\\Enum\\USB。
    Enum\\USB 下拔掉后仍会残留旧条目,所以要和上一步求交集。
    返回 [{port, vid, pid, instance, kernelDevice}]。
    """
    if sys.platform != "win32":
        return []
    import winreg

    whitelist = whitelist or VID_PID_WHITELIST
    present: dict[str, str] = {}
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM") as k:
            i = 0
            while True:
                try:
                    dev_name, com, _ = winreg.EnumValue(k, i)
                except OSError:
                    break
                i += 1
                present[com.upper()] = dev_name
    except OSError:
        pass
    found = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Enum\USB") as usb:
            i = 0
            while True:
                try:
                    dev = winreg.EnumKey(usb, i)
                except OSError:
                    break
                i += 1
                m = re.match(r"VID_([0-9A-F]{4})&PID_([0-9A-F]{4})", dev, re.I)
                if not m:
                    continue
                vid, pid = m.group(1).upper(), m.group(2).upper()
                if (vid, pid) not in whitelist:
                    continue
                with winreg.OpenKey(usb, dev) as dk:
                    j = 0
                    while True:
                        try:
                            inst = winreg.EnumKey(dk, j)
                        except OSError:
                            break
                        j += 1
                        try:
                            with winreg.OpenKey(dk, inst + r"\Device Parameters") as pk:
                                com, _ = winreg.QueryValueEx(pk, "PortName")
                        except OSError:
                            continue
                        if com.upper() in present:
                            found.append({"port": com, "vid": vid, "pid": pid,
                                          "instance": f"USB\\{dev}\\{inst}", "kernelDevice": present[com.upper()]})
    except OSError:
        pass
    return sorted(found, key=lambda f: _port_number(f["port"]))


def _port_number(port: str) -> int:
    m = re.fullmatch(r"COM(\d+)", port, re.I)
    return int(m.group(1)) if m else 0


def port_presence(port: str):
    """返回 present() 函数:该 COM 口当前是否在线。只读注册表,不碰串口。"""
    target = port.upper()

    def present() -> bool:
        return any(f["port"].upper() == target for f in find_ports())

    return present


def wait_reboot(port: str, present=None, timeout: float = 20.0, settle: float = 3.0, poll: float = 0.05,
                _sleep=time.sleep, _clock=time.monotonic) -> float:
    """restart(0x01) 之后调用:等屏把 USB 重新枚举完 —— COM 口先消失再出现 —— 再留 settle 秒余量。

    只读注册表,绝不打开串口。返回总耗时(秒);COM 口到 timeout 秒还没回来则抛 TimeoutError。
    真机实测:端口约 0.05 ~ 0.2 秒消失、约 12 秒回来。
    settle 取 3 秒:回来后马上就连的几次里,屏出现过长时间不应答,宁可多等。
    """
    if sys.platform != "win32":
        raise OSError("只在 Windows 上可用")
    present = present or port_presence(port)
    t0 = _clock()
    while present() and _clock() - t0 < 3.0:       # 等它消失;固件若没重启(端口一直在)最多等 3 秒
        _sleep(poll)
    while not present() and _clock() - t0 < timeout:
        _sleep(poll)
    if not present():
        raise TimeoutError(f"COM 口 {port} 在 {timeout:.0f} 秒内没有重新出现(屏可能卡在启动里,请拔插 USB 线)。")
    _sleep(settle)
    return _clock() - t0

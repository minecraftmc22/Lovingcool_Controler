# SPDX-License-Identifier: MIT
"""Win32 串口:重叠 I/O(overlapped)+ 自己的超时。只用 kernel32,不依赖 pyserial。

移植自逆向参考实现(`_reverse/reference/lcmonitor.py`,MIT),这部分已在真机上验证。

为什么不用同步读写:真机上见过屏不应答时同步调用无限期阻塞 —— WriteFile 卡住 60 秒,
GetCommState 永不返回(进程被杀后还残留成僵尸)。node-serialport 用的也是异步 I/O。
这里每一步等待都有上限:
  open_timeout   打开 + 配置(放线程里做)的上限
  write_timeout  单次写入完成的上限
读请求一直挂在驱动里,read(timeout) 只是在等它完成,没有额外的等待开销。
"""
from __future__ import annotations

import ctypes
import sys
import threading
import time

if sys.platform == "win32":
    from ctypes import wintypes
else:  # Linux 打包版可以启动 UI;Win32 串口调用在运行时给出提示
    wintypes = None  # type: ignore[assignment]

ERROR_ACCESS_DENIED = 5
ERROR_IO_PENDING = 997
ERROR_OPERATION_ABORTED = 995
WAIT_OBJECT_0 = 0
FILE_FLAG_OVERLAPPED = 0x40000000
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

if sys.platform == "win32":
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class DCB(ctypes.Structure):
        _fields_ = [
            ("DCBlength", wintypes.DWORD), ("BaudRate", wintypes.DWORD), ("flags", wintypes.DWORD),
            ("wReserved", wintypes.WORD), ("XonLim", wintypes.WORD), ("XoffLim", wintypes.WORD),
            ("ByteSize", ctypes.c_ubyte), ("Parity", ctypes.c_ubyte), ("StopBits", ctypes.c_ubyte),
            ("XonChar", ctypes.c_char), ("XoffChar", ctypes.c_char), ("ErrorChar", ctypes.c_char),
            ("EofChar", ctypes.c_char), ("EvtChar", ctypes.c_char), ("wReserved1", wintypes.WORD),
        ]

    class COMMTIMEOUTS(ctypes.Structure):
        _fields_ = [
            ("ReadIntervalTimeout", wintypes.DWORD), ("ReadTotalTimeoutMultiplier", wintypes.DWORD),
            ("ReadTotalTimeoutConstant", wintypes.DWORD), ("WriteTotalTimeoutMultiplier", wintypes.DWORD),
            ("WriteTotalTimeoutConstant", wintypes.DWORD),
        ]

    class OVERLAPPED(ctypes.Structure):
        _fields_ = [
            ("Internal", ctypes.c_size_t), ("InternalHigh", ctypes.c_size_t),
            ("Offset", wintypes.DWORD), ("OffsetHigh", wintypes.DWORD), ("hEvent", wintypes.HANDLE),
        ]

    def _proto(func, restype, *argtypes):
        func.restype, func.argtypes = restype, argtypes
        return func

    _CreateFileW = _proto(k32.CreateFileW, wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                          ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    _CloseHandle = _proto(k32.CloseHandle, wintypes.BOOL, wintypes.HANDLE)
    _GetCommState = _proto(k32.GetCommState, wintypes.BOOL, wintypes.HANDLE, ctypes.POINTER(DCB))
    _SetCommState = _proto(k32.SetCommState, wintypes.BOOL, wintypes.HANDLE, ctypes.POINTER(DCB))
    _SetCommTimeouts = _proto(k32.SetCommTimeouts, wintypes.BOOL, wintypes.HANDLE, ctypes.POINTER(COMMTIMEOUTS))
    _SetupComm = _proto(k32.SetupComm, wintypes.BOOL, wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD)
    _WriteFile = _proto(k32.WriteFile, wintypes.BOOL, wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                        ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(OVERLAPPED))
    _ReadFile = _proto(k32.ReadFile, wintypes.BOOL, wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                       ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(OVERLAPPED))
    _CreateEventW = _proto(k32.CreateEventW, wintypes.HANDLE, ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL,
                           wintypes.LPCWSTR)
    _ResetEvent = _proto(k32.ResetEvent, wintypes.BOOL, wintypes.HANDLE)
    _WaitForSingleObject = _proto(k32.WaitForSingleObject, wintypes.DWORD, wintypes.HANDLE, wintypes.DWORD)
    _GetOverlappedResult = _proto(k32.GetOverlappedResult, wintypes.BOOL, wintypes.HANDLE, ctypes.POINTER(OVERLAPPED),
                                  ctypes.POINTER(wintypes.DWORD), wintypes.BOOL)
    _CancelIoEx = _proto(k32.CancelIoEx, wintypes.BOOL, wintypes.HANDLE, ctypes.POINTER(OVERLAPPED))

    # DCB.flags 位域(见 winbase.h 的 DCB 定义)
    _F_BINARY = 1 << 0
    _F_PARITY = 1 << 1
    _F_OUTX_CTS = 1 << 2
    _F_OUTX_DSR = 1 << 3
    _M_DTR = 0x3 << 4          # 0=DISABLE 1=ENABLE 2=HANDSHAKE
    _F_DSR_SENS = 1 << 6
    _F_TXCONTXOFF = 1 << 7
    _F_OUTX = 1 << 8
    _F_INX = 1 << 9
    _F_ERRCHAR = 1 << 10
    _F_NULL = 1 << 11
    _M_RTS = 0x3 << 12         # 0=DISABLE 1=ENABLE 2=HANDSHAKE 3=TOGGLE
    _F_ABORT = 1 << 14

    _PINNED: list = []         # 关闭句柄线程还在跑的 SerialPort 对象,保证驱动仍可能引用的缓冲区不被回收


class SerialPort:
    """串口:重叠 I/O(overlapped)+ 自己的超时。只用 Win32 API,不依赖 pyserial。"""

    def __init__(self, port: str, baud: int = 2_000_000, dtr: bool = True, rts: bool = True,
                 open_timeout: float = 8.0, write_timeout: float = 5.0) -> None:
        # DTR 必须拉高:屏的固件只在 DTR 置位后才处理主机发来的数据(真机实测:
        # 不拉 DTR → 任何命令都无应答;只拉 RTS 也无应答)。node-serialport 的默认值同样是 dtr/rts = true。
        self.port, self.baud, self.dtr, self.rts = port, baud, dtr, rts
        self.open_timeout, self.write_timeout = open_timeout, write_timeout
        self.write_secs = 0.0      # 最近一次 write() 从提交到完成花的时间
        self._h = None
        self._ov_w = self._ov_r = None
        self._rbuf = None
        self._read_pending = self._write_pending = False
        self._abandon = False      # open() 等超时后放弃,迟到的句柄要立刻关掉

    @property
    def is_open(self) -> bool:
        return self._h is not None

    # -- 打开
    def open(self) -> None:
        if self.is_open:
            return
        if sys.platform != "win32":
            raise OSError(1, "串口层只实现了 Win32 重叠 I/O,请在 Windows 上运行")
        done, box = threading.Event(), {}

        def worker():
            try:
                self._configure()
                box["ok"] = True
            except OSError as e:
                box["err"] = e
            finally:
                done.set()
                if self._abandon and self._h is not None:      # 调用方已经不等了:别留下句柄
                    self._drop_handle()

        self._abandon = False
        threading.Thread(target=worker, name="llk-serial-open", daemon=True).start()
        if not done.wait(self.open_timeout):
            self._abandon = True
            if done.is_set() and self._h is not None:
                self._drop_handle()
            raise TimeoutError(f"打开 {self.port} 的步骤在 {self.open_timeout:.0f} 秒内没有完成:"
                               "屏可能正在重启或已无响应")
        if "err" in box:
            raise box["err"]

    def _configure(self) -> None:
        path = self.port if self.port.startswith("\\\\.\\") else "\\\\.\\" + self.port
        h = _CreateFileW(path, 0xC0000000, 0, None, 3, FILE_FLAG_OVERLAPPED, None)   # GENERIC_READ|WRITE, 不共享, OPEN_EXISTING
        if h is None or h == INVALID_HANDLE_VALUE:
            err = ctypes.get_last_error()
            raise OSError(err, f"打开 {self.port} 失败: {ctypes.FormatError(err).strip()}")
        try:
            dcb = DCB()
            dcb.DCBlength = ctypes.sizeof(DCB)
            if not _GetCommState(h, ctypes.byref(dcb)):
                raise ctypes.WinError(ctypes.get_last_error())
            dcb.BaudRate = self.baud
            clear = (_F_PARITY | _F_OUTX_CTS | _F_OUTX_DSR | _M_DTR | _F_DSR_SENS | _F_TXCONTXOFF
                     | _F_OUTX | _F_INX | _F_ERRCHAR | _F_NULL | _M_RTS | _F_ABORT)
            dcb.flags = (dcb.flags & ~clear) | _F_BINARY | (int(self.dtr) << 4) | (int(self.rts) << 12)
            dcb.ByteSize, dcb.Parity, dcb.StopBits = 8, 0, 0
            if not _SetCommState(h, ctypes.byref(dcb)):
                raise ctypes.WinError(ctypes.get_last_error())
            # ReadIntervalTimeout=20ms:字节到齐一小段就算一次读完成;读写都不设总超时,由我们自己的等待控制
            if not _SetCommTimeouts(h, ctypes.byref(COMMTIMEOUTS(20, 0, 0, 0, 0))):
                raise ctypes.WinError(ctypes.get_last_error())
            _SetupComm(h, 1 << 16, 1 << 20)                            # 64K 收 / 1M 发缓冲,失败无所谓
            self._ov_w = OVERLAPPED()
            self._ov_r = OVERLAPPED()
            self._ov_w.hEvent = _CreateEventW(None, True, False, None)   # 手动复位事件
            self._ov_r.hEvent = _CreateEventW(None, True, False, None)
            self._rbuf = ctypes.create_string_buffer(65536)
        except BaseException:
            _CloseHandle(h)
            raise
        self._h = h

    # -- 关闭
    def _drop_handle(self, wait: float = 3.0) -> None:
        h, self._h = self._h, None
        if h is None or h == INVALID_HANDLE_VALUE:
            return
        _CancelIoEx(h, None)                                    # 取消这个句柄上所有未决 I/O
        deadline = time.monotonic() + wait                      # 等它们真的结束(驱动不再引用我们的缓冲区)
        for ov, pending in ((self._ov_r, self._read_pending), (self._ov_w, self._write_pending)):
            if pending and ov is not None:
                left = max(0, int((deadline - time.monotonic()) * 1000))
                _WaitForSingleObject(ov.hEvent, left)
        self._read_pending = self._write_pending = False
        _PINNED.append(self)
        threading.Thread(target=self._close_handle, args=(h,), name="llk-serial-close", daemon=True).start()

    def _close_handle(self, h) -> None:
        try:
            _CloseHandle(h)                 # 设备无响应时这一步可能阻塞很久,所以放线程里
        finally:
            try:
                _PINNED.remove(self)
            except ValueError:
                pass

    def close(self) -> None:
        self._abandon = True
        self._drop_handle()

    # -- 写
    def write(self, data: bytes) -> None:
        if self._h is None:
            raise OSError(6, "串口未打开")
        ov, n = self._ov_w, wintypes.DWORD(0)
        buf = ctypes.create_string_buffer(bytes(data), len(data))
        _ResetEvent(ov.hEvent)
        t0 = time.perf_counter()
        if not _WriteFile(self._h, buf, len(data), ctypes.byref(n), ctypes.byref(ov)):
            err = ctypes.get_last_error()
            if err != ERROR_IO_PENDING:
                raise OSError(err, f"写 {self.port} 失败: {ctypes.FormatError(err).strip()}")
        self._write_pending = True
        try:
            if _WaitForSingleObject(ov.hEvent, int(self.write_timeout * 1000)) != WAIT_OBJECT_0:
                _CancelIoEx(self._h, ctypes.byref(ov))
                _WaitForSingleObject(ov.hEvent, 3000)
                raise TimeoutError(f"写入 {len(data)} 字节超过 {self.write_timeout:.0f} 秒未完成:屏没有在接收数据")
            if not _GetOverlappedResult(self._h, ctypes.byref(ov), ctypes.byref(n), False):
                err = ctypes.get_last_error()
                if err == ERROR_OPERATION_ABORTED:
                    raise TimeoutError(f"写入 {len(data)} 字节被取消") from None
                raise OSError(err, f"写 {self.port} 失败: {ctypes.FormatError(err).strip()}")
        finally:
            self._write_pending = False
        self.write_secs = time.perf_counter() - t0
        if n.value != len(data):
            raise OSError(0, f"只写出 {n.value}/{len(data)} 字节")

    # -- 读
    def _arm_read(self) -> None:
        ov, n = self._ov_r, wintypes.DWORD(0)
        _ResetEvent(ov.hEvent)
        if not _ReadFile(self._h, self._rbuf, len(self._rbuf), ctypes.byref(n), ctypes.byref(ov)):
            err = ctypes.get_last_error()
            if err != ERROR_IO_PENDING:
                if err == ERROR_OPERATION_ABORTED:
                    return                      # 正在关闭
                raise OSError(err, f"读 {self.port} 失败: {ctypes.FormatError(err).strip()}")
        self._read_pending = True

    def read(self, timeout: float = 0.05) -> bytes:
        """已到达的字节;timeout 秒内没有就返回 b''。"""
        if self._h is None:
            return b""
        if not self._read_pending:
            self._arm_read()
        ov, n = self._ov_r, wintypes.DWORD(0)
        if _WaitForSingleObject(ov.hEvent, max(0, int(timeout * 1000))) != WAIT_OBJECT_0:
            return b""
        self._read_pending = False
        if not _GetOverlappedResult(self._h, ctypes.byref(ov), ctypes.byref(n), False):
            return b""                          # 被取消 / 设备断开:当作没有数据,由随后的写入报错
        return self._rbuf.raw[:n.value]

    def purge_rx(self, quiet: float = 0.03) -> bytes:
        """丢掉已经到达但还没读走的数据,返回丢掉的内容(诊断用)。

        不用 PurgeComm —— 那是同步调用,设备无响应时可能阻塞。驱动里已经积压的数据一提交读就会立刻完成;
        quiet 秒内没有新数据就认为清空了,读请求继续挂在驱动里留给下一次 read()。"""
        dropped = bytearray()
        if self._h is None:
            return b""
        if not self._read_pending:
            self._arm_read()
        deadline = time.monotonic() + 0.5                        # 硬上限
        while self._read_pending and time.monotonic() < deadline:
            if _WaitForSingleObject(self._ov_r.hEvent, int(quiet * 1000)) != WAIT_OBJECT_0:
                break
            self._read_pending = False
            n = wintypes.DWORD(0)
            if not _GetOverlappedResult(self._h, ctypes.byref(self._ov_r), ctypes.byref(n), False):
                break                                           # 被取消 / 设备断开
            dropped += self._rbuf.raw[:n.value]
            if n.value:
                self._arm_read()
        return bytes(dropped)

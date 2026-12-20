"""python -m app / 打包后的可执行程序:启动服务并打开浏览器。"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import threading
import webbrowser

from app.storage.settings_store import SettingsStore


def _ensure_stdio() -> None:
    """Windows 无控制台打包(sys.stdout/stderr 为 None)时把日志落到数据目录;输出统一用 UTF-8。"""
    if sys.stdout is None or sys.stderr is None:
        try:
            from app.config import data_dir
            log_dir = data_dir() / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            stream = open(log_dir / "console.log", "a", encoding="utf-8", buffering=1)
        except OSError:
            stream = open(os.devnull, "w", encoding="utf-8")
        if sys.stdout is None:
            sys.stdout = stream
        if sys.stderr is None:
            sys.stderr = stream
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, OSError, ValueError):
            pass


def main(argv: list[str] | None = None) -> int:
    _ensure_stdio()
    settings = SettingsStore().settings
    ap = argparse.ArgumentParser(prog="Lovingcool_Controler", description="LOVINGCOOL MONITOR 串口屏控制程序")
    ap.add_argument("--host", default=settings.host, help="监听地址(默认 127.0.0.1)")
    ap.add_argument("--port", type=int, default=settings.port, help="监听端口(默认 8000)")
    ap.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    ap.add_argument("--log-level", default="info", choices=["debug", "info", "warning", "error"])
    args = ap.parse_args(argv)

    logging.basicConfig(level=getattr(logging, args.log_level.upper()),
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s", datefmt="%H:%M:%S")

    if not args.no_browser:
        url = f"http://{args.host}:{args.port}"
        threading.Timer(1.5, webbrowser.open, args=(url,)).start()

    import uvicorn

    from app.main import app as fastapi_app

    uvicorn.run(fastapi_app, host=args.host, port=args.port, log_level=args.log_level)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

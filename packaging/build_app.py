"""PyInstaller onedir 构建:Lovingcool_Controler(Windows / Linux 通用)。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_NAME = "Lovingcool_Controler"


def main() -> int:
    try:
        import PyInstaller.__main__ as pyi
    except ImportError:
        print("PyInstaller is not installed. Run: pip install pyinstaller", file=sys.stderr)
        return 2

    sep = os.pathsep
    datas = [
        ("app/templates", "app/templates"),
        ("app/static", "app/static"),
        ("app/presets", "app/presets"),
        ("app/plugins/builtin", "app/plugins/builtin"),
    ]
    hidden = [
        "app.main",
        "uvicorn.logging",
        "uvicorn.loops.auto",
        "uvicorn.loops.asyncio",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.http.h11_impl",
        "uvicorn.protocols.websockets.auto",
        "uvicorn.lifespan.on",
        "uvicorn.lifespan.off",
    ]
    args = [
        "--noconfirm",
        "--clean",
        "--name", APP_NAME,
        "--onedir",
        "--console",
        "--paths", str(ROOT),
        "--distpath", str(ROOT / "dist"),
        "--workpath", str(ROOT / "build" / "pyinstaller"),
        "--specpath", str(ROOT / "build"),
        "--collect-submodules", "uvicorn",
        "--collect-submodules", "app",
    ]
    for mod in hidden:
        args += ["--hidden-import", mod]
    for src, dst in datas:
        args += ["--add-data", f"{ROOT / src}{sep}{dst}"]
    if sys.platform == "win32":
        icon = ROOT / "packaging" / "windows" / "app.ico"
        if icon.exists():
            args += ["--icon", str(icon)]
    args.append(str(ROOT / "packaging" / "entry.py"))

    print("PyInstaller args:", " ".join(args), flush=True)
    pyi.run(args)

    out = ROOT / "dist" / APP_NAME
    exe = out / f"{APP_NAME}.exe" if sys.platform == "win32" else out / APP_NAME
    if not exe.exists():
        print(f"Missing build output: {exe}", file=sys.stderr)
        return 1
    print(f"Build complete: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

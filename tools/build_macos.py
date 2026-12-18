#!/usr/bin/env python3
"""macOS 双架构打包脚本。

用法:
    python tools/build_macos.py                     # 用当前 Python 的架构打一个包
    python tools/build_macos.py --x64-python PATH   # 额外用 x86_64 的 Python 打 Intel 包
    python tools/build_macos.py --all --x64-python PATH   # arm64 + x64 都打

产物(与自动更新下载的资产名一致):
    dist/FistAlarm-macOS-arm64.zip
    dist/FistAlarm-macOS-x64.zip
zip 里是 FistAlarm.app(ditto 打包,保留可执行权限和符号链接)。

在 Apple Silicon 上用 x86_64 的 Python 打包时,系统 CLT 的 lipo / install_name_tool /
codesign 经由 xcrun 加载,可能缺少 x86_64 切片;脚本会自动给它们套一层
`arch -arm64` 包装,绕过这个环境问题。
"""
from __future__ import annotations

import argparse
import os
import platform
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _arch_of(python: str) -> str:
    out = subprocess.check_output(
        [python, "-c", "import platform; print(platform.machine())"], text=True
    ).strip()
    return "arm64" if out in ("arm64", "aarch64") else "x64"


def _host_is_apple_silicon() -> bool:
    """宿主是不是 Apple Silicon。

    不能用 platform.machine():本脚本若由 x86_64 的 Python 运行(Rosetta 下),
    它报告 x86_64。hw.optional.arm64 反映的是真实芯片,不受 Rosetta 影响。
    """
    try:
        out = subprocess.run(
            ["sysctl", "-n", "hw.optional.arm64"], capture_output=True, text=True
        ).stdout.strip()
        return out == "1"
    except OSError:
        return platform.machine() == "arm64"


def _wrapper_dir_for_x64() -> str | None:
    """在 arm64 宿主上打 x64 包时,给经由 xcrun 的系统工具套 arm64 包装。"""
    if not _host_is_apple_silicon():
        return None
    tmp = tempfile.mkdtemp(prefix="fistalarm-x64-tools-")
    for tool in ("lipo", "install_name_tool", "otool", "codesign"):
        path = Path(tmp) / tool
        path.write_text(f'#!/bin/sh\nexec arch -arm64 /usr/bin/{tool} "$@"\n')
        path.chmod(0o755)
    return tmp


def build(python: str) -> Path:
    """用指定 Python 构建 .app 并打成 zip,返回 zip 路径。"""
    arch = _arch_of(python)
    distpath = ROOT / "dist"
    workpath = ROOT / f"build-macos-{arch}"
    env = os.environ.copy()
    if arch == "x64":
        wrapper = _wrapper_dir_for_x64()
        if wrapper:
            env["PATH"] = wrapper + os.pathsep + env.get("PATH", "")
    subprocess.run(
        [
            python,
            "-m",
            "PyInstaller",
            str(ROOT / "FistAlarm.spec"),
            "--noconfirm",
            "--distpath",
            str(distpath),
            "--workpath",
            str(workpath),
        ],
        cwd=ROOT,
        env=env,
        check=True,
    )
    app = distpath / "FistAlarm.app"
    if not app.is_dir():
        raise SystemExit(f"打包失败:找不到 {app}")
    zip_path = distpath / f"FistAlarm-macOS-{arch}.zip"
    zip_path.unlink(missing_ok=True)
    subprocess.run(
        ["ditto", "-c", "-k", "--keepParent", str(app), str(zip_path)],
        check=True,
    )
    print(f"✓ {arch}: {zip_path}")
    return zip_path


def main() -> int:
    parser = argparse.ArgumentParser(description="FistAlarm macOS 双架构打包")
    parser.add_argument("--x64-python", metavar="PATH", default=None,
                        help="x86_64 的 Python 路径(通常是一个 x86_64 虚拟环境的 bin/python)")
    parser.add_argument("--all", action="store_true",
                        help="当前架构 + x64 都打(需要配合 --x64-python)")
    args = parser.parse_args()

    if platform.system() != "Darwin":
        raise SystemExit("只能在 macOS 上运行")

    if args.all:
        pythons = [sys.executable]
        if not args.x64_python:
            raise SystemExit("--all 需要同时提供 --x64-python")
        pythons.append(args.x64_python)
    else:
        pythons = [sys.executable]
        if args.x64_python:
            pythons.append(args.x64_python)

    for python in pythons:
        build(python)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

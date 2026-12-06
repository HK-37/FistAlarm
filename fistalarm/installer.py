"""把下载好的新版 exe 换到当前 exe 的位置。

Windows 上运行中的 exe 不能被覆盖、也不能被删除,所以替换不能在本进程里做:

    托盘(旧版)  →  拉起「新版 exe --apply-update <旧 exe> --wait-pid <旧 PID>」
                 →  立即退出
    新版进程     →  等旧 PID 消失 → 旧 exe 改名留作 .old 备份 → 新版就位 → 拉起它 → 自己退出

之所以让**新版**去执行替换:替换逻辑每一版都得有一份,而改完就重启的用户手边
最新版一定是最全的;而且新版进程自己的文件在临时目录里,不涉及"改自己"。

源码运行(`python -m fistalarm` / `run_fistalarm.py`)没有可替换的目标,
`current_exe()` 返回 None,托盘据此退回"打开下载页"。

失败处置:替换失败只写 tray.log 并弹一个消息框,不动旧文件;替换前的旧 exe
留一份 `.old`,新版起不来时手工换回来即可。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

from .store import default_data_dir

APPLY_ARG = "--apply-update"
WAIT_ARG = "--wait-pid"

# 下载下来的新版放在数据目录里,不污染 exe 所在文件夹(可能是 Program Files)。
UPDATE_DIR_NAME = "update"

# 拉起后不跟着父进程一起死:托盘点完"重启并更新"就会退出。
_DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def is_frozen() -> bool:
    """是不是打包后的 exe。源码运行时没有可替换的 exe。"""
    return bool(getattr(sys, "frozen", False))


def current_exe() -> Path | None:
    """当前运行的 exe 路径;源码运行时 None。"""
    return Path(sys.executable) if is_frozen() else None


def update_dir() -> Path:
    return default_data_dir() / UPDATE_DIR_NAME


def staging_path(target: Path) -> Path:
    """新版先复制到这里,再一次性换上去。"""
    return target.with_name(target.name + ".new")


def backup_path(target: Path) -> Path:
    return target.with_name(target.name + ".old")


def apply_command(new_exe: Path, target: Path, wait_pid: int) -> list[str]:
    """替换进程的命令行。新版 exe 也是本程序,靠这两个参数进"替换模式"。"""
    return [str(new_exe), APPLY_ARG, str(target), WAIT_ARG, str(wait_pid)]


def spawn_applier(
    new_exe: Path,
    target: Path,
    wait_pid: int,
    popen: Callable[..., object] = subprocess.Popen,
) -> None:
    """拉起替换进程。它必须活过本进程的退出,所以要 detached。"""
    popen(
        apply_command(new_exe, target, wait_pid),
        close_fds=True,
        creationflags=_DETACHED | _NO_WINDOW if sys.platform == "win32" else 0,
    )


def wait_for_exit(pid: int, timeout: float = 60.0) -> bool:
    """等进程消失。超时或失败都返回 False,由调用方决定要不要继续。

    Windows 上用 OpenProcess + WaitForSingleObject(阻塞等,不轮询);
    其他平台用 os.kill(pid, 0) 轮询,测试和无 Windows 环境也能跑。
    """
    if pid <= 0:
        return True
    if sys.platform == "win32":
        return _wait_windows(pid, timeout)

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            return True
        time.sleep(0.05)
    return False


def _wait_windows(pid: int, timeout: float) -> bool:
    import ctypes

    SYNCHRONIZE = 0x00100000
    WAIT_OBJECT_0 = 0
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(SYNCHRONIZE, False, pid)
    if not handle:
        return True  # 打不开 = 已经没了(或权限不足,再等也没用)
    try:
        result = kernel32.WaitForSingleObject(handle, int(timeout * 1000))
        return result == WAIT_OBJECT_0
    finally:
        kernel32.CloseHandle(handle)


def install_staged(new_exe: Path, target: Path) -> Path:
    """复制 → 备份旧版 → 就位。返回 target。任何一步失败都抛异常。"""
    staged = staging_path(target)
    shutil.copy2(new_exe, staged)

    backup = backup_path(target)
    if target.exists():
        try:
            os.replace(target, backup)
        except OSError:
            backup.unlink(missing_ok=True)  # 旧备份清不掉就先删掉再试一次
            os.replace(target, backup)

    os.replace(staged, target)
    return target


def cleanup_leftovers(target: Path | None) -> None:
    """删掉上次更新留下的 .old / .new / .part。

    在程序**成功启动之后**调用:能跑到这里说明新版本身没崩,
    那份 .old 备份已经不需要了。清不掉也无所谓,不抛异常。
    """
    if target is None:
        return
    for path in (
        backup_path(target),
        staging_path(target),
        target.with_name(target.name + ".part"),
    ):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def cleanup_downloads() -> None:
    """清空下载目录。替换进程自己删不掉正在运行的 exe,所以留到下次启动再清。"""
    directory = update_dir()
    if not directory.is_dir():
        return
    for path in directory.iterdir():
        try:
            path.unlink()
        except OSError:
            pass
    try:
        directory.rmdir()
    except OSError:
        pass


def apply_update(
    new_exe: Path,
    target: Path,
    wait_pid: int = 0,
    *,
    wait: Callable[[int, float], bool] = wait_for_exit,
    launch: Callable[[Path], None] | None = None,
) -> None:
    """替换进程的主体:等旧进程 → 换上新版 → 拉起它。失败一律抛异常。"""
    if wait_pid > 0:
        wait(wait_pid)
    install_staged(new_exe, target)
    (launch or _launch)(target)
    cleanup_new_exe(new_exe)


def _launch(path: Path) -> None:
    subprocess.Popen([str(path)], close_fds=True)


def cleanup_new_exe(new_exe: Path) -> None:
    """删掉临时目录里那份新 exe。删不掉(还被自己占着)就算了,下次启动再清。"""
    try:
        new_exe.unlink(missing_ok=True)
    except OSError:
        pass

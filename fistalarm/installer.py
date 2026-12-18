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
    """当前运行的 exe / 可执行文件路径;源码运行时 None。

    macOS 打包后 sys.executable 指向 .app/Contents/MacOS/FistAlarm,
    真正要替换的是外层 .app 目录——用 current_target() 拿。
    """
    return Path(sys.executable) if is_frozen() else None


def find_app_bundle(path: Path) -> Path | None:
    """从给定路径向上找外层 .app 包(macOS)。找不到返回 None。"""
    path = Path(path)
    start = path if path.is_dir() else path.parent
    for candidate in (start, *start.parents):
        if candidate.suffix == ".app":
            return candidate
    return None


def current_target() -> Path | None:
    """自动更新要替换的目标:Windows 是 exe 本身,macOS 是 .app 包。"""
    exe = current_exe()
    if exe is None:
        return None
    if sys.platform == "darwin":
        return find_app_bundle(exe)
    return exe


def update_dir() -> Path:
    return default_data_dir() / UPDATE_DIR_NAME


def staging_path(target: Path) -> Path:
    """新版先复制到这里,再一次性换上去。"""
    return target.with_name(target.name + ".new")


def backup_path(target: Path) -> Path:
    return target.with_name(target.name + ".old")


def apply_command(new_exe: Path, target: Path, wait_pid: int) -> list[str]:
    """替换进程的命令行。新版程序也是本程序,靠这两个参数进"替换模式"。"""
    return [str(new_exe), APPLY_ARG, str(target), WAIT_ARG, str(wait_pid)]


def extract_app_bundle(zip_path: Path, dest_dir: Path) -> Path:
    """macOS:把下载的 zip 解压成 .app 包,返回 .app 路径。

    用系统的 ditto 而不是 Python zipfile:zipfile 会丢可执行权限和符号链接,
    解出来的 .app 可能起不来。ditto 完整保留 bundle 结构。
    """
    dest_dir = Path(dest_dir)
    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        ["ditto", "-x", "-k", str(zip_path), str(dest_dir)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise OSError(f"解压更新包失败：{result.stderr.strip() or result.returncode}")
    apps = sorted(dest_dir.glob("*.app"))
    if not apps:
        raise OSError("更新包里没有找到 FistAlarm.app")
    return apps[0]


def _app_executable(app: Path) -> Path:
    """取 .app 包里的主可执行文件。"""
    macos_dir = app / "Contents" / "MacOS"
    preferred = macos_dir / "FistAlarm"
    if preferred.exists():
        return preferred
    candidates = sorted(p for p in macos_dir.iterdir() if p.is_file()) if macos_dir.is_dir() else []
    if not candidates:
        raise OSError(f"应用包里找不到可执行文件：{app}")
    return candidates[0]


def spawn_applier(
    new_package: Path,
    target: Path,
    wait_pid: int,
    popen: Callable[..., object] = subprocess.Popen,
) -> None:
    """拉起替换进程。它必须活过本进程的退出,所以要 detached。

    Windows:new_package 就是新版 exe,直接拉起。
    macOS:new_package 是下载的 zip,先解压出 .app,再拉起里面的可执行文件。
    """
    if sys.platform == "darwin":
        new_app = extract_app_bundle(new_package, update_dir() / "extracted")
        binary = _app_executable(new_app)
        popen(
            apply_command(binary, target, wait_pid),
            close_fds=True,
            start_new_session=True,
        )
        return
    popen(
        apply_command(new_package, target, wait_pid),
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


def install_staged_app(new_app: Path, target: Path) -> Path:
    """macOS:用新版 .app 包整个替换旧 .app。任何一步失败都抛异常。

    target 和 new_app 都是 .app 目录。先拷到 target 旁边的 .new(与 target 同盘,
    rename 才可靠),再把旧的改名为 .old,最后 .new 就位。
    """
    staged = staging_path(target)
    backup = backup_path(target)
    _remove(staged)
    shutil.copytree(new_app, staged, symlinks=True)

    if target.exists():
        _remove(backup)
        os.replace(target, backup)

    os.replace(staged, target)
    return target


def _remove(path: Path) -> None:
    """删文件或目录;不存在就算了。"""
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)
    except OSError:
        pass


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
        _remove(path)


def cleanup_downloads() -> None:
    """清空下载目录。替换进程自己删不掉正在运行的程序,所以留到下次启动再清。"""
    directory = update_dir()
    if not directory.is_dir():
        return
    for path in directory.iterdir():
        _remove(path)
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
    if sys.platform == "darwin" and target.suffix == ".app":
        new_app = find_app_bundle(new_exe)
        if new_app is None:
            raise OSError(f"找不到新版本的 .app 包：{new_exe}")
        install_staged_app(new_app, target)
    else:
        install_staged(new_exe, target)
    (launch or _launch)(target)
    cleanup_new_exe(new_exe)


def _launch(path: Path) -> None:
    if sys.platform == "darwin" and path.suffix == ".app":
        # 通过 LaunchServices 拉起整个 .app;直接 exec 里面的可执行文件也可以,
        # 但 open 更接近用户双击的行为,菜单栏/Dock 图标状态也正常。
        subprocess.Popen(["open", "-n", str(path)], close_fds=True)
        return
    subprocess.Popen([str(path)], close_fds=True)


def cleanup_new_exe(new_exe: Path) -> None:
    """删掉临时目录里那份新 exe。删不掉(还被自己占着)就算了,下次启动再清。"""
    try:
        new_exe.unlink(missing_ok=True)
    except OSError:
        pass

from __future__ import annotations

"""进程清理工具。

pywebview 在 Windows 上用 WebView2,它会派生多个 msedgewebview2.exe 子进程。
当本进程结束时,这些子进程**不保证**被系统回收——尤其是进程被强杀时,
它们会变成孤儿留在后台,累积起来吃内存、拖慢机器(实际踩过:攒到几十个)。

这里提供一个务实的兜底:在打开窗口前记录已存在的 WebView2 进程,关闭后把
"本次新冒出来的"杀掉。只杀新增的,避免误伤用户其他正在用 WebView2 的程序。

仅 Windows 有效(本程序本就是 Windows 专用);其他平台下所有函数都是空操作。
"""

import os
import subprocess
import sys
import time

_WEBVIEW_IMAGE = "msedgewebview2.exe"

# 打包成 windowed exe 后,subprocess 拉 tasklist/taskkill 会各弹一个控制台黑框。
# CREATE_NO_WINDOW 抑制它。仅 Windows 有此标志。
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def _is_windows() -> bool:
    return sys.platform == "win32"


def webview_pids() -> set[int]:
    """返回当前所有 msedgewebview2.exe 的 PID 集合。取不到时返回空集。"""
    if not _is_windows():
        return set()
    try:
        out = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {_WEBVIEW_IMAGE}", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, timeout=10, creationflags=_NO_WINDOW,
        ).stdout
    except Exception:
        return set()

    pids: set[int] = set()
    for line in out.splitlines():
        # CSV 行形如: "msedgewebview2.exe","12345","Console","1","50,000 K"
        parts = [p.strip('"') for p in line.split(",")]
        if len(parts) >= 2 and parts[0].lower() == _WEBVIEW_IMAGE:
            try:
                pids.add(int(parts[1]))
            except ValueError:
                pass
    return pids


def kill_pids(pids: set[int]) -> None:
    """强杀指定 PID 及其子进程树。

    用**一次** taskkill 批量传入所有 PID(而不是每个 PID 起一次进程):
    窗口关闭时往往同时有多个 WebView2 子进程要清,逐个起进程会很慢
    (每个进程启动都可能被杀软扫描拖住,表现为"关窗口卡一下")。
    """
    if not _is_windows() or not pids:
        return
    args = ["taskkill"]
    for pid in pids:
        args.extend(["/PID", str(pid)])
    args.extend(["/T", "/F"])
    try:
        subprocess.run(
            args, capture_output=True, timeout=15, check=False, creationflags=_NO_WINDOW,
        )
    except Exception:
        pass


def select_child_webviews(
    entries: list[tuple[int, int, str]],
    parent_pid: int,
    image: str = _WEBVIEW_IMAGE,
) -> set[int]:
    """从进程表里挑出「父进程是 parent_pid、且映像名是 WebView2」的 PID。

    纯函数,便于测试。entries 每项是 (pid, 父pid, 映像名)。
    只看直接子进程:WebView2 的渲染进程挂在浏览器进程下面,
    kill_pids 的 /T 会连带把整棵树清掉。
    """
    wanted = image.lower()
    return {
        pid
        for pid, ppid, name in entries
        if ppid == parent_pid and (name or "").lower() == wanted
    }


def _process_table() -> list[tuple[int, int, str]]:
    """读一份进程快照 [(pid, 父pid, 映像名)]。取不到时返回空列表。

    用 Toolhelp32 而不是 wmic:wmic 在较新的 Windows 上已被移除,
    而且这样不必为每个查询起一个控制台进程。
    """
    if not _is_windows():
        return []

    import ctypes
    from ctypes import wintypes

    TH32CS_SNAPPROCESS = 0x00000002
    MAX_PATH = 260

    class _PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_void_p),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * MAX_PATH),
        ]

    kernel32 = ctypes.windll.kernel32
    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == -1:  # INVALID_HANDLE_VALUE
        return []

    entries: list[tuple[int, int, str]] = []
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        if not kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
            return []
        while True:
            entries.append(
                (
                    int(entry.th32ProcessID),
                    int(entry.th32ParentProcessID),
                    entry.szExeFile,
                )
            )
            if not kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                break
    except Exception:
        return entries
    finally:
        kernel32.CloseHandle(snapshot)
    return entries


def webview_children_of(pid: int) -> set[int]:
    """本进程(pid)直接派生的 WebView2 子进程。非 Windows 返回空集。"""
    return select_child_webviews(_process_table(), pid)


def kill_webview_children_of(pid: int, wait_seconds: float = 3.0) -> set[int]:
    """强杀本进程派生的 WebView2 子进程,并等到它们真的退出。

    为什么必须等:PyInstaller 单文件包在**本进程退出之后**由引导器删除
    _MEI 解压目录。子进程还开着目录里的 DLL 时删除会失败,弹出
    「Failed to remove temporary directory」。返回前确认它们已经消失,
    引导器才有机会删干净。

    只按「父进程 = pid」精确匹配,不做全系统 PID 差集——
    后者在多个播放器并发时会误杀别人(实锤过)。
    """
    pids = webview_children_of(pid)
    if not pids:
        return set()

    kill_pids(pids)

    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        if not (webview_children_of(pid) & pids):
            break
        time.sleep(0.05)
    return pids


_SINGLE_INSTANCE_HANDLE = None


def _lock_file(name: str):
    """单实例锁文件的位置(macOS 用)。放在数据目录,按名字区分不同锁。"""
    from .store import default_data_dir

    safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in name)
    return default_data_dir() / f"{safe}.lock"


def acquire_single_instance(name: str) -> bool:
    """单实例锁。抢到返回 True;已有同名实例在跑返回 False。

    Windows 用命名 mutex:进程退出时系统自动释放,不留残留锁文件。
    macOS 用 flock:锁文件可以残留(里面存 PID),但文件锁随进程退出自动释放,
    不会因为上次崩溃而再也打不开。句柄存模块全局,防止被 GC 提前释放。
    其他平台一律返回 True(不拦)。
    """
    global _SINGLE_INSTANCE_HANDLE
    if sys.platform == "darwin":
        return _acquire_flock(name)
    if sys.platform != "win32":
        return True
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        ERROR_ALREADY_EXISTS = 183
        handle = kernel32.CreateMutexW(None, False, name)
        if not handle:
            return True  # 创建失败就别拦,宁可多开也别开不出来
        if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
            return False
        _SINGLE_INSTANCE_HANDLE = handle  # 持有到进程结束
        return True
    except Exception:
        return True


def _acquire_flock(name: str) -> bool:
    """macOS 单实例锁:对数据目录下的锁文件加非阻塞排他锁,并写入本进程 PID。"""
    global _SINGLE_INSTANCE_HANDLE
    try:
        import fcntl

        path = _lock_file(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = path.open("a+", encoding="utf-8")
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        handle.seek(0)
        handle.truncate()
        handle.write(str(os.getpid()))
        handle.flush()
        _SINGLE_INSTANCE_HANDLE = handle  # 持有到进程结束,锁才会一直生效
        return True
    except Exception:
        return True


def single_instance_owner_pid(name: str) -> int | None:
    """读取单实例锁文件里记录的持有者 PID(macOS)。没有或读不到返回 None。"""
    if sys.platform != "darwin":
        return None
    try:
        text = _lock_file(name).read_text(encoding="utf-8").strip()
        return int(text) if text else None
    except (OSError, ValueError):
        return None


class WebviewReaper:
    """上下文管理器:进入时记录已有 WebView2,退出时清掉本次新增的。

    用法:
        with WebviewReaper():
            webview.start()
        # start() 返回(窗口关闭)后,本次窗口派生的 WebView2 子进程被回收
    """

    def __enter__(self) -> WebviewReaper:
        self._before = webview_pids()
        return self

    def __exit__(self, *exc) -> None:
        new = webview_pids() - self._before
        kill_pids(new)
        return None

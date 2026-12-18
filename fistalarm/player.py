"""提醒播放器的调用与结果约定。

托盘端和播放器之间用**退出码**通信,不用 socket / 文件:
- 播放器是独立子进程,崩了也不会拖垮托盘
- 退出码是操作系统级的,不需要额外依赖
- 语义简单,一眼能懂

约定:
    0  用户点了关闭(或动画播完正常退出)
    2  用户点了"贪睡 5 分钟"
    其他 异常退出,托盘端按"关闭"处理并记一条日志
"""
from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .screens import (
    CaptureShot,
    WindowTarget,
    is_primary_window,
    pair_shots_with_windows,
)

EXIT_SNOOZE = 2
EXIT_CLOSED = 0

# 打包成 windowed exe 后,用 subprocess 拉子进程会新建一个控制台黑框。
# CREATE_NO_WINDOW 让子进程不带控制台。仅 Windows 有这个标志。
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


@dataclass(frozen=True)
class PlanScreen:
    """计划里的一块屏:用哪张截图、是否主屏、位置(用于和显示器配对)。"""

    shot_path: Path | None
    primary: bool = False
    left: int = 0
    top: int = 0

    def to_dict(self) -> dict:
        return {
            "shot_path": str(self.shot_path) if self.shot_path else None,
            "primary": self.primary,
            "left": self.left,
            "top": self.top,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "PlanScreen":
        raw = data.get("shot_path")
        return cls(
            shot_path=Path(raw) if raw else None,
            primary=bool(data.get("primary", False)),
            left=int(data.get("left", 0)),
            top=int(data.get("top", 0)),
        )


@dataclass
class StrikePlan:
    """一次提醒要做的事。写成 JSON 交给播放器子进程。

    为什么用文件而不是命令行参数:多屏 + 素材以后参数越来越多,
    中文、路径、空值混在一起很容易在 argparse 上出错(踩过)。一份文件
    好读、好测,播放器读坏了也能清楚看到是哪个字段。
    """

    message: str
    hold_seconds: float | None = None
    mode: str = "shatter"                     # shatter / image / video
    media_path: Path | None = None            # 素材绝对路径(只有 image/video 有)
    text_timing: str = "immediate"            # immediate / delay / after_video
    text_delay_seconds: float = 0.0
    muted: bool = False
    screens: list[PlanScreen] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "message": self.message,
            "hold_seconds": self.hold_seconds,
            "mode": self.mode,
            "media_path": str(self.media_path) if self.media_path else None,
            "text_timing": self.text_timing,
            "text_delay_seconds": self.text_delay_seconds,
            "muted": self.muted,
            "screens": [screen.to_dict() for screen in self.screens],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "StrikePlan":
        raw_media = data.get("media_path")
        return cls(
            message=data.get("message", ""),
            hold_seconds=data.get("hold_seconds"),
            mode=data.get("mode", "shatter"),
            media_path=Path(raw_media) if raw_media else None,
            text_timing=data.get("text_timing", "immediate"),
            text_delay_seconds=float(data.get("text_delay_seconds") or 0.0),
            muted=bool(data.get("muted", False)),
            screens=[PlanScreen.from_dict(item) for item in data.get("screens") or []],
        )

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2)

    @classmethod
    def from_json(cls, text: str) -> "StrikePlan":
        return cls.from_dict(json.loads(text))

    def save(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.to_json(), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "StrikePlan":
        return cls.from_json(Path(path).read_text(encoding="utf-8"))


@dataclass(frozen=True)
class WindowJob:
    """播放器要开的一个窗口。window=None 表示"取不到显示器列表时开一个默认全屏窗"。"""

    window: WindowTarget | None
    shot_path: Path | None
    primary: bool


def media_for_job(plan: StrikePlan, job: WindowJob) -> tuple[Path | None, bool]:
    """这个窗口放不放素材、要不要静音。返回 (素材路径, 是否静音)。

    素材模式下每块屏都放同一份素材(不然扩展屏只有黑底,看起来像没生效)。
    副屏一律静音:两块屏同时出声会把声音叠在一起,反而听不清。
    """
    if plan.mode == "shatter" or plan.media_path is None:
        return None, False
    return plan.media_path, bool(plan.muted or not job.primary)


def build_window_jobs(plan: StrikePlan, windows: list[WindowTarget]) -> list[WindowJob]:
    """决定开几个窗口、每个窗口放什么。纯计算,便于测试。

    - 碎屏:每块屏一个窗口,配它自己那张截图;
    - 素材:只有主屏一个窗口放素材,其他屏只显示黑底 + 文字
      (两块屏同时出声会把声音重叠,反而听不清);
    - 截图整体失败或取不到显示器:仍然开出窗口,至少让提醒能看见。
    """
    if plan.mode == "shatter":
        pairs = pair_shots_with_windows(
            [CaptureShot(left=s.left, top=s.top, width=0, height=0,
                         is_primary=s.primary, path=s.shot_path) for s in plan.screens],
            windows,
        )
        if pairs:
            return [
                WindowJob(window=window, shot_path=shot.path, primary=shot.is_primary)
                for shot, window in pairs
            ]
        if windows:
            return [
                WindowJob(window=window, shot_path=None, primary=is_primary_window(window))
                for window in windows
            ]
        return [WindowJob(window=None, shot_path=None, primary=True)]

    # 素材模式:主屏放素材,其余屏黑底出文字
    if not windows:
        return [WindowJob(window=None, shot_path=None, primary=True)]
    primary_window = next((w for w in windows if is_primary_window(w)), windows[0])
    jobs = [WindowJob(window=primary_window, shot_path=None, primary=True)]
    jobs.extend(
        WindowJob(window=window, shot_path=None, primary=False)
        for window in windows
        if window is not primary_window
    )
    return jobs


class StrikeResult:
    """一次提醒的结果。"""

    def __init__(self, returncode: int, snooze_minutes: int = 5) -> None:
        self.returncode = returncode
        self.snooze_minutes = snooze_minutes

    @property
    def snoozed(self) -> bool:
        """用户是否选择了贪睡。异常退出(崩溃/被强杀)不算贪睡。"""
        return self.returncode == EXIT_SNOOZE

    @property
    def failed(self) -> bool:
        return self.returncode not in (EXIT_CLOSED, EXIT_SNOOZE)


def build_strike_command(
    message: str, shot_path: Path | None, hold_seconds: float | None = None
) -> list[str]:
    """拼出拉起播放器的命令行。

    独立成函数是为了可测——不用真的起进程就能验证参数拼装。
    用 sys.executable 保证在打包成 exe 后也指向自己。
    """
    args: list[str] = []
    if getattr(sys, "frozen", False):
        # PyInstaller 打包后,sys.executable 就是 FistAlarm.exe 本身
        args.append(sys.executable)
    else:
        args.extend([sys.executable, "-m", "fistalarm"])
    # 消息必须紧跟 --strike 作为它的值。若放到命令行末尾当位置参数,
    # argparse 会因为 --strike 后面直接是 --shot 而判定 --strike 没取到值,
    # 末尾的中文就成了"无法识别的参数"(实际踩过:管理界面点试播崩在这里)。
    args.extend(["--strike", message or ""])
    if shot_path is not None:
        args.extend(["--shot", str(shot_path)])
    if hold_seconds is not None:
        args.extend(["--hold", str(hold_seconds)])
    return args


def build_plan_command(plan_path: Path) -> list[str]:
    """拼出「按计划文件播放」的命令行。

    计划文件路径里可能有空格,subprocess 用列表传参不会被拆开,
    所以不需要额外加引号。
    """
    args: list[str] = []
    if getattr(sys, "frozen", False):
        args.append(sys.executable)
    else:
        args.extend([sys.executable, "-m", "fistalarm"])
    args.extend(["--strike-plan", str(plan_path)])
    return args


def build_preview_plan(
    message: str, hold_seconds: float | None, data_dir: Path
) -> StrikePlan:
    """试播用的计划:截当前所有屏,播一次碎屏动画。

    试播和正式触发走同一套多屏计划,看到的效果才和真到点一致
    (之前试播只截主屏,双屏用户试播永远发现不了副屏问题)。
    """
    from . import capture

    plan = StrikePlan(message=message, hold_seconds=hold_seconds)
    try:
        shots = capture.capture_all_screens(data_dir / "shots" / "preview")
    except capture.CaptureError:
        shots = []  # 降级纯黑,照常播放
    plan.screens = [
        PlanScreen(shot_path=shot.path, primary=shot.is_primary,
                   left=shot.left, top=shot.top)
        for shot in shots
    ]
    return plan


def build_manage_command() -> list[str]:
    """拼出拉起「管理窗口」子进程的命令行。

    管理窗口必须独立进程:pywebview.start() 要独占主线程的 GUI 事件循环,
    在托盘进程里开窗会和 pystray 的事件循环抢消息泵而死锁(实际踩过假死)。
    """
    if getattr(sys, "frozen", False):
        return [sys.executable, "--manage"]
    return [sys.executable, "-m", "fistalarm", "--manage"]


# 管理窗口的标题。单例检测靠它:已有同标题窗口就激活,不再开新的。
# 必须与 ui/manager.py 里 create_window(title=...) 完全一致。
MANAGER_WINDOW_TITLE = "拳头闹钟 — 管理"


def _activate_existing_manager() -> bool:
    """若管理窗口已开着,把它拉到前台并返回 True;没有则返回 False。

    Windows 用 Win32 FindWindow 按标题找窗口。
    macOS 从单实例锁文件读持有者 PID,再用 NSRunningApplication 激活那个进程。
    """
    if sys.platform == "darwin":
        return _activate_manager_mac()
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, MANAGER_WINDOW_TITLE)
        if not hwnd:
            return False
        # 若最小化了先还原,再置前
        SW_RESTORE = 9
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


def _activate_manager_mac() -> bool:
    from .procutil import single_instance_owner_pid

    pid = single_instance_owner_pid("FistAlarm.Manager.SingleInstance")
    if not pid:
        return False
    try:
        import AppKit  # type: ignore[import-untyped]

        app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is None:
            return False
        app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
        return True
    except Exception:
        return False


def launch_manager() -> None:
    """打开管理窗口。已经开着就激活那一个(单例),否则起一个新子进程。

    不等待子进程结束——托盘不能被它阻塞。
    """
    if _activate_existing_manager():
        return
    # --manage 是 GUI 子进程,不加 CREATE_NO_WINDOW(会伤 WebView2,同 run_strike)。
    # 打包后 FistAlarm.exe windowed,无控制台黑框。
    subprocess.Popen(build_manage_command(), close_fds=True)


def run_strike(
    message: str,
    shot_path: Path | None,
    timeout: float = 300.0,
    hold_seconds: float | None = None,
) -> StrikeResult:
    """拉起播放器并等它结束,返回结果。

    ``timeout`` 是保险:万一播放器卡死,不能让托盘端一起卡住。
    超时按"关闭"处理。

    这里保留旧的「文字 + 一张截图」签名,供 --test 和管理界面的快速试播用;
    正式触发走 run_plan()。
    """
    command = build_strike_command(message, shot_path, hold_seconds)
    return _run(command, timeout)


def run_plan(plan: StrikePlan, plan_path: Path, timeout: float = 300.0) -> StrikeResult:
    """按计划文件拉起播放器并等它结束。

    计划先落盘再起进程:播放器是独立进程,只能从文件读参数。
    """
    plan.save(plan_path)
    return _run(build_plan_command(plan_path), timeout)


def _run(command: list[str], timeout: float) -> StrikeResult:
    _append_log(f"拉起播放器子进程：{command}")
    try:
        # 不加 CREATE_NO_WINDOW:--strike 是 GUI 子进程(要显示全屏动画),
        # 这个标志会破坏子进程里 WebView2 的消息环境,导致页面 loaded 事件不触发、
        # 黑屏一下就结束(实际踩过:自动触发黑屏、手动命令行正常)。
        # 打包后的 FistAlarm.exe 是 windowed,拉起自身 --strike 本就无控制台黑框,
        # 不需要这个标志。黑框只需在 tasklist/taskkill 那类控制台工具上抑制。
        #
        # stderr 必须写文件:windowed 进程没有控制台,子进程的报错(参数不认、
        # 启动失败)本来会消失得无影无踪。之前管理界面点试播"没反应却显示完成",
        # 就是因为它(zero 证据)。stdin 用 DEVNULL,避免继承到无效句柄。
        with _child_err_log().open("ab") as err_file:
            completed = subprocess.run(
                command,
                timeout=timeout,
                stdin=subprocess.DEVNULL,
                stderr=err_file,
            )
        _append_log(f"播放器子进程结束：returncode={completed.returncode}")
        return StrikeResult(completed.returncode)
    except subprocess.TimeoutExpired:
        _append_log("播放器子进程超时,按关闭处理")
        return StrikeResult(EXIT_CLOSED)
    except Exception as exc:
        # 这里必须留痕:之前把异常吞掉,管理界面点试播没反应却显示"已完成",
        # 日志里一片空白,只能靠猜(实锤过)。
        _append_log(f"❌ 拉起播放器失败：{type(exc).__name__}: {exc}")
        return StrikeResult(EXIT_CLOSED)


def _child_err_log() -> Path:
    from .store import default_data_dir

    path = default_data_dir() / "player-child.err.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _append_log(message: str) -> None:
    """从托盘/管理进程写一行到 player.log。

    和 strike_player._log 分开写:player.py 是被 strike_player 导入的,
    反向导入会形成循环。两边写同一个文件、同一种格式。
    """
    try:
        from datetime import datetime

        from .store import default_data_dir

        log_dir = default_data_dir()
        log_dir.mkdir(parents=True, exist_ok=True)
        with (log_dir / "player.log").open("a", encoding="utf-8") as handle:
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
            handle.write(f"[{stamp}] {message}\n")
    except Exception:
        pass  # 日志失败不能影响播放

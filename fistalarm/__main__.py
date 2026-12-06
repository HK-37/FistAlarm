"""FistAlarm 入口。

两种模式,靠启动参数区分:

    FistAlarm.exe                          托盘常驻(默认)
    FistAlarm.exe --strike "文字" [--shot 图]  播放碎屏动画后退出
    FistAlarm.exe --test                   立刻试播一次动画(调试用)
    FistAlarm.exe --list                   打印现有闹钟(调试用)

托盘端到点时会用 --strike 拉起自己的一个子进程,所以两种模式共用同一个 exe。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .models import Alarm, RepeatKind, parse_hhmm
from .store import AlarmStore

EXIT_CLOSED = 0
EXIT_SNOOZE = 2
EXIT_ERROR = 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="fistalarm", description="拳头闹钟")
    parser.add_argument(
        "--strike",
        metavar="文字",
        nargs="?",
        const="",
        help="播放碎屏动画后退出(托盘端内部调用)",
    )
    parser.add_argument("--shot", metavar="图片路径", help="碎屏动画要用的桌面截图")
    parser.add_argument(
        "--strike-plan",
        metavar="计划文件",
        default=None,
        help="按 JSON 计划播放(托盘端内部调用;多屏和素材都走这个)",
    )
    parser.add_argument("--hold", metavar="秒", type=float, default=None,
                        help="拳头停留秒数(配合 --strike,1~3)")
    parser.add_argument("--test", action="store_true", help="立刻试播一次动画")
    parser.add_argument("--manage", action="store_true", help="打开管理窗口(托盘内部调用)")
    parser.add_argument(
        "--auto-preview",
        metavar="闹钟ID",
        default=None,
        help="调试用:打开管理窗口后自动按这条闹钟试播一次",
    )
    parser.add_argument(
        "--check-update", action="store_true", help="检查一次更新,结果写入 tray.log(诊断用)"
    )
    parser.add_argument(
        "--apply-update",
        metavar="目标exe",
        default=None,
        help="替换模式:把本进程(新版 exe)换到目标 exe 的位置再拉起(托盘内部调用)",
    )
    parser.add_argument(
        "--wait-pid", metavar="PID", type=int, default=0,
        help="配合 --apply-update:先等这个进程退出,再替换",
    )
    parser.add_argument("--list", action="store_true", help="打印现有闹钟")
    parser.add_argument("--add", metavar="HH:MM", help="新增一条每天重复的闹钟")
    parser.add_argument("--message", metavar="文字", default="", help="配合 --add 使用")
    return parser


def main(argv: list[str] | None = None) -> int:
    # Windows 控制台默认 GBK,直接 print 中文会乱码甚至抛异常。
    # 这里统一改成 UTF-8,顺带处理 emoji。
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = build_parser()
    args = parser.parse_args(argv)

    if args.strike_plan is not None:
        return _run_strike_plan(Path(args.strike_plan))
    if args.strike is not None:
        return _run_strike(
            args.strike, Path(args.shot) if args.shot else None, args.hold
        )
    if args.apply_update is not None:
        return _run_apply_update(Path(args.apply_update), args.wait_pid)
    if args.test:
        return _run_preview()
    if args.manage:
        return _run_manage(args.auto_preview)
    if args.check_update:
        return _run_check_update()
    if args.list:
        return _run_list()
    if args.add:
        return _run_add(args.add, args.message)
    return _run_tray()


# ------------------------------ 播放模式 ------------------------------

def _try_capture() -> Path | None:
    """给试播/触发用:截主屏,失败就返回 None 让动画走纯黑降级。"""
    from . import capture

    try:
        return capture.capture_primary_screen(
            AlarmStore().path.parent / "shots" / "preview.png"
        )
    except capture.CaptureError:
        return None


def _run_preview() -> int:
    """试播:按当前所有屏截一张,播一次碎屏动画。"""
    from . import player

    store = AlarmStore()
    store.load()
    data_dir = store.path.parent
    try:
        plan = player.build_preview_plan(
            store.default_message, store.fist_hold_seconds, data_dir
        )
        return player.run_plan(plan, data_dir / "shots" / "preview-plan.json").returncode
    except Exception as exc:
        print(f"[FistAlarm] 试播失败：{exc}", file=sys.stderr)
        return EXIT_CLOSED


def _default_message() -> str:
    """读全局默认文案(试播时用),读不到就用出厂值。"""
    store = AlarmStore()
    store.load()
    return store.default_message


def _default_hold() -> float:
    """读全局拳头停留秒数(试播时用)。"""
    store = AlarmStore()
    store.load()
    return store.fist_hold_seconds


def _run_strike_plan(plan_path: Path) -> int:
    """按计划文件播放。任何异常都降级成"正常关闭",不让托盘端看到崩溃。"""
    from . import player, strike_player

    try:
        plan = player.StrikePlan.load(plan_path)
    except Exception as exc:
        print(f"[FistAlarm] 读取播放计划失败：{exc}", file=sys.stderr)
        return EXIT_CLOSED

    try:
        return strike_player.play_plan(plan)
    except Exception as exc:
        print(f"[FistAlarm] 播放提醒失败：{exc}", file=sys.stderr)
        return EXIT_CLOSED


def _run_strike(message: str, shot: Path | None, hold: float | None = None) -> int:
    """播放一次碎屏动画。任何异常都降级成"正常关闭",不让托盘端看到崩溃。"""
    from . import strike_player

    try:
        return strike_player.play(message, shot, hold)
    except Exception as exc:
        # 播放器起不来时,至少把提醒内容打到日志,别让闹钟静默消失
        print(f"[FistAlarm] 播放提醒失败：{exc}", file=sys.stderr)
        return EXIT_CLOSED


# ------------------------------ 托盘模式 ------------------------------

def _run_tray() -> int:
    try:
        from .tray import run_tray
    except ImportError as exc:
        print(f"[FistAlarm] 托盘模式需要 pystray 与 Pillow：{exc}", file=sys.stderr)
        return EXIT_ERROR
    return run_tray()


# ------------------------------ 管理窗口模式 ------------------------------

def _run_check_update() -> int:
    """检查一次更新并记日志。打包后的 exe 没有控制台,结果看 tray.log。"""
    from . import updater
    from .tray import tray_log

    tray_log("命令行 --check-update 开始")
    try:
        result = updater.check_for_update()
    except Exception as exc:
        tray_log(f"命令行检查异常：{exc!r}")
        return EXIT_ERROR
    line = f"命令行检查结果:status={result.status} latest={result.latest} error={result.error}"
    tray_log(line)
    print(line)
    return 0


def _update_error_box(message: str) -> None:
    """替换失败时的提示。exe 没有控制台,不弹框用户就永远不知道。"""
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(
            None,
            f"自动更新没有完成:{message}\n\n旧版本仍可正常使用。",
            "拳头闹钟 - 更新失败",
            0x10 | 0x40000,  # MB_ICONERROR | MB_TOPMOST
        )
    except Exception:
        pass


def _run_apply_update(target: Path, wait_pid: int) -> int:
    """替换模式:本进程是刚下载的新版,负责把旧 exe 换掉再拉起它。"""
    from . import installer
    from .tray import tray_log

    tray_log(f"替换模式启动:目标={target} 等待 PID={wait_pid}")
    new_exe = installer.current_exe()
    if new_exe is None:
        tray_log("替换模式:当前不是打包后的 exe,放弃")
        return EXIT_ERROR
    try:
        installer.apply_update(new_exe, target, wait_pid)
    except Exception as exc:
        tray_log(f"自动更新失败:{exc!r}")
        _update_error_box(str(exc) or exc.__class__.__name__)
        return EXIT_ERROR
    tray_log("自动更新完成:新版已就位并拉起")
    return 0


def _run_manage(auto_preview: str | None = None) -> int:
    """独立进程打开管理窗口。托盘用 --manage 拉起它,避免两个 GUI 循环冲突。"""
    try:
        from .ui.manager import run_manager
    except ImportError as exc:
        print(f"[FistAlarm] 管理窗口需要 pywebview：{exc}", file=sys.stderr)
        return EXIT_ERROR
    return run_manager(auto_preview=auto_preview)


# ------------------------------ 调试命令 ------------------------------

def _run_list() -> int:
    store = AlarmStore()
    alarms = store.load()
    if not alarms:
        print("（没有任何闹钟）")
        return 0
    for alarm in store.sorted_by_time():
        flag = "启用" if alarm.enabled else "停用"
        note = f"  {alarm.message}" if alarm.message else ""
        print(f"{alarm.time:%H:%M}  {alarm.repeat_label():<12} [{flag}]{note}")
    return 0


def _run_add(hhmm: str, message: str) -> int:
    store = AlarmStore()
    store.load()
    try:
        alarm = Alarm(time=parse_hhmm(hhmm), repeat=RepeatKind.DAILY, message=message)
    except ValueError as exc:
        print(f"[FistAlarm] 时间格式不对：{exc}", file=sys.stderr)
        return EXIT_ERROR
    store.add(alarm)
    store.save()
    print(f"已添加：{alarm.time:%H:%M} 每天  {message}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""把桌面的样子截下来。

单独成模块的原因:这是唯一依赖第三方库(mss)的地方,而且它在
无显示器、远程会话、全屏独占程序等场景下会失败。调用方需要能拿到
"失败"这个结果并降级,而不是让整个闹钟崩掉。
"""
from __future__ import annotations

import sys
from pathlib import Path

from .screens import CaptureShot


class CaptureError(RuntimeError):
    """截图失败。调用方应降级为纯黑背景,而不是取消本次提醒。"""


def screen_permission_granted() -> bool | None:
    """macOS 是否已获得屏幕录制权限。非 macOS 返回 None(不适用)。"""
    if sys.platform != "darwin":
        return None
    try:
        import Quartz  # type: ignore[import-untyped]

        return bool(Quartz.CGPreflightScreenCaptureAccess())
    except Exception:
        return None


def request_screen_permission() -> bool:
    """macOS:请求屏幕录制权限(首次会弹系统授权框)。返回当前是否已授权。"""
    if sys.platform != "darwin":
        return True
    try:
        import Quartz  # type: ignore[import-untyped]

        return bool(Quartz.CGRequestScreenCaptureAccess())
    except Exception:
        return False


# 本进程是否已经触发过一次系统授权请求(弹窗每次进程弹一次就够)
_PERMISSION_REQUESTED = False


def _require_screen_permission() -> None:
    """macOS 未授权屏幕录制时主动失败。

    没授权时 mss 不一定抛异常,可能只截到桌面壁纸(没有窗口)——不拦的话
    会静默播放一张"错误的碎屏图"。宁可这里明确失败,让调用方降级纯黑。

    另外:macOS 只有程序**请求**过屏幕录制权限,才会出现在系统设置的列表里。
    只静默检查的话,用户到列表里根本找不到本程序。所以首次发现未授权时
    调一次 CGRequestScreenCaptureAccess:弹出系统授权提示,并把程序登记进列表。
    """
    global _PERMISSION_REQUESTED
    if screen_permission_granted() is False:
        if not _PERMISSION_REQUESTED:
            _PERMISSION_REQUESTED = True
            try:
                request_screen_permission()
            except Exception:
                pass
        raise CaptureError(
            "没有屏幕录制权限：请到「系统设置 → 隐私与安全性 → 屏幕录制」"
            "里勾选本程序（从终端运行是终端/编辑器，打包后是 FistAlarm），然后重启程序"
        )


def capture_all_screens(dest_dir: Path) -> list[CaptureShot]:
    """把每块屏各截一张,返回每块屏的位置与图片路径。

    两种失败要区分:
    - 整体失败(mss 没装、没有显示器)→ 抛 CaptureError,调用方降级纯黑;
    - 单块屏失败(某块屏正在全屏独占之类)→ 那块保 path=None,其余照常。
      不能因为一块屏截不到就让所有屏都没画面。
    """
    try:
        import mss  # type: ignore[import-untyped]
        import mss.tools  # type: ignore[import-untyped]
    except ImportError as exc:
        raise CaptureError("未安装 mss,无法截屏") from exc

    _require_screen_permission()

    dest_dir = Path(dest_dir)
    try:
        with mss.mss() as sct:
            # monitors[0] 是所有显示器的合并区域,从 [1] 开始才是真正的屏
            monitors = list(sct.monitors[1:])
            if not monitors:
                raise CaptureError("没有检测到可用显示器")
            dest_dir.mkdir(parents=True, exist_ok=True)

            shots: list[CaptureShot] = []
            for index, monitor in enumerate(monitors):
                path: Path | None = None
                try:
                    shot = sct.grab(monitor)
                    path = dest_dir / f"screen-{index}.png"
                    mss.tools.to_png(shot.rgb, shot.size, output=str(path))
                except Exception:
                    path = None  # 单块屏失败,不拖垮其他屏
                shots.append(
                    CaptureShot(
                        left=int(monitor.get("left", 0)),
                        top=int(monitor.get("top", 0)),
                        width=int(monitor.get("width", 0)),
                        height=int(monitor.get("height", 0)),
                        is_primary=bool(monitor.get("is_primary", index == 0)),
                        path=path,
                    )
                )
            return shots
    except CaptureError:
        raise
    except Exception as exc:  # 驱动的各种失败都归到这一类
        raise CaptureError(f"截屏失败：{exc}") from exc


def capture_primary_screen(dest: Path) -> Path:
    """截主屏,存成 PNG,返回文件路径。

    失败时抛 CaptureError——包括 mss 未安装、没有可用显示器、权限不足。
    刻意不在这里吞异常:让调用方显式决定怎么降级。
    """
    try:
        import mss  # type: ignore[import-untyped]
        import mss.tools  # type: ignore[import-untyped]
    except ImportError as exc:
        raise CaptureError("未安装 mss,无法截屏") from exc

    _require_screen_permission()

    try:
        with mss.mss() as sct:
            # monitors[0] 是所有显示器的合并区域,monitors[1] 才是主屏。
            # 我们要主屏。
            if len(sct.monitors) < 2:
                raise CaptureError("没有检测到可用显示器")
            monitor = sct.monitors[1]
            shot = sct.grab(monitor)
            dest.parent.mkdir(parents=True, exist_ok=True)
            mss.tools.to_png(shot.rgb, shot.size, output=str(dest))
    except CaptureError:
        raise
    except Exception as exc:  # 驱动的各种失败都归到这一类
        raise CaptureError(f"截屏失败：{exc}") from exc

    return dest


def screen_size() -> tuple[int, int]:
    """返回主屏分辨率 (宽, 高)。取不到时抛 CaptureError。"""
    try:
        import mss  # type: ignore[import-untyped]
    except ImportError as exc:
        raise CaptureError("未安装 mss,无法获取屏幕尺寸") from exc
    try:
        with mss.mss() as sct:
            if len(sct.monitors) < 2:
                raise CaptureError("没有检测到可用显示器")
            monitor = sct.monitors[1]
            return int(monitor["width"]), int(monitor["height"])
    except CaptureError:
        raise
    except Exception as exc:
        raise CaptureError(f"获取屏幕尺寸失败：{exc}") from exc

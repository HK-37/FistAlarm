"""多屏配对 —— 纯计算,不碰任何 GUI / 截图库。

为什么需要这一层:
    截图库(mss)报的坐标是**物理像素**,播放器(pywebview)报的坐标是
    **缩放后的逻辑像素**。屏幕只要有一块开了非 100% 缩放,两边的数值就
    对不上,按坐标精确匹配会配错屏。

做法:
    两边都按「左上角 (x, y)」排序,再按顺序一一配对。屏幕之间的相对排列
    在两边是一致的,缩放只是把数值等比压缩,不会改变顺序。

主屏认定:
    Windows 的主显示器左上角永远是虚拟桌面的原点 (0, 0),所以播放器那侧
    用「窗口位置在原点」来判定主屏;截图那侧用 mss 自己给的 is_primary。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class CaptureShot:
    """一块屏的截图结果。path 为 None 表示这块屏没截到,播放时应降级纯黑。"""

    left: int
    top: int
    width: int
    height: int
    is_primary: bool = False
    path: Path | None = None

    @property
    def position(self) -> tuple[int, int]:
        return (self.left, self.top)


@dataclass(frozen=True)
class WindowTarget:
    """播放器能开窗的一块屏(逻辑坐标)。"""

    x: int
    y: int
    width: int
    height: int

    @property
    def position(self) -> tuple[int, int]:
        return (self.x, self.y)


def is_primary_window(window: WindowTarget) -> bool:
    """主显示器在 Windows 上永远位于虚拟桌面原点。

    macOS 转成截图坐标系后,主屏左上角同样是 (0, 0)。
    """
    return window.x == 0 and window.y == 0


def appkit_frames_to_targets(
    frames: list[tuple[int, int, int, int]] | tuple[tuple[int, int, int, int], ...],
) -> list[WindowTarget]:
    """把 macOS AppKit 的屏幕 frame(左下原点,y 向上)转成截图坐标系(左上原点,y 向下)。

    mss 在 macOS 上返回 CGDisplayBounds(左上原点、y 向下);pywebview 的
    webview.screens 给的是 NSScreen.frame(左下原点、y 向上)。不转换的话,
    上下排列的多屏按位置排序时会配错屏。
    主屏(AppKit 原点 (0, 0))在两种坐标系里左上角都是 (0, 0)。
    """
    if not frames:
        return []
    main = next((f for f in frames if f[0] == 0 and f[1] == 0), None)
    main_height = main[3] if main is not None else max(f[1] + f[3] for f in frames)
    return [
        WindowTarget(
            x=int(x),
            y=int(main_height - (y + height)),
            width=int(width),
            height=int(height),
        )
        for x, y, width, height in frames
    ]


def pair_shots_with_windows(
    shots: list[CaptureShot] | tuple[CaptureShot, ...],
    windows: list[WindowTarget] | tuple[WindowTarget, ...],
) -> list[tuple[CaptureShot, WindowTarget]]:
    """按左上角排序后一一配对。

    数量对不上(例如截图时刚拔掉一块屏)时,只保留主屏这一对:
    宁可少覆盖一块屏,也不能因为配不上就让整次提醒不响。
    """
    if not shots or not windows:
        return []

    ordered_shots = sorted(shots, key=lambda s: s.position)
    ordered_windows = sorted(windows, key=lambda w: w.position)

    if len(ordered_shots) == len(ordered_windows):
        return list(zip(ordered_shots, ordered_windows))

    primary_shot = next((s for s in ordered_shots if s.is_primary), ordered_shots[0])
    primary_window = next(
        (w for w in ordered_windows if is_primary_window(w)), ordered_windows[0]
    )
    return [(primary_shot, primary_window)]

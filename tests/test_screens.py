"""多屏配对逻辑的单测。

不依赖任何 GUI / 截图库:这是纯计算,输入是「每块屏截到的图」和
「播放器能开窗的位置」,输出谁和谁配对。
"""
from __future__ import annotations

from pathlib import Path

from fistalarm.screens import CaptureShot, WindowTarget, pair_shots_with_windows


def shot(left: int, top: int, w: int = 1920, h: int = 1080, primary: bool = False,
         path: Path | None = None) -> CaptureShot:
    return CaptureShot(left=left, top=top, width=w, height=h, is_primary=primary, path=path)


def win(x: int, y: int, w: int = 1920, h: int = 1080) -> WindowTarget:
    return WindowTarget(x=x, y=y, width=w, height=h)


class TestPairing:
    def test_single_screen(self) -> None:
        s = shot(0, 0, primary=True, path=Path("a.png"))
        w = win(0, 0)
        assert pair_shots_with_windows([s], [w]) == [(s, w)]

    def test_two_screens_side_by_side(self) -> None:
        left = shot(0, 0, 1920, 1200, primary=True, path=Path("a.png"))
        right = shot(1920, 0, 2560, 1440, path=Path("b.png"))
        wl = win(0, 0, 1920, 1200)
        wr = win(1920, 0, 2560, 1440)

        pairs = pair_shots_with_windows([left, right], [wl, wr])

        assert pairs == [(left, wl), (right, wr)]

    def test_sorts_by_position_not_input_order(self) -> None:
        """输入顺序打乱也要按左上角位置配对。"""
        a = shot(0, 0, primary=True, path=Path("a.png"))
        b = shot(1920, 0, path=Path("b.png"))
        wa = win(0, 0)
        wb = win(1920, 0)

        pairs = pair_shots_with_windows([b, a], [wb, wa])

        assert pairs == [(a, wa), (b, wb)]

    def test_secondary_left_of_primary_negative_x(self) -> None:
        """副屏在主屏左边时坐标是负的,排序仍要正确。"""
        secondary = shot(-1600, 0, 1600, 900, path=Path("b.png"))
        primary = shot(0, 0, 1920, 1080, primary=True, path=Path("a.png"))
        ws = win(-1600, 0, 1600, 900)
        wp = win(0, 0, 1920, 1080)

        pairs = pair_shots_with_windows([primary, secondary], [wp, ws])

        assert pairs == [(secondary, ws), (primary, wp)]

    def test_vertical_stack(self) -> None:
        top = shot(0, 0, primary=True, path=Path("a.png"))
        bottom = shot(0, 1080, path=Path("b.png"))
        wt = win(0, 0)
        wb = win(0, 1080)

        assert pair_shots_with_windows([bottom, top], [wb, wt]) == [(top, wt), (bottom, wb)]

    def test_scale_differences_do_not_break_pairing(self) -> None:
        """分辨率/缩放不同、坐标数值对不上,按顺序配仍然对。"""
        secondary = shot(-1280, 0, 1280, 720, path=Path("b.png"))   # 逻辑坐标
        primary = shot(0, 0, 1920, 1080, primary=True, path=Path("a.png"))
        ws = win(-1280, 0, 1280, 720)
        wp = win(0, 0, 1920, 1080)

        assert pair_shots_with_windows([primary, secondary], [wp, ws]) == [
            (secondary, ws),
            (primary, wp),
        ]


class TestMismatch:
    def test_count_mismatch_falls_back_to_primary(self) -> None:
        """截图时刚拔掉一块屏:只开主屏,不让整次提醒失败。"""
        primary = shot(0, 0, primary=True, path=Path("a.png"))
        extra = shot(1920, 0, path=Path("b.png"))
        wp = win(0, 0)

        pairs = pair_shots_with_windows([primary, extra], [wp])

        assert pairs == [(primary, wp)]

    def test_more_windows_than_shots_falls_back_to_primary(self) -> None:
        primary = shot(0, 0, primary=True, path=Path("a.png"))
        wp = win(0, 0)
        w2 = win(1920, 0)

        assert pair_shots_with_windows([primary], [wp, w2]) == [(primary, wp)]

    def test_no_shots(self) -> None:
        assert pair_shots_with_windows([], [win(0, 0)]) == []

    def test_no_windows(self) -> None:
        assert pair_shots_with_windows([shot(0, 0, primary=True)], []) == []

    def test_primary_falls_back_to_first_when_flag_missing(self) -> None:
        """截图端没标主屏时,退回"位置最靠前的那块"。"""
        a = shot(0, 0, path=Path("a.png"))
        b = shot(1920, 0, path=Path("b.png"))
        wp = win(0, 0)

        assert pair_shots_with_windows([a, b], [wp]) == [(a, wp)]


class TestAppKitCoordinateConversion:
    """macOS:AppKit 左下原点坐标 → 截图用左上原点坐标。"""

    def test_single_screen(self) -> None:
        from fistalarm.screens import appkit_frames_to_targets

        assert appkit_frames_to_targets([(0, 0, 1920, 1080)]) == [win(0, 0, 1920, 1080)]

    def test_secondary_right(self) -> None:
        from fistalarm.screens import appkit_frames_to_targets

        # 主屏 1920x1080 在原点;副屏在右边,AppKit 里 y=0
        targets = appkit_frames_to_targets([(0, 0, 1920, 1080), (1920, 0, 2560, 1440)])
        assert targets == [win(0, 0, 1920, 1080), win(1920, -360, 2560, 1440)]

    def test_secondary_below_primary(self) -> None:
        from fistalarm.screens import appkit_frames_to_targets

        # 副屏在主屏下方:AppKit y 为负;CG 坐标应为 y=1080(主屏下方)
        targets = appkit_frames_to_targets([(0, 0, 1920, 1080), (0, -900, 1600, 900)])
        assert targets == [win(0, 0, 1920, 1080), win(0, 1080, 1600, 900)]

    def test_secondary_above_primary(self) -> None:
        from fistalarm.screens import appkit_frames_to_targets

        targets = appkit_frames_to_targets([(0, 0, 1920, 1080), (0, 1080, 1920, 1080)])
        assert targets == [win(0, 0, 1920, 1080), win(0, -1080, 1920, 1080)]

    def test_empty(self) -> None:
        from fistalarm.screens import appkit_frames_to_targets

        assert appkit_frames_to_targets([]) == []


class TestMacPairingEndToEnd:
    def test_vertical_stack_pairs_correctly_after_conversion(self) -> None:
        """AppKit 坐标(左下原点)转换后,上下排列的多屏能正确配对截图。"""
        from fistalarm.screens import appkit_frames_to_targets

        # 主屏 1920x1080;副屏在下方(AppKit y=-900)
        targets = appkit_frames_to_targets([(0, 0, 1920, 1080), (0, -900, 1600, 900)])
        shots = [
            shot(0, 0, 1920, 1080, primary=True, path=Path("main.png")),
            shot(0, 1080, 1600, 900, path=Path("below.png")),
        ]
        pairs = pair_shots_with_windows(shots, targets)
        assert pairs == [(shots[0], targets[0]), (shots[1], targets[1])]

"""播放器进程清理的单元测试:不真开窗口,只验证"退出前回收自己派生的 WebView2"。"""
from __future__ import annotations

import os

from fistalarm import procutil, strike_player


def test_cleanup_own_webviews_kills_only_our_children(monkeypatch) -> None:
    """必须按本进程 PID 精确清理,不能拿全系统 PID 差集乱杀。"""
    killed: list[int] = []
    logs: list[str] = []
    monkeypatch.setattr(
        procutil, "kill_webview_children_of",
        lambda pid: killed.append(pid) or {7, 8},
    )
    monkeypatch.setattr(strike_player, "_log", lambda text: logs.append(text))

    strike_player._cleanup_own_webviews()

    assert killed == [os.getpid()]
    assert logs and "7" in logs[0] and "8" in logs[0]


def test_cleanup_own_webviews_logs_nothing_when_no_children(monkeypatch) -> None:
    logs: list[str] = []
    monkeypatch.setattr(procutil, "kill_webview_children_of", lambda pid: set())
    monkeypatch.setattr(strike_player, "_log", lambda text: logs.append(text))

    strike_player._cleanup_own_webviews()

    assert logs == []


def test_cleanup_own_webviews_never_raises(monkeypatch) -> None:
    """清理失败不能影响播放器的退出码。"""
    logs: list[str] = []

    def boom(pid: int) -> set[int]:
        raise RuntimeError("taskkill 挂了")

    monkeypatch.setattr(procutil, "kill_webview_children_of", boom)
    monkeypatch.setattr(strike_player, "_log", lambda text: logs.append(text))

    strike_player._cleanup_own_webviews()  # 不抛异常即通过

    assert logs and "taskkill 挂了" in logs[0]


class _FakeWebview:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def create_window(self, **kwargs):
        self.calls.append(kwargs)
        return object()


def test_create_window_uses_native_fullscreen_on_windows() -> None:
    from fistalarm.player import WindowJob
    from fistalarm.screens import WindowTarget

    fake = _FakeWebview()
    job = WindowJob(window=WindowTarget(0, 0, 1920, 1080), shot_path=None, primary=True)
    strike_player._create_window(fake, None, job, None, is_mac=False)
    assert fake.calls[0]["fullscreen"] is True
    assert "x" not in fake.calls[0]


def test_create_window_uses_overlay_on_macos() -> None:
    """macOS 不用原生全屏(会进独立 Space),改成铺满屏幕的无边框窗口。"""
    from fistalarm.player import WindowJob
    from fistalarm.screens import WindowTarget

    fake = _FakeWebview()
    job = WindowJob(window=WindowTarget(0, 0, 1920, 1080), shot_path=None, primary=True)
    strike_player._create_window(fake, None, job, None, is_mac=True)
    kwargs = fake.calls[0]
    assert kwargs["fullscreen"] is False
    assert kwargs["frameless"] is True
    assert kwargs["on_top"] is True
    assert (kwargs["x"], kwargs["y"]) == (0, 0)
    assert (kwargs["width"], kwargs["height"]) == (1920, 1080)


def test_create_window_macos_without_screen_info_still_opens() -> None:
    from fistalarm.player import WindowJob

    fake = _FakeWebview()
    job = WindowJob(window=None, shot_path=None, primary=True)
    strike_player._create_window(fake, None, job, None, is_mac=True)
    assert fake.calls[0]["fullscreen"] is False
    assert "width" not in fake.calls[0]

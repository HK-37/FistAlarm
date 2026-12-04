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

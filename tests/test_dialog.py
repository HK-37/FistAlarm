"""跨平台消息框的分发逻辑测试(不真的弹窗)。"""
from __future__ import annotations

from fistalarm import dialog


def test_dispatches_to_windows(monkeypatch) -> None:
    called = []
    monkeypatch.setattr(dialog.sys, "platform", "win32")
    monkeypatch.setattr(dialog, "_windows_message_box", lambda t, m, a: called.append((t, m, a)) or True)
    assert dialog.message_box("标题", "内容", True) is True
    assert called == [("标题", "内容", True)]


def test_dispatches_to_macos(monkeypatch) -> None:
    called = []
    monkeypatch.setattr(dialog.sys, "platform", "darwin")
    monkeypatch.setattr(dialog, "_macos_message_box", lambda t, m, a: called.append((t, m, a)) or False)
    assert dialog.message_box("标题", "内容", False) is False
    assert called == [("标题", "内容", False)]


def test_other_platform_returns_false(monkeypatch) -> None:
    monkeypatch.setattr(dialog.sys, "platform", "linux")
    assert dialog.message_box("标题", "内容", True) is False

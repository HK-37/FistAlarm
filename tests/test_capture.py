"""截屏权限检查的单测(不真的截屏)。"""
from __future__ import annotations

from fistalarm import capture


def test_screen_permission_not_applicable_on_windows(monkeypatch) -> None:
    monkeypatch.setattr(capture.sys, "platform", "win32")
    assert capture.screen_permission_granted() is None


def test_permission_denied_raises_capture_error(monkeypatch, tmp_path) -> None:
    """macOS 未授权屏幕录制:必须明确失败(调用方据此降级纯黑),不能截到壁纸。"""
    monkeypatch.setattr(capture, "screen_permission_granted", lambda: False)
    requested = []
    monkeypatch.setattr(capture, "request_screen_permission", lambda: requested.append(1) or False)
    monkeypatch.setattr(capture, "_PERMISSION_REQUESTED", False)
    try:
        capture.capture_all_screens(tmp_path)
    except capture.CaptureError as exc:
        assert "屏幕录制权限" in str(exc)
    else:
        raise AssertionError("未授权时应抛 CaptureError")
    assert requested == [1], "首次未授权要触发一次系统授权请求,程序才会出现在设置列表里"


def test_permission_granted_passes_gate(monkeypatch, tmp_path) -> None:
    """已授权时不应被权限检查拦下(后续截屏逻辑照常走)。"""
    monkeypatch.setattr(capture, "screen_permission_granted", lambda: True)
    monkeypatch.setattr(capture, "_require_screen_permission", lambda: None)
    # 不装 mss 时仍会因为 mss 缺失失败,但不应是权限错误
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "mss":
            raise ImportError("no mss")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    try:
        capture.capture_all_screens(tmp_path)
    except capture.CaptureError as exc:
        assert "屏幕录制权限" not in str(exc)
    else:
        raise AssertionError("没有 mss 应该失败")

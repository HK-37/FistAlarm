"""跨平台消息框。

托盘常驻进程和自动更新的「替换模式」进程都要弹确认/提示框。两个进程都没有
控制台,不弹框用户就不知道发生了什么。

- Windows:系统自带 MessageBoxW(ctypes,不引入额外依赖)。
- macOS:AppKit NSAlert。必须有主线程——从后台线程调用时经 AppHelper.callAfter
  派到主线程,阻塞等结果;本身就在主线程时直接弹。
- 其他平台:不做任何事,返回 False(不阻塞流程)。
"""
from __future__ import annotations

import sys
import threading


def message_box(title: str, message: str, ask: bool) -> bool:
    """弹一个置顶消息框。ask=True 时是「是/否」,返回是否点了「是」。"""
    if sys.platform == "darwin":
        return _macos_message_box(title, message, ask)
    if sys.platform == "win32":
        return _windows_message_box(title, message, ask)
    return False


def _windows_message_box(title: str, message: str, ask: bool) -> bool:
    import ctypes

    MB_YESNO, MB_ICONINFORMATION, MB_ICONQUESTION = 0x4, 0x40, 0x20
    MB_TOPMOST, MB_SETFOREGROUND, IDYES = 0x40000, 0x10000, 6
    flags = MB_TOPMOST | MB_SETFOREGROUND
    flags |= (MB_YESNO | MB_ICONQUESTION) if ask else MB_ICONINFORMATION
    return ctypes.windll.user32.MessageBoxW(None, message, title, flags) == IDYES


def _macos_message_box(title: str, message: str, ask: bool) -> bool:
    """AppKit NSAlert。

    注意:NSAlert.runModal 必须在主线程。托盘里「检查更新」是从后台线程调的,
    所以不在主线程时用 AppHelper.callAfter 派过去,再用 Event 等它弹完;
    「替换失败」提示则是在替换进程的主线程直接调。
    """
    result = {"yes": False}

    if threading.current_thread() is threading.main_thread():
        result["yes"] = _show_mac_alert(title, message, ask)
        return result["yes"]

    from PyObjCTools import AppHelper

    done = threading.Event()

    def _show() -> None:
        try:
            result["yes"] = _show_mac_alert(title, message, ask)
        finally:
            done.set()

    AppHelper.callAfter(_show)
    done.wait()
    return result["yes"]


def _show_mac_alert(title: str, message: str, ask: bool) -> bool:
    import AppKit

    app = AppKit.NSApplication.sharedApplication()
    app.activateIgnoringOtherApps_(True)
    alert = AppKit.NSAlert.alloc().init()
    alert.setMessageText_(title)
    alert.setInformativeText_(message)
    if ask:
        alert.addButtonWithTitle_("是")
        alert.addButtonWithTitle_("否")
    else:
        alert.addButtonWithTitle_("好")
    return alert.runModal() == AppKit.NSAlertFirstButtonReturn

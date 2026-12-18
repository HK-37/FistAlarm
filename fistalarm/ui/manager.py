"""管理界面 —— 独立进程运行。

**为什么独立进程**:pywebview 的 `webview.start()` 必须在主线程跑,且会独占一个
GUI 事件循环。托盘(pystray)本身也有一个事件循环。若在托盘进程里再开管理窗口,
两个事件循环抢同一个 Windows 消息泵 → 死锁、整个程序假死(实际踩过)。

所以管理窗口由托盘用子进程(`python -m fistalarm --manage`)拉起,自己在自己的
主线程跑 GUI,退出即回收 WebView2,互不干扰。

它直接读写 alarms.json(与托盘共享同一份文件),改完存盘,托盘下次对表自然读到。
"""
from __future__ import annotations

import sys
from pathlib import Path

from ..paths import resource
from ..store import AlarmStore

_PAGE = resource("ui", "manager.html")


def run_manager(auto_preview: str | None = None) -> int:
    """作为独立进程打开管理窗口,阻塞直到用户关闭。返回退出码。

    单实例:若已有管理窗口在跑,激活那一个并直接退出,不再开新窗口。
    真正的"不多开"由这里的 mutex 兜底——即使托盘误拉了多个 --manage 进程,
    后启动的都会在这里抢锁失败而退出。

    auto_preview 是调试开关(--auto-preview <闹钟ID>):窗口打开后自动按这条
    闹钟试播一次。用来在真实环境里复现"管理进程拉起播放器"这条链路,
    不用人工点按钮。
    """
    import webview

    from ..procutil import acquire_single_instance

    if not acquire_single_instance("FistAlarm.Manager.SingleInstance"):
        # 已有管理窗口,尽力把它拉到前台,然后本进程退出
        try:
            from ..player import _activate_existing_manager

            _activate_existing_manager()
        except Exception:
            pass
        return 0

    store = AlarmStore()
    store.load()

    api = _ManagerApi(store)
    window = webview.create_window(
        title="拳头闹钟 — 管理",
        url=_PAGE.as_uri(),
        js_api=api,
        width=880,
        height=620,
        min_size=(680, 480),
        background_color="#12161c",
    )
    api._window = window

    if auto_preview:
        def _auto() -> None:
            import threading
            import time as _time

            def work() -> None:
                # 等窗口真正起来,和用户手点的时机接近
                _time.sleep(1.5)
                api._log(f"自动试播：{auto_preview}")
                result = api.test_alarm(auto_preview)
                api._log(f"自动试播结果：{result}")

            threading.Thread(target=work, daemon=True).start()

        window.events.loaded += _auto

    # 不用 WebviewReaper:它按 PID 差集 taskkill 会误杀并发的动画进程(实锤过)。
    # WebView2 子进程随本进程正常退出被系统回收即可。
    webview.start()
    return 0


class _ManagerApi:
    """暴露给管理页面的接口。每个方法都能被 JS 通过 pywebview.api.xxx() 调用。

    只依赖 AlarmStore(读写同一份 alarms.json),不依赖托盘进程里的任何对象——
    这样管理窗口才能作为独立进程存在。
    """

    def __init__(self, store: AlarmStore) -> None:
        self.store = store
        self._window = None

    # ---------- 读 ----------

    def list_alarms(self) -> list[dict]:
        """返回全部闹钟,按时间排序。供页面渲染表格。"""
        from datetime import datetime

        from ..schedule import next_occurrence

        now = datetime.now()
        result = []
        for alarm in self.store.sorted_by_time():
            moment = next_occurrence(alarm, now) if alarm.enabled else None
            data = alarm.to_dict()
            data["repeat_label"] = alarm.repeat_label()
            data["next_at"] = moment.strftime("%m-%d %H:%M") if moment else ""
            data["disabled"] = not alarm.enabled
            result.append(data)
        return result

    def get_default_message(self) -> str:
        """读全局默认文案,供配置界面回填。"""
        return self.store.default_message

    def set_default_message(self, text: str) -> dict:
        """改全局默认文案并落盘。空字符串会被忽略(保持原值)。"""
        text = (text or "").strip()
        if not text:
            return {"ok": False, "error": "默认文案不能为空"}
        self.store.default_message = text
        self.store.save()
        return {"ok": True}

    def get_fist_hold_seconds(self) -> float:
        """读拳头停留秒数,供配置界面回填。"""
        return self.store.fist_hold_seconds

    def set_fist_hold_seconds(self, seconds) -> dict:
        """改拳头停留秒数并落盘。超出 1~3 会被夹到区间。"""
        from ..store import clamp_hold_seconds

        self.store.fist_hold_seconds = clamp_hold_seconds(seconds)
        self.store.save()
        return {"ok": True, "value": self.store.fist_hold_seconds}

    def get_autostart(self) -> dict:
        """开机自启开关状态。available=False 时(源码运行)前端应置灰。"""
        from ..autostart import AutoStart

        auto = AutoStart()
        return {"available": auto.available, "enabled": auto.is_enabled()}

    def set_autostart(self, enabled: bool) -> dict:
        """开/关开机自启(Windows 写注册表 Run 键,macOS 写 LaunchAgent)。"""
        from ..autostart import AutoStart

        auto = AutoStart()
        if not auto.available:
            return {"ok": False, "error": "开机自启仅在打包安装后可用"}
        try:
            auto.set(bool(enabled))
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "enabled": auto.is_enabled()}

    def get_screen_permission(self) -> dict:
        """macOS 屏幕录制权限状态。其他平台 applicable=False。"""
        from .. import capture

        granted = capture.screen_permission_granted()
        return {
            "applicable": granted is not None,
            "granted": bool(granted),
            "platform": sys.platform,
        }

    def request_screen_permission(self) -> dict:
        """macOS:弹出系统的屏幕录制授权框,并把应用加入权限列表。"""
        from .. import capture

        try:
            granted = capture.request_screen_permission()
            return {"ok": True, "granted": bool(granted)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def open_screen_permission_settings(self) -> dict:
        """打开「系统设置 → 隐私与安全性 → 屏幕录制」页面(macOS)。"""
        if sys.platform != "darwin":
            return {"ok": False, "error": "仅 macOS 可用"}
        import subprocess

        try:
            subprocess.Popen(
                [
                    "open",
                    "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
                ],
                close_fds=True,
            )
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def status_text(self) -> str:
        """状态栏:独立进程里没有 runner 统计,显示闹钟条数与数据文件位置。"""
        total = len(self.store.alarms)
        enabled = len(self.store.enabled_alarms())
        return f"共 {total} 条闹钟，启用 {enabled} 条"

    # ---------- 写 ----------

    def save_alarm(self, payload: dict) -> dict:
        """新增或更新一条闹钟。payload 里带 id 就是更新,不带就是新增。

        返回 {"ok": True} 或 {"ok": False, "error": "..."}。
        用返回体而不是抛异常:页面要能读到错误并显示出来。

        先 reload 再改:独立进程期间托盘可能也动过文件(如贪睡写入),
        避免用内存里的旧快照覆盖掉。
        """
        from ..models import Alarm

        # 诊断:记录前端实际传来的关键字段,排查"设1分钟却存成5"之类
        self._log(
            f"save_alarm payload: repeat={payload.get('repeat')!r} "
            f"interval_minutes={payload.get('interval_minutes')!r} "
            f"time={payload.get('time')!r} active_end={payload.get('active_end')!r}"
        )

        try:
            alarm = Alarm.from_dict(payload)
        except (ValueError, KeyError, TypeError) as exc:
            return {"ok": False, "error": str(exc)}

        self.store.load()
        if self.store.get(alarm.id) is not None:
            self.store.replace(alarm)
        else:
            self.store.add(alarm)
        self.store.save()
        self._collect_garbage()
        return {"ok": True, "id": alarm.id}

    def delete_alarm(self, alarm_id: str) -> dict:
        self.store.load()
        removed = self.store.remove(alarm_id)
        self.store.save()
        self._collect_garbage()
        return {"ok": removed}

    def toggle_alarm(self, alarm_id: str, enabled: bool) -> dict:
        self.store.load()
        alarm = self.store.get(alarm_id)
        if alarm is None:
            return {"ok": False, "error": "找不到这条闹钟"}
        alarm.enabled = enabled
        self.store.save()
        return {"ok": True}

    def test_strike(self) -> dict:
        """页面上点"试播"时调用:拉起一个播放子进程,按当前默认文案和停留时长。

        试播走和正式触发相同的多屏计划,这样看到的效果(包括扩展屏)和真到点一致。
        """
        from .. import player

        try:
            data_dir = self.store.path.parent
            plan = player.build_preview_plan(
                self.store.default_message, self.store.fist_hold_seconds, data_dir
            )
            self._log(f"试播默认文案：mode={plan.mode} message={plan.message!r}")
            result = player.run_plan(plan, data_dir / "shots" / "preview-plan.json")
            if result.failed:
                return {"ok": False, "error": f"播放器异常退出（返回码 {result.returncode}）"}
            return {"ok": True}
        except Exception as exc:
            self._log(f"试播默认文案失败：{type(exc).__name__}: {exc}")
            return {"ok": False, "error": str(exc)}

    def test_alarm(self, alarm_id: str) -> dict:
        """试播某一条闹钟:用这条自己的文案、提醒方式和素材,看效果不用等到点。

        和管理窗口里的「试播(默认文案)」不同:那个只播全局默认文案的碎屏动画,
        这个按单条闹钟的设置来,配了视频就能当场看到视频。
        """
        from datetime import datetime

        from .. import player
        from ..runner import Runner

        self.store.load()
        alarm = self.store.get(alarm_id)
        if alarm is None:
            return {"ok": False, "error": "找不到这条闹钟"}

        try:
            plan = Runner(self.store).build_plan(alarm, datetime.now())
            data_dir = self.store.path.parent
            file_tag = f"preview-{alarm.id}"
            self._log(f"试播单条闹钟：mode={plan.mode} message={plan.message!r}")
            result = player.run_plan(plan, data_dir / "shots" / f"{file_tag}-plan.json")
            if result.failed:
                return {"ok": False, "error": f"播放器异常退出（返回码 {result.returncode}）"}
            return {"ok": True}
        except Exception as exc:
            self._log(f"试播单条闹钟失败：{type(exc).__name__}: {exc}")
            return {"ok": False, "error": str(exc)}

    # ---------- 素材 ----------

    def _media_dir(self) -> Path:
        return self.store.path.parent / "media"

    def choose_media(self, mode: str) -> dict:
        """弹出文件选择框,选好后立刻拷进素材目录,返回存下来的文件名。

        取消选择返回 {"ok": True, "cancelled": True},页面据此保持原样。
        """
        import webview

        from ..media import MediaError, import_media

        if self._window is None:
            return {"ok": False, "error": "窗口还没准备好"}

        expect = "video" if mode == "video" else "image"
        if expect == "video":
            file_types = ("视频 (*.mp4;*.webm)", "所有文件 (*.*)")
        else:
            file_types = ("图片 (*.png;*.jpg;*.jpeg;*.gif;*.webp)", "所有文件 (*.*)")

        try:
            picked = self._window.create_file_dialog(
                webview.FileDialog.OPEN, allow_multiple=False, file_types=file_types
            )
        except Exception as exc:
            return {"ok": False, "error": f"打开文件选择框失败：{exc}"}

        if not picked:
            return {"ok": True, "cancelled": True}

        try:
            name = import_media(Path(picked[0]), self._media_dir(), expect=expect)
        except MediaError as exc:
            return {"ok": False, "error": str(exc)}
        self._log(f"导入素材：{picked[0]} → {name}")
        return {"ok": True, "file": name}

    def _collect_garbage(self) -> None:
        """删掉素材目录里已经没有闹钟引用的文件。保存/删除后各调一次。"""
        from ..media import collect_garbage

        referenced = {alarm.media_file for alarm in self.store.alarms if alarm.media_file}
        removed = collect_garbage(self._media_dir(), referenced)
        if removed:
            self._log(f"清理无用素材：{[p.name for p in removed]}")

    def close(self) -> None:
        if self._window is not None:
            self._window.destroy()

    def _log(self, text: str) -> None:
        """写一条诊断日志到 manager.log。"""
        import datetime

        try:
            log = self.store.path.parent / "manager.log"
            log.parent.mkdir(parents=True, exist_ok=True)
            with log.open("a", encoding="utf-8") as h:
                h.write(f"[{datetime.datetime.now():%Y-%m-%d %H:%M:%S}] {text}\n")
        except Exception:
            pass

    def log_js_error(self, text: str) -> None:
        """页面 JS 报错时回传记日志,便于排查黑屏。"""
        self._log(f"JS: {text}")

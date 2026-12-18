"""提醒播放器 —— 全屏窗口 + 碎屏动画。

进这个模式的方式是命令行带 --strike,由托盘端拉起,播完即退。

**退出码约定**(托盘端据此决定要不要贪睡,见 player.py):
    点"关闭"   → 0
    点"贪睡"   → 2

窗口用 pywebview(Windows 上是系统自带的 WebView2),动画是纯 HTML/Canvas。
这样做的理由:碎屏效果在 Web 动画里最好做,而 pywebview 让这层不需要
额外背一个 Electron 的体积。
"""
from __future__ import annotations

import json
import sys
import time as _time_module
from pathlib import Path

from .paths import resource
from .player import StrikePlan, WindowJob, build_window_jobs, media_for_job
from .screens import WindowTarget, appkit_frames_to_targets

# 进程启动早期的时刻(import 本模块时)。_log 用它算"进程已运行多久",
# 方便定位偶发卡顿到底卡在哪一步(进程启动 / WebView2 初始化 / 页面加载)。
_T0 = _time_module.perf_counter()


class PlayerError(RuntimeError):
    """播放器起不来(缺 pywebview、WebView2 不可用等)。"""


# 这两个码是与托盘端的契约,改这里必须同步改 player.py
EXIT_CLOSED = 0
EXIT_SNOOZE = 2

# 动画页位置(兼容源码运行与 PyInstaller 打包)
_PAGE = resource("ui", "strike.html")


def _log(message: str) -> None:
    """把播放器行为记到日志文件,带毫秒时间戳 + 进程相对耗时。

    播放器是独立进程,窗口一闪而过时看不到控制台输出;
    出问题时没有日志就只能靠猜。路径与 alarms.json 同目录。
    末尾 [+N.NNs] 是从进程启动到这一步的累计耗时,用来定位偶发卡顿节点。
    """
    import os  # noqa: F401  (保留:历史依赖,无副作用)

    from .store import default_data_dir

    try:
        elapsed = _time_module.perf_counter() - _T0
        log_dir = default_data_dir()
        log_dir.mkdir(parents=True, exist_ok=True)
        with (log_dir / "player.log").open("a", encoding="utf-8") as handle:
            stamp = __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
            handle.write(f"[{stamp}] [+{elapsed:5.2f}s] {message}\n")
    except Exception:
        pass  # 日志失败不能影响播放


def _cleanup_own_webviews() -> None:
    """退出前回收**本进程自己派生的** WebView2 子进程。

    为什么要做:PyInstaller 单文件包退出后由引导器删除 _MEI 解压目录。
    若本进程派生的 WebView2 还开着目录里的 DLL,删除会失败,弹出
    「Failed to remove temporary directory」——用户看到一个莫名其妙的
    警告框,Temp 里还留下几十 MB 的残留。

    为什么要按父进程精确匹配:早先的 WebviewReaper 用全系统 PID 差集,
    在多个播放器并发时会误杀别人正在启动的窗口(实锤过:自动触发黑屏)。
    这里只杀「父进程 = 本进程」的,谁也不会误伤。

    清理失败只记日志,绝不改变播放结果。
    """
    try:
        import os

        from .procutil import kill_webview_children_of

        killed = kill_webview_children_of(os.getpid())
        if killed:
            _log(f"已回收本进程的 WebView2 子进程：{sorted(killed)}")
    except Exception as exc:
        _log(f"回收 WebView2 子进程失败(不影响播放)：{exc!r}")


def play(message: str, shot_path: Path | None, hold_seconds: float | None = None) -> int:
    """开全屏窗口播碎屏动画,返回退出码。

    保留这个入口供手动调试(--strike / 旧的 --test);正式触发走 play_plan()。
    """
    from .player import PlanScreen

    return play_plan(
        StrikePlan(
            message=message,
            hold_seconds=hold_seconds,
            screens=[PlanScreen(shot_path=shot_path, primary=True)],
        )
    )


def play_plan(plan: StrikePlan) -> int:
    """按计划开窗播放,返回退出码。

    多屏就是「每块屏一个窗口」:pywebview 的 fullscreen 会铺满窗口所在的那块屏,
    所以给每个窗口指定 screen 即可各占一屏。所有窗口共用一个 js_api:
    任意一屏点关闭,所有窗口一起关,退出码按约定返回。
    """
    try:
        import webview  # type: ignore[import-untyped]
    except ImportError as exc:
        raise PlayerError("未安装 pywebview,无法播放提醒动画") from exc

    if not _PAGE.exists():
        raise PlayerError(f"找不到动画页面：{_PAGE}")

    _log(
        f"开始播放计划：message={plan.message!r} mode={plan.mode} "
        f"timing={plan.text_timing} media={plan.media_path} "
        f"shots={[str(s.shot_path) for s in plan.screens]}"
    )

    # webview.screens 要等 GUI 后端初始化后才有值;这是只读查询,不会启动事件循环。
    is_mac = sys.platform == "darwin"
    try:
        raw_screens = list(webview.screens)
        if is_mac:
            # pywebview 在 macOS 上给的是 AppKit 坐标(左下原点、y 向上),
            # 转成和 mss 截图一致的左上原点坐标,多屏配对才不会上下颠倒。
            specs = appkit_frames_to_targets(
                [(int(s.x), int(s.y), int(s.width), int(s.height)) for s in raw_screens]
            )
        else:
            specs = [
                WindowTarget(x=int(s.x), y=int(s.y), width=int(s.width), height=int(s.height))
                for s in raw_screens
            ]
    except Exception as exc:
        _log(f"取显示器列表失败,按单屏处理：{exc!r}")
        raw_screens = []
        specs = []

    jobs = build_window_jobs(plan, specs)
    _log(f"窗口计划：{[(j.window, str(j.shot_path), j.primary) for j in jobs]}")

    # Screen 对象按坐标找回,create_window(screen=...) 要用它
    screen_by_pos = {}
    if is_mac:
        for screen, target in zip(raw_screens, specs):
            screen_by_pos[(target.x, target.y)] = screen
    else:
        for screen in raw_screens:
            screen_by_pos[(int(screen.x), int(screen.y))] = screen

    outcome = {"code": EXIT_CLOSED}
    created: list = []

    def close_all() -> None:
        for handle in list(created):
            try:
                handle.destroy()
            except Exception:
                pass

    class Api:
        """暴露给页面的接口。所有窗口共用一个实例,关闭就是"全部关闭"。"""

        def close_window(self) -> None:
            outcome["code"] = EXIT_CLOSED
            _log("用户选择：关闭")
            close_all()

        def log(self, text: str) -> None:
            """页面端回传计时/诊断,统一记进 player.log(带进程相对耗时)。"""
            _log(f"[页面] {text}")

        def notice_shown(self) -> None:
            """主屏在「视频播完后」出了文字——通知副屏同步出文字。"""
            _log("主屏文字已出现,通知副屏")
            for handle in list(created):
                try:
                    handle.evaluate_js("window.__fistalarm_show_notice && window.__fistalarm_show_notice()")
                except Exception:
                    pass

    api = Api()

    for job in jobs:
        screen = None
        if job.window is not None:
            screen = screen_by_pos.get((job.window.x, job.window.y))
        try:
            window = _create_window(webview, api, job, screen, is_mac)
        except Exception as exc:
            _log(f"创建窗口失败(跳过这一屏)：{exc!r}")
            continue
        created.append(window)
        _bind_window(window, job, plan, outcome, close_all)
        if is_mac:
            _tune_macos_window(window, screen)

    if not created:
        # 一个窗口都开不出来:退回单窗口,至少把提醒播出来
        _log("没有窗口创建成功,退回单屏窗口")
        fallback_screen = None
        if is_mac:
            fallback_screen = screen_by_pos.get((0, 0)) or (raw_screens[0] if raw_screens else None)
        fallback_job = jobs[0] if jobs else WindowJob(None, None, True)
        window = _create_window(webview, api, fallback_job, fallback_screen, is_mac)
        created.append(window)
        _bind_window(window, fallback_job, plan, outcome, close_all)
        if is_mac:
            _tune_macos_window(window, fallback_screen)

    if is_mac:
        _install_macos_escape_monitor(close_all)

    _log(f"已创建 {len(created)} 个窗口")

    if is_mac:
        gui_backend = "cocoa"
    else:
        gui_backend = "edgechromium" if _has_edge() else None
    _log(f"准备启动 webview：gui={gui_backend!r} page={_PAGE}")

    # WebView2 子进程必须在**本进程退出前**回收:单文件包退出后引导器要删
    # _MEI 解压目录,子进程还占着里面的 DLL 就删不掉,会弹
    # 「Failed to remove temporary directory」。清理按父进程精确匹配
    # (见 _cleanup_own_webviews),不会重蹈早先 PID 差集误杀并发播放器的覆辙。
    try:
        webview.start(gui=gui_backend)
    except Exception as exc:
        _log(f"❌ webview.start 抛异常：{exc!r}")
        _cleanup_own_webviews()
        raise
    _log(f"窗口关闭，返回退出码 {outcome['code']}")
    _cleanup_own_webviews()
    if is_mac:
        _hard_exit(outcome["code"])
    return outcome["code"]


def _hard_exit(code: int) -> None:
    """macOS:窗口全关后立即结束播放器进程。

    实测:页面点「知道了」走的是 pywebview 的 JS 桥线程(非守护线程),窗口关掉后
    它不再返回,解释器退出时一直等它——进程挂着不走,托盘端要等 5 分钟超时,
    已关闭的全屏窗口也留在屏幕上,看起来像卡死。播放器是一次性子进程,日志已写完,
    没有要收尾的东西,直接 os._exit。
    """
    import os

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:
            pass
    os._exit(code)


def _create_window(webview, api, job: WindowJob, screen, is_mac: bool):
    """按平台创建一屏的播放窗口。

    macOS 不用原生全屏(fullscreen=True):那会进入独立的 Space 并带切换动画,
    多屏各开一个全屏 Space 基本不可用。改成无边框窗口铺满所在屏,
    再在 _tune_macos_window 里把层级提到菜单栏/Dock 之上。
    """
    kwargs = dict(
        title="FistAlarm",
        url=_PAGE.as_uri(),
        js_api=api,
        frameless=True,
        on_top=True,
        background_color="#000000",
        # 不显示右键菜单/缩放条,避免破坏"整个屏幕被砸碎"的错觉
        easy_drag=False,
        screen=screen,
    )
    if is_mac:
        width = job.window.width if job.window is not None else 0
        height = job.window.height if job.window is not None else 0
        kwargs.update(fullscreen=False)
        if width > 0 and height > 0:
            kwargs.update(x=0, y=0, width=width, height=height)
        return webview.create_window(**kwargs)
    kwargs.update(fullscreen=True)
    return webview.create_window(**kwargs)


def _tune_macos_window(window, screen=None) -> None:
    """macOS:让窗口真正铺满整块屏,并压过菜单栏/Dock、加入所有 Space。

    - 样式改成 borderless:pywebview 的 frameless 窗口仍带 Titled 样式,系统会把
      这类窗口压进「菜单栏以下、Dock 以上」的可见区域(实测成了 1694x1095、
      x 偏移 226),所以去掉标题栏样式后再按屏幕完整 frame 铺满。
    - 层级提到 NSScreenSaverWindowLevel(1000):pywebview 的 on_top 只到 25,
      压不住菜单栏和 Dock。
    必须在主线程执行,经 AppHelper.callAfter 派过去。多屏时除主窗口外的窗口
    异步创建,此时 native 还是 None,挂到 shown 事件上等窗口真正显示后再调。
    """
    if getattr(window, "_fistalarm_tuned", False):
        return
    if getattr(window, "native", None) is None:
        try:
            window.events.shown += lambda *_: _tune_macos_window(window, screen)
        except Exception as exc:
            _log(f"挂载 macOS 窗口调整事件失败：{exc!r}")
        return
    window._fistalarm_tuned = True
    try:
        from PyObjCTools import AppHelper

        def _apply() -> None:
            try:
                import AppKit

                ns_window = getattr(window, "native", None)
                if ns_window is None:
                    return
                target = getattr(screen, "frame", None) if screen is not None else None
                if target is None:
                    ns_screen = ns_window.screen() or AppKit.NSScreen.mainScreen()
                    target = ns_screen.frame()
                ns_window.setStyleMask_(AppKit.NSWindowStyleMaskBorderless)
                ns_window.setLevel_(AppKit.NSScreenSaverWindowLevel)
                # canJoinAllSpaces(1) | stationary(16) | ignoresCycle(64) | fullScreenAuxiliary(256)
                ns_window.setCollectionBehavior_(1 | 16 | 64 | 256)
                ns_window.setHasShadow_(False)
                ns_window.setMovable_(False)
                ns_window.setFrame_display_(target, True)
                ns_window.makeKeyAndOrderFront_(None)
                ns_window.orderFrontRegardless()
                f = ns_window.frame()
                _log(
                    f"macOS 窗口铺满：({f.origin.x:.0f},{f.origin.y:.0f}) "
                    f"{f.size.width:.0f}x{f.size.height:.0f}"
                )
            except Exception as exc:
                _log(f"调整 macOS 窗口失败：{exc!r}")

        AppHelper.callAfter(_apply)
    except Exception as exc:
        _log(f"调整 macOS 窗口失败：{exc!r}")


def _install_macos_escape_monitor(close_all) -> None:
    """macOS:全局监听 Esc。多屏时只有一个窗口是 key window,其余屏收不到键盘事件。"""
    try:
        from PyObjCTools import AppHelper

        def _install() -> None:
            try:
                import AppKit

                def _handler(event):
                    try:
                        if event.keyCode() == 53:  # Esc
                            _log("收到 Esc,关闭全部窗口")
                            close_all()
                            return None
                    except Exception:
                        pass
                    return event

                AppKit.NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
                    AppKit.NSEventMaskKeyDown, _handler
                )
            except Exception as exc:
                _log(f"安装 macOS Esc 监听失败：{exc!r}")

        AppHelper.callAfter(_install)
    except Exception as exc:
        _log(f"安装 macOS Esc 监听失败：{exc!r}")


def _bind_window(window, job: WindowJob, plan: StrikePlan, outcome: dict, close_all) -> None:
    """给一个窗口挂上"加载完注入数据"和"关掉就全关"两个行为。"""

    def _inject() -> None:
        shot_url = (
            job.shot_path.as_uri()
            if job.shot_path is not None and job.shot_path.exists()
            else ""
        )
        # 素材模式下每块屏都放同一份素材;副屏静音(见 player.media_for_job)
        media_file, muted = media_for_job(plan, job)
        media_url = ""
        if media_file is not None:
            if media_file.exists():
                media_url = media_file.as_uri()
            else:
                _log(f"素材文件不存在：{media_file}")
        config = {
            "shotUrl": shot_url,
            "message": plan.message,
            "holdSeconds": plan.hold_seconds,
            "role": "primary" if job.primary else "secondary",
            "mode": plan.mode,
            "mediaUrl": media_url,
            "timing": plan.text_timing,
            "delaySeconds": plan.text_delay_seconds,
            "muted": muted,
        }
        _log(
            f"页面已加载,注入数据 role={config['role']} "
            f"media={media_url!r} muted={config['muted']}"
        )
        window.evaluate_js(
            f"window.__fistalarm_init({json.dumps(config, ensure_ascii=False)})"
        )

    def _on_js_error(*args) -> None:
        _log(f"页面 JS 报错：{args}")

    def _on_closed(*args) -> None:
        # 用户用 Alt+F4 或任务栏关掉某一屏时,别的屏也要一起关,
        # 否则 webview.start() 会一直等剩下的窗口,闹钟卡在屏幕上。
        _log("某个窗口被关闭,关闭全部窗口")
        close_all()

    window.events.loaded += _inject
    try:
        window.events.error += _on_js_error
        window.events.closed += _on_closed
    except Exception:
        pass


def _has_edge() -> bool:
    """是否可以用 Edge Chromium 后端(Windows 上需要 WebView2 运行时)。

    检测不到时返回 False,交给 pywebview 自己挑后端,
    而不是硬报错——用户机器上可能装了别的可用后端。
    """
    import os
    import sys

    if sys.platform != "win32":
        return False
    program_files = os.environ.get("ProgramFiles(x86)") or os.environ.get("ProgramFiles")
    if not program_files:
        return False
    runtime = Path(program_files) / "Microsoft" / "EdgeWebView" / "Application"
    return runtime.exists()


def _js_string(text: str) -> str:
    """把 Python 字符串转成安全的 JS 字面量。

    用 json.dumps 而不是手写引号拼接:备注里出现引号、反斜杠、换行时
    拼接会直接语法错误或注入。
    """
    import json

    return json.dumps(text, ensure_ascii=False)

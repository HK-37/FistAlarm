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
import time as _time_module
from pathlib import Path

from .paths import resource
from .player import StrikePlan, WindowJob, build_window_jobs, media_for_job
from .screens import WindowTarget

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
    try:
        specs = [
            WindowTarget(x=int(s.x), y=int(s.y), width=int(s.width), height=int(s.height))
            for s in webview.screens
        ]
    except Exception as exc:
        _log(f"取显示器列表失败,按单屏处理：{exc!r}")
        specs = []

    jobs = build_window_jobs(plan, specs)
    _log(f"窗口计划：{[(j.window, str(j.shot_path), j.primary) for j in jobs]}")

    # Screen 对象按坐标找回,create_window(screen=...) 要用它
    screen_by_pos = {}
    try:
        for screen in webview.screens:
            screen_by_pos[(int(screen.x), int(screen.y))] = screen
    except Exception:
        pass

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
            window = webview.create_window(
                title="FistAlarm",
                url=_PAGE.as_uri(),
                js_api=api,
                fullscreen=True,
                frameless=True,
                on_top=True,
                background_color="#000000",
                # 不显示右键菜单/缩放条,避免破坏"整个屏幕被砸碎"的错觉
                easy_drag=False,
                screen=screen,
            )
        except Exception as exc:
            _log(f"创建窗口失败(跳过这一屏)：{exc!r}")
            continue
        created.append(window)
        _bind_window(window, job, plan, outcome, close_all)

    if not created:
        # 一个窗口都开不出来:退回单窗口,至少把提醒播出来
        _log("没有窗口创建成功,退回单屏窗口")
        window = webview.create_window(
            title="FistAlarm",
            url=_PAGE.as_uri(),
            js_api=api,
            fullscreen=True,
            frameless=True,
            on_top=True,
            background_color="#000000",
            easy_drag=False,
        )
        created.append(window)
        _bind_window(window, jobs[0] if jobs else WindowJob(None, None, True), plan, outcome, close_all)

    _log(f"已创建 {len(created)} 个窗口")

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
    return outcome["code"]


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

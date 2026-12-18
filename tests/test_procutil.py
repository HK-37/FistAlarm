"""procutil 的纯逻辑测试:不真起进程,只验证 PID 解析与差集回收逻辑。"""
from __future__ import annotations

from fistalarm import procutil


def test_webview_pids_parses_csv(monkeypatch) -> None:
    """tasklist 的 CSV 输出应被正确解析成 PID 集合。"""
    sample = (
        '"msedgewebview2.exe","12345","Console","1","50,000 K"\n'
        '"msedgewebview2.exe","67890","Console","1","40,000 K"\n'
    )

    class _R:
        stdout = sample

    monkeypatch.setattr(procutil.sys, "platform", "win32")
    monkeypatch.setattr(procutil.subprocess, "run", lambda *a, **k: _R())
    assert procutil.webview_pids() == {12345, 67890}


def test_webview_pids_empty_on_non_windows(monkeypatch) -> None:
    monkeypatch.setattr(procutil.sys, "platform", "linux")
    assert procutil.webview_pids() == set()


def test_reaper_kills_only_new_pids(monkeypatch) -> None:
    """只回收窗口期间新增的 PID,已存在的不动(避免误伤他人的 WebView2)。"""
    killed: list[set[int]] = []
    seq = [{1, 2}, {1, 2, 3, 4}]  # 进入时已有 1,2;退出时多了 3,4

    monkeypatch.setattr(procutil, "webview_pids", lambda: seq.pop(0))
    monkeypatch.setattr(procutil, "kill_pids", lambda pids: killed.append(pids))

    with procutil.WebviewReaper():
        pass

    assert killed == [{3, 4}]


def test_kill_pids_empty_is_noop(monkeypatch) -> None:
    """空集合不该起 taskkill 进程。"""
    calls = []
    monkeypatch.setattr(procutil.sys, "platform", "win32")
    monkeypatch.setattr(procutil.subprocess, "run", lambda *a, **k: calls.append(a))
    procutil.kill_pids(set())
    assert calls == []


def test_kill_pids_batches_one_call(monkeypatch) -> None:
    """多个 PID 应合并成一次 taskkill 调用(而不是每个一次)。"""
    calls = []
    monkeypatch.setattr(procutil.sys, "platform", "win32")
    monkeypatch.setattr(procutil.subprocess, "run",
                        lambda *a, **k: calls.append(a[0]) or type("R", (), {"stdout": ""})())
    procutil.kill_pids({111, 222, 333})
    assert len(calls) == 1, "应只调一次 taskkill"
    args = calls[0]
    assert args.count("/PID") == 3, "三个 PID 都在同一条命令里"


# ---------------- 退出前只回收「自己派生的」WebView2 ----------------
# 背景:PyInstaller 单文件包退出时由引导器删除 _MEI 解压目录。若本进程派生的
# WebView2 子进程还开着目录里的 DLL,删除失败会弹
# 「Failed to remove temporary directory」。所以要按「父进程 = 本进程」精确清理,
# 不能用全系统 PID 差集(以前那样会误杀并发播放器,实锤过)。


def test_select_child_webviews_matches_parent_and_image() -> None:
    entries = [
        (100, 50, "msedgewebview2.exe"),   # 是我派生的
        (101, 50, "msedgewebview2.exe"),   # 也是
    ]
    assert procutil.select_child_webviews(entries, 50) == {100, 101}


def test_select_child_webviews_ignores_other_parents() -> None:
    """别人的 WebView2 绝对不能碰。"""
    entries = [
        (100, 50, "msedgewebview2.exe"),
        (200, 999, "msedgewebview2.exe"),  # 父进程不是我
    ]
    assert procutil.select_child_webviews(entries, 50) == {100}


def test_select_child_webviews_ignores_other_images() -> None:
    entries = [
        (100, 50, "msedgewebview2.exe"),
        (101, 50, "FistAlarm.exe"),        # 同父,但不是 WebView2
        (102, 50, "conhost.exe"),
    ]
    assert procutil.select_child_webviews(entries, 50) == {100}


def test_select_child_webviews_case_insensitive() -> None:
    entries = [(100, 50, "MSEDGEWEBVIEW2.EXE")]
    assert procutil.select_child_webviews(entries, 50) == {100}


def test_select_child_webviews_empty_table() -> None:
    assert procutil.select_child_webviews([], 50) == set()


def test_select_child_webviews_no_match() -> None:
    entries = [(100, 51, "msedgewebview2.exe")]
    assert procutil.select_child_webviews(entries, 50) == set()


def test_kill_webview_children_of_noop_when_none(monkeypatch) -> None:
    called = []
    monkeypatch.setattr(procutil, "webview_children_of", lambda pid: set())
    monkeypatch.setattr(procutil, "kill_pids", lambda pids: called.append(pids))
    assert procutil.kill_webview_children_of(1234) == set()
    assert called == []


def test_kill_webview_children_of_kills_then_waits_until_gone(monkeypatch) -> None:
    """杀掉后要等它们真的消失,否则仍可能删不掉 _MEI 目录。"""
    killed: list[set[int]] = []
    seq = [{11, 12}, {11, 12}, set()]  # 第一次扫描、等一次、确认已退出
    monkeypatch.setattr(procutil, "webview_children_of", lambda pid: seq.pop(0))
    monkeypatch.setattr(procutil, "kill_pids", lambda pids: killed.append(pids))
    monkeypatch.setattr(procutil.time, "sleep", lambda s: None)

    assert procutil.kill_webview_children_of(1234) == {11, 12}
    assert killed == [{11, 12}]


def test_kill_webview_children_of_gives_up_after_timeout(monkeypatch) -> None:
    """杀不掉也不能永远等,超时就返回(播放器不能卡住)。"""
    monkeypatch.setattr(procutil, "webview_children_of", lambda pid: {11})
    monkeypatch.setattr(procutil, "kill_pids", lambda pids: None)
    monkeypatch.setattr(procutil.time, "sleep", lambda s: None)
    assert procutil.kill_webview_children_of(1234, wait_seconds=0.0) == {11}


def test_webview_children_of_empty_on_non_windows(monkeypatch) -> None:
    monkeypatch.setattr(procutil.sys, "platform", "linux")
    assert procutil.webview_children_of(1234) == set()


class TestSingleInstanceDarwin:
    def test_acquire_then_second_acquire_fails(self, tmp_path, monkeypatch) -> None:
        """macOS 用 flock:同一个锁名第二次获取应失败(已有一实例在跑)。"""
        import sys

        if sys.platform != "darwin":
            import pytest

            pytest.skip("仅在 macOS 上验证 flock 实现")
        from fistalarm import store

        monkeypatch.setattr(store, "default_data_dir", lambda: tmp_path)
        monkeypatch.setattr(procutil, "_SINGLE_INSTANCE_HANDLE", None)

        assert procutil.acquire_single_instance("FistAlarm.Test.Lock") is True
        assert procutil.acquire_single_instance("FistAlarm.Test.Lock") is False
        assert procutil.single_instance_owner_pid("FistAlarm.Test.Lock") is not None

    def test_non_windows_non_darwin_does_not_block(self, monkeypatch) -> None:
        monkeypatch.setattr(procutil.sys, "platform", "linux")
        assert procutil.acquire_single_instance("anything") is True

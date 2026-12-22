"""检查更新的测试。

不碰网络:取"最新版本跳转地址"的函数通过参数注入,测试里传假的。
"""
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from fistalarm import updater
from fistalarm.updater import (
    RELEASES_URL,
    CheckResult,
    check_for_update,
    parse_version,
    tag_from_location,
)

TAG_URL = "https://github.com/HK-37/FistAlarm/releases/tag/v0.2.0"


class TestParseVersion:
    def test_with_v_prefix(self) -> None:
        assert parse_version("v0.1.0") == (0, 1, 0)

    def test_without_prefix(self) -> None:
        assert parse_version("1.2.3") == (1, 2, 3)

    def test_garbage_is_none(self) -> None:
        assert parse_version("latest") is None

    def test_prerelease_suffix_is_none(self) -> None:
        """带 -beta 之类后缀的不认,避免把测试版当正式版提醒。"""
        assert parse_version("v1.0.0-beta") is None

    def test_numeric_not_string_compare(self) -> None:
        """0.1.10 比 0.1.9 新;按字符串比会反过来。"""
        assert parse_version("0.1.10") > parse_version("0.1.9")


class TestTagFromLocation:
    def test_tag_url(self) -> None:
        assert tag_from_location(TAG_URL) == "v0.2.0"

    def test_no_release_redirects_to_list(self) -> None:
        """一个版本都没发过时,GitHub 跳到 Release 列表页而不是某个 tag。"""
        assert tag_from_location(RELEASES_URL) is None

    def test_none(self) -> None:
        assert tag_from_location(None) is None


class TestCheckForUpdate:
    def test_newer_available(self) -> None:
        result = check_for_update("0.1.0", fetch=lambda: TAG_URL)
        assert result.status == "update"
        assert result.latest == "v0.2.0"
        assert result.url == TAG_URL

    def test_same_version_is_latest(self) -> None:
        result = check_for_update("0.2.0", fetch=lambda: TAG_URL)
        assert result.status == "latest"

    def test_local_newer_is_latest(self) -> None:
        """本地比线上还新(比如还没发版的开发版),不提醒。"""
        result = check_for_update("0.3.0", fetch=lambda: TAG_URL)
        assert result.status == "latest"

    def test_trailing_zero_counts_as_same(self) -> None:
        """本地写 0.2、线上 tag 是 v0.2.0,是同一版,不该提醒。"""
        result = check_for_update("0.2", fetch=lambda: TAG_URL)
        assert result.status == "latest"

    def test_no_release_yet_is_latest(self) -> None:
        result = check_for_update("0.1.0", fetch=lambda: RELEASES_URL)
        assert result.status == "latest"

    def test_network_error_is_error_not_latest(self) -> None:
        """断网时必须报"检查失败",不能误报"已是最新"。"""

        def boom() -> str:
            raise OSError("网络不通")

        result = check_for_update("0.1.0", fetch=boom)
        assert result.status == "error"
        assert "网络不通" in (result.error or "")

    def test_unparseable_tag_is_error(self) -> None:
        url = "https://github.com/HK-37/FistAlarm/releases/tag/nightly"
        result = check_for_update("0.1.0", fetch=lambda: url)
        assert result.status == "error"


class TestTrayUpdateCheck:
    """托盘侧:发现新版提醒一次,同版本不重复提醒;手动检查总要给结果。"""

    @staticmethod
    def _app(tmp_path, results):
        from fistalarm.store import AlarmStore
        from fistalarm.tray import TrayApp

        app = TrayApp(AlarmStore(tmp_path / "alarms.json"))
        seq = list(results)
        app.update_checker = lambda: seq.pop(0)
        notes: list[tuple[str, str]] = []
        app.notifier = lambda title, msg: notes.append((title, msg))
        return app, notes

    def test_auto_check_notifies_new_version_once(self, tmp_path) -> None:
        upd = CheckResult("update", latest="v0.2.0", url=TAG_URL)
        app, notes = self._app(tmp_path, [upd, upd])
        app.run_update_check(manual=False)
        app.run_update_check(manual=False)
        assert len(notes) == 1, "同一个新版本只提醒一次"
        assert "v0.2.0" in notes[0][1]
        assert app.update_available is True

    def test_auto_check_silent_when_latest_or_error(self, tmp_path) -> None:
        app, notes = self._app(
            tmp_path, [CheckResult("latest"), CheckResult("error", error="x")]
        )
        app.run_update_check(manual=False)
        app.run_update_check(manual=False)
        assert notes == [], "自动检查没新版或失败时不打扰用户"
        assert app.update_available is False

    def test_manual_check_reports_latest(self, tmp_path) -> None:
        app, notes = self._app(tmp_path, [CheckResult("latest")])
        app.run_update_check(manual=True)
        assert len(notes) == 1
        assert "最新" in notes[0][1]

    def test_manual_check_reports_error(self, tmp_path) -> None:
        app, notes = self._app(tmp_path, [CheckResult("error", error="超时")])
        app.run_update_check(manual=True)
        assert len(notes) == 1
        assert "失败" in notes[0][1]

    def test_manual_check_reports_known_update_again(self, tmp_path) -> None:
        """自动检查已提醒过,用户手动再查时仍要告诉他有新版。"""
        upd = CheckResult("update", latest="v0.2.0", url=TAG_URL)
        app, notes = self._app(tmp_path, [upd, upd])
        app.run_update_check(manual=False)
        app.run_update_check(manual=True)
        assert len(notes) == 2


class TestTrayStatusText:
    """菜单常驻状态项:无论系统气泡弹没弹,结果都要显示在菜单里。

    实际遇到过:点"检查更新"什么都没弹出来——系统气泡被勿扰/专注模式吞了,
    而结果当时只靠气泡告诉用户。状态项是兜底。
    """

    @staticmethod
    def _app(tmp_path, result):
        from fistalarm.store import AlarmStore
        from fistalarm.tray import TrayApp

        app = TrayApp(AlarmStore(tmp_path / "alarms.json"))
        app.update_checker = lambda: result
        app.notifier = None  # 模拟气泡完全不可用
        return app

    def test_initial_status(self, tmp_path) -> None:
        app = self._app(tmp_path, CheckResult("latest"))
        assert "未检查" in app.update_status_text

    def test_latest_shown_without_notifier(self, tmp_path) -> None:
        app = self._app(tmp_path, CheckResult("latest"))
        app.run_update_check(manual=True)
        assert "最新" in app.update_status_text

    def test_update_shown_without_notifier(self, tmp_path) -> None:
        app = self._app(tmp_path, CheckResult("update", latest="v0.3.0", url=TAG_URL))
        app.run_update_check(manual=True)
        assert "v0.3.0" in app.update_status_text

    def test_error_shown_without_notifier(self, tmp_path) -> None:
        app = self._app(tmp_path, CheckResult("error", error="超时"))
        app.run_update_check(manual=True)
        assert "失败" in app.update_status_text and "超时" in app.update_status_text

    def test_auto_check_also_updates_status(self, tmp_path) -> None:
        """自动检查虽然不弹气泡,但菜单状态也要更新,用户点开就能看到。"""
        app = self._app(tmp_path, CheckResult("latest"))
        app.run_update_check(manual=False)
        assert "最新" in app.update_status_text


class TestCheckNeverFailsSilently:
    """exe 不弹控制台,后台线程里抛的异常会直接消失——用户看到的就是"点了没反应"。
    所以检查过程中任何异常都必须变成菜单上的"检查失败",并写进 tray.log。
    """

    def test_checker_exception_becomes_failed_status(self, tmp_path, monkeypatch) -> None:
        from fistalarm import tray as tray_mod
        from fistalarm.store import AlarmStore
        from fistalarm.tray import TrayApp

        monkeypatch.setattr(tray_mod, "default_data_dir", lambda: tmp_path)
        app = TrayApp(AlarmStore(tmp_path / "alarms.json"))

        def boom():
            raise RuntimeError("证书错误")

        app.update_checker = boom
        app.run_update_check(manual=True)  # 不能把异常抛出去
        assert "失败" in app.update_status_text
        assert "证书错误" in app.update_status_text
        assert "证书错误" in (tmp_path / "tray.log").read_text(encoding="utf-8")

    def test_check_logs_result(self, tmp_path, monkeypatch) -> None:
        from fistalarm import tray as tray_mod
        from fistalarm.store import AlarmStore
        from fistalarm.tray import TrayApp

        monkeypatch.setattr(tray_mod, "default_data_dir", lambda: tmp_path)
        app = TrayApp(AlarmStore(tmp_path / "alarms.json"))
        app.update_checker = lambda: CheckResult("latest", latest="v0.2.0")
        app.run_update_check(manual=True)
        log = (tmp_path / "tray.log").read_text(encoding="utf-8")
        assert "latest" in log


class TestCheckUpdateCli:
    """--check-update:不开托盘,直接跑一次检查并把结果写进 tray.log,用来诊断打包后的 exe。"""

    def test_cli_writes_result_to_log(self, tmp_path, monkeypatch) -> None:
        from fistalarm import __main__ as entry
        from fistalarm import tray as tray_mod
        from fistalarm import updater

        monkeypatch.setattr(tray_mod, "default_data_dir", lambda: tmp_path)
        monkeypatch.setattr(
            updater, "check_for_update", lambda: CheckResult("update", latest="v9.9.9", url=TAG_URL)
        )
        assert entry.main(["--check-update"]) == 0
        log = (tmp_path / "tray.log").read_text(encoding="utf-8")
        assert "v9.9.9" in log


class TestManualCheckDialog:
    """手动检查用对话框给结果(弹窗通知在 Win11 上会被吞,实际遇到过"点了没反应")。

    dialog(title, message, ask) -> bool:ask=True 时是"是/否"对话框,返回用户是否点了"是"。
    """

    @staticmethod
    def _app(tmp_path, monkeypatch, result, answer=False):
        from fistalarm import tray as tray_mod
        from fistalarm.store import AlarmStore
        from fistalarm.tray import TrayApp

        monkeypatch.setattr(tray_mod, "default_data_dir", lambda: tmp_path)
        app = TrayApp(AlarmStore(tmp_path / "alarms.json"))
        app.update_checker = lambda: result
        shown: list[tuple[str, bool]] = []

        def dialog(title, message, ask):
            shown.append((message, ask))
            return answer

        app.dialog = dialog
        notes: list[str] = []
        app.notifier = lambda title, msg: notes.append(msg)
        opened: list[bool] = []
        app.open_download_page = lambda: opened.append(True)
        return app, shown, notes, opened

    def test_manual_latest_shows_dialog(self, tmp_path, monkeypatch) -> None:
        app, shown, notes, _ = self._app(tmp_path, monkeypatch, CheckResult("latest"))
        app.run_update_check(manual=True)
        assert len(shown) == 1 and "最新" in shown[0][0] and shown[0][1] is False
        assert notes == [], "有对话框时不再重复发弹窗通知"

    def test_manual_error_shows_dialog(self, tmp_path, monkeypatch) -> None:
        app, shown, _, _ = self._app(tmp_path, monkeypatch, CheckResult("error", error="超时"))
        app.run_update_check(manual=True)
        assert "失败" in shown[0][0] and "超时" in shown[0][0]

    def test_manual_update_asks_and_opens_on_yes(self, tmp_path, monkeypatch) -> None:
        upd = CheckResult("update", latest="v0.3.0", url=TAG_URL)
        app, shown, _, opened = self._app(tmp_path, monkeypatch, upd, answer=True)
        app.run_update_check(manual=True)
        assert shown[0][1] is True and "v0.3.0" in shown[0][0]
        assert opened == [True], "点了「是」要打开下载页"

    def test_manual_update_no_does_not_open(self, tmp_path, monkeypatch) -> None:
        upd = CheckResult("update", latest="v0.3.0", url=TAG_URL)
        app, _, _, opened = self._app(tmp_path, monkeypatch, upd, answer=False)
        app.run_update_check(manual=True)
        assert opened == []

    def test_auto_check_never_shows_dialog(self, tmp_path, monkeypatch) -> None:
        """自动检查是后台行为,不能突然弹对话框打断用户。"""
        upd = CheckResult("update", latest="v0.3.0", url=TAG_URL)
        app, shown, notes, _ = self._app(tmp_path, monkeypatch, upd)
        app.run_update_check(manual=False)
        assert shown == []
        assert len(notes) == 1


class TestAutoUpdate:
    """自动更新:发现新版 → 后台下载 → 用户点一下确认 → 退出并替换重启。

    替换动作需要"打包后的 exe + 一个新版 exe 进程",测试里注入假的
    downloader / applier,重点验证「什么时候下载、什么时候替换、失败怎么办」。
    """

    @staticmethod
    def _app(tmp_path, monkeypatch, result, *, answer=True, download=None, can_apply=True):
        from fistalarm import tray as tray_mod
        from fistalarm.store import AlarmStore
        from fistalarm.tray import TrayApp

        monkeypatch.setattr(tray_mod, "default_data_dir", lambda: tmp_path)
        app = TrayApp(AlarmStore(tmp_path / "alarms.json"))
        app.update_checker = lambda: result

        shown: list[tuple[str, bool]] = []

        def dialog(title, message, ask):
            shown.append((message, ask))
            return answer

        app.dialog = dialog
        notes: list[str] = []
        app.notifier = lambda title, msg: notes.append(msg)

        opened: list[bool] = []
        app.open_download_page = lambda: opened.append(True)

        downloads: list[Path] = []
        staged = tmp_path / "update" / "FistAlarm.exe"
        staged.parent.mkdir(exist_ok=True)
        staged.write_bytes(b"MZ-new")

        def default_download() -> Path:
            downloads.append(staged)
            return staged

        app.update_downloader = download if download is not None else default_download
        applied: list[Path] = []
        quit_calls: list[bool] = []
        if can_apply:
            app.update_applier = lambda path: applied.append(path)
        app.quit_app = lambda: quit_calls.append(True)
        return SimpleNamespace(
            app=app, shown=shown, notes=notes, opened=opened,
            downloads=downloads, applied=applied, quit_calls=quit_calls, staged=staged,
        )

    def test_auto_check_downloads_silently(self, tmp_path, monkeypatch) -> None:
        upd = CheckResult("update", latest="v0.3.0", url=TAG_URL)
        ns = self._app(tmp_path, monkeypatch, upd)
        ns.app.run_update_check(manual=False)
        assert len(ns.downloads) == 1, "自动检查要顺手把新版下下来"
        assert ns.shown == [], "下载不弹框"
        assert ns.app.staged_update == ns.staged
        assert "已下载" in ns.app.update_status_text

    def test_auto_check_does_not_restart_by_itself(self, tmp_path, monkeypatch) -> None:
        """下载是后台行为,但重启必须用户同意。"""
        upd = CheckResult("update", latest="v0.3.0", url=TAG_URL)
        ns = self._app(tmp_path, monkeypatch, upd)
        ns.app.run_update_check(manual=False)
        assert ns.applied == []
        assert ns.quit_calls == []

    def test_menu_text_invites_restart_after_download(self, tmp_path, monkeypatch) -> None:
        upd = CheckResult("update", latest="v0.3.0", url=TAG_URL)
        ns = self._app(tmp_path, monkeypatch, upd)
        ns.app.run_update_check(manual=False)
        assert "重启并更新" in ns.app.update_menu_text()

    def test_install_staged_applies_and_quits(self, tmp_path, monkeypatch) -> None:
        upd = CheckResult("update", latest="v0.3.0", url=TAG_URL)
        ns = self._app(tmp_path, monkeypatch, upd, answer=True)
        ns.app.run_update_check(manual=False)
        ns.app.install_staged()
        assert ns.applied == [ns.staged], "把下载好的 exe 交给替换进程"
        assert ns.quit_calls == [True], "替换前必须先退出托盘,否则 exe 被占用"

    def test_install_staged_respects_no(self, tmp_path, monkeypatch) -> None:
        upd = CheckResult("update", latest="v0.3.0", url=TAG_URL)
        ns = self._app(tmp_path, monkeypatch, upd, answer=False)
        ns.app.run_update_check(manual=False)
        ns.app.install_staged()
        assert ns.applied == [] and ns.quit_calls == []

    def test_install_without_download_downloads_first(self, tmp_path, monkeypatch) -> None:
        """用户直接在菜单里点"更新"(还没下过)。"""
        upd = CheckResult("update", latest="v0.3.0", url=TAG_URL)
        ns = self._app(tmp_path, monkeypatch, upd, answer=True)
        ns.app.update_info = upd
        ns.app.install_staged()
        assert len(ns.downloads) == 1 and ns.applied == [ns.staged]

    def test_manual_check_yes_downloads_and_installs(self, tmp_path, monkeypatch) -> None:
        upd = CheckResult("update", latest="v0.3.0", url=TAG_URL)
        ns = self._app(tmp_path, monkeypatch, upd, answer=True)
        ns.app.run_update_check(manual=True)
        assert ns.shown and ns.shown[0][1] is True
        assert "下载" in ns.shown[0][0]
        assert ns.applied == [ns.staged] and ns.quit_calls == [True]
        assert ns.opened == [], "能自动更新就不要再去开浏览器"

    def test_manual_check_no_does_nothing(self, tmp_path, monkeypatch) -> None:
        upd = CheckResult("update", latest="v0.3.0", url=TAG_URL)
        ns = self._app(tmp_path, monkeypatch, upd, answer=False)
        ns.app.run_update_check(manual=True)
        assert ns.downloads == [] and ns.applied == []

    def test_download_failure_keeps_app_running(self, tmp_path, monkeypatch) -> None:
        upd = CheckResult("update", latest="v0.3.0", url=TAG_URL)

        def boom() -> Path:
            raise updater.UpdateError("连不上")

        ns = self._app(tmp_path, monkeypatch, upd, download=boom)
        ns.app.run_update_check(manual=False)  # 不能把异常抛出来
        assert ns.app.staged_update is None
        assert "下载失败" in ns.app.update_status_text
        ns.app.run_update_check(manual=True)
        assert any("下载失败" in msg for msg, _ask in ns.shown)
        assert ns.applied == []

    def test_download_failure_is_logged(self, tmp_path, monkeypatch) -> None:
        upd = CheckResult("update", latest="v0.3.0", url=TAG_URL)

        def boom() -> Path:
            raise updater.UpdateError("磁盘满了")

        ns = self._app(tmp_path, monkeypatch, upd, download=boom)
        ns.app.run_update_check(manual=False)
        assert "磁盘满了" in (tmp_path / "tray.log").read_text(encoding="utf-8")

    def test_source_run_falls_back_to_download_page(self, tmp_path, monkeypatch) -> None:
        """源码运行没有可替换的 exe:退回"打开下载页",不能在菜单里画饼。"""
        upd = CheckResult("update", latest="v0.3.0", url=TAG_URL)
        ns = self._app(tmp_path, monkeypatch, upd, answer=True, can_apply=False)
        ns.app.run_update_check(manual=False)
        assert ns.downloads == []
        assert "下载" in ns.app.update_menu_text()
        ns.app.run_update_check(manual=True)
        assert ns.opened == [True], "点了「是」还是去开下载页"


class TestPlatformAssetGuard:
    """新版本里没有本平台安装包时不提示更新(某个平台晚发不能坑这个平台的用户)。"""

    LOC = "https://github.com/HK-37/FistAlarm/releases/tag/v9.9.9"

    def test_update_when_asset_present(self) -> None:
        seen: list[str] = []
        result = updater.check_for_update(
            current="0.7.0", fetch=lambda: self.LOC,
            asset_check=lambda url: seen.append(url) or True,
        )
        assert result.status == "update"
        assert seen == [updater.asset_url_for("v9.9.9")]

    def test_latest_when_asset_missing(self) -> None:
        result = updater.check_for_update(
            current="0.7.0", fetch=lambda: self.LOC, asset_check=lambda url: False,
        )
        assert result.status == "latest"
        assert result.latest == "v9.9.9"

    def test_no_asset_check_when_not_newer(self) -> None:
        called: list[str] = []
        updater.check_for_update(
            current="9.9.9", fetch=lambda: self.LOC,
            asset_check=lambda url: called.append(url) or True,
        )
        assert called == [], "本地不比线上旧时不用多发一次请求"

    def test_asset_url_is_pinned_to_tag(self) -> None:
        assert updater.asset_url_for("v1.2.3", "FistAlarm.exe") == (
            "https://github.com/HK-37/FistAlarm/releases/download/v1.2.3/FistAlarm.exe"
        )
        assert updater.asset_url_for("v1.2.3", "FistAlarm-macOS-arm64.zip").endswith(
            "/download/v1.2.3/FistAlarm-macOS-arm64.zip"
        )


class TestSslCertificateFallback:
    """macOS 根证书回退。

    实际踩过:v0.7.1 的 Apple Silicon 包由 GitHub Actions 用 python.org 官方版
    Python 打包,它的 OpenSSL 被编译成去 /Library/Frameworks/.../etc/openssl/cert.pem
    找根证书。用户机器上没有这个文件,检查更新全报 CERTIFICATE_VERIFY_FAILED。
    默认证书路径不可用时要退回系统自带的 /etc/ssl/cert.pem。
    """

    def test_default_cafile_usable_no_fallback(self) -> None:
        assert updater.choose_ca_fallback(
            "/default/cert.pem", None, exists=lambda p: p == "/default/cert.pem"
        ) is None

    def test_default_capath_usable_no_fallback(self) -> None:
        assert updater.choose_ca_fallback(
            "/missing/cert.pem", "/default/certs", exists=lambda p: p == "/default/certs"
        ) is None

    def test_fallback_to_system_bundle(self) -> None:
        system = updater.SYSTEM_CA_BUNDLE
        assert updater.choose_ca_fallback(
            "/missing/cert.pem", "/missing/certs", exists=lambda p: p == system
        ) == system

    def test_no_fallback_when_nothing_exists(self) -> None:
        assert updater.choose_ca_fallback(
            "/missing/cert.pem", "/missing/certs", exists=lambda p: False
        ) is None

    def test_none_paths_windows_style(self) -> None:
        """Windows 上 get_default_verify_paths 的 cafile/capath 可能是 None。"""
        system = updater.SYSTEM_CA_BUNDLE
        assert updater.choose_ca_fallback(
            None, None, exists=lambda p: p == system
        ) == system

    @pytest.mark.skipif(
        not os.path.exists(updater.SYSTEM_CA_BUNDLE),
        reason="本机没有系统根证书文件(Windows)",
    )
    def test_build_context_loads_fallback_certs(self, monkeypatch) -> None:
        """默认证书环境坏了(模拟 CI 包)时,上下文里仍要有可用根证书。"""
        monkeypatch.setenv("SSL_CERT_FILE", "/nonexistent/cert.pem")
        monkeypatch.setenv("SSL_CERT_DIR", "/nonexistent/certs")
        context = updater.build_ssl_context()
        assert context.get_ca_certs(), "回退后必须加载到根证书,否则 HTTPS 仍会失败"

    def test_open_stream_passes_ssl_context(self, monkeypatch) -> None:
        sentinel = object()
        captured = {}

        def fake_urlopen(req, timeout=None, context=None):
            captured["context"] = context
            return object()

        monkeypatch.setattr(updater, "build_ssl_context", lambda: sentinel)
        monkeypatch.setattr(updater.urllib.request, "urlopen", fake_urlopen)
        updater._open_stream("https://example.com/x.zip", 5.0)
        assert captured["context"] is sentinel

    def test_opener_uses_ssl_context(self, monkeypatch) -> None:
        import urllib.request

        sentinel = object()
        captured = {}

        def fake_build_opener(*handlers):
            captured["handlers"] = handlers

            class _Opener:
                def open(self, *a, **kw):
                    raise OSError("不该走到这里")

            return _Opener()

        monkeypatch.setattr(updater, "build_ssl_context", lambda: sentinel)
        monkeypatch.setattr(urllib.request, "build_opener", fake_build_opener)
        updater._https_opener()
        https = [
            h for h in captured["handlers"]
            if isinstance(h, urllib.request.HTTPSHandler)
        ]
        assert https and https[0]._context is sentinel

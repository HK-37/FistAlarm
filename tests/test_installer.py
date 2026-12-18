"""自动更新的测试:下载新 exe、替换旧 exe。

不碰网络、不真的起进程:下载的"流"和"等旧进程退出""拉起新版"都由参数注入。
"""
from __future__ import annotations

import io
import os
from pathlib import Path

import pytest

from fistalarm import installer, updater

BIG = b"MZ" + b"\0" * (updater.MIN_EXE_BYTES + 16)
BIG_ZIP = b"PK\x03\x04" + b"\0" * (updater.MIN_EXE_BYTES + 16)


class TestDownloadUpdate:
    def test_downloads_from_latest_asset_url(self, tmp_path) -> None:
        seen: list[str] = []

        def fake_open(url: str, timeout: float):
            seen.append(url)
            return io.BytesIO(BIG)

        path = updater.download_update(tmp_path, asset="FistAlarm.exe", open_stream=fake_open)
        assert seen == [updater.LATEST_ASSET_URL]
        assert path == tmp_path / "FistAlarm.exe"
        assert path.read_bytes() == BIG

    def test_default_asset_follows_platform(self, tmp_path) -> None:
        """不传 asset 时按当前平台选资产名,并校验对应的文件头。"""
        name = updater.asset_name()
        payload = BIG_ZIP if name.endswith(".zip") else BIG
        seen: list[str] = []

        def fake_open(url: str, timeout: float):
            seen.append(url)
            return io.BytesIO(payload)

        path = updater.download_update(tmp_path, open_stream=fake_open)
        assert path == tmp_path / name
        assert seen == [updater.latest_asset_url(name)]

    def test_no_partial_file_left(self, tmp_path) -> None:
        path = updater.download_update(
            tmp_path, asset="FistAlarm.exe",
            open_stream=lambda url, timeout: io.BytesIO(BIG),
        )
        assert path.exists()
        assert list(tmp_path.glob("*.part")) == []

    def test_html_instead_of_exe_is_refused(self, tmp_path) -> None:
        """GitHub 在资产不存在时会给一个 HTML 页面,不能当成品 install。"""
        html = b"<html>" + b"x" * (updater.MIN_EXE_BYTES + 16)
        with pytest.raises(updater.UpdateError) as exc:
            updater.download_update(
                tmp_path, asset="FistAlarm.exe",
                open_stream=lambda url, timeout: io.BytesIO(html),
            )
        assert "安装包" in str(exc.value)
        assert list(tmp_path.iterdir()) == [], "失败不能留下半个文件"

    def test_truncated_exe_is_refused(self, tmp_path) -> None:
        """只有 MZ 头、大小明显不够:截断的下载。"""
        with pytest.raises(updater.UpdateError):
            updater.download_update(
                tmp_path, asset="FistAlarm.exe",
                open_stream=lambda url, timeout: io.BytesIO(b"MZ\x00"),
            )
        assert list(tmp_path.iterdir()) == []

    def test_zip_asset_requires_zip_header(self, tmp_path) -> None:
        """macOS 资产是 zip:下到 exe 头或 HTML 都不能当安装包。"""
        with pytest.raises(updater.UpdateError):
            updater.download_update(
                tmp_path, asset="FistAlarm-macOS-arm64.zip",
                open_stream=lambda url, timeout: io.BytesIO(BIG),
            )
        assert list(tmp_path.iterdir()) == []

        path = updater.download_update(
            tmp_path, asset="FistAlarm-macOS-arm64.zip",
            open_stream=lambda url, timeout: io.BytesIO(BIG_ZIP),
        )
        assert path.name == "FistAlarm-macOS-arm64.zip"

    def test_network_error_is_update_error(self, tmp_path) -> None:
        def boom(url: str, timeout: float):
            raise OSError("连不上")

        with pytest.raises(updater.UpdateError) as exc:
            updater.download_update(
                tmp_path, asset="FistAlarm.exe",
                open_stream=boom,
            )
        assert "连不上" in str(exc.value)
        assert list(tmp_path.iterdir()) == []

    def test_creates_destination_dir(self, tmp_path) -> None:
        dest = tmp_path / "深" / "一层"
        updater.download_update(
            dest, asset="FistAlarm.exe",
            open_stream=lambda url, timeout: io.BytesIO(BIG),
        )
        assert (dest / "FistAlarm.exe").exists()


class TestAssetName:
    def test_windows_keeps_historic_name(self) -> None:
        assert updater.asset_name("win32") == "FistAlarm.exe"

    def test_macos_arm64(self) -> None:
        assert updater.asset_name("darwin", "arm64") == "FistAlarm-macOS-arm64.zip"

    def test_macos_x64(self) -> None:
        assert updater.asset_name("darwin", "x86_64") == "FistAlarm-macOS-x64.zip"


class TestUpdateDir:
    def test_lives_under_data_dir(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setattr(installer, "default_data_dir", lambda: tmp_path)
        assert installer.update_dir() == tmp_path / installer.UPDATE_DIR_NAME


class TestCurrentExe:
    def test_none_when_running_from_source(self, monkeypatch) -> None:
        monkeypatch.delattr(installer.sys, "frozen", raising=False)
        assert installer.current_exe() is None

    def test_path_when_frozen(self, monkeypatch, tmp_path) -> None:
        fake = tmp_path / "FistAlarm.exe"
        monkeypatch.setattr(installer.sys, "frozen", True, raising=False)
        monkeypatch.setattr(installer.sys, "executable", str(fake))
        assert installer.current_exe() == fake


class TestAppBundle:
    def test_find_app_bundle_from_inner_binary(self, tmp_path) -> None:
        app = tmp_path / "Applications" / "FistAlarm.app"
        binary = app / "Contents" / "MacOS" / "FistAlarm"
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b"x")
        assert installer.find_app_bundle(binary) == app

    def test_find_app_bundle_returns_none_outside_bundle(self, tmp_path) -> None:
        binary = tmp_path / "FistAlarm"
        binary.write_bytes(b"x")
        assert installer.find_app_bundle(binary) is None

    def test_current_target_is_bundle_on_darwin(self, monkeypatch, tmp_path) -> None:
        app = tmp_path / "FistAlarm.app"
        binary = app / "Contents" / "MacOS" / "FistAlarm"
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b"x")
        monkeypatch.setattr(installer.sys, "frozen", True, raising=False)
        monkeypatch.setattr(installer.sys, "executable", str(binary))
        monkeypatch.setattr(installer.sys, "platform", "darwin")
        assert installer.current_target() == app

    def test_current_target_is_exe_on_windows(self, monkeypatch, tmp_path) -> None:
        fake = tmp_path / "FistAlarm.exe"
        monkeypatch.setattr(installer.sys, "frozen", True, raising=False)
        monkeypatch.setattr(installer.sys, "executable", str(fake))
        monkeypatch.setattr(installer.sys, "platform", "win32")
        assert installer.current_target() == fake


class TestInstallStagedApp:
    def test_replaces_bundle_dir_and_keeps_backup(self, tmp_path) -> None:
        target = tmp_path / "FistAlarm.app"
        (target / "Contents").mkdir(parents=True)
        (target / "Contents" / "old.txt").write_text("old")
        new_app = tmp_path / "upd" / "FistAlarm.app"
        (new_app / "Contents").mkdir(parents=True)
        (new_app / "Contents" / "new.txt").write_text("new")

        installer.install_staged_app(new_app, target)

        assert (target / "Contents" / "new.txt").read_text() == "new"
        assert not (target / "Contents" / "old.txt").exists()
        assert (installer.backup_path(target) / "Contents" / "old.txt").read_text() == "old"
        assert not installer.staging_path(target).exists(), "中间目录要清掉"

    def test_works_when_target_missing(self, tmp_path) -> None:
        target = tmp_path / "FistAlarm.app"
        new_app = tmp_path / "upd" / "FistAlarm.app"
        new_app.mkdir(parents=True)
        (new_app / "marker").write_text("new")

        installer.install_staged_app(new_app, target)

        assert (target / "marker").read_text() == "new"
        assert not installer.backup_path(target).exists()

    def test_cleanup_leftovers_removes_dirs(self, tmp_path) -> None:
        target = tmp_path / "FistAlarm.app"
        target.mkdir()
        for suffix in (".old", ".new"):
            leftover = tmp_path / f"FistAlarm.app{suffix}"
            leftover.mkdir()
            (leftover / "x").write_text("x")
        installer.cleanup_leftovers(target)
        assert sorted(p.name for p in tmp_path.iterdir()) == ["FistAlarm.app"]

    def test_apply_update_replaces_bundle_on_darwin(self, monkeypatch, tmp_path) -> None:
        target = tmp_path / "FistAlarm.app"
        (target / "Contents").mkdir(parents=True)
        (target / "Contents" / "old.txt").write_text("old")
        new_app = tmp_path / "extracted" / "FistAlarm.app"
        (new_app / "Contents").mkdir(parents=True)
        (new_app / "Contents" / "new.txt").write_text("new")
        new_exe = new_app / "Contents" / "MacOS" / "FistAlarm"
        new_exe.parent.mkdir()
        new_exe.write_bytes(b"x")

        monkeypatch.setattr(installer.sys, "platform", "darwin")
        launched: list[str] = []
        installer.apply_update(
            new_exe, target, wait_pid=0,
            wait=lambda pid, timeout: True,
            launch=lambda path: launched.append(str(path)),
        )

        assert (target / "Contents" / "new.txt").read_text() == "new"
        assert launched == [str(target)]


class TestExtractAppBundle:
    def test_extracts_zip_to_app(self, tmp_path) -> None:
        """用系统 ditto 解压;没有 ditto 的平台(非 macOS)跳过。"""
        import shutil
        import subprocess
        import zipfile

        if not shutil.which("ditto"):
            pytest.skip("需要 macOS 的 ditto")
        zip_path = tmp_path / "FistAlarm-macOS-arm64.zip"
        src_app = tmp_path / "src" / "FistAlarm.app"
        (src_app / "Contents" / "MacOS").mkdir(parents=True)
        binary = src_app / "Contents" / "MacOS" / "FistAlarm"
        binary.write_text("#!/bin/sh\necho hi\n")
        binary.chmod(0o755)
        subprocess.run(
            ["ditto", "-c", "-k", "--keepParent", str(src_app), str(zip_path)],
            check=True,
        )

        app = installer.extract_app_bundle(zip_path, tmp_path / "extracted")

        assert app.name == "FistAlarm.app"
        assert (app / "Contents" / "MacOS" / "FistAlarm").exists()

    def test_zip_without_app_is_refused(self, tmp_path) -> None:
        import shutil
        import subprocess

        if not shutil.which("ditto"):
            pytest.skip("需要 macOS 的 ditto")
        zip_path = tmp_path / "bad.zip"
        src = tmp_path / "src" / "hello.txt"
        src.parent.mkdir()
        src.write_text("x")
        subprocess.run(["ditto", "-c", "-k", str(src), str(zip_path)], check=True)
        with pytest.raises(OSError):
            installer.extract_app_bundle(zip_path, tmp_path / "extracted")


class TestApplyCommand:
    def test_uses_new_exe_and_passes_target_and_pid(self) -> None:
        cmd = installer.apply_command(Path(r"C:\upd\FistAlarm.exe"), Path(r"C:\app\FistAlarm.exe"), 4242)
        assert cmd[0] == r"C:\upd\FistAlarm.exe"
        assert installer.APPLY_ARG in cmd
        assert r"C:\app\FistAlarm.exe" in cmd
        assert "4242" in cmd


class TestInstallStaged:
    def test_replaces_target_and_keeps_backup(self, tmp_path) -> None:
        target = tmp_path / "FistAlarm.exe"
        target.write_bytes(b"MZ-old")
        new = tmp_path / "upd" / "FistAlarm.exe"
        new.parent.mkdir()
        new.write_bytes(b"MZ-new")

        installer.install_staged(new, target)

        assert target.read_bytes() == b"MZ-new"
        assert installer.backup_path(target).read_bytes() == b"MZ-old"
        assert not installer.staging_path(target).exists(), "中间文件要清掉"

    def test_works_when_target_missing(self, tmp_path) -> None:
        """旧 exe 被手动删过也不能崩,照常放新的进去。"""
        target = tmp_path / "FistAlarm.exe"
        new = tmp_path / "upd.exe"
        new.write_bytes(b"MZ-new")
        installer.install_staged(new, target)
        assert target.read_bytes() == b"MZ-new"
        assert not installer.backup_path(target).exists()


class TestCleanupLeftovers:
    def test_removes_old_backup_and_partials(self, tmp_path) -> None:
        target = tmp_path / "FistAlarm.exe"
        target.write_bytes(b"MZ")
        for name in ("FistAlarm.exe.old", "FistAlarm.exe.new", "FistAlarm.exe.part"):
            (tmp_path / name).write_bytes(b"x")
        installer.cleanup_leftovers(target)
        assert target.exists()
        assert sorted(p.name for p in tmp_path.iterdir()) == ["FistAlarm.exe"]

    def test_missing_things_is_not_an_error(self, tmp_path) -> None:
        installer.cleanup_leftovers(tmp_path / "什么都没有.exe")


class TestCleanupDownloads:
    def test_removes_downloaded_exe(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setattr(installer, "default_data_dir", lambda: tmp_path)
        directory = installer.update_dir()
        directory.mkdir(parents=True)
        (directory / "FistAlarm.exe").write_bytes(b"MZ")
        installer.cleanup_downloads()
        assert not directory.exists()

    def test_missing_dir_is_not_an_error(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setattr(installer, "default_data_dir", lambda: tmp_path)
        installer.cleanup_downloads()


class TestWaitForExit:
    def test_dead_pid_returns_immediately(self) -> None:
        dead = 999_999
        assert installer.wait_for_exit(dead, timeout=2.0) is True

    def test_own_pid_times_out(self) -> None:
        assert installer.wait_for_exit(os.getpid(), timeout=0.2) is False

    def test_zero_pid_is_skipped(self) -> None:
        assert installer.wait_for_exit(0, timeout=0.1) is True


class TestApplyUpdate:
    def test_installs_then_launches_target(self, tmp_path) -> None:
        target = tmp_path / "FistAlarm.exe"
        target.write_bytes(b"MZ-old")
        new = tmp_path / "upd" / "FistAlarm.exe"
        new.parent.mkdir()
        new.write_bytes(b"MZ-new")
        waited: list[int] = []
        launched: list[str] = []

        installer.apply_update(
            new,
            target,
            wait_pid=4242,
            wait=lambda pid, timeout=60.0: waited.append(pid) or True,
            launch=lambda path: launched.append(str(path)),
        )

        assert waited == [4242], "必须先等旧进程退出,否则覆盖不了"
        assert target.read_bytes() == b"MZ-new"
        assert launched == [str(target)]

    def test_does_not_launch_when_copy_fails(self, tmp_path) -> None:
        """替换失败就不要再拉起(会把用户留在没有程序的状态)。"""
        target = tmp_path / "FistAlarm.exe"
        target.write_bytes(b"MZ-old")
        launched: list[str] = []

        with pytest.raises(OSError):
            installer.apply_update(
                tmp_path / "不存在.exe",
                target,
                wait_pid=0,
                wait=lambda pid, timeout=60.0: True,
                launch=lambda path: launched.append(str(path)),
            )
        assert launched == []


class TestApplyUpdateCli:
    def test_cli_runs_apply(self, tmp_path, monkeypatch) -> None:
        from fistalarm import __main__ as entry

        calls: list[tuple[str, int]] = []
        monkeypatch.setattr(
            installer,
            "apply_update",
            lambda new_exe, target, wait_pid=0, **kw: calls.append((str(target), wait_pid)),
        )
        monkeypatch.setattr(installer, "current_exe", lambda: tmp_path / "new.exe")
        rc = entry.main(
            [installer.APPLY_ARG, str(tmp_path / "FistAlarm.exe"), "--wait-pid", "777"]
        )
        assert rc == 0
        assert calls == [(str(tmp_path / "FistAlarm.exe"), 777)]

    def test_cli_reports_failure(self, tmp_path, monkeypatch) -> None:
        from fistalarm import __main__ as entry

        monkeypatch.setattr(installer, "current_exe", lambda: tmp_path / "new.exe")

        def boom(*_a, **_k):
            raise OSError("文件被占用")

        monkeypatch.setattr(installer, "apply_update", boom)
        monkeypatch.setattr(entry, "_update_error_box", lambda msg: None)
        rc = entry.main(
            [installer.APPLY_ARG, str(tmp_path / "FistAlarm.exe"), "--wait-pid", "0"]
        )
        assert rc == entry.EXIT_ERROR

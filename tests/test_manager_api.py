"""管理窗口后端接口的单测。

只测不依赖 GUI 的部分:保存/删除闹钟时对素材字段的校验与清理。
文件对话框、试播这类必须开窗口的行为由人工实测。
"""
from __future__ import annotations

from fistalarm.store import AlarmStore
from fistalarm.ui.manager import _ManagerApi


def make_api(tmp_path) -> tuple[_ManagerApi, AlarmStore]:
    store = AlarmStore(tmp_path / "alarms.json")
    store.load()
    return _ManagerApi(store), store


def media_file(tmp_path, name: str) -> None:
    folder = tmp_path / "media"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(b"x")


class TestSaveMediaAlarm:
    def test_saves_image_alarm(self, tmp_path) -> None:
        api, store = make_api(tmp_path)
        media_file(tmp_path, "pic.png")

        result = api.save_alarm({
            "time": "07:30",
            "repeat": "daily",
            "message": "起床",
            "mode": "image",
            "media_file": "pic.png",
            "text_timing": "delay",
            "text_delay_seconds": 3,
        })

        assert result["ok"] is True
        saved = store.get(result["id"])
        assert saved is not None
        assert saved.mode == "image"
        assert saved.text_delay_seconds == 3

    def test_rejects_video_file_in_image_mode(self, tmp_path) -> None:
        api, _ = make_api(tmp_path)
        media_file(tmp_path, "clip.mp4")

        result = api.save_alarm({
            "time": "07:30", "repeat": "daily",
            "mode": "image", "media_file": "clip.mp4",
        })

        assert result["ok"] is False
        assert "格式" in result["error"]

    def test_rejects_missing_media_file(self, tmp_path) -> None:
        api, _ = make_api(tmp_path)

        result = api.save_alarm({
            "time": "07:30", "repeat": "daily", "mode": "video",
        })

        assert result["ok"] is False

    def test_shatter_alarm_has_no_media(self, tmp_path) -> None:
        api, store = make_api(tmp_path)
        result = api.save_alarm({"time": "07:30", "repeat": "daily"})
        saved = store.get(result["id"])
        assert saved.mode == "shatter"


class TestMediaGarbageCollection:
    def test_save_removes_unreferenced_files(self, tmp_path) -> None:
        api, _ = make_api(tmp_path)
        media_file(tmp_path, "used.png")
        media_file(tmp_path, "orphan.png")

        api.save_alarm({
            "time": "07:30", "repeat": "daily",
            "mode": "image", "media_file": "used.png",
            "text_timing": "delay", "text_delay_seconds": 2,
        })

        assert (tmp_path / "media" / "used.png").exists()
        assert not (tmp_path / "media" / "orphan.png").exists()

    def test_delete_removes_its_media(self, tmp_path) -> None:
        api, _ = make_api(tmp_path)
        media_file(tmp_path, "pic.png")
        result = api.save_alarm({
            "time": "07:30", "repeat": "daily",
            "mode": "image", "media_file": "pic.png",
            "text_timing": "immediate", "text_delay_seconds": 0,
        })

        api.delete_alarm(result["id"])

        assert not (tmp_path / "media" / "pic.png").exists()


class TestTestAlarmPreview:
    """单条闹钟的「试播」:按这条自己的设置拼计划,不碰调度状态。"""

    def test_uses_alarm_message_and_media(self, tmp_path, monkeypatch) -> None:
        from fistalarm import player

        captured = {}

        def fake_run(plan, plan_path):
            captured["plan"] = plan
            return player.StrikeResult(0)

        monkeypatch.setattr(player, "run_plan", fake_run)

        api, _ = make_api(tmp_path)
        media_file(tmp_path, "pic.png")
        saved = api.save_alarm({
            "time": "07:30", "repeat": "daily", "message": "起床喝水",
            "mode": "image", "media_file": "pic.png",
            "text_timing": "delay", "text_delay_seconds": 1,
        })

        result = api.test_alarm(saved["id"])

        assert result["ok"] is True
        plan = captured["plan"]
        assert plan.message == "起床喝水"
        assert plan.mode == "image"
        assert plan.media_path is not None and plan.media_path.name == "pic.png"

    def test_unknown_alarm_returns_error(self, tmp_path) -> None:
        api, _ = make_api(tmp_path)
        result = api.test_alarm("nope")
        assert result["ok"] is False

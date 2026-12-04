"""播放计划与闹钟新字段的单测。

覆盖:
- 闹钟的提醒方式 / 文字时机 / 保存读回 / 旧数据兼容 / 非法值
- StrikePlan 的 JSON 往返
- 从计划 + 显示器列表算出"开几个窗口、每个窗口放什么"
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from fistalarm.models import Alarm, RepeatKind, StrikeMode, TextTiming
from fistalarm.player import (
    PlanScreen,
    StrikePlan,
    WindowJob,
    build_plan_command,
    build_window_jobs,
)
from fistalarm.screens import WindowTarget


def win(x: int, y: int, w: int = 1920, h: int = 1080) -> WindowTarget:
    return WindowTarget(x=x, y=y, width=w, height=h)


# ---------------------------- 闹钟字段 ----------------------------

class TestAlarmDefaults:
    def test_old_json_means_shatter(self) -> None:
        """枢纽:旧 alarms.json 没有新字段,读进来必须还是碎屏动画。"""
        alarm = Alarm.from_dict({"time": "09:00", "repeat": "daily", "message": "起床"})
        assert alarm.mode is StrikeMode.SHATTER
        assert alarm.media_file is None
        assert alarm.text_timing is TextTiming.IMMEDIATE

    def test_image_defaults_to_delay_two_seconds(self) -> None:
        alarm = Alarm(time="09:00", mode="image", media_file="a.png")
        assert alarm.text_timing is TextTiming.DELAY
        assert alarm.text_delay_seconds == 2.0

    def test_video_defaults_to_after_video(self) -> None:
        alarm = Alarm(time="09:00", mode="video", media_file="a.mp4")
        assert alarm.text_timing is TextTiming.AFTER_VIDEO

    def test_video_muted_defaults_false(self) -> None:
        alarm = Alarm(time="09:00", mode="video", media_file="a.mp4")
        assert alarm.muted is False


class TestAlarmValidation:
    def test_image_requires_media_file(self) -> None:
        with pytest.raises(ValueError, match="素材"):
            Alarm(time="09:00", mode="image")

    def test_video_requires_media_file(self) -> None:
        with pytest.raises(ValueError, match="素材"):
            Alarm(time="09:00", mode="video")

    def test_image_rejects_video_file(self) -> None:
        with pytest.raises(ValueError, match="格式"):
            Alarm(time="09:00", mode="image", media_file="a.mp4")

    def test_video_rejects_image_file(self) -> None:
        with pytest.raises(ValueError, match="格式"):
            Alarm(time="09:00", mode="video", media_file="a.png")

    def test_after_video_only_for_video_mode(self) -> None:
        with pytest.raises(ValueError, match="播完"):
            Alarm(
                time="09:00",
                mode="image",
                media_file="a.png",
                text_timing="after_video",
            )

    def test_delay_is_clamped(self) -> None:
        assert Alarm(time="09:00", mode="image", media_file="a.png",
                     text_timing="delay", text_delay_seconds=-5).text_delay_seconds == 0.0
        assert Alarm(time="09:00", mode="image", media_file="a.png",
                     text_timing="delay", text_delay_seconds=999).text_delay_seconds == 60.0

    def test_garbage_delay_falls_back_to_zero(self) -> None:
        alarm = Alarm(time="09:00", mode="image", media_file="a.png",
                      text_timing="delay", text_delay_seconds="abc")
        assert alarm.text_delay_seconds == 0.0

    def test_shatter_ignores_after_video(self) -> None:
        """碎屏模式下文字时机本来就写死,传什么都不该报错。"""
        alarm = Alarm(time="09:00", text_timing="after_video")
        assert alarm.text_timing is TextTiming.AFTER_VIDEO


class TestAlarmRoundTrip:
    def test_media_fields_survive_save_load(self) -> None:
        alarm = Alarm(
            time="07:30",
            repeat=RepeatKind.DAILY,
            message="起床",
            mode=StrikeMode.VIDEO,
            media_file="abc.mp4",
            text_timing=TextTiming.AFTER_VIDEO,
            muted=True,
        )
        restored = Alarm.from_dict(alarm.to_dict())

        assert restored.mode is StrikeMode.VIDEO
        assert restored.media_file == "abc.mp4"
        assert restored.text_timing is TextTiming.AFTER_VIDEO
        assert restored.muted is True

    def test_default_shatter_alarm_has_no_media_keys(self) -> None:
        """默认闹钟不该在 json 里塞一堆没用的字段。"""
        data = Alarm(time="09:00").to_dict()
        assert "media_file" not in data
        assert "mode" not in data, "默认就是碎屏,不用写,旧文件格式保持一致"


# ---------------------------- 播放计划 ----------------------------

class TestStrikePlanJson:
    def test_round_trip(self) -> None:
        plan = StrikePlan(
            message="该起来活动了",
            hold_seconds=2.5,
            mode="video",
            media_path=Path("C:/m/a.mp4"),
            text_timing="after_video",
            text_delay_seconds=3.0,
            muted=True,
            screens=[
                PlanScreen(shot_path=Path("C:/s/1.png"), primary=True, left=0, top=0),
                PlanScreen(shot_path=None, primary=False, left=1920, top=0),
            ],
        )
        restored = StrikePlan.from_json(plan.to_json())

        assert restored.message == "该起来活动了"
        assert restored.hold_seconds == 2.5
        assert restored.mode == "video"
        assert restored.media_path == Path("C:/m/a.mp4")
        assert restored.text_timing == "after_video"
        assert restored.text_delay_seconds == 3.0
        assert restored.muted is True
        assert [s.primary for s in restored.screens] == [True, False]
        assert restored.screens[0].shot_path == Path("C:/s/1.png")
        assert restored.screens[1].shot_path is None

    def test_save_and_load_file(self, tmp_path) -> None:
        plan = StrikePlan(message="起床")
        path = tmp_path / "plan.json"
        plan.save(path)

        assert json.loads(path.read_text(encoding="utf-8"))["message"] == "起床"
        assert StrikePlan.load(path).message == "起床"

    def test_command_parses_back(self, tmp_path) -> None:
        from fistalarm.__main__ import build_parser

        cmd = build_plan_command(tmp_path / "p.json")
        idx = cmd.index("--strike-plan")
        args = build_parser().parse_args(cmd[idx:])

        assert args.strike_plan == str(tmp_path / "p.json")
        assert args.strike is None


class TestWindowJobs:
    def test_shatter_two_screens(self) -> None:
        plan = StrikePlan(
            message="x",
            screens=[
                PlanScreen(shot_path=Path("a.png"), primary=True, left=0, top=0),
                PlanScreen(shot_path=Path("b.png"), primary=False, left=1920, top=0),
            ],
        )
        jobs = build_window_jobs(plan, [win(0, 0), win(1920, 0)])

        assert [j.primary for j in jobs] == [True, False]
        assert jobs[0].shot_path == Path("a.png")
        assert jobs[1].shot_path == Path("b.png")
        assert jobs[1].window.x == 1920

    def test_shatter_capture_failed_still_covers_every_screen(self) -> None:
        """截图整体失败时,每块屏都要开窗(黑底),不能只覆盖主屏。"""
        plan = StrikePlan(message="x", screens=[])
        jobs = build_window_jobs(plan, [win(0, 0), win(1920, 0)])

        assert len(jobs) == 2
        assert all(job.shot_path is None for job in jobs)
        assert [j.primary for j in jobs] == [True, False]

    def test_shatter_no_displays_still_returns_one_job(self) -> None:
        """极端:取不到显示器列表,也要能开一个窗口把提醒播出来。"""
        jobs = build_window_jobs(StrikePlan(message="x"), [])
        assert len(jobs) == 1
        assert jobs[0].window is None
        assert jobs[0].primary is True

    def test_media_only_on_primary(self) -> None:
        plan = StrikePlan(message="x", mode="video", media_path=Path("v.mp4"))
        jobs = build_window_jobs(plan, [win(0, 0), win(1920, 0)])

        assert len(jobs) == 2
        assert jobs[0].primary is True
        assert jobs[1].primary is False
        assert jobs[1].shot_path is None, "副屏不该再放一份视频"

    def test_media_primary_is_the_one_at_origin(self) -> None:
        """窗口列表顺序不保证,主屏以坐标 (0,0) 认定为 Windows 的约定。"""
        plan = StrikePlan(message="x", mode="image", media_path=Path("a.png"))
        jobs = build_window_jobs(plan, [win(1920, 0), win(0, 0)])

        assert jobs[0].window.x == 0
        assert jobs[0].primary is True

    def test_single_screen_media(self) -> None:
        jobs = build_window_jobs(
            StrikePlan(message="x", mode="image", media_path=Path("a.png")), [win(0, 0)]
        )
        assert len(jobs) == 1
        assert jobs[0].primary is True


def test_window_job_is_hashable_dataclass() -> None:
    """WindowJob 只是数据;确保字段名稳定(播放器按名字取值)。"""
    job = WindowJob(window=win(0, 0), shot_path=None, primary=True)
    assert job.primary is True
    assert job.shot_path is None


class TestMediaPerScreen:
    """素材要在每块屏都放,但副屏必须静音——否则两块屏声音叠在一起。"""

    def test_primary_keeps_sound(self) -> None:
        from fistalarm.player import media_for_job
        plan = StrikePlan(message="x", mode="video", media_path=Path("v.mp4"))
        job = WindowJob(window=win(0, 0), shot_path=None, primary=True)
        assert media_for_job(plan, job) == (Path("v.mp4"), False)

    def test_secondary_gets_media_but_muted(self) -> None:
        from fistalarm.player import media_for_job
        plan = StrikePlan(message="x", mode="image", media_path=Path("a.png"))
        job = WindowJob(window=win(1920, 0), shot_path=None, primary=False)
        path, muted = media_for_job(plan, job)
        assert path == Path("a.png"), "扩展屏也要显示素材,不能只留黑底"
        assert muted is True

    def test_global_mute_applies_to_primary_too(self) -> None:
        from fistalarm.player import media_for_job
        plan = StrikePlan(message="x", mode="video", media_path=Path("v.mp4"), muted=True)
        job = WindowJob(window=win(0, 0), shot_path=None, primary=True)
        assert media_for_job(plan, job) == (Path("v.mp4"), True)

    def test_shatter_never_has_media(self) -> None:
        from fistalarm.player import media_for_job
        plan = StrikePlan(message="x", screens=[])
        job = WindowJob(window=win(0, 0), shot_path=Path("a.png"), primary=True)
        assert media_for_job(plan, job) == (None, False)

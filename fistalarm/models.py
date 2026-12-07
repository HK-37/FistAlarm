"""闹钟的数据结构。

只描述"一条闹钟是什么",不含任何计算逻辑(计算在 schedule.py)。
设计原则:纯数据 + 可序列化,不依赖 UI、不依赖任何第三方库。
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field, fields
from datetime import date, datetime, time
from enum import StrEnum


class RepeatKind(StrEnum):
    """重复规则。用字符串枚举,序列化成 JSON 时可读。"""

    ONCE = "once"          # 单次:只在指定日期响一次
    DAILY = "daily"        # 每天
    WEEKDAYS = "weekdays"  # 工作日(周一至周五)
    CUSTOM = "custom"      # 自选星期,见 Alarm.weekdays
    INTERVAL = "interval"  # 每隔 N 分钟,见 Alarm.interval_minutes(久坐提醒)


class StrikeMode(StrEnum):
    """提醒方式。选了图片/视频就不再播砸屏动画。"""

    SHATTER = "shatter"  # 拳头砸碎屏幕(默认,也是旧数据的含义)
    IMAGE = "image"      # 全屏展示一张图片
    VIDEO = "video"      # 全屏播放一段视频


class TextTiming(StrEnum):
    """素材模式下提醒文字什么时候出现。"""

    IMMEDIATE = "immediate"      # 立刻(图片默认)
    DELAY = "delay"              # 延迟 N 秒
    AFTER_VIDEO = "after_video"  # 视频播完后(视频默认)


# 文字延迟秒数的合法区间。太短等于「立刻」,太长等于用户忘了设。
TEXT_DELAY_MIN = 0.0
TEXT_DELAY_MAX = 60.0
FACTORY_TEXT_DELAY = 2.0


# 星期编号与 Python 的 date.weekday() 一致:周一=0 … 周日=6
WEEKDAY_NAMES: tuple[str, ...] = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


@dataclass
class Alarm:
    """一条闹钟。

    time 与 repeat 是必填的,其余都有合理默认值。
    snooze_until 由"贪睡"功能写入:一个绝对时刻,早于它不再触发。
    """

    time: time
    repeat: RepeatKind = RepeatKind.DAILY
    message: str = ""
    enabled: bool = True
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    # 仅 RepeatKind.ONCE 使用:哪一天响
    on_date: date | None = None

    # 仅 RepeatKind.CUSTOM 使用:哪几个星期几,0=周一
    weekdays: list[int] = field(default_factory=list)

    # 仅 RepeatKind.INTERVAL 使用:
    #   time 复用为"每天的开始时间";interval_minutes 是频率(每 N 分钟);
    #   active_end 是当天的结束时间(None=到午夜,次日从 time 再来)。
    interval_minutes: int | None = None
    active_end: time | None = None

    # 贪睡:绝对时刻。设置后,在它之前不触发。
    snooze_until: datetime | None = None

    # ---- 提醒方式(选了图片/视频就不播砸屏动画)----
    mode: StrikeMode = StrikeMode.SHATTER
    # 素材文件名(只记 media 目录里的文件名,不记绝对路径)。
    media_file: str | None = None
    # 文字出现时机。None 表示「按提醒方式取默认值」:
    #   图片 → 延迟 2 秒;视频 → 播完后;碎屏 → 立刻(但碎屏实际由动画自己决定)。
    text_timing: TextTiming | None = None
    text_delay_seconds: float = FACTORY_TEXT_DELAY
    # 视频声音:默认有声,可勾静音。
    muted: bool = False

    # 本版本不认识的字段,读文件时原样收在这里,保存时再写回去。
    # 为什么要有它:新版加的字段被旧版打开一次就会丢。真实发生过——0.5.0 存的
    # mode/media_file 被 0.3.0 读一遍再存,用户的视频设置变回默认动画。
    # 由于 0.3.0 早于这个字段,那次事故无法挽回,但以后升级/回退不会再丢。
    extra: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        # 允许从 JSON 传字符串进来(JSON 里没有 enum 和 time 对象)
        if isinstance(self.repeat, str):
            self.repeat = RepeatKind(self.repeat)
        if isinstance(self.time, str):
            self.time = parse_hhmm(self.time)
        if isinstance(self.on_date, str):
            self.on_date = date.fromisoformat(self.on_date)
        if isinstance(self.active_end, str):
            self.active_end = parse_hhmm(self.active_end)
        if isinstance(self.snooze_until, str):
            self.snooze_until = datetime.fromisoformat(self.snooze_until)
        if isinstance(self.mode, str):
            self.mode = StrikeMode(self.mode)
        if isinstance(self.text_timing, str):
            self.text_timing = TextTiming(self.text_timing)
        self.text_delay_seconds = clamp_text_delay(self.text_delay_seconds)

        if self.repeat is RepeatKind.ONCE and self.on_date is None:
            raise ValueError("单次闹钟必须指定日期（on_date）")
        if self.repeat is RepeatKind.CUSTOM and not self.weekdays:
            raise ValueError("自选星期的闹钟必须至少指定一天（weekdays）")
        if self.repeat is RepeatKind.CUSTOM:
            bad = [d for d in self.weekdays if d not in range(7)]
            if bad:
                raise ValueError(f"weekdays 取值必须是 0-6（周一至周日），收到 {bad}")
            # 去重并排序,便于比较与展示
            self.weekdays = sorted(set(self.weekdays))
        if self.repeat is RepeatKind.INTERVAL:
            if not self.interval_minutes or self.interval_minutes <= 0:
                raise ValueError("间隔闹钟必须指定正的频率分钟数（interval_minutes）")
            if self.active_end is not None and self.active_end <= self.time:
                raise ValueError("间隔闹钟的结束时间必须晚于开始时间")

        self._resolve_media()

    def _resolve_media(self) -> None:
        """补全文字时机默认值,并校验素材相关字段。"""
        if self.mode is StrikeMode.SHATTER:
            # 碎屏动画的文字时机由动画自己决定,这里只把 None 落成「立刻」,
            # 让保存下来的数据没有"空值"这种模糊状态。
            if self.text_timing is None:
                self.text_timing = TextTiming.IMMEDIATE
            return

        if not (self.media_file or "").strip():
            raise ValueError("选了图片/视频提醒，必须指定素材文件")

        from .media import media_kind  # 避免模块级循环导入

        kind = media_kind(self.media_file)
        if kind != str(self.mode):
            want = "jpg/png/gif/webp" if self.mode is StrikeMode.IMAGE else "mp4/webm"
            raise ValueError(f"素材格式不对：{self.mode} 模式需要 {want} 文件")

        if self.text_timing is None:
            self.text_timing = (
                TextTiming.AFTER_VIDEO
                if self.mode is StrikeMode.VIDEO
                else TextTiming.DELAY
            )
        if self.text_timing is TextTiming.AFTER_VIDEO and self.mode is not StrikeMode.VIDEO:
            raise ValueError("只有视频模式才能选「视频播完后」出现文字")

    # ---------- 序列化 ----------

    def to_dict(self) -> dict:
        """转成可json.dumps 的普通 dict。只写非空字段,让文件保持可读。"""
        # 先铺上"本版本不认识的字段",后面认识的字段再覆盖过去:
        # 一是保证跨版本不丢数据,二是保证本版本认识的值永远以本版本为准。
        data: dict = dict(self.extra)
        data.update(
            {
                "id": self.id,
                "time": self.time.strftime("%H:%M"),
                "repeat": str(self.repeat),
                "message": self.message,
                "enabled": self.enabled,
            }
        )
        if self.on_date is not None:
            data["on_date"] = self.on_date.isoformat()
        if self.weekdays:
            data["weekdays"] = list(self.weekdays)
        if self.interval_minutes is not None:
            data["interval_minutes"] = self.interval_minutes
        if self.active_end is not None:
            data["active_end"] = self.active_end.strftime("%H:%M")
        if self.snooze_until is not None:
            data["snooze_until"] = self.snooze_until.isoformat(timespec="seconds")
        # 提醒方式只在不是默认的碎屏动画时才写,让旧文件的格式保持干净
        if self.mode is not StrikeMode.SHATTER:
            data["mode"] = str(self.mode)
            data["media_file"] = self.media_file
            data["text_timing"] = str(self.text_timing)
            data["text_delay_seconds"] = self.text_delay_seconds
            data["muted"] = self.muted
        return data

    @classmethod
    def from_dict(cls, data: dict) -> Alarm:
        """从 JSON 读回的 dict 还原。缺失字段用默认值,不认识的字段收进 extra。"""
        return cls(
            extra={k: v for k, v in data.items() if k not in _ALARM_KNOWN_KEYS},
            id=data.get("id") or uuid.uuid4().hex[:12],
            time=data["time"],
            repeat=data.get("repeat", RepeatKind.DAILY),
            message=data.get("message", ""),
            enabled=bool(data.get("enabled", True)),
            on_date=data.get("on_date"),
            weekdays=list(data.get("weekdays") or []),
            interval_minutes=data.get("interval_minutes"),
            active_end=data.get("active_end"),
            snooze_until=data.get("snooze_until"),
            mode=data.get("mode") or StrikeMode.SHATTER,
            media_file=data.get("media_file"),
            text_timing=data.get("text_timing"),
            text_delay_seconds=data.get("text_delay_seconds", FACTORY_TEXT_DELAY),
            muted=bool(data.get("muted", False)),
        )

    # ---------- 展示 ----------

    def repeat_label(self) -> str:
        """给人看的重复规则描述。"""
        if self.repeat is RepeatKind.ONCE:
            return f"{self.on_date.isoformat()} 单次" if self.on_date else "单次"
        if self.repeat is RepeatKind.DAILY:
            return "每天"
        if self.repeat is RepeatKind.WEEKDAYS:
            return "工作日"
        if self.repeat is RepeatKind.INTERVAL:
            start = self.time.strftime("%H:%M")
            if self.active_end is not None:
                return f"{start}~{self.active_end.strftime('%H:%M')} 每{self.interval_minutes}分钟"
            return f"{start} 起每{self.interval_minutes}分钟"
        return "、".join(WEEKDAY_NAMES[d] for d in self.weekdays)


# Alarm 认识的字段名。从 dataclass 字段表推导,以后加字段无需同步改这里;
# 不在表里的键视为"其他版本写的",收进 extra 原样保留。
_ALARM_KNOWN_KEYS: frozenset[str] = frozenset(
    f.name for f in fields(Alarm) if f.name != "extra"
)


def clamp_text_delay(value) -> float:
    """把文字延迟秒数夹到合法区间。非数值按 0 处理(等于「立刻」)。"""
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(TEXT_DELAY_MIN, min(TEXT_DELAY_MAX, seconds))


def parse_hhmm(text: str) -> time:
    """解析 "HH:MM" 或 "H:MM" 为 time。非法输入抛 ValueError。"""
    parts = text.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"时间格式应为 HH:MM，收到 {text!r}")
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"时间超出范围：{text!r}")
    return time(hour, minute)

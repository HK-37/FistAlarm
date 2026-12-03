"""用户素材(图片/视频)的落盘管理。

为什么拷一份进数据目录,而不是记原文件路径:
    原文件可能被移动、删除,或者放在没插的移动硬盘上。到点时素材不见了,
    闹钟就只剩一句文字——拷一份进 `%APPDATA%\\FistAlarm\\media\\` 最稳。

为什么不逐个场景删旧文件,而是「扫描 + 删没被引用的」:
    换素材、删闹钟、选了文件又不保存,场景太多,逐个写删除逻辑迟早漏。
    统一在保存/删除后扫描一次,只删没有任何闹钟引用的文件,一处覆盖全部。
"""
from __future__ import annotations

import uuid
from pathlib import Path

# 单个素材文件上限。超过就不拷,直接在管理界面提示。
MAX_MEDIA_BYTES = 500 * 1024 * 1024

IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".gif", ".webp"})
VIDEO_EXTS = frozenset({".mp4", ".webm"})


class MediaError(ValueError):
    """素材不能导入(格式不支持、太大、文件不存在)。消息直接给用户看。"""


def media_kind(filename: str) -> str | None:
    """按扩展名判断素材类型:image / video / None(不支持)。"""
    suffix = Path(filename).suffix.lower()
    if suffix in IMAGE_EXTS:
        return "image"
    if suffix in VIDEO_EXTS:
        return "video"
    return None


def import_media(src: Path, media_dir: Path, expect: str | None = None) -> str:
    """把用户选的文件拷进素材目录,返回存下来的文件名。

    - 文件名随机,避免两张同名图片互相覆盖;
    - 扩展名统一小写保留,播放器按扩展名选 img / video 标签;
    - expect 传 image / video 时,格式不符直接拒绝(界面上用户先选了类型)。
    """
    src = Path(src)
    if not src.is_file():
        raise MediaError(f"文件不存在：{src}")

    kind = media_kind(src.name)
    if kind is None:
        raise MediaError("不支持这种格式，图片请用 jpg/png/gif/webp，视频请用 mp4/webm")
    if expect is not None and kind != expect:
        want = "图片" if expect == "image" else "视频"
        raise MediaError(f"这里需要{want}，你选的是另一种格式")

    size = src.stat().st_size
    if size > MAX_MEDIA_BYTES:
        limit_mb = MAX_MEDIA_BYTES // (1024 * 1024)
        raise MediaError(f"文件太大了（{size / 1024 / 1024:.0f} MB），上限 {limit_mb} MB")

    media_dir.mkdir(parents=True, exist_ok=True)
    suffix = src.suffix.lower()
    name = f"{uuid.uuid4().hex}{suffix}"
    target = media_dir / name
    target.write_bytes(src.read_bytes())
    return name


def collect_garbage(media_dir: Path, referenced: set[str]) -> list[Path]:
    """删掉素材目录里没有闹钟引用的文件,返回被删的路径。

    目录不存在(从没用过素材)时是空操作。
    """
    media_dir = Path(media_dir)
    if not media_dir.is_dir():
        return []

    removed: list[Path] = []
    for entry in media_dir.iterdir():
        if entry.is_file() and entry.name not in referenced:
            try:
                entry.unlink()
            except OSError:
                continue  # 被占用等,下次保存时再清
            removed.append(entry)
    return removed

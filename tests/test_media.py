"""素材文件管理的单测:拷贝、类型识别、大小限制、清理没人引用的文件。"""
from __future__ import annotations

from pathlib import Path

import pytest

from fistalarm.media import (
    MAX_MEDIA_BYTES,
    MediaError,
    collect_garbage,
    import_media,
    media_kind,
)


def make_file(path: Path, size: int = 1024) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


class TestMediaKind:
    @pytest.mark.parametrize("name", ["a.png", "b.JPG", "c.jpeg", "d.gif", "e.webp"])
    def test_image_extensions(self, name: str) -> None:
        assert media_kind(name) == "image"

    @pytest.mark.parametrize("name", ["a.mp4", "b.WEBM"])
    def test_video_extensions(self, name: str) -> None:
        assert media_kind(name) == "video"

    @pytest.mark.parametrize("name", ["a.exe", "b.txt", "", "c.mkv"])
    def test_unsupported(self, name: str) -> None:
        assert media_kind(name) is None


class TestImportMedia:
    def test_copies_into_media_dir(self, tmp_path) -> None:
        src = make_file(tmp_path / "src" / "photo.PNG")
        media_dir = tmp_path / "media"

        name = import_media(src, media_dir)

        assert media_dir.joinpath(name).exists()
        # 扩展名保留(统一小写),文件名换掉,避免重名冲突
        assert name.endswith(".png")
        assert name != "photo.PNG"

    def test_does_not_modify_or_move_source(self, tmp_path) -> None:
        src = make_file(tmp_path / "src" / "clip.mp4")

        import_media(src, tmp_path / "media")

        assert src.exists(), "用户的原文件必须原样保留"

    def test_two_imports_get_different_names(self, tmp_path) -> None:
        src = make_file(tmp_path / "src" / "a.png")
        media_dir = tmp_path / "media"

        first = import_media(src, media_dir)
        second = import_media(src, media_dir)

        assert first != second
        assert media_dir.joinpath(first).exists()
        assert media_dir.joinpath(second).exists()

    def test_unsupported_extension_rejected(self, tmp_path) -> None:
        src = make_file(tmp_path / "src" / "virus.exe")
        with pytest.raises(MediaError):
            import_media(src, tmp_path / "media")

    def test_missing_file_rejected(self, tmp_path) -> None:
        with pytest.raises(MediaError):
            import_media(tmp_path / "nope.png", tmp_path / "media")

    def test_oversize_rejected(self, tmp_path) -> None:
        src = make_file(tmp_path / "src" / "huge.mp4", size=MAX_MEDIA_BYTES + 1)
        with pytest.raises(MediaError) as info:
            import_media(src, tmp_path / "media")
        assert "500" in str(info.value), "错误信息要告诉用户上限是多少"

    def test_expected_kind_enforced(self, tmp_path) -> None:
        """声明要图片却选了视频,应拒绝。"""
        src = make_file(tmp_path / "src" / "clip.mp4")
        with pytest.raises(MediaError):
            import_media(src, tmp_path / "media", expect="image")


class TestGarbageCollection:
    def test_removes_unreferenced(self, tmp_path) -> None:
        media_dir = tmp_path / "media"
        keep = make_file(media_dir / "keep.png")
        dead = make_file(media_dir / "dead.png")

        removed = collect_garbage(media_dir, {"keep.png"})

        assert media_dir.joinpath("keep.png").exists()
        assert not media_dir.joinpath("dead.png").exists()
        assert [p.name for p in removed] == ["dead.png"]

    def test_missing_dir_is_noop(self, tmp_path) -> None:
        assert collect_garbage(tmp_path / "nope", set()) == []

    def test_keeps_everything_when_all_referenced(self, tmp_path) -> None:
        media_dir = tmp_path / "media"
        make_file(media_dir / "a.png")
        make_file(media_dir / "b.mp4")

        assert collect_garbage(media_dir, {"a.png", "b.mp4"}) == []
        assert len(list(media_dir.iterdir())) == 2

"""strike.html 的层叠顺序回归测试。

素材层(#media)是铺满整屏的黑色容器。文字层(#notice)和提示层(#hint)
如果没有 z-index,按 CSS 层叠规则会被正 z-index 的素材层/遮罩/闪光盖住——
表现就是"视频播完不出字"。这里把顺序钉死,防止以后调样式时又踩回去。
"""
from __future__ import annotations

import pathlib
import re

HTML = pathlib.Path(__file__).resolve().parents[1] / "fistalarm" / "ui" / "strike.html"


def _z_index(selector: str) -> int | None:
    css = HTML.read_text(encoding="utf-8")
    rule = re.search(rf"(?m)^\s*{re.escape(selector)}\s*\{{([^}}]*)\}}", css)
    assert rule, f"strike.html 里找不到 {selector} 的样式规则"
    match = re.search(r"z-index\s*:\s*(-?\d+)", rule.group(1))
    return int(match.group(1)) if match else None


def test_media_layer_has_z_index() -> None:
    """素材层必须有 z-index,否则后面的层没法参照它排序。"""
    assert _z_index("#media") == 1


def test_notice_is_above_media_layers() -> None:
    """文字层必须压在素材、遮罩、闪光之上,否则视频模式下文字看不见。"""
    notice = _z_index("#notice")
    assert notice is not None, "#notice 没有 z-index,会被 #media 盖住"
    assert notice > max(_z_index("#media"), _z_index("#scrim"), _z_index("#flash"))


def test_hint_is_above_media_layers() -> None:
    """底部操作提示同样不能藏在素材层后面。"""
    hint = _z_index("#hint")
    assert hint is not None, "#hint 没有 z-index,会被 #media 盖住"
    assert hint > max(_z_index("#media"), _z_index("#scrim"), _z_index("#flash"))

"""手机原图查看器双指捏合缩放（用户 2026-12-20）。

Element Plus image-viewer 只有滚轮缩放 + 单指拖动，没有双指捏合；
用全局 handler 读取 touh 距离比例并写 props.scale 驱动它自己的 transform.scale。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FE = ROOT / "frontend" / "src"


def _read(rel: str) -> str:
    return (FE / rel).read_text(encoding="utf-8")


def test_pinch_handler_is_installed_in_both_entrypoints_and_uses_viewer_scale_prop():
    src = _read("utils/imageViewerPinch.js")
    assert "touchstart" in src and "touchmove" in src
    assert "event.touches.length < 2" in src
    assert "inst.props.scale = value" in src
    assert "scaleFromImage" in src
    assert "touchDistance" in src
    assert "stopImmediatePropagation" in src
    assert "preventDefault" in src

    for rel in ("main.js", "admin/main.js"):
        entry = _read(rel)
        assert "installViewerPinchZoom" in entry, rel
        assert "installViewerPinchZoom()" in entry, rel


def test_viewer_touch_action_blocks_browser_pinch_scroll():
    css = _read("styles/global.css")
    assert ".el-image-viewer__wrapper," in css
    assert ".el-image-viewer__img {" in css
    assert "touch-action: none;" in css

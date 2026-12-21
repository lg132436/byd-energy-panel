"""弹窗标题提醒 + 长图转圈位置（2026-12-10 用户要求）。

用户原话：
    「编辑充电记录弹窗 已选择新图片：点「保存」后才上传并替换关联。⚠ 旧图....
      这个显示不全，把这个提示移动到 el-dialog__title 编辑充电记录 后面显示」

    「上面改的 识别中 转圈的图标调整一下，如果图片高度超过1000
      就让转圈在图片500高度显示。」

## 改动 ①：换图提醒搬到弹窗标题后面

原来那条 130+ 字的警告塞在图片框标题栏（420px 宽）里：

    原始图片 Screenshot_...jpg        [更换图片] [解除关联]
    已选择新图片：点「保存」后才上传并替换关联。⚠ 旧图…   ← 被截断

它讲的是「旧图会不会残留 + 正确操作顺序」，**恰恰不能省**。

现在改用 `el-dialog` 的 `#header` 插槽，把提醒挂在标题后面：
  · 宽度是整个弹窗（92%）
  · 允许换行（`white-space: normal`）
  · 只在 **warn / err** 级别时显示

## 改动 ②：长图转圈固定 500px

默认遮罩用 `justify-content:center` 落在容器中点。
长截图（> 1000px）时中点可能滚出可视区 → 看不到转圈。

改成：量图片 `naturalHeight`，> 1000 时给遮罩加 `.is-tall`，
转圈固定在距顶部 500px。

⚠ 为什么用 `naturalHeight` 而不是容器高度：
  图片按 `object-fit:contain` 缩放，容器高跟屏幕有关。
  同一张图在不同电脑上容器高不同 —— 用容器判定会导致行为不稳定。
  图片固有高度才是「这张图本身长不长」的稳定判据。
"""

from __future__ import annotations

import re
from pathlib import Path

DIALOG = (
    Path(__file__).resolve().parents[2]
    / "frontend" / "src" / "components" / "EditDialog.vue"
)


def _src() -> str:
    assert DIALOG.is_file(), f"找不到 {DIALOG}"
    return DIALOG.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 改动 ①：标题提醒
# ---------------------------------------------------------------------------


def test_dialog_uses_header_slot():
    """★ 必须用 #header 插槽才能把提醒放到标题后面。"""
    src = _src()
    assert "<template #header" in src or "<template v-slot:header" in src, (
        "el-dialog 应使用 #header 插槽自定义标题"
    )


def test_header_has_hint_element():
    """★ 标题后面要有提醒元素。"""
    src = _src()
    assert "er-dialog-hint" in src, "缺少标题后的提醒元素"
    assert "headerHint" in src, "缺少 headerHint 计算属性"


def test_header_hint_only_warn_and_err():
    """★ 只有 warn / err 级别才搬到标题。

    ok 级别的轻提示（「已关联图片」）留在图片区 ——
    搬上去会喧宾夺主，而且它们本来就短。
    """
    src = _src()
    m = re.search(r"const headerHint = computed\(\(\) => \{(.*?)\}\);", src, re.S)
    assert m, "找不到 headerHint 定义"
    body = m.group(1)
    assert '"warn"' in body and '"err"' in body, (
        "headerHint 应只对 warn / err 返回内容"
    )
    assert '"ok"' not in body, "headerHint 不该包含 ok 级别"


def test_header_hint_allows_wrapping():
    """★ 提醒文案必须允许换行（不能 ellipsis 截断）。

    它是一条说明书，截断会让用户看不懂操作顺序。
    """
    src = _src()
    m = re.search(r"\.er-dialog-hint-t\s*\{(.*?)\}", src, re.S)
    assert m, "找不到 .er-dialog-hint-t 样式"
    css = m.group(1)
    assert "white-space: normal" in css, (
        "提醒文案应允许换行（white-space: normal）"
    )
    assert "ellipsis" not in css, "不该用省略号截断 —— 用户要看完整说明"


def test_old_image_warning_text_still_exists():
    """原警告文案本身要保留（只是换了位置，内容没删）。"""
    src = _src()
    for kw in ("旧图片不会自动删除", "孤立图片", "先点垃圾桶清空旧图"):
        assert kw in src, f"警告文案缺少关键内容：{kw}"


# ---------------------------------------------------------------------------
# 改动 ②：长图转圈位置
# ---------------------------------------------------------------------------


def test_img_measures_natural_height():
    """★ 图片必须量 `naturalHeight`（不是 clientHeight）。"""
    src = _src()
    assert "naturalHeight" in src, (
        "应量 naturalHeight —— clientHeight 受容器约束，测不出「图很长」"
    )
    assert "@load" in src, "img 应有 @load 事件触发测量"


def test_tall_threshold_is_1000():
    """★ 阈值是 1000（用户明确要求）。"""
    src = _src()
    m = re.search(r"imageTall\.value\s*=\s*h\s*>\s*(\d+)", src)
    assert m, "找不到 imageTall 的判定语句"
    assert m.group(1) == "1000", f"阈值应为 1000，实际 {m.group(1)}"


def test_tall_class_applied_to_overlay():
    """★ 长图时遮罩要加上 `is-tall`。"""
    src = _src()
    assert "'is-tall'" in src or '"is-tall"' in src, "缺少 is-tall 类绑定"
    # 确认绑在遮罩上
    m = re.search(r'<div[^>]*v-if="ocrRunning"[^>]*er-img-loading[^>]*>', src, re.S)
    assert m, "找不到遮罩元素"
    assert "is-tall" in m.group(0), "is-tall 应绑在遮罩上"


def test_tall_offsets_to_500():
    """★ `.is-tall` 要把转圈推到 500px 高度。"""
    src = _src()
    m = re.search(r"\.er-img-loading\.is-tall\s*\{(.*?)\}", src, re.S)
    assert m, "找不到 .er-img-loading.is-tall 样式"
    css = m.group(1)
    assert "500px" in css, "应对齐 500px"
    assert "justify-content: flex-start" in css, (
        "必须 flex-start —— 否则 padding-top 会被 center 抵消"
    )


def test_tall_has_container_height_fallback():
    """★ 矮容器兜底：不能死用 500px 把转圈顶出可见区。"""
    src = _src()
    m = re.search(r"\.er-img-loading\.is-tall\s*\{(.*?)\}", src, re.S)
    css = m.group(1)
    assert "min(" in css and "max(" in css, (
        "padding-top 应做 clamp（max(min(500px, 60%), 80px)），"
        "否则小窗口下转圈会溢出"
    )


def test_height_reset_on_image_change():
    """★ 换图 / 清空时必须重置高度判定，否则短图会继承长图的偏移。"""
    src = _src()
    assert "resetImageHeight" in src, "缺少 resetImageHeight"
    # clearImage 里要调
    m = re.search(r"function clearImage\(\)\s*\{(.*?)\n\}", src, re.S)
    assert m, "找不到 clearImage"
    assert "resetImageHeight" in m.group(1), "clearImage 应重置高度判定"


def test_short_image_keeps_centered():
    """短图（≤1000）不该带 is-tall —— 保持默认居中。"""
    src = _src()
    # 默认 .er-img-loading 仍是 center
    m = re.search(r"\.er-img-loading\s*\{(.*?)\}", src, re.S)
    assert m, "找不到 .er-img-loading"
    assert "justify-content: center" in m.group(1), (
        "默认（短图）应保持垂直居中"
    )

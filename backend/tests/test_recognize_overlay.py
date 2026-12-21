"""识别中提示要「不可能看不见」（2026-12-10 用户报）。

用户原话：
    「编辑充电记录 拖入图片后 识别中 的提示在图片最底部，看不见 有什么好方法？」

根因
====
`ocrMessage = "识别中…"` 渲染在图片框**外面、下面**的 `.er-ocr-msg`：

    <div class="ot-box-b ot-img-area"></div>     ← 图片框，flex:1 撑满
    <div v-if="ocrMessage" class="er-ocr-msg">   ← 状态条在它下面

弹窗高度固定 84vh、图片区 flex:1，图片占满后那条状态就被挤出可视区。

修复
====
改成**盖在图片上的遮罩**（`.er-img-loading`）：
  · `position:absolute; inset:0` → 铺满图片区，只要看图就看到
  · 转圈 + 文案居中
  · `pointer-events:all` → 识别中拖不进新图（避免状态错乱）
  · `v-if="ocrRunning"` → 结束自动消失

⚠ 插入时踩过一个模板结构坑（本文件重点）
=========================================
第一版把遮罩插在 `<img v-if>` 和 `<div v-else>` **中间**，把 v-if/v-else 链断开了：

    <img v-if="imagePreview" ...>
    <div v-if="ocrRunning" class="er-img-loading">...</div>   ← 插这里
    <div v-else class="ot-drop">...</div>   ← 现在对应 ocrRunning，不是 imagePreview

后果：**有图片但不在识别中时，`ot-drop`（「拖入或点击选择图片」）压在图片上**。

正确顺序是：img(v-if) → ot-drop(v-else) → 遮罩(独立的 v-if)。
下面 test_v_if_else_chain_intact 盯住这一点。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

DIALOG = (
    Path(__file__).resolve().parents[2]
    / "frontend" / "src" / "components" / "EditDialog.vue"
)


def _src() -> str:
    assert DIALOG.is_file(), f"找不到 {DIALOG}"
    return DIALOG.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 1. 遮罩必须存在，且绑定在 ocrRunning 上
# ---------------------------------------------------------------------------


def test_overlay_exists():
    """★ 必须有识别中遮罩这个元素。"""
    src = _src()
    assert "er-img-loading" in src, (
        "缺少识别中遮罩 —— 提示会回到「图片下方看不见」的状态"
    )


def test_overlay_bound_to_ocr_running():
    """★ 遮罩必须由 `ocrRunning` 控制（识别完自动消失）。"""
    src = _src()
    m = re.search(r'<div\s+v-if="(\w+)"\s+class="er-img-loading"', src)
    assert m, "遮罩的 v-if 条件写法变了"
    assert m.group(1) == "ocrRunning", (
        f"遮罩应绑定 ocrRunning，实际 {m.group(1)!r}"
    )


def test_overlay_uses_absolute_full_inset():
    """★ 必须铺满图片区（absolute + inset:0），不能是普通块。

    普通块会被挤到下面 —— 那正是原来的问题。
    """
    src = _src()
    m = re.search(r"\.er-img-loading\s*\{(.*?)\}", src, re.S)
    assert m, "找不到 .er-img-loading 样式"
    css = m.group(1)
    assert "position: absolute" in css, "遮罩必须 absolute 定位"
    assert "inset: 0" in css or "inset:0" in css, (
        "遮罩必须铺满图片区（inset:0）"
    )


def test_overlay_blocks_pointer():
    """★ 遮罩必须吃掉鼠标事件，防止识别中拖入新图。"""
    src = _src()
    m = re.search(r"\.er-img-loading\s*\{(.*?)\}", src, re.S)
    css = m.group(1)
    assert "pointer-events" in css, (
        "遮罩应设 pointer-events:all，否则识别中还能往图片上拖新图"
    )


def test_overlay_above_action_buttons():
    """遮罩 z-index 要高于右上角按钮组（3），否则按钮会浮在遮罩上。"""
    src = _src()
    m = re.search(r"\.er-img-loading\s*\{(.*?)\}", src, re.S)
    css = m.group(1)
    z = re.search(r"z-index:\s*(\d+)", css)
    assert z, "遮罩应显式设 z-index"
    assert int(z.group(1)) > 3, (
        f"遮罩 z-index={z.group(1)} 应大于按钮组的 3"
    )


# ---------------------------------------------------------------------------
# 2. 不许破坏 v-if / v-else 配对（踩过的坑）
# ---------------------------------------------------------------------------


def test_v_if_else_chain_intact():
    """★ `img(v-if)` 和 `ot-drop(v-else)` 必须**紧邻**，中间不能插别的元素。

    第一版把遮罩插在中间，导致：
      「有图片但不在识别中」时，ot-drop 会压在图片上。
    """
    src = _src()
    # 取出图片区那一段（从 ot-img-area 到它的闭合）
    start = src.find('class="ot-box-b ot-img-area er-imgarea"')
    assert start > 0, "找不到图片区容器"
    seg = src[start:start + 3000]

    # 找 img 和 ot-drop 的位置
    img_pos = seg.find('class="ot-img"')
    drop_pos = seg.find('class="ot-drop"')
    overlay_pos = seg.find('class="er-img-loading"')

    assert img_pos > 0, "找不到 <img class='ot-img'>"
    assert drop_pos > 0, "找不到 .ot-drop"
    assert overlay_pos > 0, "找不到遮罩"

    # ot-drop 必须紧跟 img（v-else），遮罩在最后
    assert img_pos < drop_pos, "img 应在 ot-drop 之前"
    assert drop_pos < overlay_pos, (
        "遮罩必须在 ot-drop **之后**！\n"
        "  插在 img 和 ot-drop 中间会断开 v-if/v-else 链，\n"
        "  导致「有图但没在识别」时 ot-drop 压在图片上。\n"
        f"  实测位置：img={img_pos} drop={drop_pos} overlay={overlay_pos}"
    )


def test_img_and_drop_are_adjacent():
    """`img` 的结束到 `ot-drop` 的开头之间，只允许空白。

    ⚠ 断点要取 `<div v-else class="ot-drop"` 的**起点**，
      不能取 `class="ot-drop"` 的位置 —— 后者会把 `v-else` 本身
      算进"中间内容"，误判成违规（第一版测试就错在这里）。
    """
    src = _src()
    start = src.find('class="ot-box-b ot-img-area er-imgarea"')
    seg = src[start:start + 3200]

    img_end = seg.find("/>", seg.find('class="ot-img"')) + 2
    # 从 `<div` 开始找第二个 div（ot-drop 的那个）
    m = re.search(r'<div\s+v-else\s+class="ot-drop"', seg)
    assert m, "找不到 <div v-else class=\"ot-drop\">"
    drop_start = m.start()

    middle = seg[img_end:drop_start]
    stripped = re.sub(r"<!--.*?-->", "", middle, flags=re.S)
    stripped = re.sub(r"\s+", "", stripped)
    assert stripped == "", (
        f"img 和 ot-drop 之间夹了内容：{stripped[:120]!r}\n"
        f"这会断开 v-if/v-else 链"
    )


# ---------------------------------------------------------------------------
# 3. 旧的「图片下方状态条」不该再承载识别中
# ---------------------------------------------------------------------------


def test_ocr_message_not_used_for_recognizing_text():
    """★ 不许再把「识别中…」写进下方状态条。

    那正是用户看不到的东西。
    """
    src = _src()
    # ⚠ 必须先把 HTML 注释块整段挖掉：
    #   遮罩那段注释里写了「原来 ocrMessage = "识别中…" 显示在下方」这句说明，
    #   它的中间行不以 `*` 或 `<!--` 开头，逐行判行首会误判成违规（踩过）。
    no_comment = re.sub(r"<!--.*?-->", "", src, flags=re.S)
    live = [
        ln for ln in no_comment.splitlines()
        if "识别中" in ln and "ocrMessage" in ln
        and not ln.strip().startswith(("//", "*", "·"))
    ]
    assert not live, (
        f"「识别中…」仍写进 ocrMessage（下方看不到）：{live}"
    )


def test_overlay_text_present():
    """遮罩上要有明确文案，不能只有转圈。"""
    src = _src()
    assert "er-img-loading-text" in src, "遮罩应有文字说明"
    m = re.search(r'class="er-img-loading-text">([^<]+)<', src)
    assert m, "找不到遮罩文案"
    assert "识别" in m.group(1), f"文案应说明在识别，实际 {m.group(1)!r}"

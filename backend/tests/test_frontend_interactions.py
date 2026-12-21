"""前端交互约束：图片查看器滚轮范围 + 试跑区图片框（2026-11-28）。

用户提了三条：

    1. 「图片弹窗打开后改为 鼠标滚轮只在图片范围内滚动才缩放」
    2. 「垃圾桶放在右上角」
    3. 文件名：「类似于不可编辑文本框」+ 双击全选复制

这些是纯前端行为，Python 测试只能做**静态检查**（文件内容断言）——
但它能挡住「以后有人把守卫删了 / 把换行加回来」这类回归，
成本低、覆盖明确。真正的交互效果靠人眼验收。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

FRONT = Path(__file__).resolve().parents[2] / "frontend" / "src"


def _read(*parts: str) -> str:
    p = FRONT.joinpath(*parts)
    if not p.is_file():
        pytest.skip(f"前端文件不在预期位置：{p}")
    return p.read_text(encoding="utf-8", errors="ignore")


def _name_style_block() -> str:
    """取出 `.try-media-name { ... }` 的样式体。"""
    css = _read("admin", "views", "AdminAi.vue")
    m = re.search(r"\.try-media-name\s*\{(.*?)\}", css, re.S)
    assert m, "找不到 .try-media-name 样式"
    return m.group(1)


def _name_input_tag() -> str:
    """取出文件名那个 `<input ... class="try-media-name" ... />` 标签。"""
    vue = _read("admin", "views", "AdminAi.vue")
    m = re.search(
        r"<input[\s\S]{0,600}?class=\"try-media-name\"[\s\S]{0,300}?/>", vue
    )
    assert m, "找不到 class=try-media-name 的 <input> 标签"
    return m.group(0)


# ---------------------------------------------------------------------------
# 1. 滚轮只在图片范围内缩放
# ---------------------------------------------------------------------------


def test_wheel_guard_module_exists():
    """必须存在滚轮守卫模块。"""
    code = _read("utils", "imageViewerWheel.js")
    assert "installViewerWheelGuard" in code


def test_wheel_guard_uses_capture_phase():
    """必须在**捕获阶段**拦截。

    为什么这一点是关键：
      Element Plus 把 wheel 监听绑在 wrapper 上（冒泡阶段）。
      只有捕获阶段的监听比它更早执行，才能在它之前拦下来。
      用冒泡阶段是拦不住的 —— 那是常见错误。
    """
    code = _read("utils", "imageViewerWheel.js")
    assert "capture: true" in code, (
        "必须用 capture: true 在捕获阶段拦截，"
        "否则组件的冒泡监听先执行，拦不住"
    )
    assert "stopPropagation" in code, "要靠 stopPropagation 阻止事件传给组件"


def test_wheel_guard_targets_only_the_image():
    """判断必须基于 `el-image-viewer__img`（图片元素），不是整个 wrapper。"""
    code = _read("utils", "imageViewerWheel.js")
    assert ".el-image-viewer__img" in code, "要判断鼠标是否落在图片上"
    # wrapper 只用来「确认弹窗是否打开」，不能作为「允许缩放」的判据
    assert "VIEWER_WRAPPER" in code


def test_wheel_guard_installed_in_admin_entry():
    """守卫必须在后台入口安装，否则 5 个页面的查看器都不生效。"""
    code = _read("admin", "main.js")
    assert "installViewerWheelGuard" in code, "main.js 里要调用安装函数"
    assert re.search(r"^\s*installViewerWheelGuard\(\)", code, re.M), (
        "要有 `installViewerWheelGuard();` 的调用语句"
    )


def test_wheel_guard_does_not_break_page_scroll():
    """守卫不能 `preventDefault` —— 否则页面正常滚动会被卡住。"""
    code = _read("utils", "imageViewerWheel.js")
    body = "\n".join(
        line for line in code.splitlines()
        if not line.strip().startswith("*")
        and not line.strip().startswith("//")
    )
    assert "event.preventDefault()" not in body, (
        "不要 preventDefault —— 遮罩没滚动条，这只会误伤页面滚动"
    )


# ---------------------------------------------------------------------------
# 2. 垃圾桶在右上角
# ---------------------------------------------------------------------------


def test_delete_button_at_top_right():
    """`.ot-img-del` 必须定位在右上角。"""
    css = _read("admin", "views", "AdminAi.vue")
    m = re.search(r"\.ot-img-del\s*\{(.*?)\}", css, re.S)
    assert m, "找不到 .ot-img-del 样式"
    block = m.group(1)
    assert "top:" in block, "要定位到顶部（用户要求右上角）"
    assert "bottom:" not in block, (
        "不能同时有 bottom —— 用户 2026-11-28 要求从右下角改到右上角"
    )
    assert "right:" in block


def test_delete_button_uses_delete_icon():
    """删除按钮用 Delete 图标。"""
    vue = _read("admin", "views", "AdminAi.vue")
    assert "Delete" in vue
    assert re.search(r'class="ot-img-del"', vue), "按钮要有 ot-img-del 类"


# ---------------------------------------------------------------------------
# 3. 文件名 = 只读文本框（单行、不换行、超出裁剪、双击全选）
# ---------------------------------------------------------------------------


def test_filename_is_readonly_input():
    """文件名要用**只读 input**（用户：「类似于不可编辑文本框」）。"""
    frag = _name_input_tag()
    assert "readonly" in frag, "必须是只读，不能让人误编辑"
    assert ":value=" in frag, "input 用 :value 传文件名，不是插值文本"


def test_filename_does_not_wrap():
    """文件名不换行。"""
    block = _name_style_block()
    assert "white-space: nowrap" in block or "white-space:nowrap" in block, (
        "必须单行不换行"
    )
    assert "white-space: normal" not in block, "不要允许换行"
    assert "word-break: break-all" not in block, "不需要断行"


def test_filename_hides_overflow_without_scrollbar():
    """超出部分裁掉即可，不要滚动条、不要省略号。"""
    block = _name_style_block()
    assert "overflow: hidden" in block or "overflow:hidden" in block, (
        "超出要裁掉（用户说「不用全部显示」）"
    )
    assert "text-overflow: clip" in block or "text-overflow:clip" in block, (
        "直接截断，不要省略号"
    )
    assert "scrollbar" not in block, "不要滚动条"


def test_filename_looks_like_plain_text():
    """外观要像纯文本，不能一眼看出是输入框。"""
    block = _name_style_block()
    assert "border: none" in block or "border:none" in block, "不要输入框边框"
    assert "background: transparent" in block or "background:transparent" in block
    assert "outline: none" in block or "outline:none" in block, "不要 focus 轮廓"


def test_filename_dblclick_selects_all():
    """双击文件名要能全选。"""
    frag = _name_input_tag()
    assert "@dblclick" in frag, "双击事件要绑在文件名元素上"

    vue = _read("admin", "views", "AdminAi.vue")
    assert "selectFileName" in vue
    assert ".select()" in vue, "要调用 input 的 select() 全选"


def test_file_size_still_present():
    """用户明确要求「保留 try-media-size」。"""
    vue = _read("admin", "views", "AdminAi.vue")
    assert "try-media-size" in vue, "文件大小标签要保留"
    assert re.search(r'class="try-media-size"', vue), (
        "模板里要仍然渲染大小标签"
    )


def test_filename_has_full_text_title():
    """文件名要带 title 属性，悬停能看到全名（裁剪之外的兜底）。"""
    frag = _name_input_tag()
    assert ":title=" in frag, "要有 title 显示全名"

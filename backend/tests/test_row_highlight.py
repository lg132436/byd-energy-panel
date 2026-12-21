"""表格行高亮强化（2026-12-11 用户要求）。

用户原话：
    「把前后台所有表格 鼠标悬停和点击高亮做的明显一些。比现在点击高亮更突出」

## 改前的问题

只靠背景色，且色差极小：

| 状态 | 浅色主题 | 与白底 (#ffffff) 的差 |
|---|---|---|
| 悬停 | `#f1f5f9` | 几乎看不出 |
| 选中 | `#dbeafe` | 只有几个百分点 |

而这个项目**每行都带彩色标签**（绿/橙/红/蓝），只改底色的高亮会被
彩色噪声淹没 —— 用户看不出哪行被选中了。

## 改后的四重强化

**悬停**（轻提示）
  · 底色加深
  · 文字色提亮
  · 底部一条细线

**选中**（明确标记）
  · 底色更深（与悬停形成明显阶梯）
  · **左侧 3px 竖条** —— 一眼能认出的形状信号
  · **字体加粗** —— 不依赖颜色也能分辨
  · **上下两条强调线** —— 整行被"标出来"

⚠ 为什么不给每个 td 都画框（第一版的错误）：
  `box-shadow: inset 0 0 0 1px` 加到每个 td 上，
  看起来像"一排独立小框"，反而失去"一整行"的语义。
  改成只画上下两条 + 左侧竖条，视觉上是"一条被标出的行"。

## 覆盖范围

`.table-scroll`（前台原生 table）+ `.el-table__body`（后台 Element Plus），
两个选择器并存 —— 因为前台有 5 张原生 table、后台有 8 个 el-table，
必须都覆盖到才叫"前后台所有表格"。
"""

from __future__ import annotations

import re
from pathlib import Path

CSS = (
    Path(__file__).resolve().parents[2]
    / "frontend" / "src" / "styles" / "global.css"
)

JS = (
    Path(__file__).resolve().parents[2]
    / "frontend" / "src" / "utils" / "rowHighlight.js"
)


def _css() -> str:
    assert CSS.is_file(), f"找不到 {CSS}"
    return CSS.read_text(encoding="utf-8")


def _rule(pattern: str, css: str) -> str:
    """取出匹配的 CSS 规则体。"""
    m = re.search(pattern, css, re.S)
    assert m, f"找不到规则：{pattern}"
    return m.group(0)


# ---------------------------------------------------------------------------
# 1. 变量：悬停与选中要有明显阶梯
# ---------------------------------------------------------------------------


def test_active_and_hover_vars_differ():
    """★ 选中底色必须与悬停底色**明显不同**（不能都是浅灰）。"""
    css = _css()
    dark_active = re.search(r"--row-active-bg:\s*(#[0-9a-fA-F]{6})", css)
    dark_hover = re.search(r"--row-hover-bg:\s*(#[0-9a-fA-F]{6})", css)
    assert dark_active and dark_hover

    def lum(hexstr: str) -> float:
        h = hexstr.lstrip("#")
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        return 0.299 * r + 0.587 * g + 0.114 * b

    # 取深色主题那组（第一处）
    a = lum(dark_active.group(1))
    h = lum(dark_hover.group(1))
    assert abs(a - h) >= 6, (
        f"选中({dark_active.group(1)}) 与悬停({dark_hover.group(1)}) 亮度差 {abs(a-h):.1f}，"
        f"太小了（<6），用户分不出"
    )


def test_active_bar_var_exists():
    """★ 必须有左侧竖条的颜色变量。"""
    css = _css()
    assert "--row-active-bar" in css, "缺少 --row-active-bar（左侧竖条颜色）"


def test_active_text_var_exists():
    """★ 选中行的文字色变量。"""
    css = _css()
    assert "--row-active-text" in css, "缺少 --row-active-text"


# ---------------------------------------------------------------------------
# 2. 选中行：四重强化
# ---------------------------------------------------------------------------


def test_active_row_has_left_bar():
    """★ 选中行的**第一个单元格**要有 3px 左侧竖条。

    ⚠ 只给第一个格子加：若给每个 td 都加，每格都会有一条竖线，
      看起来像竖条纹而不是"行首标记"。
    """
    css = _css()
    rule = _rule(
        r"\.el-table \.el-table__body tr\.row-active > td\.el-table__cell:first-child\s*\{(.*?)\}",
        css,
    )
    assert "inset 3px 0 0 0 var(--row-active-bar)" in rule, (
        "选中行首格缺 3px 左侧竖条"
    )


def test_active_row_not_bold():
    """★ 选中行**不许加粗**（用户 2026-12-11 要求）。

    用户原话：「点一下 后不要加粗」。

    为什么不加粗更好：
      加粗会让整行字的宽度变化，列里的数字/日期看起来会"跳"一下，
      尤其金额列右对齐时很明显。强调改由「底深 + 竖条 + 上下线」承担。
    """
    css = _css()
    rule = _rule(
        r"\.el-table \.el-table__body tr\.row-active > td\.el-table__cell\s*\{(.*?)\}",
        css,
    )
    assert "font-weight" not in rule, (
        f"选中行不该有 font-weight（用户要求不加粗），实际规则：{rule}"
    )


def test_no_font_weight_in_any_active_rule():
    """★ 所有 row-active 规则里都不许出现 font-weight。

    ⚠ 必须先把 CSS 注释挖掉：
      这次的注释里写了「为什么不加粗」的说明，
      直接正则扫描会把说明文字也当成违规（踩过）。
    """
    css = re.sub(r"/\*.*?\*/", "", _css(), flags=re.S)
    bad = []
    for m in re.finditer(r"([^\{\}]*row-active[^\{\}]*)\{([^\}]*)\}", css):
        if "font-weight" in m.group(2):
            bad.append(m.group(1).strip()[:60])
    assert not bad, f"这些 row-active 规则仍有 font-weight：{bad}"


def test_active_row_has_top_bottom_lines():
    """★ 选中的整行要有上下两条强调线（不是每格画框）。"""
    css = _css()
    rule = _rule(
        r"\.el-table \.el-table__body tr\.row-active > td\.el-table__cell\s*\{(.*?)\}",
        css,
    )
    # ⚠ 2026-12-11（用户）：「选中线太粗，我要和悬停一样粘细」
    #   → 上下线从 2px 改为 **1px**（与悬停的底部细线同粗）。
    assert "inset 0 1px 0 0 var(--row-active-bar)" in rule, "缺上边线（1px）"
    assert "inset 0 -1px 0 0 var(--row-active-bar)" in rule, "缺下边线（1px）"


def test_active_row_not_per_cell_box():
    """★★ 不许给每个 td 画完整的 1px 框（第一版的错误）。

    `inset 0 0 0 1px` 会让每格看起来像独立小框，
    视觉上变成"一排框子"而不是"一条被标出的行"。
    """
    css = _css()
    rule = _rule(
        r"\.el-table \.el-table__body tr\.row-active > td\.el-table__cell\s*\{(.*?)\}",
        css,
    )
    assert "inset 0 0 0 1px var(--row-active-glow)" not in rule, (
        "选中行不许用 inset 0 0 0 1px 画完整框（会变成一排小框）"
    )


def test_active_beats_hover():
    """★ 鼠标移到**已选中**的行上时，不能被 hover 覆盖回淡色。"""
    css = _css()
    assert re.search(
        r"\.el-table \.el-table__body tr\.row-active:hover > td\.el-table__cell\s*\{",
        css,
    ), "缺少 row-active:hover 规则 —— 鼠标移上去高亮会消失"


# ---------------------------------------------------------------------------
# 3. 悬停：也要能看出来
# ---------------------------------------------------------------------------


def test_hover_has_bottom_line():
    """★ 悬停要有形状信号（底部细线），不能只改底色。"""
    css = _css()
    m = re.search(
        r"\.el-table \.el-table__body tr:not\(\.row-active\):hover > td\.el-table__cell\s*\{(.*?)\}",
        css,
        re.S,
    )
    assert m, "找不到悬停规则"
    body = m.group(1)
    assert "box-shadow" in body, "悬停应加形状信号（底部细线）"
    assert "color:" in body, "悬停应提亮文字"


def test_hover_excludes_active():
    """悬停规则必须排除已选中行（`:not(.row-active)`）。"""
    css = _css()
    assert "tr:not(.row-active):hover" in css


# ---------------------------------------------------------------------------
# 4. 前后台都覆盖
# ---------------------------------------------------------------------------


def test_covers_both_table_families():
    """★ 必须同时覆盖 `.table-scroll`（前台）和 `.el-table`（后台）。"""
    css = _css()
    # 选中行规则里两种选择器都要出现
    assert re.search(r"\.table-scroll[^\{]*tr\.row-active", css), (
        "前台 .table-scroll 表格没覆盖"
    )
    assert re.search(r"\.el-table[^\{]*tr\.row-active", css), (
        "后台 .el-table 表格没覆盖"
    )


def test_js_highlight_still_installed():
    """JS 那侧的事件委托不能被删（否则样式再好在也没人加 class）。"""
    src = JS.read_text(encoding="utf-8")
    assert "ROW_ACTIVE_CLASS" in src
    assert "installRowHighlight" in src
    assert 'addEventListener("click"' in src


# ---------------------------------------------------------------------------
# 5. 两套主题都要定义
# ---------------------------------------------------------------------------


def test_both_themes_have_vars():
    """★ 深色与浅色主题都要有这组变量，否则切主题后高亮丢失。"""
    css = _css()
    for var in (
        "--row-active-bg",
        "--row-hover-bg",
        "--row-active-bar",
        "--row-active-text",
    ):
        n = css.count(var + ":")
        assert n >= 2, (
            f"{var} 只定义了 {n} 处，应有 2 处（深色 + 浅色主题）"
        )

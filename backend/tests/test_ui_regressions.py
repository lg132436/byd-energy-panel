"""UI / 界面回归测试（2026-12-11 合并）。

本文件由以下三个文件合并而来（原文件已删，备份在
`_pgr/_deploy/before-test-cleanup/`）：

    test_ui_fixes_20261211.py   14 个用例
    test_ui_fixes_round2.py     16 个用例
    test_ui_fixes_round3.py     48 个用例

为什么合并：
  三份文件都是「某一轮界面修复」的回归测试，命名按日期/轮次切分，
  但**功能上是同一类**（都是前端模板/CSS/交互断言）。
  散在三个文件里既难查又难维护。

⚠ 本文件只做**静态断言**（读源码文本），不启动浏览器。
  真正的交互行为（拖拽、点击）用 Chrome headless 单独验证。

组织方式（按功能分组，不再按日期）：
  1. 表格行高亮
  2. 列选择 / 列拖拽
  3. 编辑弹窗提示与引擎标识
  4. 实付 / 时长 / 日期推断
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

FE = Path(__file__).resolve().parents[2] / "frontend" / "src"
BE = Path(__file__).resolve().parents[2] / "backend" / "app"


def _read(rel: str) -> str:
    """读前端源码文件（相对 frontend/src）。"""
    p = FE / rel
    assert p.is_file(), f"找不到 {p}"
    return p.read_text(encoding="utf-8")


def _fe(rel: str) -> str:
    """`_read` 的别名（原 round3 用的名字）。"""
    return _read(rel)


def _be(rel: str) -> str:
    """读后端源码文件（相对 backend/app）。"""
    p = BE / rel
    assert p.is_file(), f"找不到 {p}"
    return p.read_text(encoding="utf-8")



# ======================================================================
# 来源：ui_fixes_20261211
# ======================================================================

"""2026-12-11 四项界面修正。

用户原话：
    1.「还是粗没有和未选中行一致。」
    2.「表格表头右键 只留ID 按钮改为 只留关键。显示 ID 日期 订单总额 实付金额
       充电电量（度）充电时长」
    3.「系统设置 watch-label 充电订单 APP月报告 加油机照片 右边加一个使用引擎标识。」
    4.「加油机照片 识别引擎 未安装 · 当前用通用引擎。这里是不是写错了，
       我记得2.0取消掉了通用引擎,未安装引擎一律进 OCR 异常管理 经过 处理按钮
       手动添加入库？你确认一下」

---

## 1. 「还是粗」的真实原因

**不是 font-weight，是文字颜色。**

确认过：所有 `row-active` 规则里已经没有 `font-weight`（前后台都没有）。
但 `--row-active-text` 用的是**比普通行更深的颜色**：

    普通行 --text:            #1c2733
    选中行 --row-active-text: #0b2540   ← 更深

深色字在浅底上**视觉上会显得更粗**（对比度变高的常见错觉），
尤其数字列（tabular-nums）更明显。用户因此反复说"还是粗"。

修法：`--row-active-text` **与 `--text` 完全一致**，强调只靠底色 + 形状。

## 2. 「只留 ID」→「只留关键」

原来把所有非锁定列都藏起来，只剩 ID —— 信息量太少，
一排 ID 看不出记录是什么。

改成保留业务上真正需要的 6 类：
    ID / 日期 / 订单总额 / 实付金额 / 充电电量 / 充电时长

⚠ 用 **prop 名**匹配而不是 label：label 随页面变
  （「订单总额」/「金额」），prop 是稳定的字段名。
⚠ 三种业务字段名不同，清单里有兼容项：
  charge_date/fuel_date/date、total_amount/amount、energy_kwh/volume_liters。

## 3. watch-label 右侧加使用引擎标识

充电/月报用 RapidOCR（镜像自带），加油机照片必须用 PaddleOCR（需下载）。
不标出来，用户看不出为什么加油目录不工作。

## 4. 「当前用通用引擎」是错误文案（用户记忆正确）

代码事实（`watch_service.py:1138-1143`）：

    「不能走完整 OCR 流程：RapidOCR 读七段数码管准确率太低
      （实测金额 2/7、油量 1/7）……
      所以这里只做「登记 + 通知」，不解析。」

所以加油照片**压根不会跑 OCR**，只会逐张登记进「OCR 异常管理」
等人工在 review-dialog 填写。原文案"当前用通用引擎"暗示它在被识别，是误导。

⚠ 注意：「2.0 取消掉通用引擎」这个记忆**不准确**：
  RapidOCR 仍是通用引擎且在正常工作（`/api/ocr/engine` → available: true），
  充电和月报都靠它。取消的是「拿通用引擎去识别加油机照片」这件事。
"""



FE = Path(__file__).resolve().parents[2] / "frontend" / "src"


def test_active_text_color_equals_normal_text():
    """★★ 选中行文字色必须与普通行**完全相同**。

    这是「还是粗」的真正原因：深色字在浅底上视觉上更粗。
    """
    css = _read("styles/global.css")
    no_cmt = re.sub(r"/\*.*?\*/", "", css, flags=re.S)

    # 收集 --text 与 --row-active-text 的值（按出现顺序配对：深色主题在前，浅色在后）
    #
    # ⚠ 用 `(?<![\w-])` 前瞻断言：
    #   不加的话 `--text:` 会命中 Element Plus 自带的
    #   `--el-text-color-primary:` 之类（它们同样含 "--text"字符串），
    #   导致收集到错的值、误报「不一致」。
    texts = re.findall(r"(?<![\w-])--text:\s*(#[0-9a-fA-F]{3,8})\s*;", no_cmt)
    actives = re.findall(r"(?<![\w-])--row-active-text:\s*(#[0-9a-fA-F]{3,8})\s*;", no_cmt)

    assert len(texts) >= 2, f"--text 应定义 2 处（深浅主题），实际 {len(texts)}"
    assert len(actives) >= 2, (
        f"--row-active-text 应定义 2 处，实际 {len(actives)}"
    )

    for i, (t, a) in enumerate(zip(texts[:2], actives[:2])):
        assert t.strip() == a.strip(), (
            f"第 {i+1} 套主题：选中行文字色 {a!r} 与普通行 {t!r} 不一致 —— "
            f"这会让字看起来变粗/变科"
        )


def test_no_font_weight_in_row_active():
    """★ row-active 规则里不许有 font-weight（上一轮已修，这里防回退）。"""
    css = _read("styles/global.css")
    no_cmt = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    bad = []
    for m in re.finditer(r"([^\{\}]*row-active[^\{\}]*)\{([^\}]*)\}", no_cmt):
        if "font-weight" in m.group(2):
            bad.append(m.group(1).strip()[:60])
    assert not bad, f"这些 row-active 规则仍有 font-weight：{bad}"


def test_highlight_shape_signals_kept():
    """去掉加粗后，形状信号（竖条/上下线）必须还在，否则强调就没了。"""
    css = _read("styles/global.css")
    assert "inset 3px 0 0 0 var(--row-active-bar)" in css, "左侧竖条丢了"
    # ⚠ 2026-12-11 第二轮：上下线已从 2px 改为 1px（与悬停同粗）
    assert "inset 0 1px 0 0 var(--row-active-bar)" in css, "上强调线丢了（1px）"
    assert "inset 0 -1px 0 0 var(--row-active-bar)" in css, "下强调线丢了（1px）"


# ---------------------------------------------------------------------------
# 2. 「只留关键」
# ---------------------------------------------------------------------------


def test_button_label_is_key():
    """★ 按钮文案必须是「只留关键」。"""
    src = _read("components/ColumnPicker.vue")
    assert ">只留关键<" in src, "按钮文案应改为「只留关键」"
    assert ">只留 ID<" not in src, "旧的「只留 ID」按钮应已移除"


def test_core_props_contains_required_columns():
    """★ 关键列清单必须含用户点名的 6 类。"""
    src = _read("components/ColumnPicker.vue")
    m = re.search(r"const CORE_PROPS = new Set\(\[(.*?)\]\);", src, re.S)
    assert m, "找不到 CORE_PROPS"
    body = m.group(1)

    required = {
        "id": "ID",
        "charge_date": "日期",
        "total_amount": "订单总额",
        "paid_amount": "实付金额",
        "energy_kwh": "充电电量",
        "duration_minutes": "充电时长",
    }
    for prop, zh in required.items():
        assert f'"{prop}"' in body, f"CORE_PROPS 缺 {zh}（{prop}）"


def test_core_props_covers_other_businesses():
    """三种业务的字段名不同，清单要有兼容项，否则加油/月报点了会只剩 ID。"""
    src = _read("components/ColumnPicker.vue")
    m = re.search(r"const CORE_PROPS = new Set\(\[(.*?)\]\);", src, re.S)
    body = m.group(1)
    for alias in ("fuel_date", "amount", "volume_liters", "year", "month"):
        assert f'"{alias}"' in body, f"CORE_PROPS 缺兼容项 {alias}"


def test_hide_all_keeps_core():
    """★ `hideAll` 只隐藏**不在 CORE_PROPS 里**的可隐藏列。"""
    src = _read("components/ColumnPicker.vue")
    m = re.search(r"function hideAll\(\)\s*\{(.*?)\n\}", src, re.S)
    assert m, "找不到 hideAll"
    body = m.group(1)
    assert "CORE_PROPS.has(c.prop)" in body, (
        "hideAll 应按 CORE_PROPS 判断，而不是把所有非锁定列都藏掉"
    )
    assert "c.locked" in body, "锁定列要跳过"


# ---------------------------------------------------------------------------
# 3. watch-label 的使用引擎标识
# ---------------------------------------------------------------------------


def test_engine_tag_near_watch_label():
    """★ 目录名旁边要有引擎标识。"""
    src = _read("admin/views/AdminSettings.vue")
    # 在 watch-label 之后出现 watch-engine-tag
    i_label = src.find('class="watch-label"')
    i_tag = src.find("watch-engine-tag")
    assert i_label > 0, "找不到 watch-label"
    assert i_tag > i_label, "引擎标识应在 watch-label 之后"
    assert i_tag - i_label < 3000, "引擎标识离 watch-label 太远（不在同一卡片）"


def test_engine_tag_shows_both_engines():
    """★ 要能区分两种引擎：RapidOCR（通用）与 PaddleOCR（增强）。"""
    src = _read("admin/views/AdminSettings.vue")
    assert "RapidOCR" in src, "缺少 RapidOCR 标识"
    assert "PaddleOCR" in src, "缺少 PaddleOCR 标识"
    assert "requires_engine" in src, "应依据后端的 requires_engine 字段区分"


def test_engine_tag_has_style():
    """标识要有样式（不被挤扁、不折行）。"""
    src = _read("admin/views/AdminSettings.vue")
    assert ".watch-engine-tag" in src
    m = re.search(r"\.watch-engine-tag\s*\{(.*?)\}", src, re.S)
    assert m
    body = m.group(1)
    assert "white-space: nowrap" in body, "标识不能折行"


# ---------------------------------------------------------------------------
# 4. 「当前用通用引擎」错误文案已改
# ---------------------------------------------------------------------------


def test_wrong_engine_text_removed():
    """★★ 「未安装 · 当前用通用引擎」必须删掉。

    它暗示加油照片正在被 RapidOCR 识别，实际**压根不跑 OCR**
    （watch_service.py:1138-1143 明确：只登记 + 通知，不解析）。
    """
    src = _read("admin/views/AdminSettings.vue")
    # 去掉注释再查（注释里引用了这句原文，是解释用的）
    no_cmt = re.sub(r"<!--.*?-->", "", src, flags=re.S)
    assert "当前用通用引擎" not in no_cmt, (
        "「当前用通用引擎」是错误文案：加油照片不跑 OCR，只进 OCR 异常管理"
    )


def test_new_engine_text_describes_review_flow():
    """★ 新文案要说明「进 OCR 异常管理、人工填写入库」。"""
    src = _read("admin/views/AdminSettings.vue")
    no_cmt = re.sub(r"<!--.*?-->", "", src, flags=re.S)
    assert "OCR 异常管理" in no_cmt, "新文案应提到 OCR 异常管理"
    assert "不识别" in no_cmt or "不做自动识别" in no_cmt, (
        "新文案应明确说明不做自动识别"
    )


def test_rapidocr_still_exists_in_backend():
    """★ 确认「2.0 取消通用引擎」的记忆不准确 —— RapidOCR 仍存在。

    取消的是「拿通用引擎识别加油机照片」，不是通用引擎本身。
    充电和月报都靠它。
    """
    be = Path(__file__).resolve().parents[2] / "backend" / "app" / "services"
    src = (be / "ocr_engine.py").read_text(encoding="utf-8")
    assert "RapidOCR" in src, "通用引擎 RapidOCR 应仍存在于后端"


def test_fuel_requires_paddle():
    """★ 加油是唯一依赖增强引擎的业务。"""
    be = Path(__file__).resolve().parents[2] / "backend" / "app" / "services"
    src = (be / "watch_settings.py").read_text(encoding="utf-8")
    m = re.search(r"ENGINE_DEPENDENT_KINDS[^=]*=\s*\{(.*?)\}", src, re.S)
    assert m, "找不到 ENGINE_DEPENDENT_KINDS"
    body = m.group(1)
    assert '"fuel"' in body and "paddle" in body, "fuel 应依赖 paddle"
    assert '"charge"' not in body, "充电不该依赖增强引擎"
    assert '"monthly"' not in body, "月报不该依赖增强引擎"


# ======================================================================
# 来源：ui_fixes_round2
# ======================================================================

"""2026-12-11 第二轮：五项修正。

用户原话：
    1.「选中线太粗，我要和悬停一样粗细」（追问后的原话）
    2.「引擎标识 样式错误，现在在第二行显示 而且会随窗口宽度变化。」
    3.「加油机是七段数码管，通用引擎读不准（实测金额 2/7、油量 1/7），
       照片会全部转人工填写。删除「加油机是七段数码管，通用引擎读不准
       （实测金额 2/7、油量 1/7），」」
    4.「系统设置 使用说明 整个 watch-notes 删掉。」
    5.「给所有表格 el-table__inner-wrapper 增加拖动表头左右排序功能。」

---

## 1. 选中线粗细对齐悬停

选中行的上下强调线原来是 **2px**，而悬停的底部细线是 **1px** ——
两者粗细不协调，看起来"选中太重"。统一改成 1px。

## 2. 引擎标识被挤到第二行

根因：`.watch-title` 是 `flex-direction: column`，
而 `.watch-engine-tag` 用的是 `flex: 0 0 auto`（固定宽度不收缩）。
所以标识必然掉到第二行，且窗口变窄时更明显。

修法：新增横向的 `.watch-name` 包住「目录名 + 标识」，
标识改为 `flex: 0 1 auto`（可收缩但不换行）。

## 3/4. 删文案

- 删「七段数码管 / 2/7 / 1/7」那句（具体率数对用户没意义）
- 删整个 `watch-notes` 块（含「使用说明」标题与运行时统计）

## 5. 表头拖拽排序

Element Plus **没有**列拖拽能力（`sortable` 是排数据行，不是调列顺序），
所以自己实现（`utils/columnDrag.js`）。

⚠ 关键实现点：**搬列时必须同时搬表头和数据行的每个 td**。
   只搬表头 → 数据整列错位。
⚠ 用 `insertBefore` 移动节点，不重建 DOM：
   el-table 单元格里有 el-button / el-switch，重建会让它们失去事件绑定。
"""



FE = Path(__file__).resolve().parents[2] / "frontend" / "src"


def test_active_lines_are_1px():
    """★ 选中行的上下强调线必须是 1px（与悬停同粗）。"""
    css = _read("styles/global.css")
    no_cmt = re.sub(r"/\*.*?\*/", "", css, flags=re.S)

    # 所有 row-active 规则里不该再出现 2px 的 inset 线
    bad = []
    for m in re.finditer(r"([^\{\}]*row-active[^\{\}]*)\{([^\}]*)\}", no_cmt):
        body = m.group(2)
        if re.search(r"inset 0 -?2px", body):
            bad.append(m.group(1).strip()[:60])
    assert not bad, f"这些规则仍用 2px 线（应为 1px）：{bad}"


def test_active_and_hover_same_thickness():
    """★ 选中线的 px 值必须与悬停线**一致**。"""
    css = _read("styles/global.css")
    no_cmt = re.sub(r"/\*.*?\*/", "", css, flags=re.S)

    # 悬停的线
    hover = re.search(
        r"tr:not\(\.row-active\):hover[^\{]*\{([^\}]*)\}", no_cmt
    )
    assert hover, "找不到悬停规则"
    hover_px = re.findall(r"inset 0 (-?\d+)px", hover.group(1))

    # 选中的线
    #
    # ⚠ 同一个选择器在文件里出现两次（旧版只改背景、新版带 box-shadow）。
    #   直接 re.search 会拿到第一个（**没有** box-shadow 的那个），
    #   于是取不到 px 值 → 假报错。必须找「含 box-shadow」那一条。
    active = None
    for m in re.finditer(
        r"tr\.row-active > td\.el-table__cell\s*\{([^\}]*)\}", no_cmt
    ):
        if "box-shadow" in m.group(1):
            active = m
            break
    assert active, "找不到带 box-shadow 的选中规则"
    active_px = re.findall(r"inset 0 (-?\d+)px", active.group(1))

    assert hover_px and active_px, (
        f"取不到线宽：hover={hover_px} active={active_px}"
    )
    assert set(map(abs, map(int, hover_px))) == set(map(abs, map(int, active_px))), (
        f"选中线 {active_px}px 与悬停线 {hover_px}px 粗细不一致"
    )


def test_left_bar_still_exists():
    """竖条必须还在（去掉粗线后靠它承担"选中"的形状信号）。"""
    css = _read("styles/global.css")
    assert "inset 3px 0 0 0 var(--row-active-bar)" in css


# ---------------------------------------------------------------------------
# 2. 引擎标识与目录名同一行
# ---------------------------------------------------------------------------


def test_engine_tag_inside_watch_name():
    """★ 引擎标识要包在横向的 `.watch-name` 里，才不会被挤到第二行。"""
    src = _read("admin/views/AdminSettings.vue")
    assert 'class="watch-name"' in src, (
        "缺少 .watch-name 包裹 —— 标识会掉到第二行"
    )
    # watch-name 必须包住 watch-label 和 watch-engine-tag
    m = re.search(r'<span class="watch-name">(.*?)</span>\s*\n\s*<span class="watch-desc"',
                  src, re.S)
    assert m, "watch-name 的范围不对（应包住 label + tag，desc 在外面）"
    inner = m.group(1)
    assert "watch-label" in inner, "watch-name 里应有目录名"
    assert "watch-engine-tag" in inner, "watch-name 里应有引擎标识"


def test_watch_name_is_horizontal():
    """★ `.watch-name` 必须横向排列且不换行。"""
    src = _read("admin/views/AdminSettings.vue")
    m = re.search(r"\.watch-name\s*\{(.*?)\}", src, re.S)
    assert m, "找不到 .watch-name 样式"
    body = m.group(1)
    assert "display: flex" in body
    assert "flex-wrap: nowrap" in body, "标识不能换行"
    assert "row" not in body or "flex-direction" not in body, (
        ".watch-name 不该是 column"
    )


def test_engine_tag_does_not_fixed_width():
    """★ 标识不能是 `flex: 0 0 auto`（固定宽度，窗口变窄时会把目录名挤下去）。"""
    src = _read("admin/views/AdminSettings.vue")
    m = re.search(r"\.watch-engine-tag\s*\{(.*?)\}", src, re.S)
    assert m, "找不到 .watch-engine-tag"
    # ⚠ 先剥掉 CSS 注释：注释里写了「原来 flex: 0 0 auto 会……」的说明，
    #   不剥会把说明文字当成违规（踩过）。
    body = re.sub(r"/\*.*?\*/", "", m.group(1), flags=re.S)
    assert "flex: 0 0 auto" not in body, (
        "标识不该固定宽度 —— 窄窗口会把目录名挤到下一行"
    )
    assert "nowrap" in body, "标识自身不能折行"


# ---------------------------------------------------------------------------
# 3. 「七段数码管 / 2/7 / 1/7」那句已删
# ---------------------------------------------------------------------------


def test_digital_tube_sentence_removed():
    """★ 删掉「加油机是七段数码管，通用引擎读不准（实测金额 2/7、油量 1/7）」。"""
    src = _read("admin/views/AdminSettings.vue")
    no_cmt = re.sub(r"<!--.*?-->", "", src, flags=re.S)
    assert "实测金额 2/7" not in no_cmt, (
        "「实测金额 2/7」那句应已删除（具体率数对用户没意义）"
    )


def test_manual_note_still_there():
    """删掉那句后，「照片会全部转人工填写」的结论要保留。"""
    src = _read("admin/views/AdminSettings.vue")
    no_cmt = re.sub(r"<!--.*?-->", "", src, flags=re.S)
    assert "照片会全部转人工填写" in no_cmt, (
        "应保留「照片会全部转人工填写」这个结论"
    )


# ---------------------------------------------------------------------------
# 4. watch-notes 整块已删
# ---------------------------------------------------------------------------


def test_watch_notes_removed():
    """★ 整个 watch-notes 块（含使用说明、运行时统计）都要删干净。"""
    src = _read("admin/views/AdminSettings.vue")
    no_cmt = re.sub(r"<!--.*?-->", "", src, flags=re.S)
    assert "watch-notes" not in no_cmt, "watch-notes 相关模板/样式仍有残留"
    assert "watch-runtime" not in no_cmt, "watch-runtime 样式仍有残留"
    assert "watchNotes" not in no_cmt, "watchNotes 变量/引用仍有残留"


def test_use_instructions_gone():
    """「使用说明」标题要一起删掉。"""
    src = _read("admin/views/AdminSettings.vue")
    no_cmt = re.sub(r"<!--.*?-->", "", src, flags=re.S)
    assert ">使用说明<" not in no_cmt, "「使用说明」标题应已删除"


# ---------------------------------------------------------------------------
# 5. 表头拖拽排序
# ---------------------------------------------------------------------------


def test_column_drag_module_exists():
    """★ 拖拽模块存在且导出安装函数。"""
    src = _read("utils/columnDrag.js")
    assert "export function installColumnDrag" in src
    assert "COL_" in src or "col-drag" in src


def test_column_drag_moves_body_cells():
    """★★ 搬列时必须同时搬**数据行**的单元格。

    只搬表头会让数据整列错位 —— 这是最容易犯的错。
    """
    src = _read("utils/columnDrag.js")
    # 必须能找到 tbody 行并逐个搬
    assert "tbody" in src, "应处理 tbody 行"
    assert "insertBefore" in src, "应用 insertBefore 移动节点"
    # 有专门的函数
    assert re.search(r"function moveColumn", src), "缺少 moveColumn"


def test_column_drag_does_not_rebuild_dom():
    """★ 不许重建 DOM（innerHTML = ...），否则 el-button 会失去事件绑定。"""
    src = _read("utils/columnDrag.js")
    assert "innerHTML" not in src, (
        "拖拽不该用 innerHTML 重建 —— 会让 el-button/el-switch 失去响应"
    )


def test_column_drag_ignores_controls():
    """★ 点在排序图标/筛选/复选框/按钮上时不该启动拖拽。

    ⚠ 2026-12-11 第二版：选择器换成了更精确的 EP 类名
      （`caret-wrapper` / `el-table__column-filter-trigger`），
      `el-table__expand-icon` 不再单独列出 —— 展开图标不在表头 th 里。
    """
    src = _read("utils/columnDrag.js")
    assert "el-table__sort-icon" in src, "应排除排序图标"
    assert "el-checkbox" in src, "应排除复选框"
    assert "caret-wrapper" in src, "应排除排序儀表（EP 的上下箭头）"
    assert "el-table__column-filter-trigger" in src, "应排除筛选图标"


def test_column_drag_installed_in_both_entries():
    """★ 前后台两个入口都要注册（项目是双入口，只挂一个另一个就失效）。"""
    for rel in ("main.js", "admin/main.js"):
        src = _read(rel)
        assert "installColumnDrag" in src, f"{rel} 没注册拖拽"
        assert "installColumnDrag()" in src, f"{rel} 只 import 没调用"


def test_column_drag_has_drag_threshold():
    """★ 要有拖动阈值，避免轻微抖动就触发重排。

    ⚠ 2026-12-11 第二版：阈值从 5px 改为 **6px**（并提取成常量），
      同时加了垂直移动判断（dy > dx*1.5 视为滚页面）。
    """
    src = _read("utils/columnDrag.js")
    assert re.search(r"DRAG_THRESHOLD\s*=\s*\d+", src), (
        "应把拖动阈值提取成 DRAG_THRESHOLD 常量"
    )
    m = re.search(r"DRAG_THRESHOLD\s*=\s*(\d+)", src)
    val = int(m.group(1))
    assert 4 <= val <= 10, f"阈值 {val}px 不在合理范围（4~10px）"


# ======================================================================
# 来源：ui_fixes_round3
# ======================================================================

"""2026-12-11 第三轮：三项修正。

用户原话：
    1.「任意表格表头 → 按住拖动可以左右换列，有蓝色插入线提示 无效」
    2.「系统设置 加油机照片 ⚠ 未安装时「加油机照片」开关不可用 ——
       避免把注定要人工处理的照片先扫进队列。上面说了 未安装引擎进异常管理
       人工经过处理按钮入库。这里开关不可用的功能和这条说明不对。」
    3.「注意安装好 PaddleOCR 引擎后 engine-note 的说明要有相应变化。」

---

## 1. 拖拽第一版为什么无效

第一版挂在 document 的 **capture 阶段**：

    document.addEventListener("mousedown", onMouseDown, true);

而 Element Plus 的 `th` 自己带了 `onMousedown: handleMouseDown`
（读 `element-plus/es/components/table/src/table-header/index.mjs` 确认），
`border` 模式下它会给列加 `noclick` 类并接管拖动。
两套逻辑抢同一组事件 → 我的 drag 状态被污染 / 没启动。

**第二版改法**：

  · 用 `pointerdown` / `pointermove` / `pointerup`（比 mouse 事件可靠）
  · `pointerdown` 时把 move/up **挂到当前 th 上**，不用 document 委托
  · `setPointerCapture` 保证鼠标移出元素也不丢事件
  · 冒泡阶段（不用 capture），不抢 EP 的列宽拖动
  · 6px 阈值 + 垂直移动判断（`dy > dx*1.5` 视为滚动页面）

✅ 已用真实浏览器验证（模拟 pointerdown/move/up）：
     表头 ["ID","金额","日期","电量"] / 数据 ["1","10","2026-01","5"]
     两处断言都 PASS。

## 2. 开关不可用与「进异常管理」矛盾（用户说得对）

原来的逻辑自相矛盾：

| 层 | 行为 |
|---|---|
| `is_effective` | 开关 AND 引擎 → 引擎没装恒为假 |
| `watch_service` | `is_effective` 为假时 → **仍会扫目录并登记照片**进 OCR 异常管理 |
| 前端开关 | 用 `is_effective` 判断 → 显示为「关、灰、点不了」 |

所以「开关开着确实有作用」，但界面告诉用户没效果、还不让点。

**修法**：拆成两个概念

  · `should_scan()`  = 用户开关。引擎没装**也要扫** —— 扫到才能登记进异常管理。
  · `is_effective()` = 开关 AND 引擎。只有它为真才能**自动入库**。

前端开关改为始终可用（绑 `enabled`），
「能不能自动入库」用小标签说明（`自动入库` / `不自动入库`）。

## 3. engine-note 要随引擎状态变化

用户要求：装好 PaddleOCR 后说明也要相应变化。

原来只有两分支（installed / 未安装）。现在「未安装」再细分三种：
  · 完全没下载         → 提供下载说明
  · 依赖有了、模型缺失 → 提示补模型（不要重复下 850MB）
  · 依赖都有但加载失败 → 显示 `engine.load_error`，别让人瞎猜

「已安装」分支原本就有正确说明（PaddleOCR 识别 + 重跑按钮）。
"""




ROOT = Path(__file__).resolve().parents[2]
FE = ROOT / "frontend" / "src"
BE = ROOT / "backend" / "app"


def test_drag_uses_pointer_events():
    """★ 必须用 pointer 事件（第一版用 mouse + capture 被 EP 抢掉了）。"""
    src = _fe("utils/columnDrag.js")
    assert 'addEventListener("pointerdown"' in src, "应用 pointerdown"
    assert "pointermove" in src
    assert "pointerup" in src


def test_drag_not_capture_phase():
    """★ pointerdown 不能用 capture 阶段 —— 会抢 EP 的列宽拖动。"""
    src = _fe("utils/columnDrag.js")
    m = re.search(
        r'document\.addEventListener\(\s*"pointerdown"[^)]*\)', src
    )
    assert m, "找不到 pointerdown 注册"
    call = m.group(0)
    assert ", true)" not in call, (
        "pointerdown 不该用 capture 阶段（会打断 EP 的列宽拖动）"
    )


def test_drag_uses_pointer_capture():
    """★ 用 setPointerCapture：鼠标移出元素也不丢事件。"""
    src = _fe("utils/columnDrag.js")
    assert "setPointerCapture" in src


def test_drag_has_threshold_and_vertical_guard():
    """★ 6px 阈值 + 垂直移动判断（避免滚动页面时误触发）。"""
    src = _fe("utils/columnDrag.js")
    assert re.search(r"DRAG_THRESHOLD\s*=\s*6", src), "阈值应为 6px"
    assert re.search(r"dy\s*>\s*dx\s*\*\s*1\.5", src), (
        "应有垂直移动判断（dy > dx*1.5 视为滚动）"
    )


def test_drag_moves_body_cells():
    """★★ 搬列必须同时搬数据行 —— 只搬表头会让数据整列错位。"""
    src = _fe("utils/columnDrag.js")
    assert "function moveColumn" in src
    # 先搬数据行、后搬表头（注释里写明了顺序原因）
    m = re.search(r"function moveColumn\(.*?\n\}", src, re.S)
    assert m
    body = m.group(0)
    assert "bodyRowsOf" in body, "moveColumn 里应处理数据行"
    assert "insertBefore" in body


def test_drag_no_dom_rebuild():
    """★ 不许用 innerHTML 重建（会让 el-button 失去事件）。"""
    src = _fe("utils/columnDrag.js")
    assert "innerHTML" not in src


def test_drag_skips_ep_controls():
    """★ 点在排序图标/筛选/复选框上不启动拖拽。"""
    src = _fe("utils/columnDrag.js")
    for kw in (
        "el-table__sort-icon",
        "caret-wrapper",
        "el-table__column-filter-trigger",
        "el-checkbox",
    ):
        assert kw in src, f"应排除 {kw}"


def test_drag_installed_both_entries():
    """★ 双入口都要注册。"""
    for rel in ("main.js", "admin/main.js"):
        src = _fe(rel)
        assert "installColumnDrag" in src
        assert "installColumnDrag()" in src, f"{rel} 只 import 没调用"


# ---------------------------------------------------------------------------
# 2. 开关与「进异常管理」不再矛盾
# ---------------------------------------------------------------------------


def test_should_scan_exists():
    """★ 后端要拆出 `should_scan`（只看用户开关）。"""
    src = _be("services/watch_settings.py")
    assert "def should_scan" in src, "缺少 should_scan"
    m = re.search(r"def should_scan\(.*?\n(?:    \"\"\".*?\"\"\"\n)?\s*return ([^\n]+)", src, re.S)
    assert m, "找不到 should_scan 的返回值"
    ret = m.group(1)
    assert "engine_ready" not in ret, (
        f"should_scan 不该看引擎状态（引擎没装也要扫），实际 return {ret!r}"
    )
    assert "get_enabled" in ret, "should_scan 应只看用户开关"


def test_watch_service_uses_should_scan():
    """★ 扫描入口要用 `should_scan`，不是 `is_effective`。

    ⚠ 这正是矛盾的根源：用 is_effective 的话，
      引擎没装时不该扫 —— 但下面又要登记照片进异常管理，逻辑打架。
    """
    src = _be("services/watch_service.py")
    # 找 scan_dir 里的判断
    m = re.search(r"if not watch_settings\.(\w+)\(db, kind\)", src)
    assert m, "找不到扫描前的开关判断"
    assert m.group(1) == "should_scan", (
        f"扫描入口应调用 should_scan，实际调用 {m.group(1)}"
    )


def test_engine_missing_still_registers_images():
    """★ 引擎没装时**仍要**把照片登记进 OCR 异常管理（这是用户要的流程）。"""
    src = _be("services/watch_service.py")
    m = re.search(r"if not watch_settings\.should_scan.*?\n(.*?)\n    if not path_text",
                  src, re.S)
    assert m, "找不到 should_scan 之后的分支"
    body = m.group(1)
    assert "_notify_engine_missing" in body, (
        "引擎缺失时仍应调用 _notify_engine_missing（把照片登记进异常管理）"
    )


def test_frontend_switch_not_disabled():
    """★ 前端开关不能因为引擎缺失而 disabled。"""
    src = _fe("admin/views/AdminSettings.vue")
    # 找 <el-switch 相关块
    blocks = re.findall(r"<el-switch[^>]*/?>", src, re.S)
    assert blocks, "找不到 el-switch"
    bad = [b for b in blocks if "disabled" in b]
    assert not bad, f"这些开关仍被 disabled：{bad}"


def test_frontend_switch_binds_enabled():
    """★ 开关要绑用户意愿 `item.enabled`。"""
    src = _fe("admin/views/AdminSettings.vue")
    # ⚠ 页面上有两类开关：
    #   · 总开关（watchForm.enabled）
    #   · 每个目录的开关（item.enabled）
    #   只查“第一个”会命中总开关 → 假报错。
    #   应专查目录循环里那个。
    assert 'v-model="item.enabled"' in src, (
        "目录开关应绑 item.enabled（用户意愿）"
    )


def test_auto_ingest_tag_exists():
    """★ 用标签区分「自动入库 / 不自动入库」。"""
    src = _fe("admin/views/AdminSettings.vue")
    assert "不自动入库" in src, "缺少「不自动入库」标签"
    assert "自动入库" in src, "缺少「自动入库」标签"


def test_wrong_switch_warning_removed():
    """★ 「未安装时开关不可用」这句矛盾说明必须删掉。"""
    src = _fe("admin/views/AdminSettings.vue")
    no_cmt = re.sub(r"<!--.*?-->", "", src, flags=re.S)
    assert "开关不可用" not in no_cmt, (
        "「开关不可用」与「进异常管理」自相矛盾，应删除"
    )


# ---------------------------------------------------------------------------
# 3. engine-note 随引擎状态变化
# ---------------------------------------------------------------------------


def test_engine_note_handles_three_states():
    """★ 「未安装」要再细分三种状态，不能一句话概括。"""
    src = _fe("admin/views/AdminSettings.vue")

    # ① 加载失败
    assert "engine.files_installed && engine.load_error" in src, (
        "应区分「文件已下载但加载失败」"
    )
    assert "engine.load_error" in src, "应显示具体加载错误"

    # ② 依赖有、模型缺
    assert "engine.deps_installed && !engine.models_present" in src, (
        "应区分「依赖已装、模型缺失」"
    )

    # ③ 完全没下载
    assert "照片会全部转人工填写" in src


def test_installed_state_note_differs():
    """★ 「已安装」状态的说明必须与未安装**不同**。"""
    src = _fe("admin/views/AdminSettings.vue")
    m = re.search(
        r'<template v-if="engine\.installed">(.*?)</template>', src, re.S
    )
    assert m, "找不到 engine.installed 分支"
    installed_note = m.group(1)
    assert "PaddleOCR" in installed_note
    assert "重跑待处理照片" in installed_note, (
        "已安装时应提示「重跑待处理照片」"
    )
    # 不该出现未安装才有的措辞
    assert "照片会全部转人工填写" not in installed_note, (
        "已安装分支不该说「全部转人工」"
    )


def test_engine_note_mentions_manual_flow():
    """★ 未安装时要说清楚照片走人工流程（与新开关行为一致）。"""
    src = _fe("admin/views/AdminSettings.vue")
    # 找未安装分支
    m = re.search(r"<template v-else>\s*<!-- =+.*?PaddleOCR", src, re.S)
    assert "OCR 异常管理" in src, "应提到照片进 OCR 异常管理"


# ---------------------------------------------------------------------------
# 4. 拖拽后不能触发单击（用户 2026-12-11）
# ---------------------------------------------------------------------------


def test_drag_tracks_any_movement():
    """★ 必须记录「任何位移」，不只是「超过阈值的位移」。

    用户原话：
        「拖动表头 如果鼠标移动不够远没有换位置 会触发表头单击，
          这个是错误的。只要鼠标动了就不该触发单击。」

    根因：3px 的小幅拖动没超过 6px 阈值 → 之前什么都不做
          → 浏览器照常把 click 派发给 th → 触发 EP 的排序。
    """
    src = _fe("utils/columnDrag.js")
    assert "anyMoved" in src, (
        "应记录 anyMoved（任何位移），而不是只用 moved（超阈值）"
    )


def test_any_moved_set_before_threshold_check():
    """★★ `anyMoved` 必须在**阈值判断之前**赋值。

    ⚠ 顺序错了就白做：如果先 `if (dx < THRESHOLD) return;` 再记录，
      3px 的移动根本走不到记录那一步。
    """
    src = _fe("utils/columnDrag.js")
    m = re.search(r"function onPointerMove\(ev\)\s*\{(.*?)\n\}", src, re.S)
    assert m, "找不到 onPointerMove"
    body = m.group(1)

    i_any = body.find("anyMoved = true")
    i_check = body.find("DRAG_THRESHOLD")
    assert i_any > 0, "onPointerMove 里应设 anyMoved = true"
    assert i_check > 0, "找不到阈值判断"
    assert i_any < i_check, (
        f"anyMoved 赋值（位置 {i_any}）必须在阈值判断（位置 {i_check}）之前"
    )


def test_click_swallowed_after_drag():
    """★ 拖动后要用 capture 阶段吞掉一次 click。"""
    src = _fe("utils/columnDrag.js")
    assert "stopPropagation" in src
    assert "once: true" in src, "应只吞一次 click，不影响后续真实点击"
    assert "capture: true" in src, "应在 capture 阶段拦截（抢在 EP 前面）"


def test_swallow_cleaned_up():
    """★ 吞 click 的监听要被清掉，否则会吞掉下一次真实点击。"""
    src = _fe("utils/columnDrag.js")
    assert "removeEventListener(\"click\"" in src, (
        "应清理 click 监听，否则会误吞下一次点击"
    )


# ---------------------------------------------------------------------------
# 5. 无优惠时不显示实付箭头
# ---------------------------------------------------------------------------


def test_no_discount_no_displayed_paid():
    """★★ 实付 = 应付（无优惠）时，`displayed_paid` 必须是 None。

    用户原话：
        「编辑充电记录 #96 重新识别 就是2.7 没有优惠
          还是会有实付（元） 图片：2.7的绿色箭头。」

    原来只要页面有「实付金额」就返回，不管有没有优惠 ——
    于是「实付 = 应付」这种无信息量的情况也冒出绿色箭头。
    """
    from app.services.generic_charging_parser import parse_generic_order

    o = parse_generic_order("应付金额\n2.70元\n实付金额\n2.70元\n", reference_date=None)
    assert o.total_amount == pytest.approx(2.7)
    assert o.displayed_paid is None, (
        f"实付=应付（无优惠）不该给提示，实际 {o.displayed_paid}"
    )


def test_discount_gives_displayed_paid():
    """★ 有优惠时才给 `displayed_paid`（这才是箭头存在的意义）。"""
    from app.services.generic_charging_parser import parse_generic_order

    text = "应付金额\n12.36元\n高德红包\n-￥1.24\n实付金额\n11.12元\n"
    o = parse_generic_order(text, reference_date=None)
    assert o.displayed_paid == pytest.approx(11.12)
    assert o.displayed_discount == pytest.approx(1.24)


def test_paid_red_line_still_holds():
    """★ 加了这个判断后，paid_amount 必须仍然是 None（红线）。"""
    from app.services.generic_charging_parser import parse_generic_order

    text = "应付金额\n12.36元\n高德红包\n-￥1.24\n实付金额\n11.12元\n"
    o = parse_generic_order(text, reference_date=None)
    assert o.paid_amount is None, "paid_amount 必须恒为 None"


# ---------------------------------------------------------------------------
# 6. 搬列时必须同步 colgroup（用户 2026-12-11）
# ---------------------------------------------------------------------------


def test_colgroup_reordered_on_move():
    """★★ 搬列必须同时搬 `<colgroup><col>`，否则列宽错位、标题被截断。

    用户原话：
        「拖动表头 充电电量（度）后 表头标题显示不全 充电电量（..」

    根因：Element Plus 的列宽由 `<colgroup><col>` 控制（读 h-helper.mjs 确认），
    只搬 th/td 而 col 没动 → 宽度仍按旧顺序对应 → 标题被截断。
    """
    src = _fe("utils/columnDrag.js")
    assert "colgroup" in src, "应处理 colgroup"
    assert "reorderColgroup" in src, "应有 colgroup 重排函数"


def test_colgroup_covers_body_table():
    """★ 数据表的 colgroup 也要搬（表头和数据是两张 table）。"""
    src = _fe("utils/columnDrag.js")
    assert "el-table__body-wrapper table" in src, (
        "应遍历数据表的 colgroup"
    )


# ---------------------------------------------------------------------------
# 7. 列宽拖动不能被列拖拽抢掉（用户 2026-12-11）
# ---------------------------------------------------------------------------


def test_column_resize_hotzone_excluded():
    """★★ th 右边界附近要让给 Element Plus 的列宽拖动。

    用户原话：「鼠标←|→拖动调整列宽功能失效了」

    根因：EP 的列宽拖动是纯 mouse 事件（mousedown → document.mousemove → mouseup），
    而 `setPointerCapture` 会捕获指针，导致 document.mousemove 收不到。
    """
    src = _fe("utils/columnDrag.js")
    assert "COLUMN_RESIZE_HOTZONE" in src, "应有列宽热区常量"
    m = re.search(r"COLUMN_RESIZE_HOTZONE\s*=\s*(\d+)", src)
    assert m, "找不到热区常量定义"
    val = int(m.group(1))
    assert 6 <= val <= 20, f"热区 {val}px 不在合理范围（6~20px）"


def test_pointer_capture_not_used():
    """★★ 不能调用 `setPointerCapture`（会打断 EP 的列宽拖动）。

    ⚠ 只允许出现在注释里解释原因，不能有实际调用。
    """
    src = _fe("utils/columnDrag.js")
    # 去掉注释行后不该再有 setPointerCapture
    code_lines = [
        ln for ln in src.splitlines()
        if "setPointerCapture" in ln and not ln.strip().startswith(("*", "//", "/*"))
    ]
    assert not code_lines, (
        f"仍有 setPointerCapture 实际调用（会打断列宽拖动）：{code_lines}"
    )


def test_drag_switches_to_document_after_start():
    """★ 开始拖列后 move/up 要改挂 document（否则移出 th 就丢事件）。"""
    src = _fe("utils/columnDrag.js")
    assert 'document.addEventListener("pointermove"' in src, (
        "拖列开始后应挂 document pointermove"
    )


def test_teardown_cleans_document_listeners():
    """★ teardown 要清理 document 上的监听。"""
    src = _fe("utils/columnDrag.js")
    assert 'document.removeEventListener("pointermove"' in src
    assert 'document.removeEventListener("pointerup"' in src


# ---------------------------------------------------------------------------
# 8. 无年份截图要从文件名推日期（用户 2026-12-11）
# ---------------------------------------------------------------------------


def test_reference_date_from_filename():
    """★★ 从文件名推年份，让只写「月日」的截图能解出起止时间。

    用户原话：
        「编辑充电记录 #87  编辑充电记录 #102 重新识别 无法读取到
          充电开始后结束时间」

    原文只写 `03月29日`（无年份）+ `13:04起` / `13:44止`。
    解析器严守「不猜年份」→ 日期留空 → start/end 全 None。
    而文件名带 `Screenshot_20260329_000000`，能确定年份。
    """
    from app.routers.ocr import _reference_date_from_filename
    from datetime import date

    cases = {
        "Screenshot_20260329_000000_com_eg_android.jpg": date(2026, 3, 29),
        "com.eg.android.AlipayGphone_20260406172228.jpg": date(2026, 4, 6),
        "IMG_2026-03-29.jpg": date(2026, 3, 29),
        "IMG_2026_04_06.jpg": date(2026, 4, 6),
    }
    for name, want in cases.items():
        got = _reference_date_from_filename(name)
        assert got == want, f"{name} → 应 {want}，实际 {got}"


def test_reference_date_rejects_invalid():
    """★ 提不到 / 非法日期要返回 None —— **绝不猜**。"""
    from app.routers.ocr import _reference_date_from_filename

    for name in (None, "", "abc.jpg", "IMG_1234.jpg", "Screenshot_20261399_bad.jpg"):
        assert _reference_date_from_filename(name) is None, (
            f"{name!r} 不该推出日期"
        )


def test_preview_charge_uses_reference_date():
    """★ `_parse_preview_charge` 要接受 reference_date 并真正用上。"""
    from datetime import date
    from app.routers.ocr import _parse_preview_charge

    text = """历史订单详情
充电信息
03月29日
13:04起
40分钟
13:44止
合计充电电量
22.5780 度 kWh
"""
    r = _parse_preview_charge(text, reference_date=date(2026, 3, 29))
    assert r is not None
    f = r.get("fields") or {}
    assert f.get("start_time") == "2026-03-29T13:04:00", (
        f"应解出 13:04，实际 {f.get('start_time')}"
    )
    assert f.get("end_time") == "2026-03-29T13:44:00", (
        f"应解出 13:44，实际 {f.get('end_time')}"
    )


def test_test_recognize_accepts_file_name():
    """★ `/test-recognize` 要接受 `file_name` 参数（前端传文件名）。"""
    from app.routers import ocr

    import inspect

    sig = inspect.signature(ocr.test_recognize)
    assert "file_name" in sig.parameters, (
        "test_recognize 应接受 file_name 参数（用于推断年份）"
    )


def test_frontend_sends_file_name():
    """★ 前端调用 test-recognize 时要带 file_name。"""
    src = _fe("api/index.js")
    assert "file_name" in src, "前端应把 file_name 传给 test-recognize"
    assert "file.name" in src, "应取 file.name"


# ---------------------------------------------------------------------------
# 9. 手改起止时间 → 绿色箭头提示时长（用户 2026-12-11 #49）
# ---------------------------------------------------------------------------


def _duration_watch_body(src: str) -> str:
    """取「起止时间 → 时长」那个 watch 的代码块。

    ⚠ 不用正则匹配花括号：watch 内部有嵌套花括号，
      跨行匹配会在第一个内层就截断（踩过）。
      用「起始锚点 → 下一个 watch 锚点」切片最稳。
    """
    start = src.find("() => [model.value?.start_time")
    assert start > 0, "找不到起止时间的 watch"
    end = src.find("() => props.record", start)
    assert end > start, "找不到下一个 watch 作为结尾锚点"
    return src[start:end]


def test_duration_uses_arrow_not_autofill():
    """★★ 手改起止时间后，时长用**绿色箭头**提示，不再直接写入。

    用户原话：
        「编辑充电记录 #49 手动修改完 充电开始时间 充电结束时间
          应该立即重新计算 时长（分钟） 用绿色下箭头显示。」

    ⚠ 原来这个 watch 直接写 `model.value.duration_minutes = rounded`，
      属于“自动改用户数据”。现在改成写 `fieldDiffs`
      → 出现箭头 → 用户点了才生效。
    """
    src = _fe("components/EditDialog.vue")
    body = _duration_watch_body(src)

    assert "fieldDiffs.value = {" in body, (
        "应把算出的时长写进 fieldDiffs（产生绿色箭头）"
    )
    assert "model.value.duration_minutes =" not in body, (
        "不该直接写 model（那是自动填，用户要求点了箭头才生效）"
    )


def test_duration_hint_label_is_not_image():
    """★ 提示文案不能是「图片：」——时长是按时间算的，不是从图里读的。"""
    src = _fe("components/EditDialog.vue")
    body = _duration_watch_body(src)
    assert "hintLabel" in body, "应设置 hintLabel（自定义提示前缀）"
    assert "按时间算出" in body, "提示文案应为「按时间算出」"


def test_duration_skips_initial_load():
    """★ 刚打开弹窗（没改时间）不该冒箭头。"""
    src = _fe("components/EditDialog.vue")
    body = _duration_watch_body(src)
    assert "startText === prevStart" in body, (
        "应比较前后值，初始化时跳过"
    )
    assert "endText === prevEnd" in body


def test_duration_clears_on_invalid():
    """★ 时间填一半（解析不出）时要清掉旧提示，不能留个过期箭头。"""
    src = _fe("components/EditDialog.vue")
    body = _duration_watch_body(src)
    assert "delete remain.duration_minutes" in body, (
        "解析不出时应清掉 duration_minutes 的 diff"
    )


def test_template_supports_hint_label():
    """★ 模板要支持 `hintLabel`，否则仍显示「图片：」。"""
    src = _fe("components/EditDialog.vue")
    assert "diffOf(field.key).hintLabel" in src, "模板应读取 hintLabel"


# ---------------------------------------------------------------------------
# 10. 分段计价区间不能被当成起止时间（用户 2026-12-11 #46）
# ---------------------------------------------------------------------------


def test_price_period_not_taken_as_start_end():
    """★★ `13:22-13:29` 这种分段计价区间**不是**起止时间。

    用户原话：
        「编辑充电记录 #46 重新识别 不动编辑看里的时长
          点保存的时候 会把 时长（分钟） 清空 然后提示 请先修正表单中的错误 无法保存。
          点绿色下箭头填入时长（分钟）后还是会显示红框 不能为 0
          这2个问题 是不是跟图片上结束时间被遮挡有关？」

    ✅ 用户猜对了。真实原文：

        电费
        ￥9.46
        13:22-13:29      ← 分段计价区间
        ¥7.06
        14:00-14:16
        ￥2.40
        ...
        充电开始时间
        2026-01-24 13:22:14
        充电结束时间
        2026-01-24 14:1c     ← 「6」被 OCR 读成「c」，时刻解析失败

    策略 2 把 `13:22-13:29` 当成起止 → end=13:29:00（真值 14:16）
    → 时长 6.77 分钟（真值 54）→ 与库里 54 不符 → 冒出绿色箭头
    → 用户点箭头填入 6.77 → 但库里/校验期望 54 → 报错。
    """
    from datetime import date
    from app.services.generic_charging_parser import (
        _looks_like_price_period,
        parse_generic_order,
    )

    # 判据本身
    assert _looks_like_price_period("13:22-13:29") is True
    assert _looks_like_price_period("14:00-14:16") is True
    # 真起止不能误杀
    assert _looks_like_price_period("充电时间：18:18:43～18:39:27") is False
    assert _looks_like_price_period("10:50起") is False

    # 端到端
    text = """电费
￥9.46
13:22-13:29
¥7.06
14:00-14:16
￥2.40
充电开始时间
2026-01-24 13:22:14
充电结束时间
2026-01-24 14:1c
"""
    o = parse_generic_order(text, reference_date=date(2026, 1, 24))
    assert o.start_time is not None
    # 结束时间读坏 → 不该拿 13:29 顶替
    assert o.end_time is None, (
        f"不该把分段区间当结束时间，实际 {o.end_time}"
    )
    # 时长也不该是 6.77
    assert o.duration_minutes is None, (
        f"算不出时长就该留空，实际 {o.duration_minutes}"
    )


def test_broken_end_time_has_warning():
    """★ 结束时间被 OCR 读坏时要有明确告警（不是默默留空）。"""
    from datetime import date
    from app.services.generic_charging_parser import parse_generic_order

    text = """充电开始时间
2026-01-24 13:22:14
充电结束时间
2026-01-24 14:1c
"""
    o = parse_generic_order(text, reference_date=date(2026, 1, 24))
    assert any("结束时间" in w for w in o.warnings), (
        f"应提醒「结束时间读不完整」，实际 warnings={o.warnings}"
    )


def test_frontend_never_writes_model_duration():
    """★★ 前端不许直接写 `model.duration_minutes`（那会清空用户数据）。

    用户报「点保存会把时长清空」—— 旧版 watch 直接写 model 导致。
    现在只能写 fieldDiffs（出箭头），由用户点击 applyDiff 才写 model。
    """
    src = _fe("components/EditDialog.vue")
    import re as _re

    # 去掉注释后扫描
    no_cmt = _re.sub(r"/\*.*?\*/", "", src, flags=_re.S)
    no_cmt = _re.sub(r"//[^\n]*", "", no_cmt)
    bad = [
        ln for ln in no_cmt.splitlines()
        if "model.value.duration_minutes =" in ln
        or "model.value.duration_minutes=" in ln
    ]
    assert not bad, f"不许直接写 model.duration_minutes：{bad}"


# ---------------------------------------------------------------------------
# 11. 数字/时间输入框改单向绑定（用户 2026-12-11）
# ---------------------------------------------------------------------------


def test_number_input_one_way_binding():
    """★★ `el-input-number` 必须用 `:model-value` + `@change`，不能用 `v-model`。

    用户原话：
        「上一轮 时长自动计算是不是改错了。现在输入开始 结束时间后
          直接给 el-input__inner 赋值，不是绿色向下箭头」
        （追问后确认：输入框被填了值，且无箭头）

    **根因不在我的 watch**（那个只写 fieldDiffs，已用测试锁住）。
    真正元凶是 `el-input-number` 的 `v-model` 是**双向**的：
    Element Plus 内部有 `watch(() => props.precision, ...)`，
    它会调 `verifyValue(props.modelValue)` 并在需要时
    `emit("update:modelValue", newVal)` —— **主动写回 model**。

    而 `:precision="field.precision ?? 2"` 每次渲染都重算，
    一旦父级重渲染（改了起止时间 → fieldDiffs 变化 → 整表重渲染），
    这个 watch 就可能触发，把内部值写回 `model.duration_minutes`。
    """
    import re as _re
    src = _fe("components/EditDialog.vue")

    # ⚠ 页面上有**两个** el-input-number：
    #   ① readonly 分支（:model-value + :disabled="true"，不需要 @change）
    #   ② 普通分支（用户可改，必须 :model-value + @change）
    #   只查第一个会命中 readonly 那个 → 假报错（踩过）。
    # ⚠ 上限要够大：普通分支前面有一大段注释（约 1500 字），
    #   700 字会在注释里就截断，拿不到 @change（踩过）。
    blocks = _re.findall(r"<el-input-number[\s\S]{0,2500}?/>", src)
    assert len(blocks) >= 2, f"应有两个 el-input-number，实际 {len(blocks)}"

    # 找那个带 @change 的（普通分支）
    #
    # ⚠ 判据用 `@change=` 而不是 `field.readonly`：
    #   readonly 分支写的是 `:disabled="true"`，
    #   根本不含 `field.readonly === true` 这个字串 —— 用它当判据会两个都匹不上（踩过）。
    target = next((b for b in blocks if "@change=" in b), None)
    assert target, "找不到带 @change 的 el-input-number（普通分支）"

    assert ":model-value=" in target, (
        "el-input-number 应用 :model-value（单向），不用 v-model"
    )
    assert 'v-model=' not in target, (
        "el-input-number 不能有 v-model（EP 会在内部主动写回）"
    )
    assert "@change=" in target, "应监听 @change 由用户输入触发写入"


def test_value_on_clear_is_null():
    """★ `:value-on-clear="null"`：清空就是 null，不能变 0。"""
    src = _fe("components/EditDialog.vue")
    assert ":value-on-clear=" in src, "应显式设 value-on-clear"


def test_date_picker_one_way_binding():
    import re as _re
    """★ `el-date-picker` 同样改单向。"""
    src = _fe("components/EditDialog.vue")

    m = _re.search(r"<el-date-picker[\s\S]{0,500}?/>", src)
    assert m, "找不到 el-date-picker"
    block = m.group(0)
    assert ":model-value=" in block, "date-picker 应用 :model-value"
    assert "v-model=" not in block, "date-picker 不能有 v-model"


def test_on_number_change_exists():
    """★ 要有 `onNumberChange` 处理用户输入。"""
    src = _fe("components/EditDialog.vue")
    assert "function onNumberChange" in src


# ---------------------------------------------------------------------------
# 12. 「原始数据（只读）」与「OCR 原文」重复，已删（用户 2026-12-12）
# ---------------------------------------------------------------------------


def test_edit_dialog_has_no_raw_data_block():
    """★★ 编辑弹窗不能同时有「原始数据（只读）」和「OCR 原文」。

    用户原话：
        「原始数据（只读）和OCR 原文都读的是ocr_data？
          那 原始数据（只读）没有存在的意义了」

    ✅ 确实重复。两块读的都是 `charging_orders.ocr_data`：
      · 「原始数据」= 父组件传入的 `rawData`（就是 `row.ocr_data`）
      · 「OCR 原文」  = `/api/{biz}/{id}/ocr-text`，返回的也是 `ocr_data`
        （见 `services/ocr_text.py`：「数据来源唯一：业务表自己的 ocr_data」）

    用户选择：删「原始数据」，保留功能更完整的「OCR 原文」。
    """
    src = _fe("components/EditDialog.vue")
    no_cmt = re.sub(r"<!--.*?-->", "", src, flags=re.S)

    assert "原始数据（只读）" not in no_cmt, (
        "编辑弹窗不该再有「原始数据（只读）」区块"
    )
    assert "OCR 原文" in no_cmt, "应保留「OCR 原文」"


def test_edit_dialog_rawdata_prop_removed():
    """★ `rawData` prop 应已删除（没人再传）。"""
    src = _fe("components/EditDialog.vue")
    assert "rawData:" not in src, "rawData prop 应已移除"


def test_edit_drawer_deleted():
    """★ `EditDrawer.vue` 是死代码（零引用），应已删除。"""
    p = FE / "components" / "EditDrawer.vue"
    assert not p.exists(), "EditDrawer.vue 应已删除（全项目零引用）"


def test_frontend_detail_views_hide_sensitive_fields():
    """★ **前台**详情弹窗不得出现隐私字段。

    ⚠⚠ 2026-12-14（用户）：「上面这些修改都因为可能暴露隐私，
      充电站名称暴露地理位置，备注暴露私人信息。」

    原来这个测试反过来要求前台**必须有**「OCR 原文」——
    但 OCR 原文是整张截图的文字，包含充电站、订单号、车牌等全部信息，
    比单独显示一个字段更暴露。
    现在改为反向断言：前台不得出现这些字段。

    后台（AdminCharging / AdminFuel / EditDialog）仍需保留「OCR 原文」，
    那部分由 `test_admin_views_keep_ocr_text_label` 保护。
    """
    forbidden = ["OCR 原文", "原始数据"]
    for rel in (
        "views/ChargingView.vue",
        "views/FuelView.vue",
        "views/TransactionsView.vue",
    ):
        src = _fe(rel)
        # 去掉注释（注释里写了「为什么删」，不能当成正文）
        no_cmt = re.sub(r"<!--.*?-->", "", src, flags=re.S)
        for word in forbidden:
            assert word not in no_cmt, (
                f"{rel} 前台不应出现「{word}」（隐私风险）"
            )


def test_admin_views_keep_ocr_text_label():
    """后台编辑页必须保留「OCR 原文」（人工核对需要它）。"""
    for rel in (
        "components/EditDialog.vue",
    ):
        src = _fe(rel)
        no_cmt = re.sub(r"<!--.*?-->", "", src, flags=re.S)
        assert "OCR 原文" in no_cmt, f"{rel} 仍应保留「OCR 原文」"
def test_admin_views_no_raw_data_passing():
    """★ 后台三个页面不再传 `:raw-data`。"""
    for rel in (
        "admin/views/AdminCharging.vue",
        "admin/views/AdminFuel.vue",
        "admin/views/AdminMonthly.vue",
    ):
        src = _fe(rel)
        no_cmt = re.sub(r"<!--.*?-->", "", src, flags=re.S)
        assert ":raw-data=" not in no_cmt, f"{rel} 不应再传 :raw-data"


# ---------------------------------------------------------------------------
# 13. 后台侧边栏：返回前台下移 + 折叠开关（用户 2026-12-12）
# ---------------------------------------------------------------------------


def test_back_link_moved_into_nav():
    """★★ 「返回前台」要移进 nav 末尾（系统设置之后），不再是独立 side-foot。

    用户原话：
        「← 返回前台 移动到 side-item 系统设置 下面，且总在最下」
    """
    src = _fe("admin/AdminApp.vue")
    no_cmt = re.sub(r"<!--.*?-->", "", src, flags=re.S)

    assert "side-item-back" in no_cmt, "返回前台应有 side-item-back 类"
    # 它必须在 nav 内部，且在 v-for 之后
    i_nav = no_cmt.find('class="side-nav"')
    i_back = no_cmt.find("side-item-back")
    i_nav_end = no_cmt.find("</nav>")
    assert i_nav > 0 and i_back > i_nav, "返回前台应在 nav 内部"
    assert i_back < i_nav_end, "返回前台应在 </nav> 之前"


def test_back_link_pinned_bottom_by_css():
    """★ 返回前台要用 `margin-top: auto` 固定在底部。"""
    css = _fe("styles/admin.css")
    m = re.search(r"\.side-item-back\s*\{([^}]*)\}", css)
    assert m, "找不到 .side-item-back 样式"
    assert "margin-top: auto" in m.group(1), (
        "返回前台应用 margin-top:auto 顶到底部，菜单多少都不影响"
    )


def test_collapse_toggle_exists():
    """★ 底部要有折叠开关（替代原来的返回前台位置）。"""
    src = _fe("admin/AdminApp.vue")
    assert "side-collapse" in src, "缺少折叠开关按钮"
    assert "toggleCollapse" in src, "缺少 toggleCollapse 函数"
    assert "collapsed" in src, "缺少 collapsed 状态"


def test_collapse_persists():
    """★ 折叠状态要存 localStorage（刷新不丢）。"""
    src = _fe("admin/AdminApp.vue")
    assert "localStorage" in src, "应用 localStorage 持久化"
    assert "COLLAPSE_KEY" in src, "应有存储键常量"


def test_collapsed_width_is_64():
    """★ 折叠后宽度应为 64px（只显示图标）。"""
    css = _fe("styles/admin.css")
    m = re.search(
        r"\.admin-shell\.collapsed\s+\.admin-side\s*\{([^}]*)\}", css
    )
    assert m, "找不到折叠态 .admin-side 样式"
    body = m.group(1)
    assert "64px" in body, f"折叠宽度应为 64px，实际：{body}"


def test_collapsed_hides_labels_accessibly():
    """★ 折叠时隐藏文字要用 width:0，不能用 display:none（读屏要能读）。"""
    css = _fe("styles/admin.css")
    m = re.search(
        r"\.admin-shell\.collapsed\s+\.side-item-label\s*\{([^}]*)\}", css
    )
    assert m, "找不到折叠态 .side-item-label 样式"
    body = m.group(1)
    assert "width: 0" in body or "width:0" in body, (
        "应用 width:0 隐藏（保留在 DOM 里供读屏），而不是 display:none"
    )
    assert "display: none" not in body, "不该用 display:none（读屏读不到）"


def test_collapsed_badge_becomes_dot():
    """★ 折叠态角标要变小圆点，不占位。"""
    css = _fe("styles/admin.css")
    assert ".side-badge.dot" in css, "应有折叠态小圆点样式"
    src = _fe("admin/AdminApp.vue")
    assert '"side-badge"' in src or "side-badge" in src
    assert "{ dot: collapsed }" in src or "dot: collapsed" in src, (
        "折叠时角标应加 dot 类"
    )


# ---------------------------------------------------------------------------
# 14. 列宽紧凑化 + 可调宽（用户 2026-12-12）
# ---------------------------------------------------------------------------


def test_padding_matches_small_table():
    """★ padding 要按 `size="small"` 的 `0 8px`（16px）算，不是默认尺寸的 24px。

    用户原话：
        「table-scroll 自动列宽不够紧凑，还是有内容40px左右的空白」
    """
    src = _fe("utils/autowidth.js")
    assert "PADDING" in src
    m = re.search(r"const PADDING = ([^;]+);", src)
    assert m, "找不到 PADDING 定义"
    expr = m.group(1)
    assert "16" in expr, f"PADDING 应基于 16px（small 表格），实际：{expr}"
    assert "24" not in expr, f"PADDING 不该还是 24px，实际：{expr}"


def test_right_gap_totals_exactly_20px():
    """★★ 内容右侧总留白必须是 **20px**（用户明确要求）。

    ⚠ 2026-12-12 第二次修正：用户反馈「2026-12-08 00:24后面还是有40px的空白」。

    实测发现右侧总留白是 **30px**，三个分量叠加：
        右侧 cell padding  8px（`size="small"` 是 `0 8px`）
      + PADDING 里的余量 2px（原来写 `16 + 2`）
      + RIGHT_GAP            20px
      = 30px

    正确算法：PADDING = 16（纯 cell padding），RIGHT_GAP = 12，
    右侧总留白 = 8 + 12 = **20px**。
    """
    src = _fe("utils/autowidth.js")

    m_pad = re.search(r"const PADDING = ([^;]+);", src)
    m_gap = re.search(r"const RIGHT_GAP = (\d+);", src)
    assert m_pad, "找不到 PADDING"
    assert m_gap, "找不到 RIGHT_GAP"

    pad_expr = m_pad.group(1).strip()
    gap = int(m_gap.group(1))

    # PADDING 必须就是 16（不能再加余量）
    assert pad_expr == "16", (
        f"PADDING 应为纯 16（cell padding），实际 {pad_expr}"
    )

    # 右侧 cell padding 8 + RIGHT_GAP 必须 = 20
    right_total = 8 + gap
    assert right_total == 20, (
        f"右侧总留白应为 20px，实际 8+{gap}={right_total}px"
    )


def test_sort_icon_only_for_sortable():
    """★ SORT_ICON 只加给可排序的列。

    ⚠ 原来无条件加 18px，不可排序的列（备注/电桩编号）白多出 18px 空白。
    """
    src = _fe("utils/autowidth.js")
    assert "column.sortable" in src or "sortable" in src, "应判断 column.sortable"
    assert re.search(r"sortable \?\s*SORT_ICON", src), (
        "SORT_ICON 应只在可排序时加入"
    )


def test_long_columns_have_sortable_for_resize():
    """★★ 长文本列必须有 `sortable`，否则无法拖动调宽。

    用户原话：
        「电桩编号 备注 的列宽无法手动调整，鼠标移动到表头右边没有变成←|→」

    **根因**（读 Element Plus 源码确认）：
        `const a = $u(i, "is-sortable");`
        `if (a) { i.style.cursor = "col-resize"; ... }`
    只有 `is-sortable` 的列才会显示 `col-resize` 光标、才响应拖动。
    """
    checks = [
        ("views/ChargingView.vue", "charger_id"),
        ("views/ChargingView.vue", "note"),
        ("views/FuelView.vue", "note"),
        ("views/TransactionsView.vue", "note"),
        ("admin/views/AdminCharging.vue", "charger_id"),
        ("admin/views/AdminCharging.vue", "note"),
        ("admin/views/AdminFuel.vue", "note"),
    ]
    for rel, prop in checks:
        src = _fe(rel)
        # 找包含该 prop 的那一行
        for line in src.splitlines():
            if f'prop="{prop}"' in line and "el-table-column" in line:
                assert "sortable" in line, (
                    f"{rel} 的 {prop} 列缺 sortable，无法拖动调宽：{line.strip()[:100]}"
                )
                break


def test_body_cells_nowrap():
    """★ 数据单元格不能折行（手动调小列宽时）。"""
    css = _fe("styles/global.css")
    # 找 body td 的 cell 规则
    m = re.search(
        r"\.el-table \.el-table__body td\.el-table__cell \.cell \{([^}]*)\}",
        css,
    )
    assert m, "找不到数据单元格样式"
    assert "white-space: nowrap" in m.group(1), (
        "数据单元格应 nowrap，避免手动调小后折行"
    )


# ---------------------------------------------------------------------------
# 15. 手机上分页器不可见（用户 2026-12-12）
# ---------------------------------------------------------------------------


def test_pager_layout_is_reactive():
    """★★ `pagerLayout` 必须响应窗口尺寸变化，不能用 `window.innerWidth` 直接算。

    用户原话（附手机截图）：
        「在手机上显示不分页组件 出 el-pagination is-background el-pagination--small」

    **根因**：原来写的是

        const pagerLayout = computed(() =>
          window.innerWidth < 900 ? "prev, pager, next" : "prev, pager, next, jumper"
        );

    `window.innerWidth` 不在 computed 的响应式依赖里 ——
    它只在首次求值时读一次，**窗口缩放永远不重算**。

    后果：先在宽屏打开页面（带 jumper 跳页输入框），再缩到手机宽度，
    分页器仍然带着 jumper → 更宽 → 被挤出可视区。
    """
    src = _fe("components/TablePager.vue")

    assert "viewportWidth" in src, "应有响应式 viewportWidth"
    assert re.search(r"viewportWidth\.value\s*<\s*900", src), (
        "pagerLayout 应用 viewportWidth.value 判断"
    )
    assert 'addEventListener("resize"' in src, "应监听 resize 事件"
    assert 'removeEventListener("resize"' in src, "组件卸载时应移除监听"

    # 不该再直接拿 window.innerWidth 当判据（注释里提到不算）
    for line in src.splitlines():
        s = line.strip()
        if s.startswith(("//", "*", "/*")):
            continue
        if "window.innerWidth" in s and "viewportWidth" not in s:
            # 只允许在 onResize 里赋值
            assert "viewportWidth.value = window.innerWidth" in s, (
                f"window.innerWidth 只能用于给 viewportWidth 赋值：{s[:80]}"
            )


def test_mobile_pager_line_centered():
    """★ 窄屏时分页器要居中，不被挤出去。

    ⚠ 2026-12-13 第二次修正：`.pager-row` 已废弃（下拉框移到统计文字同行），
      分页器改用 `.pager-line`，它本身就是 `width: 100%`。
      所以旧断言「窄屏 .pager-row 应 width:100%」已过时。
    """
    src = _fe("components/TablePager.vue")

    # pager-line 本身必须是整行
    m = re.search(r"\.pager-line \{([^}]*)\}", src)
    assert m, "找不到 .pager-line"
    assert "width: 100%" in m.group(1), ".pager-line 应独占整行"

    # 窄屏媒体查询里分页器要居中
    m2 = re.search(r"@media \(max-width: 900px\)\s*\{([\s\S]*?)\n\}", src)
    assert m2, "找不到 900px 媒体查询"
    block = m2.group(1)
    assert "pager-line" in block, "窄屏应有 .pager-line 规则"
    assert "justify-content: center" in block, "窄屏分页器应居中"


def test_frontend_search_placeholder_hides_sensitive_hints():
    """★ 前台搜索框占位符不得列举敏感字段名。

    ⚠⚠ 2026-12-14（用户）：隐私清理。

    原来占位符写的是「搜索备注 / OCR 原文 / 订单编号 / 充电站」
    —— 即使不返回数据，它也告诉了看这个页面的人「这系统里存了这些信息」。

    现在统一改成中性的「搜索关键字」。
    """
    forbidden = ("备注", "原始数据", "OCR 原文", "充电站", "订单编号")
    for rel in (
        "views/ChargingView.vue",
        "views/FuelView.vue",
        "views/TransactionsView.vue",
    ):
        src = _fe(rel)
        for line in src.splitlines():
            if "placeholder=" not in line:
                continue
            for word in forbidden:
                assert word not in line, (
                    f"{rel} 搜索框占位符不应出现「{word}」：{line.strip()}"
                )
# ---------------------------------------------------------------------------
# 16. 「丨」被 OCR 读成数字 1（用户 2026-12-13 #2）
# ---------------------------------------------------------------------------


def test_pipe_misread_as_digit_one():
    """★★ 订单号末尾的「丨」被 OCR 读成数字 `1` 时，要能剥掉。

    用户原话：
        「编辑充电记录 #2 重新识别 订单号识别错误
          图片：25112247658107611 ，实际是 2511224765810761| 复制」

    **根因**：解析器 `clean()` 的正则是 ```[丨|I]?\\s*复制```，**漏了数字 `1`**。
      而实测「丨」被读成 `1` 是最常见的情况。
      验证层 `ocr_validation` 的正则 ``[丨|I1l!¦]?`` 是对的，两处不一致 ——
      所以验证层能发现这个错、但「重新识别」路径不走验证层，用户只看到错的号。

    ⚠ 但不能简单往字符类里加 `1`：库里有 30 个订单号本来就以 `1` 结尾
      （如 `...263001`），那些是真实数字。无条件吃掉会把 16 位真号变成 15 位。
      判据必须带长度校验 —— 见 `_clean_copy_mark`。
    """
    from app.services.generic_charging_parser import (
        _clean_copy_mark,
        parse_generic_order,
    )
    from datetime import date

    # 单元级：各种分隔符形态
    cases = [
        ("25112247658107611复制", "2511224765810761"),   # 丨读成 1
        ("2511224765810761|复制", "2511224765810761"),   # 丨读成 |
        ("2511224765810761丨复制", "2511224765810761"),  # 丨读成 丨
        ("2511224765810761复制", "2511224765810761"),    # 16 位真号，不剥
        ("20260406765654305001复制", "20260406765654305001"),  # 20 位以 1 结尾，不剥
    ]
    for raw, want in cases:
        got = _clean_copy_mark(raw)
        assert got == want, f"{raw!r} 应得 {want!r}，实际 {got!r}"

    # 端到端：解析器整条链路
    text = """订单编号
25112247658107611复制
充电信息
11月22日
12:28起
5分钟
12:33止
合计充电电量
5.0000度kWh
"""
    o = parse_generic_order(text, reference_date=date(2025, 11, 22))
    assert o.order_no == "2511224765810761", (
        f"端到端应得 16 位，实际 {o.order_no!r}"
    )


def test_pipe_misread_leaves_trace():
    """★ 自动修正必须留痕（改前/改后值 + 错误码）。"""
    from app.services.generic_charging_parser import parse_generic_order
    from datetime import date

    text = "订单编号\n25112247658107611复制\n"
    o = parse_generic_order(text, reference_date=date(2025, 11, 22))
    joined = " ".join(o.warnings)
    assert "已自动修正" in joined, f"trace 缺修正说明：{o.warnings}"
    assert "25112247658107611" in joined, "应记录改前的值"
    assert "order_no_pipe_misread" in joined, "应带错误码，便于日后搜日志"


def test_join_does_not_readd_pipe_char():
    """★★ 跨行拼接不能把「丨」读成的 `1` 又拼回来。

    ⚠ 这是 #2 的**第二层 bug**：
      `clean()` 修好之后拿到 16 位，但 `_join_order_no_lines` 又用
      ``re.sub(r"\\D", "", cand)`` 把 `25112247658107611复制` 的 17 位拼到后面，
      结果又变错。

    修法：拼接前先 `_clean_copy_mark(cand)`。
    """
    from app.services.generic_charging_parser import parse_generic_order
    from datetime import date

    # 只有一行带复制标记，拼接逻辑不应再补数字
    text = "订单编号\n25112247658107611复制\n充电量\n5.0度\n"
    o = parse_generic_order(text, reference_date=date(2025, 11, 22))
    assert o.order_no == "2511224765810761"
    assert len(o.order_no) == 16

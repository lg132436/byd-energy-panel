"""高德红包 / 实付金额：能识别、但不自动填（2026-12-11 用户报）。

用户原话：
    「ID86 拖入图片 没有识别到 高德红包的优惠。
      所以没有提供 实付的下拉填入按钮」

用户补充（这条最关键，明确了红线该怎么守）：
    「之前有约束 实付金额是不能程序自动填写的，但是这是编辑订单 拖入操作
      应该要有绿色向下箭头。如果是自动入库的话应该给异常通知。
      现在按照 12.36 入库 再从通知里关联到订单 手动编辑填入」

## 订单 #86 的原文（高德）

    费用信息
    应付金额    ￥12.36     ← total_amount
    电费        ￥9.88
    服务费      ￥2.48
    高德红包    -￥1.24     ← 这一行之前被完全忽略
    实付金额    ￥11.12     ← 识别到了，但没暴露给前端

## 问题

`page_paid` 只作为**局部变量**存在，只用来产生一条 warning，
没有作为属性暴露。前端拿不到 → 没法显示绿色箭头。

## 修复（守住红线的前提下）

1. `ParsedGenericOrder` 新增两个**只读提示字段**：
     - `displayed_paid`     → 照片上写的实付（11.12）
     - `displayed_discount` → 红包/优惠金额（1.24）
   **两个都不进业务表**，`paid_amount` 依然恒为 None。

2. `/test-recognize` 返回独立的 `displayed` 块（**不放进 fields**）。

3. 前端 `runRecognize` 把 `displayed.paid_amount` 并入**待比对字段**，
   于是「实付（元）」旁出现「图片：11.12 + 绿色箭头」，
   **用户点了才写入** —— 这正是用户要的交互。

⚠ 为什么不用 `paid_amount` 直接透传：
  一旦有人把解析结果直接写进业务表，就变成「程序自动填实付」，破了红线。
  两个字段名不同，谁想越界都得先改名，改动会很明显。
"""

from __future__ import annotations

import inspect
import re
from pathlib import Path

import pytest

from app.services.generic_charging_parser import (
    ParsedGenericOrder,
    parse_generic_order,
)

FE = Path(__file__).resolve().parents[2] / "frontend" / "src"
BE = Path(__file__).resolve().parents[2] / "backend" / "app"

#: 订单 #86 的原文片段（高德，带红包）
GAODE_COUPON = """费用信息
应付金额
￥12.36
电费
￥9.88
服务费
￥2.48
高德红包
-￥1.24
实付金额
￥11.12
"""


# ---------------------------------------------------------------------------
# 1. 解析：红包与实付都要能读出来
# ---------------------------------------------------------------------------


def test_displayed_paid_parsed():
    """★ 高德的「实付金额 ￥11.12」要能读到。"""
    o = parse_generic_order(GAODE_COUPON, reference_date=None)
    assert o.displayed_paid == pytest.approx(11.12), (
        f"应读到实付 11.12，实际 {o.displayed_paid}"
    )


def test_displayed_discount_parsed():
    """★ 「高德红包 -￥1.24」要能读到 1.24。

    用户报的正是这个：红包行之前被完全忽略，
    导致看不出 12.36 - 1.24 = 11.12 这段关系。
    """
    o = parse_generic_order(GAODE_COUPON, reference_date=None)
    assert o.displayed_discount == pytest.approx(1.24), (
        f"应读到红包 1.24，实际 {o.displayed_discount}"
    )


def test_discount_in_sourced():
    """来源要标注清楚，便于人工核对。"""
    o = parse_generic_order(GAODE_COUPON, reference_date=None)
    assert o.sourced.get("discount"), "sourced 里应记录 discount 来源"


# ---------------------------------------------------------------------------
# 2. ★ 红线：paid_amount 必须恒为 None
# ---------------------------------------------------------------------------


def test_paid_amount_still_none():
    """★★ 最关键的断言：实付金额**绝不**自动写进 paid_amount。

    用户 2026-11-14 定的红线：
        「paid_amount 只允许人工写」。

    这条测试防止将来有人图省事把 displayed_paid 直接赋给 paid_amount。
    """
    o = parse_generic_order(GAODE_COUPON, reference_date=None)
    assert o.paid_amount is None, (
        f"paid_amount 必须恒为 None（红线），实际 {o.paid_amount}"
    )


def test_mapped_fields_excludes_displayed():
    """`mapped_fields()` 不能包含 displayed_* / discount —— 它会被直接写库。"""
    o = parse_generic_order(GAODE_COUPON, reference_date=None)
    mf = o.mapped_fields()
    assert "displayed_paid" not in mf
    assert "displayed_discount" not in mf
    assert "paid_amount" in mf
    assert mf["paid_amount"] is None, "映射表里的 paid_amount 也必须是 None"


def test_parser_source_never_assigns_paid():
    """★ 解析器源码里不许给 `paid_amount` 赋非 None 值。"""
    from app.services import generic_charging_parser as mod

    import re as _re

    src = inspect.getsource(mod)
    live = []
    for ln in src.splitlines():
        s = ln.strip()
        if "paid_amount" not in s or s.startswith("#"):
            continue
        # 只看**赋值语句**：`xxx.paid_amount = ...` 或 `paid_amount = ...`
        m = _re.search(r"(?:^|\b)(?:self\.|out\.|result\.)?paid_amount\s*=\s*(.+)$", s)
        if not m:
            continue
        rhs = m.group(1).strip()
        # 允许 None / None 相关写法
        if rhs.startswith("None"):
            continue
        # ⚠ 排除保护红线的常量定义（如 MANUAL_ONLY = {"paid_amount"}）
        if "{" in rhs or "MANUAL" in s or "frozenset" in rhs:
            continue
        live.append(s)
    assert not live, (
        f"解析器给 paid_amount 赋了非 None 值（破红线）：{live}"
    )


# ---------------------------------------------------------------------------
# 3. 后端接口：displayed 必须独立返回，不进 fields
# ---------------------------------------------------------------------------


def test_preview_returns_displayed_block():
    """★ `/test-recognize` 要把提示值放在独立的 `displayed` 块。"""
    from app.routers.ocr import _parse_preview_charge

    r = _parse_preview_charge(GAODE_COUPON)
    assert r is not None
    displayed = r.get("displayed") or {}
    assert displayed.get("paid_amount") == pytest.approx(11.12)
    assert displayed.get("discount") == pytest.approx(1.24)


def test_preview_fields_excludes_paid():
    """★ `fields` 里不能有 paid_amount —— 那会被前端当成可填字段。"""
    from app.routers.ocr import _parse_preview_charge

    r = _parse_preview_charge(GAODE_COUPON)
    fields = r.get("fields") or {}
    assert "paid_amount" not in fields, (
        f"fields 不该含 paid_amount（会导致自动填），实际 {fields}"
    )


# ---------------------------------------------------------------------------
# 4. 前端：并入待比对字段，由用户点击才写
# ---------------------------------------------------------------------------


def test_frontend_merges_displayed_paid():
    """★ 前端要把 `displayed.paid_amount` 并入待比对字段，才能出绿色箭头。"""
    p = FE / "components" / "EditDialog.vue"
    src = p.read_text(encoding="utf-8")
    assert "parsed?.displayed" in src or "parsed.displayed" in src, (
        "前端应读取 parsed.displayed"
    )
    assert "fields.paid_amount" in src, (
        "应把 displayed.paid_amount 并入 fields 以便 markDiffs 生成差异"
    )


def test_frontend_does_not_write_model_directly():
    """★ 不许把识别值直接写进 model —— 必须等用户点箭头。

    `markDiffs` 的职责是「只对比、只标红、不写 model」。
    """
    p = FE / "components" / "EditDialog.vue"
    src = p.read_text(encoding="utf-8")
    # 在 runRecognize 函数体内不该出现 model.value.paid_amount = ...
    m = src.find("async function runRecognize")
    assert m > 0
    body = src[m:m + 6000]
    assert "model.value.paid_amount =" not in body, (
        "runRecognize 里不许直接写 model.value.paid_amount"
    )
    assert "model.value.paid_amount=" not in body


def test_apply_diff_exists():
    """绿色箭头要走 `applyDiff()`（用户主动点击才生效）。"""
    p = FE / "components" / "EditDialog.vue"
    src = p.read_text(encoding="utf-8")
    assert "function applyDiff" in src, "缺少 applyDiff（箭头点击处理）"
    assert "er-ocr-apply" in src, "缺少绿色箭头按钮"


# ---------------------------------------------------------------------------
# 5. ★ fieldMap 必须有 paid_amount（这次踩的坑）
# ---------------------------------------------------------------------------


def test_field_map_has_paid_amount():
    """★★ `chargeFieldMap` 必须包含 `paid_amount`。

    **这是「绿色箭头不出现」的真正原因**（2026-12-11 第二次报障）：

        const mapping = props.fieldMap;
        const sources = Object.entries(mapping);
        for (const [formKey, src] of sources) {
          const field = props.fields.find((f) => f.key === formKey);
          if (!field) continue;
          ...
        }

    `markDiffs` **只遍历映射表里的键**。上一轮我只在 `fields`（表单字段）
    里加了 `paid_amount`，映射表没加 → 根本不遍历 → 永远不生成 diff
    → 绿色箭头永远不出现。

    ⚠ 这个错误很难从代码里看出来：`fields` 有、表单也渲染了、
      数据也确实传到了前端，但就是不显示箭头。
    """
    p = FE / "admin" / "views" / "AdminCharging.vue"
    src = p.read_text(encoding="utf-8")
    m = re.search(r"const chargeFieldMap = \{(.*?)\};", src, re.S)
    assert m, "找不到 chargeFieldMap"
    body = m.group(1)
    assert "paid_amount" in body, (
        "chargeFieldMap 缺 paid_amount → markDiffs 不会遍历它 → 绿色箭头不出现"
    )


def test_field_map_maps_to_displayed_paid():
    """★ 映射源必须是 `displayed_paid`（不是 `paid_amount`）。

    只有用提示字段名，才能守住「解析结果不含 paid_amount」这条红线。
    如果映射写成 `paid_amount: "paid_amount"`，
    就意味着 `fields` 里要放一个叫 paid_amount 的键 —— 那是破红线的前兆。
    """
    p = FE / "admin" / "views" / "AdminCharging.vue"
    src = p.read_text(encoding="utf-8")
    m = re.search(r"const chargeFieldMap = \{(.*?)\};", src, re.S)
    body = m.group(1)
    # ⚠ 只看**赋值行**：注释里也提到了 paid_amount，
    #   直接拿"第一个含 paid_amount 的行"会命中注释（踩过）。
    line = next(
        (
            ln for ln in body.splitlines()
            if ln.strip().startswith("paid_amount")
        ),
        "",
    )
    assert line, f"chargeFieldMap 里找不到 paid_amount 的赋值行：{body[:200]}"
    assert "displayed_paid" in line, (
        f"paid_amount 的映射源应为 displayed_paid，实际那行是：{line.strip()!r}"
    )


def test_frontend_merges_with_displayed_paid_key():
    """★ 前端合并时要用 `displayed_paid` 键名（与映射表一致）。"""
    p = FE / "components" / "EditDialog.vue"
    src = p.read_text(encoding="utf-8")
    assert "fields.displayed_paid =" in src, (
        "应把 displayed.paid_amount 合并为 fields.displayed_paid"
    )
    # 不许再写成 fields.paid_amount（键名不一致会导致取不到值）
    assert "fields.paid_amount =" not in src, (
        "不许合并成 fields.paid_amount —— 与 chargeFieldMap 的源名不一致"
    )

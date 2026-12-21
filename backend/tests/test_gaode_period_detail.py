"""高德车服「时段收费明细」版式（2026-12-06 用户报）。

用户原话：
    「充电订单ID 4和6，订单号无法识别，充电量和时长识别错误（没有累加）。
      电费和服务费识别正确（多组累加）。」

三处 bug
========

**① 订单号识别不出来**（`order_no = None`）

原文里标签被 OCR **拆成两行**：

    高德订单                    ← 标签上半截
    163007892789614507676964复制  ← 值
    编号                        ← 标签下半截

    「运营商订」+「单编号」= 完整标签（同理）

`_extract_order_no` 只按**单行** `startswith` 匹配完整别名，
两半各自都不匹配 → 整条订单号丢失 → 留空转人工。
用户是**手动编辑补进去**的。

**② 电量 / 时长没有累加**

    总充电度数：12.33度     ← 时段 1
    充电时长：17分钟
    总充电度数：17.31度     ← 时段 2
    充电时长：30分钟
    总充电度数：1.26度      ← 时段 3
    充电时长：10分钟

`_pick` 只返回**第一个**匹配 → 只拿到时段 1（12.33 / 17）。
真值应为 12.33+17.31+1.26=30.90 度、17+30+10=57 分钟。

**③ 电费 / 服务费取成了「单价」**（用户没报，但更严重）

    电费（￥0.43/度）：￥5.32
          ↑单价                ↑这一段真正的电费

`_money_of` 先看到同行的 `0.43` → 实测 electricity_fee=0.43。
真值 13.32 是各段相加。

修复
====
1. 新增「高德订单编号 / 高德订单 / 高德单号」别名
2. 新增 `_label_by_two_lines()`：识别被拆成两半的标签
3. 新增 `_period_detail_segment()` + `_sum_period_details()`：
   限定「时段收费明细」段落范围，段内电量/时长/电费/服务费**分别累加**
4. 时段累加结果优先于 `_pick`

⚠ 为什么必须限定段落范围：
   段外的「电费 ￥13.32」是**合计**，段内的是**分时段**。
   混在一起会把合计再算一遍。
"""

from __future__ import annotations

import pytest

from app.services.generic_charging_parser import (
    _period_detail_segment,
    _sum_period_details,
    parse_generic_order,
)

#: 用户报的 ID#6 真实原文（3 个时段）
GAODE_ID6 = """已完成
感谢您的支持，期待您再次使用高德充电服务
信用付信息
本单使用芝麻免密付款￥14.96，已自动从您的支付宝
账户扣款
费用信息
应付金额
￥17.96
电费
￥13.32
服务费
￥4.64
高德优惠
-￥3.00
实付金额
￥14.96
时段收费明细
总充电度数：12.33度
充电时间：2026/12/0501:43-2026/12/0502:00
充电时长：17分钟
电费（￥0.43/度）：￥5.32
服务费（￥0.15/度）：￥1.85
总充电度数：17.31度
充电时间：2026/12/0502:00-2026/12/0502:30
充电时长：30分钟
电费（￥0.43/度）：￥7.46
服务费（￥0.15/度）：￥2.60
总充电度数：1.26度
充电时间：2026/12/0502:30-2026/12/0502:40
充电时长：10分钟
电费（￥0.43/度）：￥0.54
服务费（￥0.15/度）：￥0.19
收起全部^
订单信息
高德订单
163041074769434581094317 复制
编号
运营商订
7916785238589854381050725
复制
单编号
充电开始
2026/12/05 01:43:15
时间
充电结束
2026/12/05 02:40:23
时间
"""

#: 用户报的 ID#4 真实原文（2 个时段）
GAODE_ID4 = """已完成
费用信息
应付金额
￥22.14
电费
￥16.55
服务费
￥5.59
高德优惠
-￥3.00
实付金额
￥19.14
时段收费明细
总充电度数：16.75度
充电时间：2026/12/0308:36-2026/12/0309:00
充电时长：24分钟
电费（￥0.65/度）：￥10.91
服务费（￥0.22/度）：￥3.69
总充电度数：8.65度
充电时间：2026/12/0309:00-2026/12/0309:29
充电时长：29分钟
电费（¥0.65/度）：￥5.64
服务费（￥0.22/度）：￥1.90
收起全部^
订单信息
高德订单
163007892789614507676964复制
编号
运营商订
7916965630383214309690962
复制
单编号
充电开始
2026/12/03 08:36:17
时间
充电结束
2026/12/0309:29:06
时间
"""


# ---------------------------------------------------------------------------
# 1. 订单号：标签被拆成两行
# ---------------------------------------------------------------------------


def test_order_no_when_label_split_two_lines():
    """★ 订单号标签被 OCR 拆成两行时，仍要取到值。

    原实现只按单行匹配完整别名 → 两半都不匹配 → 整条丢失。
    """
    o = parse_generic_order(GAODE_ID6, reference_date=None)
    assert o.order_no == "163041074769434581094317", (
        f"应取到高德订单编号，实际 {o.order_no!r}"
    )


def test_order_no_id4():
    """ID#4 同理。"""
    o = parse_generic_order(GAODE_ID4, reference_date=None)
    assert o.order_no == "163007892789614507676964"


def test_order_no_prefers_gaode_over_operator():
    """有两个编号时取「高德订单编号」（用户 2026-12-06 确认选 1）。

    原文里还有「运营商订单编号」7916785238589854381050725，
    不该取那个。
    """
    o = parse_generic_order(GAODE_ID6, reference_date=None)
    assert o.order_no != "7916785238589854381050725"
    assert len(o.order_no) == 24


# ---------------------------------------------------------------------------
# 2. 电量 / 时长：多时段累加
# ---------------------------------------------------------------------------


def test_energy_accumulated_three_periods():
    """★ 3 个时段电量必须相加：12.33 + 17.31 + 1.26 = 30.90。"""
    o = parse_generic_order(GAODE_ID6, reference_date=None)
    assert o.energy_kwh == pytest.approx(30.90, abs=1e-6), (
        f"应累加为 30.90，实际 {o.energy_kwh}（只取了第一段 12.33）"
    )


def test_duration_from_times_not_period_sum():
    """★ 时长用**起止时间**算，不用时段累加（2026-12-10 用户定口径）。

    ⚠ 口径变更原因：
      时段明细里每个时段只写整分钟（`17分钟` / `30分钟` / `10分钟`），
      累加得 57.0 —— 是整数，丢掉了秒级精度。
      而按起止时间相减得 57.13（含秒），与其他所有订单口径一致。

      用户要求「充电时长全部保留 2 位小数」，所以统一走起止时间。
      时段累加值仍在 `out.sourced["duration_period_sum"]` 里可查。
    """
    o = parse_generic_order(GAODE_ID6, reference_date=None)
    # 起止时间算出来的值（含秒）
    assert o.duration_minutes == pytest.approx(57.13), (
        f"应按时长 57.13（起止时间），实际 {o.duration_minutes}"
    )
    # 时段累加值仍可查，只是不作为时长来源
    assert o.sourced.get("duration_period_sum") == pytest.approx(57.0), (
        "时段累加值应保留在 sourced 里以便核对"
    )


def test_energy_accumulated_two_periods():
    """ID#4：16.75 + 8.65 = 25.40。"""
    o = parse_generic_order(GAODE_ID4, reference_date=None)
    assert o.energy_kwh == pytest.approx(25.40, abs=1e-6)


def test_duration_from_times_two_periods():
    """ID#4：时段累加 24+29=53，但时长取起止时间 52.82。"""
    o = parse_generic_order(GAODE_ID4, reference_date=None)
    assert o.duration_minutes == pytest.approx(52.82), (
        f"应按时长 52.82（起止时间），实际 {o.duration_minutes}"
    )
    assert o.sourced.get("duration_period_sum") == pytest.approx(53.0)


# ---------------------------------------------------------------------------
# 3. 电费 / 服务费：不能被「单价」抢走
# ---------------------------------------------------------------------------


def test_electricity_fee_not_unit_price():
    """★ 「电费（￥0.43/度）：￥5.32」里，0.43 是单价，5.32 才是电费。

    原实现取到 0.43（同行先出现），累加后应是 5.32+7.46+0.54=13.32。
    """
    o = parse_generic_order(GAODE_ID6, reference_date=None)
    assert o.electricity_fee == pytest.approx(13.32), (
        f"应累加为 13.32，实际 {o.electricity_fee}（取成了单价 0.43）"
    )


def test_service_fee_accumulated():
    """服务费同理：1.85 + 2.60 + 0.19 = 4.64。"""
    o = parse_generic_order(GAODE_ID6, reference_date=None)
    assert o.service_fee == pytest.approx(4.64)


def test_fees_balance_with_total():
    """电费+服务费应等于总额（勾稽通过，无 warning）。

    #6: 13.32 + 4.64 = 17.96 = 总额 ✅
    #4: 16.55 + 5.59 = 22.14 = 总额 ✅
    """
    for text in (GAODE_ID4, GAODE_ID6):
        o = parse_generic_order(text, reference_date=None)
        total = round(o.electricity_fee + o.service_fee, 2)
        assert total == pytest.approx(o.total_amount, abs=0.02), (
            f"电费+服务费={total} 与总额={o.total_amount} 不符"
        )


# ---------------------------------------------------------------------------
# 4. 段落识别本身
# ---------------------------------------------------------------------------


def test_segment_extracted():
    """能切出「时段收费明细」那一段。"""
    lines = GAODE_ID6.splitlines()
    seg = _period_detail_segment(lines)
    assert seg, "应该切出段落"
    assert any("总充电度数" in ln for ln in seg)
    # 段外内容不该进来
    assert not any("应付金额" in ln for ln in seg), "段前的合计不该被包含"


def test_segment_empty_when_no_section():
    """没有这个版式 → 空段落（不影响其它平台）。"""
    assert _period_detail_segment(["订单总额", "12.34元"]) == []


def test_sum_details_counts_all():
    """累加函数直接验算。"""
    lines = GAODE_ID6.splitlines()
    seg = _period_detail_segment(lines)
    elec, svc, kwh, dur = _sum_period_details(seg)
    assert elec == pytest.approx(13.32)
    assert svc == pytest.approx(4.64)
    assert kwh == pytest.approx(30.90)
    assert dur == pytest.approx(57.0)


def test_sum_empty_segment():
    """空段落返回四个 None（不编造 0）。"""
    assert _sum_period_details([]) == (None, None, None, None)


# ---------------------------------------------------------------------------
# 5. 不破坏其它版式
# ---------------------------------------------------------------------------


def test_plain_layout_still_works():
    """普通版式（无时段明细）不受影响。"""
    text = """订单编号
2611293456169600丨复制
订单总额
21.80元
电费
15.86元
服务费
5.94元
合计充电电量
27.048度
充电时长
50分钟
充电站
巳子未庚卯戌充电站
电桩编号
4601763270907401丨复制
"""
    o = parse_generic_order(text, reference_date=None)
    assert o.order_no == "2611293456169600"
    assert o.energy_kwh == pytest.approx(27.048)
    assert o.duration_minutes == pytest.approx(50.0)
    assert o.electricity_fee == pytest.approx(15.86)
    assert o.service_fee == pytest.approx(5.94)


def test_hour_unit_in_period():
    """时段时长支持「1小时30分钟」写法。"""
    seg = [
        "总充电度数：10.00度",
        "充电时长：1小时30分钟",
    ]
    elec, svc, kwh, dur = _sum_period_details(seg)
    assert dur == pytest.approx(90.0)

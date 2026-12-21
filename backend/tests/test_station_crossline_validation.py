"""跨行拼接的站名不能被判「编造」（2026-12-02 用户报）。

用户原话：
    「我放了一个新图片 测试自动入库的。
      1、为什么没有自动入库。」

排查过程
========
解析器**已经正确**拼出了站名：

    total_amount = 16.22   ✅
    station_name = 戊未庚丑子癸庚亥子辛戌酉午己充电站   ✅
    energy_kwh   = 27.9341 ✅

但验证层把它拦下来了：

    string_not_in_source: 字段「station_name」的值「戊未庚丑子癸庚亥子辛戌酉午
    戌酉午己充电站」在 OCR 原文中复现不出来（疑似编造）

原文结构：

    37  戊未庚丑子癸庚亥子辛戌酉午      ← 站名上半段
    38  充电场站                       ← 标签
    39  OPEC                          ← 噪声（「站」被读歪）
    40  己充电站                       ← 站名下半段

`_string_reproducible()` 原来只有三招，全都不成立：
  · 整串不在原文（被 38/39 行插断）
  · 去标签后仍是两段分离
  · 4 字切块「院区充电」跨越第 37/40 行，拼不出来

于是正确记录被当成「编造」，一条完好的订单被拦进人工队列。

修法
====
新增第 4 招：**跨行 + 中间夹标签/噪声的贪心前缀匹配**。

    blob = 「…合成前缀」+「充电场站」+「OPEC」+「己充电站」
    key  = 「…合成前缀」+            +「己充电站」

    逐字符推进：前 13 字直接命中，跳过「充电场站OPEC」，再命中「己充电站」

⚠ 必须同时保证**不误放编造值** —— 这是本文件下半部分的重点。
"""

from __future__ import annotations

import pytest

from app.services.ocr_validation import _string_reproducible

#: 用户报的那张图的真实原文片段
REAL_TEXT = """戊未庚丑子癸庚亥子辛戌酉午
充电场站
OPEC
己充电站
戌酉午己充电站-直流-5号
终端名称
"""

#: 解析器正确拼出的站名
REAL_STATION = "戊未庚丑子癸庚亥子辛戌酉午己充电站"


# ---------------------------------------------------------------------------
# 1. 正确值必须通过
# ---------------------------------------------------------------------------


def test_cross_line_span_with_label_and_noise():
    """★ 跨行 + 中间夹标签 + 中间夹噪声 → 仍算可复现。"""
    assert _string_reproducible(REAL_STATION, REAL_TEXT) is True


def test_simple_cross_line_still_works():
    """普通两行断开（老场景）不受影响。"""
    text = "午酉子癸辰亥午癸寅酉丙己庚乙壬充电\n站\n"
    assert _string_reproducible("午酉子癸辰亥午癸寅酉丙己庚乙壬充电站", text)


def test_single_line_still_works():
    """单行完整（最常见）不受影响。"""
    text = "充电站\n巳子未庚卯戌充电站>\n"
    assert _string_reproducible("巳子未庚卯戌充电站", text)


def test_order_no_style_value():
    """数字串仍正常判定。"""
    text = "订单编号\n2612027258161618\n"
    assert _string_reproducible("2612027258161618", text)


# ---------------------------------------------------------------------------
# 2. 编造值必须拦住（防过度放宽）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fake", [
    "张三家的充电站",
    "完全编造的站名",
    "火星基地充电站",
    "别处的充电站",
    "戊未庚丑子癸庚亥子辛戌酉午己充电站分站",   # 多了「分站」
])
def test_fabricated_values_rejected(fake):
    """★ 编造的站名不能被放过 —— 否则「疑似编造」这道防线就废了。"""
    assert _string_reproducible(fake, REAL_TEXT) is False, (
        f"{fake!r} 是编造的，不该被判为可复现"
    )


def test_short_substring_is_reproducible():
    """合成站名前缀确实出现在样例原文里 → 算可复现。

    验证层拦的是「原文里根本没有的字」，不是「短」；
    站名太短另有 `station_truncated` / 长度类检查兜底。
    """
    assert _string_reproducible("戊未庚丑", REAL_TEXT) is True


def test_completely_unrelated_text():
    """原文完全无关 → 任何值都不该通过。"""
    text = "今天天气不错\n吃了碗面\n"
    assert _string_reproducible("巳子未庚卯戌充电站", text) is False


def test_empty_text_short_circuits():
    """没原文时不做判断（`_check_strings_in_text` 已提前返回）。"""
    # 空文本不会走到这里，但函数自身不该崩
    assert _string_reproducible("任意值", "") is False


# ---------------------------------------------------------------------------
# 3. 贪心匹配的边界
# ---------------------------------------------------------------------------


def test_greedy_does_not_match_out_of_order():
    """★ 跳字必须「按顺序」，不能乱序拼凑。

    值里的字必须按原顺序出现在 blob 里。
    """
    from app.services.ocr_validation import _greedy_prefix_consume

    # 乱序：blob 里字都有，但顺序不对
    assert _greedy_prefix_consume("甲乙丙丁", "甲丙乙丁") is False
    # 顺序正确
    assert _greedy_prefix_consume("甲乙丙丁", "甲乙丙丁") is True


def test_greedy_limits_skipped_chars():
    """跳过的字符不能太多（超过 key 长度一半就放弃）。"""
    from app.services.ocr_validation import _greedy_prefix_consume

    # key 很短，中间插了一大堆无关字符 → 不该算同一段
    assert _greedy_prefix_consume("甲乙", "甲" + "X" * 30 + "乙") is False


def test_greedy_requires_prefix_from_start():
    """必须从 blob 里「已经开始匹配」之后才算跳过，开头乱码不影响。"""
    from app.services.ocr_validation import _greedy_prefix_consume

    # blob 前面有无关内容，但 key 能从中间开始完整命中
    assert _greedy_prefix_consume("甲乙丙", "无关甲乙丙") is True


# ---------------------------------------------------------------------------
# 4. 端到端：那张图现在应该通过验证
# ---------------------------------------------------------------------------


def test_validation_passes_for_reported_image():
    """★ 完整跑一遍 `validate_order`，station_name 不该再报 string_not_in_source。

    ⚠ 必须用**完整原文**（金额、订单号那些行也得在里面），
      否则会连带报 not_in_source / order_no_not_in_source ——
      那是测试数据不完整，不是验证层的锅。
    """
    from datetime import date, datetime

    from app.services.ocr_validation import validate_order

    # 用户那张图的完整原文
    full_text = """历史订单详情
充电单号
26120272581616181复制
16.22
元
已支付
正常结算
费用信息
个人账户
16.22元
订单总额
电费
12.04元
服务费
4.18元
16.22元
实付金额
支付方式
支付宝小程序
充电信息
12月02日
55分钟
04:39起
05:34止
SOC 28%
SOC100%
充电车辆
测AD00000
27.9341 度 kWh
合计充电电量
终端信息
辅助电源
12/24V
戊未庚丑子癸庚亥子辛戌酉午
充电场站
OPEC
己充电站
戌酉午己充电站-直流-5号
终端名称
46010789818961011复制
电桩编号
"""
    fields = {
        "order_no": "2612027258161618",
        # ⚠ 用真正的 date/datetime 对象：
        #   传字符串会被 `bad_date_type` 拦下，跟本次要测的东西无关
        "charge_date": date(2026, 12, 2),
        "start_time": datetime(2026, 12, 2, 4, 39),
        "end_time": datetime(2026, 12, 2, 5, 34),
        "total_amount": 16.22,
        "electricity_fee": 12.04,
        "service_fee": 4.18,
        "energy_kwh": 27.9341,
        "duration_minutes": 55.0,
        "start_soc": 28.0,
        "end_soc": 100.0,
        "station_name": REAL_STATION,
        "charger_id": "4601078981896101",
    }
    report = validate_order(fields, full_text)

    codes = [i.code for i in report.errors]
    assert "string_not_in_source" not in codes, (
        f"站名是跨行拼出来的真值，不该报「编造」。实际错误："
        f"{[(i.code, i.message) for i in report.errors]}"
    )

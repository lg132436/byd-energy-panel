"""桩号提取：顺序颠倒 + 16 位误截（2026-11-30）。

两个问题都出自同一张图（Screenshot_20261116_000000，石化易电）：

**① 标签和值顺序颠倒**
    分段识别（`ocr_engine.SPLIT_HEIGHT_THRESHOLD`）会改变行的顺序：

        旧（整图）            新（分段）
        41 电桩编号           41 4601343478587178丨复制
        42 4601343478587…     42 电桩编号

    原逻辑只向下找值，标签在末尾时取不到 → `charger_id = None`。
    用户截图里明确显示应该有 `4601343478587178`。

**② 16 位完整号码被误截**
    `4601343478587178` 是 16 位完整号码，但 `_strip_pipe_tail` 看到
    「末位是 1 + 原行有复制 + 去掉末位是 15 位（也在标准集合）」就截成了
    `460134347858717`，少了一位。

    数据依据（语料 220 张带「复制」标记的数字）：
        16 位 112 个 ← 主流，是完整号码
        17 位  55 个 ← **全部**末位都是 `1`，即「16 位 + 丨误读」
"""

from __future__ import annotations

import pytest

from app.services import generic_charging_parser as gcp


# ---------------------------------------------------------------------------
# ① 标签后没有值 → 回看上一行
# ---------------------------------------------------------------------------


REVERSED_LAYOUT = """历史订单详情
充电场站
未子酉戊丙丑申亥停车场充电
OpEC
站
终端名称
丙丑申亥停车场充电站-直流-2号
4601343478587178丨复制
电桩编号
合计充电电量
28.6060 度 kWh
"""


def test_charger_id_found_when_value_precedes_label():
    """★ 值在标签**之前**（分段识别导致顺序颠倒）也要能取到。"""
    out = gcp.parse_generic_order(REVERSED_LAYOUT, reference_date=None)
    assert out.charger_id == "4601343478587178", (
        f"应回看上一行取桩号，实际 {out.charger_id!r}"
    )


def test_charger_id_normal_order_still_works():
    """标签在前、值在后（正常顺序）不能受影响。"""
    text = """电桩编号
4601343478587178丨复制
充电场站
某充电站
"""
    out = gcp.parse_generic_order(text, reference_date=None)
    assert out.charger_id == "4601343478587178"


def test_charger_id_consecutive_labels_values_below():
    """标签连排、值在下（云快充类）：桩号要取第 2 个值，不能拿订单号。

    用户 2026-12-16（OCR 异常 56/66）：
        订单编号
        电桩编号
        2512011672987251        ← 订单号
        3201101218905001        ← 桩号
    原来只看标签下一行 → charger_id == order_no → order_no_is_charger_id。
    """
    text = """已支付
正常结算
订单编号
电桩编号
2512011672987251
3201101218905001
充电信息
"""
    out = gcp.parse_generic_order(text, reference_date=None)
    assert out.order_no == "2512011672987251"
    assert out.charger_id == "3201101218905001", out.charger_id


def test_charger_id_not_taken_from_far_away():
    """回看只能看紧邻的上一行，不能乱抓远处数字。"""
    text = """订单编号
2601011432581245
充电电量
5.98度
电桩编号
"""
    out = gcp.parse_generic_order(text, reference_date=None)
    # 上一行是「5.98度」，不该被当成桩号
    assert out.charger_id != "5.98"


# ---------------------------------------------------------------------------
# ② 16 位完整号码不能被截
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("value,raw,want", [
    # 16 位完整号码 + 复制标记 → **不截**
    ("4601343478587178", "4601343478587178丨复制", "4601343478587178"),
    ("2026020576905802", "2026020576905802复制", "2026020576905802"),
    ("4601343478587177", "4601343478587177复制", "4601343478587177"),
    # 17 位 = 16 位 + 丨误读 → 截
    ("46016147250187091", "46016147250187091复制", "4601614725018709"),
    ("46017098923694111", "46017098923694111复制", "4601709892369411"),
    ("46013434785878711", "46013434785878711复制", "4601343478587871"),
])
def test_pipe_tail_decision(value, raw, want):
    """16 位不截、17 位截 —— 这是语料实测的规律。"""
    assert gcp._strip_pipe_tail(value, raw) == want


def test_16_digit_never_truncated():
    """★ 长度已是标准的，一律不截（防止吃掉真实数字）。"""
    for length in sorted(gcp.CHARGER_STD_LENS):
        num = "4" * (length - 1) + "1"      # 以 1 结尾
        raw = f"{num}复制"
        assert gcp._strip_pipe_tail(num, raw) == num, (
            f"{length} 位号码以 1 结尾时被误截了"
        )


def test_no_copy_mark_no_truncation():
    """没有「复制」标记 → 不截（没有粘连证据）。"""
    assert gcp._strip_pipe_tail("46016147250187091", "46016147250187091") == \
        "46016147250187091"


def test_non_standard_length_still_handled():
    """非标准长度（如 17 位）仍按老规则截断。"""
    assert gcp._strip_pipe_tail(
        "46016147250187091", "46016147250187091复制"
    ) == "4601614725018709"


# ---------------------------------------------------------------------------
# 组合验证：那张图的完整结果
# ---------------------------------------------------------------------------


def test_full_result_for_reported_image():
    """用户报的那张图：站名和桩号都要对。"""
    text = """历史订单详情
充电单号
26111649490143041
充电信息
未子酉戊丙丑申亥停车场充电
充电场站
OpEC
站
终端名称
丙丑申亥停车场充电站-直流-2号
4601343478587178丨复制
电桩编号
合计充电电量
28.6060 度 kWh
充电开始时间
2026-11-16 02:12:49
充电结束时间
2026-11-16 03:47:05
充电时长
94分钟
充电开始SOC
23%
充电结束SOC
95%
订单总额
32.69元
电费
21.55元
服务费
11.14元
"""
    from datetime import date

    out = gcp.parse_generic_order(
        text, reference_date=date(2026, 11, 16), platform="石化易电"
    )
    assert out.station_name == "未子酉戊丙丑申亥停车场充电站"
    assert out.charger_id == "4601343478587178"

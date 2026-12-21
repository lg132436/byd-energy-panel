"""试跑界面的四项改进（2026-11-30 用户要求）。

用户原话：
    1.「开始试跑出结果后自动把滚动条拉到最下面。」
    2.「解析结果 缺失的字段要显示出来，留空。」
    3.「依据行号 / 置信度 全是 —。而且左边 OCR 结果也没标注出行号。」
    4.「OCR 结果 ocr-meta 没有限制宽度，干扰到右边了，直接把 ocr-meta 删除不要了」

其中 **第 3 条的后半段（依据行号全是 —）是后端问题**：
本地解析器不产出 `evidence`，所以界面上那一列永远是空的。
本文件测的是这个后端修复（`build_evidence` 反查）。

前端三项（滚动、缺失留空、删 ocr-meta）靠代码审查 + 人工验收。
"""

from __future__ import annotations

from datetime import date

import pytest

from app.services import generic_charging_parser as gcp

#: 真实 OCR 行（节选自特来电那张图，坐标无关、只要 text + score）
OCR_LINES = [
    {"text": "充电订单", "score": 0.9994},
    {"text": "已支付", "score": 0.9982},
    {"text": "充电信息", "score": 0.9991},
    {"text": "开始", "score": 0.9950},
    {"text": "05月25日", "score": 1.0},
    {"text": "11:03:29", "score": 0.996},
    {"text": "01时41分", "score": 0.99},
    {"text": "12:44:40", "score": 1.0},
    {"text": "11.519度", "score": 1.0},
    {"text": "¥12.30 ^", "score": 0.878},
    {"text": "￥7.81", "score": 0.904},
    {"text": "￥4.49", "score": 0.924},
    {"text": "订单编号", "score": 0.999},
    {"text": "202605256763212139", "score": 0.999},
    {"text": "充电站", "score": 1.0},
    {"text": "丁庚丑午癸园己充电站>", "score": 0.975},
    {"text": "充电终端", "score": 0.98},
    {"text": "006号交流（4206890567206）》", "score": 0.976},
]

TEXT = "\n".join(ln["text"] for ln in OCR_LINES)


# ---------------------------------------------------------------------------
# 1. build_evidence 能把字段反查到行号
# ---------------------------------------------------------------------------


def test_build_evidence_locates_fields():
    """★ 每个字段都要能找到它来自第几行。"""
    parsed = gcp.parse_generic_order(
        TEXT, reference_date=date(2026, 5, 25), platform="特来电"
    )
    ev = gcp.build_evidence(parsed, OCR_LINES)

    # 订单号在第 13 行（0-based）
    assert "order_no" in ev
    assert ev["order_no"]["evidence_lines"] == [13]
    assert "202605256763212139" in ev["order_no"]["source_text"]

    # 终端编号
    assert "charger_id" in ev
    assert ev["charger_id"]["evidence_lines"] == [17]

    # 电量
    assert "energy_kwh" in ev
    assert ev["energy_kwh"]["evidence_lines"] == [8]


def test_evidence_has_confidence():
    """置信度取 OCR 对该行的识别分数，格式化成百分比。"""
    parsed = gcp.parse_generic_order(
        TEXT, reference_date=date(2026, 5, 25), platform="特来电"
    )
    ev = gcp.build_evidence(parsed, OCR_LINES)

    conf = ev["energy_kwh"]["confidence"]
    assert conf.endswith("%")
    assert float(conf.rstrip("%")) == pytest.approx(100.0, abs=0.5)


def test_evidence_source_text_provided():
    """要带原文片段，人工核对时不用去左边翻。"""
    parsed = gcp.parse_generic_order(
        TEXT, reference_date=date(2026, 5, 25), platform="特来电"
    )
    ev = gcp.build_evidence(parsed, OCR_LINES)
    for field, meta in ev.items():
        assert meta.get("source_text"), f"{field} 没有 source_text"


def test_evidence_line_numbers_are_zero_based():
    """行号是 0-based（前端显示时 +1）。"""
    parsed = gcp.parse_generic_order(
        TEXT, reference_date=date(2026, 5, 25), platform="特来电"
    )
    ev = gcp.build_evidence(parsed, OCR_LINES)
    for meta in ev.values():
        for n in meta["evidence_lines"]:
            assert 0 <= n < len(OCR_LINES)


def test_evidence_empty_inputs():
    """没有 OCR 行 / 没有字段时返回空，不报错。"""
    parsed = gcp.parse_generic_order(TEXT, reference_date=None)
    assert gcp.build_evidence(parsed, []) == {}

    empty = gcp.ParsedGenericOrder()
    assert gcp.build_evidence(empty, OCR_LINES) == {}


# ---------------------------------------------------------------------------
# 2. 多形态匹配（关键：解析值 ≠ 原文写法）
# ---------------------------------------------------------------------------


def test_float_matches_various_decimals():
    """金额 `12.3` 要能匹配原文的 `12.30`。"""
    parsed = gcp.ParsedGenericOrder(total_amount=12.3)
    lines = [{"text": "¥12.30", "score": 0.9}]
    ev = gcp.build_evidence(parsed, lines)
    assert "total_amount" in ev, "12.3 应该能匹配 12.30"


def test_float_integer_matches_plain():
    """整数金额（如 100.0）要能匹配原文的 `100`。"""
    parsed = gcp.ParsedGenericOrder(total_amount=100.0)
    lines = [{"text": "合计 100 元", "score": 0.9}]
    assert "total_amount" in gcp.build_evidence(parsed, lines)


def test_datetime_matches_time_only_line():
    """datetime 要能匹配原文里只有时刻的行（`11:03:29`）。"""
    from datetime import datetime

    parsed = gcp.ParsedGenericOrder(
        start_time=datetime(2026, 5, 25, 11, 3, 29)
    )
    lines = [{"text": "11:03:29", "score": 0.99}]
    ev = gcp.build_evidence(parsed, lines)
    assert "start_time" in ev


def test_date_matches_chinese_format():
    """date 要能匹配 `05月25日` 这种中文写法。"""
    parsed = gcp.ParsedGenericOrder(charge_date=date(2026, 5, 25))
    lines = [{"text": "05月25日", "score": 1.0}]
    assert "charge_date" in gcp.build_evidence(parsed, lines)


def test_datetime_matches_full_format():
    """带日期的完整写法也要能匹配。"""
    from datetime import datetime

    parsed = gcp.ParsedGenericOrder(
        start_time=datetime(2026, 5, 25, 11, 3, 29)
    )
    lines = [{"text": "2026-05-25 11:03:29", "score": 0.99}]
    assert "start_time" in gcp.build_evidence(parsed, lines)


# ---------------------------------------------------------------------------
# 3. 找不到时不影响其它字段
# ---------------------------------------------------------------------------


def test_missing_field_not_in_evidence():
    """原文里根本没有的字段，不出现在 evidence 里（前端显示 —）。"""
    parsed = gcp.parse_generic_order(
        TEXT, reference_date=date(2026, 5, 25), platform="特来电"
    )
    ev = gcp.build_evidence(parsed, OCR_LINES)
    # 这张图没有 SOC 信息
    assert "start_soc" not in ev
    assert "end_soc" not in ev


def test_partial_coverage_is_ok():
    """覆盖不全不能报错，只是那些字段没有依据。"""
    parsed = gcp.parse_generic_order(
        TEXT, reference_date=date(2026, 5, 25), platform="特来电"
    )
    ev = gcp.build_evidence(parsed, OCR_LINES)
    assert 0 < len(ev) <= len(parsed.mapped_fields())


def test_first_hit_wins():
    """同一个值出现在多处时，取第一个命中的行。"""
    parsed = gcp.ParsedGenericOrder(total_amount=12.3)
    lines = [
        {"text": "¥12.30 ^", "score": 0.878},   # 第一个
        {"text": "￥12.30", "score": 0.916},    # 第二个
    ]
    ev = gcp.build_evidence(parsed, lines)
    assert ev["total_amount"]["evidence_lines"] == [0]

"""APP 三项费用勾稽校验测试（用户 2026-11-15 决定 (c)）。

规则：
  * 电费 + 燃油费 = 总费用
  * 差额 > 0.5 元 → 记 warning + 生成通知 payload
  * **绝不自动修正**（实测多解，且减法推导会编造数据）
"""

import pytest

from app.services.monthly_parser import (
    FEE_MISMATCH_TOLERANCE,
    check_fee_balance,
    fee_mismatch_notice_payload,
    parse_monthly_report,
)


# ---------------------------------------------------------------------------
# 阈值常量
# ---------------------------------------------------------------------------

def test_tolerance_is_half_yuan():
    """阈值是 0.5 元（用户 2026-11-15 从 0.15 上调）。

    0.5 意味着 0.15~0.49 的识别误差会被放过，只抓 0.50 及以上。
    """
    assert FEE_MISMATCH_TOLERANCE == 0.5


# ---------------------------------------------------------------------------
# check_fee_balance 核心逻辑
# ---------------------------------------------------------------------------

def test_balance_exact_match():
    """完全相等 → ok。"""
    r = check_fee_balance(246.19, 198.80, 444.99)
    assert r["status"] == "ok"
    assert r["diff"] == pytest.approx(0.0, abs=1e-9)


def test_balance_within_tolerance():
    """差额 0.15（APP 自身舍入）→ ok，不告警。"""
    r = check_fee_balance(76.17, 155.20, 231.52)  # 真实 2026-06 数据
    assert r["status"] == "ok"
    assert r["diff"] == pytest.approx(-0.15, abs=1e-9)


def test_balance_mismatch_detected():
    """差额远超 0.5 → mismatch。"""
    r = check_fee_balance(198.80, 198.60, 444.99)
    assert r["status"] == "mismatch"
    assert r["diff"] == pytest.approx(-47.59, abs=0.01)


def test_balance_just_over_tolerance():
    """刚好超过 0.5（0.60）→ mismatch。"""
    r = check_fee_balance(246.79, 198.80, 444.99)  # 246.79+198.80-444.99=+0.60
    assert r["status"] == "mismatch"


def test_balance_just_within_tolerance():
    """刚好在 0.5 以内（0.49）→ ok，不告警。"""
    r = check_fee_balance(246.68, 198.80, 444.99)  # +0.49
    assert r["status"] == "ok"


def test_balance_detects_digit_transposition():
    """数字换位误读：246.19 → 246.91，差额 +0.72，必须抓到。"""
    r = check_fee_balance(246.91, 198.80, 444.99)
    assert r["status"] == "mismatch"
    assert r["diff"] == pytest.approx(0.72, abs=0.01)


def test_balance_detects_confusable_digit():
    """形近字误读且差额超 0.5 → 抓到。

    246.19 → 246.79（1 读成 7），差额 +0.60 > 0.5。
    """
    r = check_fee_balance(246.79, 198.80, 444.99)
    assert r["status"] == "mismatch"


def test_small_misread_under_half_yuan_is_missed():
    """⚠ 已知代价：0.20 的误读现在会被放过（阈值 0.5）。

    这条测试是**记录行为**，不是「希望它漏」：
    用户 2026-11-15 明确要求阈值 0.5，取舍是少打扰、可能漏小误差。
    """
    r = check_fee_balance(246.19, 198.60, 444.99)   # 差额 -0.20
    assert r["status"] == "ok"


def test_balance_detects_decimal_shift():
    """小数点丢失：444.99 → 44.99。"""
    r = check_fee_balance(246.19, 198.80, 44.99)
    assert r["status"] == "mismatch"
    assert abs(r["diff"]) > 300


def test_balance_empty_when_missing():
    """任一为 None → empty，不告警。"""
    for args in (
        (None, 198.80, 444.99),
        (246.19, None, 444.99),
        (246.19, 198.80, None),
        (None, None, None),
    ):
        r = check_fee_balance(*args)
        assert r["status"] == "empty"
        assert r["diff"] is None


def test_balance_never_modifies_values():
    """校验函数只返回结果，**不修改传入值**。"""
    el, fu, tot = 246.91, 198.80, 444.99
    before = (el, fu, tot)
    check_fee_balance(el, fu, tot)
    assert (el, fu, tot) == before


# ---------------------------------------------------------------------------
# 解析器集成
# ---------------------------------------------------------------------------

def test_parser_sets_fee_check_ok():
    """2026-01 真实数据：444.99 = 246.19 + 198.80，应判 ok。"""
    text = """2026年01月
总里程1，528.1kmHEV里程325.0km
总耗电318.2kW·h总耗油28.4L
总费用444.99元
电费246.19元/燃油费198.80元
115.9h
"""
    out = parse_monthly_report(text)
    assert out.fee_check["status"] == "ok"
    assert out.needs_fee_notice is False
    assert fee_mismatch_notice_payload(out) is None


def test_parser_sets_fee_check_mismatch():
    """构造差额 > 0.5 的场景 → mismatch + needs_fee_notice。"""
    text = """2026-06
总里程697.0kmHEV里程228.0km
总耗电100.4kW·h总耗油19.4L
总费用300.00元
电费76.17元/燃油费155.20元
39.5h
"""
    out = parse_monthly_report(text)
    assert out.fee_check["status"] == "mismatch"
    assert out.needs_fee_notice is True
    # 值不能被改
    assert out.app_reference_cost == pytest.approx(300.00)
    assert out.app_electricity_fee == pytest.approx(76.17)
    assert out.app_fuel_fee == pytest.approx(155.20)


def test_parser_real_2026_06_is_ok():
    """真实 2026-06 差 0.15，在容差内，不应告警。"""
    text = """2026-06
总里程697.0kmHEV里程228.0km
总耗电100.4kW·h总耗油19.4L
总费用231.52元
电费76.17元/燃油费155.20元
39.5h
"""
    out = parse_monthly_report(text)
    assert out.fee_check["status"] == "ok"
    assert out.needs_fee_notice is False


# ---------------------------------------------------------------------------
# 通知 payload
# ---------------------------------------------------------------------------

def test_notice_payload_structure():
    """通知内容必须含金额、差额，且明确写「未自动修改」。"""
    text = """2026-06
总费用300.00元
电费76.17元/燃油费155.20元
"""
    out = parse_monthly_report(text)
    p = fee_mismatch_notice_payload(out, source_id=6)

    assert p["category"] == "monthly_fee_mismatch"
    assert p["severity"] == "warning"
    assert "2026-06" in p["title"]
    assert "76.17" in p["message"]
    assert "155.2" in p["message"]
    assert "300" in p["message"]
    # 必须说清楚没有自动改数据
    assert "未自动修改任何数据" in p["message"]
    assert p["source_type"] == "monthly_report"
    assert p["source_id"] == 6
    assert p["detail"]["diff"] == pytest.approx(round(76.17 + 155.20 - 300.00, 2))


def test_notice_payload_none_when_ok():
    """等式成立时不产生通知。"""
    text = """2026-01
总费用444.99元
电费246.19元/燃油费198.80元
"""
    out = parse_monthly_report(text)
    assert fee_mismatch_notice_payload(out) is None


def test_notice_does_not_suggest_correct_value():
    """通知里**不得**给出"正确值应该是多少"的推测（实测无法反推）。"""
    text = """2026-06
总费用300.00元
电费76.17元/燃油费155.20元
"""
    out = parse_monthly_report(text)
    p = fee_mismatch_notice_payload(out)
    msg = p["message"]
    # 不能出现「应为」「应该是」「建议改为」这类推测措辞
    for bad in ("应为", "应该是", "建议改为", "正确值", "已修正"):
        assert bad not in msg

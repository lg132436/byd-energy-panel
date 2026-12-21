"""月报里程/派生字段的解析测试。

背景（用户 2026-11-27）
======================
用户往 `/volume1/photos/APP月报告-2` 丢了一张 IMG_202610.jpg，
自动入库成功，但缺三个字段：
    driving_mileage（行驶里程）
    ev_mileage（EV里程）
    avg_electric_consumption（百公里电耗）

根因有两个，都是真 bug：
1. **OCR 把千分位逗号读成点**：真实 `总里程 1,493.5 km`，
   OCR 读成 `总里程1.493.5km`。旧数字模式 `[\\d,]+\\.?\\d*` 只允许**一个**点，
   遇到 `1.493.5` 在第二个点前停住，后面接 `km` 匹配失败 → 总里程整条取不到。
   （`hev_mileage` 却能取到，因为 `RE_HEV_ONLY` 独立命中 —— 这正是
     「部分字段有、部分没有」这种诡异现象的来源。）
2. **派生字段故意不填**：代码按任务书 6.4 只告警不计算。
   用户 2026-11-27 确认口径成立，改为自动计算。
"""

from __future__ import annotations

import pytest

from app.services import monthly_parser as mp

#: 用户那张图的真实 OCR 原文（关键行，从 NAS ocr_text_cache 取回）
RAW = """13.24
2026-10
1,493.5
86.2h
279.7kn+26.9L
427.78元
里程分析
周
总里程1.493.5kmHEV里程322.0km
能耗分析
总耗电279.7kW-h总耗油26.9L
费用分析
总费用427.78元
电费212.58元/燃油费215.20元
475.1km
数据截止于：11-07"""


# ---------------------------------------------------------------------------
# 1. 千分位逗号被读成点
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("raw,expected", [
    ("1.493.5", 1493.5),      # 点当千分位（用户报的）
    ("2.128.7", 2128.7),      # 四位
    ("12.345.6", 12345.6),    # 五位
    ("1,493.5", 1493.5),      # 正常千分位逗号
    ("1493.5", 1493.5),       # 无分隔
    ("697.0", 697.0),         # 普通小数
    ("0.87", 0.87),           # 真小数（不能被误当千分位）
    ("13.24", 13.24),         # 真小数
    ("1.5", 1.5),             # 1 位小数
])
def test_to_float_handles_thousands_dots(raw, expected):
    """`to_float` 要能还原「千分位被读成点」。"""
    assert mp.to_float(raw) == pytest.approx(expected)


@pytest.mark.parametrize("raw", [
    "1.2.3.4",      # 段长不合法（不是 3 位组）
    "1..2",         # 空段
    "12.34.5",      # 首段 2 位但中间 2 位，不是千分位
])
def test_to_float_rejects_ambiguous(raw):
    """形态可疑时返回 None，不猜（红线 8.2.3）。"""
    assert mp.to_float(raw) is None


def test_total_mileage_parsed_from_dotted_ocr():
    """用户报的那条：总里程必须能解析出来。"""
    out = mp.parse_monthly_report(RAW)
    assert out.driving_mileage == pytest.approx(1493.5)
    assert out.hev_mileage == pytest.approx(322.0)


def test_both_regex_matches_dotted_form():
    """同一行里「总里程 + HEV里程」都要命中（旧正则这里整条失败）。"""
    line = "总里程1.493.5kmHEV里程322.0km"
    m = mp.RE_TOTAL_HEV.search(line)
    assert m is not None, "总里程那半条取不到 → 就是用户报的缺字段"
    assert mp.to_float(m.group(1)) == pytest.approx(1493.5)
    assert mp.to_float(m.group(2)) == pytest.approx(322.0)


# ---------------------------------------------------------------------------
# 2. 派生字段自动计算（用户 2026-11-27 确认口径）
# ---------------------------------------------------------------------------


def test_ev_mileage_computed():
    """EV 里程 = 总里程 − HEV里程。"""
    out = mp.parse_monthly_report(RAW)
    assert out.ev_mileage == pytest.approx(1171.5)


def test_avg_electric_consumption_computed():
    """百公里电耗 = 行驶耗电 ÷ EV里程 × 100。"""
    out = mp.parse_monthly_report(RAW)
    assert out.avg_electric_consumption == pytest.approx(23.87537, abs=1e-5)


def test_derived_fields_round_to_5():
    """派生字段必须 round 到 5 位（坑 7：浮点尾巴）。"""
    out = mp.parse_monthly_report(RAW)
    for name in ("ev_mileage", "avg_electric_consumption"):
        v = getattr(out, name)
        assert v is not None
        # 小数位不超过 5
        assert round(v, 5) == v


def test_derived_not_computed_without_inputs():
    """缺总里程或 HEV → 算不出 EV，保持 None（不猜）。"""
    raw = """2026-10
总耗电100.0kW·h
总耗油10.0L
总费用100.00元
"""
    out = mp.parse_monthly_report(raw)
    assert out.ev_mileage is None
    assert out.avg_electric_consumption is None


def test_derived_zero_ev_no_division_by_zero():
    """EV 里程为 0 时不能除零。"""
    raw = """2026-10
总里程322.0kmHEV里程322.0km
总耗电100.0kW·h
总费用100.00元
"""
    out = mp.parse_monthly_report(raw)
    assert out.ev_mileage is None      # 差值为 0，不填
    assert out.avg_electric_consumption is None


def test_warning_explains_computation():
    """warning 里要说明这两个值是算出来的，不是图里读的。"""
    out = mp.parse_monthly_report(RAW)
    text = " ".join(out.warnings)
    assert "自动计算" in text
    assert "1171.5" in text

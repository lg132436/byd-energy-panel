"""APP 月报解析器测试。

用 6 张真实截图的 OCR 文本作为输入，与数据库 monthly_reports 的实际值对照。
真实数据来源：`新项目/数据源/APP月报告/`（1280x8759 长截图）
真实数据库：`data/byd_energy.db::monthly_reports`
"""

import pytest

from app.services.monthly_parser import (
    ParsedMonthlyReport,
    norm_digits,
    parse_monthly_report,
    to_float,
    to_int,
)


# ---------------------------------------------------------------------------
# 数字解析
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [
    ("697.0", 697.0),
    ("1,986.9", 1986.9),        # 千分位逗号
    ("1，528.1", 1528.1),       # 全角逗号
    ("231.52", 231.52),
    ("39.5h", 39.5),            # 带单位
    ("134km/h", 134.0),
    ("100.4kW", 100.4),
])
def test_to_float_valid(raw, expected):
    assert to_float(raw) == pytest.approx(expected, abs=1e-6)


@pytest.mark.parametrize("raw", [None, "", "  ", "无", "abc", "—"])
def test_to_float_invalid_returns_none(raw):
    """解析不出来返回 None，**绝不返回 0**（任务书 8.1）。"""
    assert to_float(raw) is None


def test_norm_digits_ocr_confusions():
    """OCR 常见误读归一化：O→0, l→1。"""
    assert norm_digits("1O0.5") == "100.5"
    assert norm_digits("l2.3") == "12.3"


# ---------------------------------------------------------------------------
# 真实截图文本
# ---------------------------------------------------------------------------

#: 2026-06（IMG_20261108_000000）的 OCR 文本（真机 RapidOCR 输出）
TEXT_202606 = """秦
2026-06
0:269
km
231.52元
驾驶时长
驾驶表现
出神入化
炉火纯青
1次
急减速
8次
频繁变道
1次中度
疲劳驾驶
里程分析
总里程697.0kmHEV里程228.0km
能耗分析
总耗电100.4kW·h总耗油19.4L
费用分析
总费用231.52元
电费76.17元/燃油费155.20元
本月之最
134km/h
最高行驶车速
460.6km
最长行驶里程
数据截止于：07-14，数据上传可能会有延迟，仅供参考
39.5h
100.4kw·h+19.4L
"""

#: 2026-07（IMG_20261108_000001），千分位里程
TEXT_202607 = """秦
2026-07
1,986.9
km
438.90元
驾驶时长
技术精湛
21次
急减速
21次
频繁变道
4次重度
疲劳驾驶
里程分析
总里程1，986.9kmHEV里程154.0km
能耗分析
总耗电454.3kW·h总耗油11.7L
费用分析
总费用438.90元
电费345.30元/燃油费93.60元
本月之最
125km/h
最高行驶车速
257.2h
"""

#: 2026-01（APP月统计），中文月份格式
TEXT_202601 = """秦
2026年01月
1,528.1
km
444.99元
驾驶时长
27次
急加速
29.5min
频繁变道
3次轻度
疲劳驾驶
总里程1，528.1kmHEV里程325.0km
总耗电318.2kW·h总耗油28.4L
总费用444.99元
电费246.19元/燃油费198.80元
130km/h
最高时速
115.9h
"""


def test_parse_2026_06_against_real_db():
    """2026-06 截图样例解析结果与预期值对照。"""
    out = parse_monthly_report(TEXT_202606)
    assert out.year == 2026
    assert out.month == 6
    assert out.driving_mileage == pytest.approx(697.0)
    assert out.hev_mileage == pytest.approx(228.0)
    assert out.driving_duration_hours == pytest.approx(39.5)
    assert out.driving_energy_kwh == pytest.approx(100.4)
    assert out.fuel_consumption_l == pytest.approx(19.4)
    assert out.app_reference_cost == pytest.approx(231.52)
    assert out.app_electricity_fee == pytest.approx(76.17)
    assert out.app_fuel_fee == pytest.approx(155.20)


def test_parse_2026_07_thousands_separator():
    """千分位逗号 `1,986.9` 与全角逗号 `1，986.9` 都要能解析。"""
    out = parse_monthly_report(TEXT_202607)
    assert out.year == 2026 and out.month == 7
    assert out.driving_mileage == pytest.approx(1986.9)
    assert out.hev_mileage == pytest.approx(154.0)
    assert out.driving_duration_hours == pytest.approx(257.2)
    assert out.app_reference_cost == pytest.approx(438.90)


def test_parse_2026_01_chinese_month():
    """`2026年01月` 这种中文月份格式也要识别。"""
    out = parse_monthly_report(TEXT_202601)
    assert out.year == 2026 and out.month == 1
    assert out.driving_mileage == pytest.approx(1528.1)
    assert out.driving_duration_hours == pytest.approx(115.9)
    assert out.app_electricity_fee == pytest.approx(246.19)


def test_ev_mileage_auto_computed():
    """EV 里程按「总里程 − HEV里程」自动计算。

    ⚠ 2026-11-27 口径变更（用户确认）：
      原任务书 6.4 要求「确认口径后才可计算」，代码只告警不填。
      用户 2026-11-27 明确确认口径成立，改为自动计算。
      本条断言随之从「必须为 None」改为「必须算出」。
    """
    out = parse_monthly_report(TEXT_202606)
    # 697.0 − 228.0 = 469.0
    assert out.ev_mileage == pytest.approx(469.0)
    # warning 要说明这是算出来的，不是图里读的
    assert any("自动计算" in w for w in out.warnings)
    assert any("469.0" in w for w in out.warnings)


def test_extra_fields_captured():
    """APP 独有字段（最高时速/最长里程/驾驶行为）要保存，不进正式统计。"""
    out = parse_monthly_report(TEXT_202606)
    assert out.max_speed_kmh == pytest.approx(134.0)
    assert out.max_trip_km == pytest.approx(460.6)
    assert out.rapid_decel == 1
    assert out.frequent_lane_change == 8
    # 这些不属于 18 个正式业务字段
    assert "max_speed_kmh" in out.extension_fields()
    assert "max_speed_kmh" not in out.mapped_fields()


def test_mapped_fields_only_m1_columns():
    """mapped_fields 只能包含 MonthlyReport 真实存在的列。"""
    out = parse_monthly_report(TEXT_202606)
    keys = set(out.mapped_fields())
    assert keys <= {
        "year", "month", "driving_mileage", "hev_mileage", "ev_mileage",
        "driving_duration_hours", "driving_energy_kwh", "fuel_consumption_l",
        "app_reference_cost", "app_electricity_fee", "app_fuel_fee",
    }


# ---------------------------------------------------------------------------
# 禁止猜测（任务书 8.1）
# ---------------------------------------------------------------------------

def test_empty_text_all_none():
    out = parse_monthly_report("")
    assert out.year is None and out.month is None
    assert out.driving_mileage is None
    assert out.app_reference_cost is None
    assert out.warnings


def test_no_month_does_not_guess():
    """没有月份 → 留空，不得用当前年份/文件名推断（任务书 6.4）。"""
    out = parse_monthly_report("总里程697.0kmHEV里程228.0km\n总耗电100.4kW·h")
    assert out.year is None
    assert out.month is None
    assert any("月份" in w for w in out.warnings)
    # 其它能识别的字段仍要解析
    assert out.driving_mileage == pytest.approx(697.0)


def test_missing_hours_not_zero():
    """识别不到时长 → None，不是 0。"""
    out = parse_monthly_report(TEXT_202606.replace("39.5h", ""))
    assert out.driving_duration_hours is None
    assert out.driving_duration_hours != 0


def test_ambiguous_hours_reported_not_guessed():
    """`0:269` 这种 OCR 误读：不得猜成某个值，要报警告。"""
    text = "2026-06\n0:269\nkm\n驾驶时长\n总里程697.0kmHEV里程228.0km"
    out = parse_monthly_report(text)
    assert out.driving_duration_hours is None
    assert any("驾驶时长" in w for w in out.warnings)


def test_zero_values_preserved():
    """真实为 0 的值要保留为 0，不能当成缺失。"""
    text = "2026-09\n总里程39.3kmHEV里程0.0km\n总耗电10.2kW·h总耗油0.0L\n" \
           "总费用7.76元\n电费7.76元/燃油费0.00元\n12.8h"
    out = parse_monthly_report(text)
    assert out.hev_mileage == 0.0
    assert out.fuel_consumption_l == 0.0
    assert out.app_fuel_fee == 0.0


# ---------------------------------------------------------------------------
# 费用口径（任务书 6.5）
# ---------------------------------------------------------------------------

def test_app_fee_sum_mismatch_warns_only():
    """电费+油费 ≠ 总费用时只警告，不改值（任务书 6.5）。

    用户 2026-11-15 之后：差额在容差 0.5 内不告警（APP 自身舍入），
    这里构造一个明显超阈值的场景来验证「只警告不改值」。
    """
    text = "2026-06\n总费用300.00元\n电费76.17元/燃油费155.20元"
    out = parse_monthly_report(text)
    assert out.app_reference_cost == pytest.approx(300.00)   # 原值不改
    assert out.app_electricity_fee == pytest.approx(76.17)
    assert out.app_fuel_fee == pytest.approx(155.20)
    assert out.fee_check["status"] == "mismatch"
    assert any("相差" in w for w in out.warnings)


def test_as_dict_serializable():
    out = parse_monthly_report(TEXT_202606)
    d = out.as_dict()
    assert d["year"] == 2026
    assert d["month"] == 6
    assert isinstance(d["warnings"], list)

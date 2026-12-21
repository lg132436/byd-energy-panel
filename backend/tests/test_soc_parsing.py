"""SOC 解析与修正（2026-11-28 初版 → 2026-11-30 按用户新规则重写）。

演进史
======
**2026-11-28 第一版**：用户报「终止 SOC 显示 86，实际应为 99」。
  → 修了 `_soc_of` 支持 `%66` 式写法、避免把起始值当成结束值。

**2026-11-28 第二版**：用户指出「图上明明是 99%，你修完变成 %66」。
  → 当时判断是 OCR 读错，加了两条 error 规则（soc_reversed / soc_percent_misread）
    把这类记录拦下转人工。

**2026-11-30 第三版（当前）**：用户给了明确业务规则 ——

    1. 「OCR识别出%66就是不对，先把这个修了，先让他识别成99%」
       → 已修在 OCR 层：长图分段识别（见 ocr_engine.SPLIT_HEIGHT_THRESHOLD）。
         整图 2800px 会把小字号压糊，切成两段就能正确读出 `99%`。

    2. 「结束充电，SOC达到100% 这个是对的，充电结束SOC100时候就停了，
       充电后台系统没更新所以显示充电结束SOC99。
       再加一条件如果遇到 结束充电方式 / 结束充电，SOC达到100%
       就把识别到的充电结束SOC修正为100%，同时在OCR异常管理发一条通知」
       → 已实现：`_correct_end_soc_by_stop_reason()`，
         原值记在 `soc_corrected_from`，服务层据此发 `soc_corrected` 通知。

所以现在的行为是：**读到 99 → 按结束方式修正为 100 → 发通知留痕**。
不再是「拦下转人工」。
"""

from __future__ import annotations

from datetime import date

import pytest

from app.services import generic_charging_parser as gcp

#: 真实 OCR 文本（已修复分段识别后，读出的是 99%）
REAL_TEXT = """474 1 56 5l 84
02:030支
已完成
已支付金额
￥ 4.40
2026-01-01 01:59:49
订单明细
订单编号
2601011432581245
充电度数
5.9800kW·h（度）
充电时长
25分钟
充电开始时间
2026-01-01 01:34:26
充电结束时间
2026-01-01 01:59:49
充电结束方式
结束充电，SOC达到100%
充电开始SOC
86%
充电结束SOC
99%
充电金额
￥4.40
电站名称
庚酉子亥1号停车场充电站
终端编号
3201703292729001
终端名称
庚酉子亥1号停车场充电站01-A
"""


# ---------------------------------------------------------------------------
# 1. _soc_of 支持多种写法
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("raw,want", [
    ("86%", 86.0),        # 数字在前（最常见）
    ("%66", 66.0),        # 百分号在前（OCR 顺序错乱时的产物）
    ("% 66", 66.0),
    ("%99", 99.0),
    ("99%", 99.0),
    ("100%", 100.0),
    ("0%", 0.0),
    ("86", 86.0),         # % 整个丢了
    ("  86  ", 86.0),
])
def test_soc_of_supports_all_notations(raw, want):
    assert gcp._soc_of(raw) == want


@pytest.mark.parametrize("raw", [None, "", "abc", "SOC达到100%待确认"])
def test_soc_of_rejects_garbage(raw):
    assert gcp._soc_of(raw) is None


def test_soc_of_rejects_out_of_range():
    assert gcp._soc_of("150") is None


# ---------------------------------------------------------------------------
# 2. 正常情况：读到 99，按结束方式修正为 100
# ---------------------------------------------------------------------------


def test_end_soc_corrected_to_100():
    """★ 结束方式说「SOC达到100%」→ 结束 SOC 修正为 100。"""
    out = gcp.parse_generic_order(
        REAL_TEXT, reference_date=date(2026, 1, 1), platform="云快充2026"
    )
    assert out.start_soc == 86.0
    assert out.end_soc == 100.0, "应按「结束充电，SOC达到100%」修正"
    assert out.soc_delta == 14.0


def test_correction_records_original_value():
    """★ 修正必须记下原值（供发通知留痕）。"""
    out = gcp.parse_generic_order(
        REAL_TEXT, reference_date=date(2026, 1, 1), platform="云快充2026"
    )
    assert out.soc_corrected_from == 99.0, "原值 99 要记下来"


def test_correction_emits_warning():
    """修正要留下可读说明。"""
    out = gcp.parse_generic_order(
        REAL_TEXT, reference_date=date(2026, 1, 1), platform="云快充2026"
    )
    warns = " ".join(out.warnings)
    assert "修正" in warns
    assert "99" in warns and "100" in warns


def test_no_correction_when_already_100():
    """已经是 100 就不该「修正」（也不该发通知）。"""
    text = REAL_TEXT.replace("充电结束SOC\n99%", "充电结束SOC\n100%")
    out = gcp.parse_generic_order(
        text, reference_date=date(2026, 1, 1), platform="云快充2026"
    )
    assert out.end_soc == 100.0
    assert out.soc_corrected_from is None, "没改就不该有原值"


def test_no_correction_without_stop_reason():
    """没有「SOC达到100%」旁证时，不能瞎改。"""
    text = """订单编号
2601011432581245
充电开始时间
2026-01-01 01:34:26
充电结束时间
2026-01-01 01:59:49
充电时长
25分钟
充电度数
5.98度
充电开始SOC
86%
充电结束SOC
95%
电站名称
某充电站
"""
    out = gcp.parse_generic_order(
        text, reference_date=date(2026, 1, 1), platform="云快充2026"
    )
    assert out.end_soc == 95.0, "没有旁证就保持原值"
    assert out.soc_corrected_from is None


@pytest.mark.parametrize("reason", [
    "结束充电，SOC达到100%",
    "SOC达到100%",
    "电池充满",
    "充满",
])
def test_various_full_charge_phrases(reason):
    """多种「充满」表述都要能识别。"""
    text = f"""订单编号
2601011432581245
充电结束方式
{reason}
充电开始SOC
86%
充电结束SOC
99%
"""
    out = gcp.parse_generic_order(
        text, reference_date=date(2026, 1, 1), platform="云快充2026"
    )
    assert out.end_soc == 100.0, f"{reason!r} 应触发修正"


def test_not_triggered_by_unrelated_reason():
    """无关的结束原因不能触发修正。"""
    text = """订单编号
2601011432581245
充电结束方式
结束充电，APP远程停止
充电开始SOC
86%
充电结束SOC
95%
"""
    out = gcp.parse_generic_order(
        text, reference_date=date(2026, 1, 1), platform="云快充2026"
    )
    assert out.end_soc == 95.0
    assert out.soc_corrected_from is None


# ---------------------------------------------------------------------------
# 3. 兜底：不能把起始值重复当成结束值
# ---------------------------------------------------------------------------


def test_end_soc_not_duplicated_from_start():
    """结束 SOC 解析失败时，不能抄起始值。"""
    text = """订单编号
2601011432581245
充电开始SOC
86%
订单金额
20.60元
"""
    out = gcp.parse_generic_order(
        text, reference_date=date(2026, 1, 1), platform="云快充2026"
    )
    assert out.start_soc == 86.0
    assert out.end_soc is None, "识别不到就留空"
    assert out.soc_delta is None


def test_soc_reverse_still_warns_without_evidence():
    """没有「100%」旁证却反向时，仍要告警（这种情况是真异常）。"""
    text = """订单编号
2601011432581245
充电开始SOC
86%
充电结束SOC
60%
"""
    out = gcp.parse_generic_order(
        text, reference_date=date(2026, 1, 1), platform="云快充2026"
    )
    assert out.end_soc == 60.0, "没有旁证，保持原值"
    warns = " ".join(out.warnings)
    assert "SOC 反向" in warns


# ---------------------------------------------------------------------------
# 4. 时间字段是标准 datetime
# ---------------------------------------------------------------------------


def test_time_fields_are_datetime_objects():
    """后端存 datetime，带 T 是 JSON 序列化的标准表示。"""
    from datetime import datetime

    out = gcp.parse_generic_order(
        REAL_TEXT, reference_date=date(2026, 1, 1), platform="云快充2026"
    )
    assert isinstance(out.start_time, datetime)
    assert isinstance(out.end_time, datetime)
    assert out.start_time == datetime(2026, 1, 1, 1, 34, 26)
    assert out.end_time == datetime(2026, 1, 1, 1, 59, 49)
    assert not isinstance(out.start_time, str)

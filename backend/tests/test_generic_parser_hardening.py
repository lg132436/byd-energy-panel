"""通用解析器补强（2026-11-27 双跑对比后）。

背景
====
要删专用解析器，先得证明通用解析器不差。双跑 220 张后发现通用解析器有 4 个缺陷：

    1. charger_id 多一位尾数 `1`      47 处（「丨」被读成数字 1，无截断）
    2. order_no 跨行拼接丢失          22 处（E充电订单号被拆成 2~3 段）
    3. station_name 粘连平台字段      19 处（`…充电站 国网桩扫码充电`）
    4. end_time 错成支付时间/午夜     11 处（独立时刻行与状态栏时间搞混）

本文件逐条锁定修复后的行为。
"""

from __future__ import annotations

from datetime import date, datetime

import pytest

from app.services import generic_charging_parser as gcp


# ---------------------------------------------------------------------------
# 1. 桩号尾数「1」截断（「丨」被 OCR 读成数字）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("raw,want", [
    ("46016147250187091", "4601614725018709"),   # 16+1
    ("46017098923694111", "4601709892369411"),
    ("46013434785878711", "4601343478587871"),
    ("46015898587494711", "4601589858749471"),
])
def test_strip_pipe_tail_on_charger_id(raw, want):
    """16 位桩号 + 误读的 1（共 17 位），且原行带「复制」→ 取前 16 位。"""
    assert gcp._strip_pipe_tail(raw, f"{raw}复制") == want


@pytest.mark.parametrize("raw", [
    "4601614725018709",      # 正好 16 位，不该动
    "4601614725018707",      # 末位是 0，不是丨类字符
    "AB1234567890123",       # 非纯数字，不处理
])
def test_strip_pipe_tail_leaves_others(raw):
    """这些形态无论有没有复制标记都不该截断。"""
    assert gcp._strip_pipe_tail(raw, f"{raw}复制") == raw


def test_strip_pipe_tail_handles_none_and_empty():
    assert gcp._strip_pipe_tail(None, "x复制") is None
    assert gcp._strip_pipe_tail("", "复制") == ""


def test_strip_pipe_tail_requires_copy_evidence():
    """**没有「复制」标记就不截断** —— 17 位可能就是真实长度。"""
    raw = "46016147250187031"          # 17 位，末位 1
    # 无复制标记 → 不动
    assert gcp._strip_pipe_tail(raw, raw) == raw
    assert gcp._strip_pipe_tail(raw, None) == raw
    # 有复制标记 → 截断（去掉末位的 1 正好 16 位）
    assert gcp._strip_pipe_tail(raw, f"{raw}复制") == "4601614725018703"


def test_charger_id_trims_when_copy_mark_present():
    """原行带「复制」标记时才截断（有复制按钮才可能粘连分隔符）。"""
    text = """电桩编号
46016147250187091复制
订单总额
19.15元
"""
    out = gcp.parse_generic_order(text, reference_date=date(2026, 2, 17))
    assert out.charger_id == "4601614725018709"


def test_charger_id_untouched_without_copy_mark():
    """没有「复制」标记时不当成丨误读，保留原值（交给验证层判断）。"""
    text = """电桩编号
46016147250187091
订单总额
19.15元
"""
    out = gcp.parse_generic_order(text, reference_date=date(2026, 2, 17))
    assert out.charger_id == "46016147250187091"


# ---------------------------------------------------------------------------
# 2. 订单号跨行拼接（E充电）
# ---------------------------------------------------------------------------


ECHARGE_CONCAT = """订单已完成
充电信息
亥壬高速癸庚丑服务己充电站 (示例方向）
国网桩扫码充电
直流桩
2026年05月11日
05:16:49
用时
05:22:47
止
充电电量
4.997度
订单编号
883021656549670507632
口
51157718254
桩编号
8830216565496705
口
费用信息
电费
￥2.08
服务费
￥3.25
实际支付￥5.33
"""


def test_order_no_joins_across_lines():
    """「口」这类装饰字符要跳过，两段数字要拼起来。

    这是专用解析器反而漏掉的场景（它的 ORDER_JOIN_NOISE 里没有「口」）。
    """
    out = gcp.parse_generic_order(ECHARGE_CONCAT, reference_date=date(2026, 5, 11))
    assert out.order_no == "88302165654967050763251157718254"
    assert len(out.order_no) == 32


def test_order_no_join_stops_at_next_label():
    """拼接遇到「桩编号」必须停，不能把桩号拼进订单号。"""
    out = gcp.parse_generic_order(ECHARGE_CONCAT, reference_date=date(2026, 5, 11))
    assert "8830216565496705" != out.order_no
    assert out.order_no.endswith("51157718254")


def test_order_no_no_join_for_normal_case():
    """单行完整的订单号不该被乱拼。"""
    text = """订单编号
2602178105692592
桩编号
4601343478587871
订单总额
19.15元
"""
    out = gcp.parse_generic_order(text, reference_date=date(2026, 2, 17))
    assert out.order_no == "2602178105692592"


# ---------------------------------------------------------------------------
# 3. 站名不粘连平台字段
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("raw,want", [
    ("乙丙高速丑丙服务区2号充电站（申未方向）国网桩",
     "乙丙高速丑丙服务区2号充电站（申未方向）"),
    ("亥壬高速癸庚丑服务己充电站 (示例方向）国网桩扫码充电",
     "亥壬高速癸庚丑服务己充电站 (示例方向）"),
    ("某充电站直流桩", "某充电站"),
    ("某充电站扫码充电", "某充电站"),
    ("某充电站国网桩扫码充电直流桩", "某充电站"),
])
def test_trim_station_tail(raw, want):
    assert gcp._trim_station_tail(raw) == want


@pytest.mark.parametrize("raw", [
    "甲辛子巳子巳丙丑申亥停车场充电站",     # 正常站名，不该动
    "霞光充电3站",
    None,
    "",
])
def test_trim_station_tail_keeps_normal(raw):
    assert gcp._trim_station_tail(raw) == raw


def test_station_name_from_real_corpus():
    """真实 E充电 原文里的站名不能被平台字段污染。"""
    out = gcp.parse_generic_order(ECHARGE_CONCAT, reference_date=date(2026, 5, 11))
    assert out.station_name == "亥壬高速癸庚丑服务己充电站 (示例方向）"
    for noise in ("国网桩", "扫码充电", "直流桩"):
        assert noise not in (out.station_name or "")


# ---------------------------------------------------------------------------
# 4. 起止时间：状态栏时间与支付时间不能混进来
# ---------------------------------------------------------------------------


ECHARGE_TIME = """17:55
2 1 4 4G 98
订单已完成
充电信息
午酉子癸辰亥午癸寅酉丙己庚乙壬充电站
社会桩」扫码充电
直流桩
2025年12月30日
··32分钟59秒·
2025年12月30日
起
17:21:20
用时
17:54:19
正
充电电量
17.187度
订单编号
999050101011000000048
桩编号
999050101011000000048
费用信息
电费
￥12.43
服务费
¥6.87
实际支付￥19.30
支付时间
2025年12月30日17:54:22
"""


def test_start_end_not_payment_time():
    """结束时间必须是 17:54:19，不能是支付时间 17:54:22。"""
    out = gcp.parse_generic_order(ECHARGE_TIME, reference_date=date(2025, 12, 30))
    assert out.start_time == datetime(2025, 12, 30, 17, 21, 20)
    assert out.end_time == datetime(2025, 12, 30, 17, 54, 19)
    assert out.end_time != datetime(2025, 12, 30, 17, 54, 22)


def test_status_bar_time_ignored():
    """顶部 `17:55`（无秒，疑似状态栏）不能被当成开始时间。"""
    out = gcp.parse_generic_order(ECHARGE_TIME, reference_date=date(2025, 12, 30))
    assert out.start_time.hour != 17 or out.start_time.minute != 55
    assert out.start_time == datetime(2025, 12, 30, 17, 21, 20)


def test_duration_matches_start_end():
    """时长应与起止时间一致（双跑发现 17 处 end_time 错，这条能兜住）。"""
    out = gcp.parse_generic_order(ECHARGE_TIME, reference_date=date(2025, 12, 30))
    actual = (out.end_time - out.start_time).total_seconds() / 60
    assert abs(actual - 32.98) < 0.5, f"实际 {actual} 分钟，页面写 32分59秒"

"""充电订单去重模块单元测试。

测试依据全部来自真实数据（73 张截图 + 数据库 246 条），不是编造样例。

任务书第九章 + 5.5 的硬性要求：
1. 单号一致 = 强重复
2. 无单号时用「日期+金额+电量」组合
3. 只有时间相同不能判重复（账本时间是人工录入的）
4. 不确定一律 suspect，不给 confirmed
5. 不得静默删除/合并，只标记 + 交人工
6. 必须说明命中依据
"""

from datetime import date, datetime

import pytest

from app.services.charging_dedup import (
    CONFIRMED,
    NEW,
    SUSPECT,
    UNKNOWN,
    compare_pair,
    detect_duplicate,
    detect_duplicates_within,
)
# ⚠ 2026-12-02：专用解析器 `charging_parser` 已删除（1.0 遗留）。
#   这里改用通用解析器 —— 这个测试的目的是「解析 → 去重全链路」，
#   和用哪个解析器无关，只要解析结果一致就行。
from app.services.generic_charging_parser import parse_generic_order


def mk(**kw):
    """构造一个最小记录对象（模拟 ORM 行 / 解析结果）。"""
    base = {
        "id": None,
        "order_no": None,
        "charge_date": date(2025, 11, 27),
        "start_time": datetime(2025, 11, 27, 12, 29),
        "end_time": datetime(2025, 11, 27, 12, 50),
        "total_amount": 13.28,
        "electricity_fee": 7.51,
        "service_fee": 5.77,
        "paid_amount": 13.28,
        "energy_kwh": 18.0324,
        "unit_price": 0.73645,
        "duration_minutes": 21,
        "start_soc": 0,
        "end_soc": 81,
        "soc_delta": 81,
        "station_name": "辛申亥午丑戌癸寅充电站",
        "charger_id": "4601614725018578",
    }
    base.update(kw)
    return type("Rec", (), base)()


# ---------------------------------------------------------------------------
# 优先级 1：订单编号一致 → 强重复（用户指出的真实案例）
# ---------------------------------------------------------------------------

def test_same_order_no_is_confirmed():
    """实测重复对：mmexport1764221570836 与 Screenshot_20251127_000000。"""
    a = mk(order_no="2511273234547651", station_name=None, charger_id=None)
    b = mk(order_no="2511273234547651")
    level, reasons, matched, differing = compare_pair(a, b)
    assert level == CONFIRMED
    assert "order_no" in matched
    assert any("单号完全一致" in r for r in reasons)


def test_same_order_no_but_one_side_missing_fields():
    """一方缺充电站/电桩编号时，仍应判强重复，并说明「一方缺失、不算冲突」。"""
    a = mk(order_no="2511273234547651", station_name=None, charger_id=None)
    b = mk(order_no="2511273234547651")
    level, reasons, matched, differing = compare_pair(a, b)
    assert level == CONFIRMED
    assert "station_name" in differing
    assert "charger_id" in differing
    assert any("一方缺失" in r for r in reasons)
    assert any("不算冲突" in r for r in reasons)


def test_same_order_no_but_amount_differs():
    """单号一致但金额不同 → 仍是强重复，但要告警交人工（可能录入错）。"""
    a = mk(order_no="2511273234547651", total_amount=13.28)
    b = mk(order_no="2511273234547651", total_amount=15.00)
    level, reasons, matched, differing = compare_pair(a, b)
    assert level == CONFIRMED
    assert "total_amount" in differing
    assert any("不同" in r for r in reasons)


def test_different_order_numbers_same_core_fields_is_suspect():
    """双方都有编号但不同，而日期/金额/电量/站点全同 → 疑似重复，转人工。

    实测 #44 与 #261：订单号一为 36 位、一为 20 位，其余核心字段完全一致。
    2026-12-16 用户明确要求不得直接判为不同记录。
    """
    a = mk(order_no="2511273234547651")
    b = mk(order_no="2601010000000001")
    level, reasons, matched, _ = compare_pair(a, b)
    assert level == SUSPECT
    assert {"charge_date", "total_amount", "energy_kwh", "station_name"} <= set(matched)
    assert any("疑似重复" in r for r in reasons)


def test_different_order_numbers_different_amount_not_duplicate():
    """订单号不同且金额不同 → 不构成重复。"""
    a = mk(order_no="2511273234547651", total_amount=13.28, energy_kwh=18.0324)
    b = mk(order_no="2601010000000001", total_amount=13.28, energy_kwh=25.0)
    level, _, _, _ = compare_pair(a, b)
    assert level == ""


def test_different_order_numbers_different_station_not_duplicate():
    """订单号不同且充电站也不同 → 认定不同记录。"""
    a = mk(order_no="2511273234547651", station_name="站A")
    b = mk(order_no="2601010000000001", station_name="站B")
    level, _, _, _ = compare_pair(a, b)
    assert level == ""


# ---------------------------------------------------------------------------
# 优先级 2：无单号时用组合规则
# ---------------------------------------------------------------------------

def test_no_order_no_combo_match_is_suspect():
    """无单号但 日期+金额+电量 全同 → suspect（不是 confirmed）。"""
    a = mk(order_no=None)
    b = mk(order_no=None, station_name=None, charger_id=None)
    level, reasons, matched, differing = compare_pair(a, b)
    assert level == SUSPECT
    assert {"charge_date", "total_amount", "energy_kwh"} <= set(matched)
    assert any("组合去重命中" in r for r in reasons)


def test_amount_only_not_enough():
    """只有金额相同、电量不同 → 不构成重复。"""
    a = mk(order_no=None, total_amount=13.28, energy_kwh=18.0324)
    b = mk(order_no=None, total_amount=13.28, energy_kwh=25.0)
    level, _, _, _ = compare_pair(a, b)
    assert level == ""


def test_energy_only_not_enough():
    """只有电量相同、金额不同 → 不构成重复。"""
    a = mk(order_no=None, total_amount=13.28, energy_kwh=18.0324)
    b = mk(order_no=None, total_amount=20.00, energy_kwh=18.0324)
    level, _, _, _ = compare_pair(a, b)
    assert level == ""


def test_same_day_only_not_duplicate():
    """同一天充电两次很常见，仅日期相同不能判重复。"""
    a = mk(order_no=None, total_amount=10.0, energy_kwh=15.0)
    b = mk(order_no=None, total_amount=20.0, energy_kwh=30.0)
    level, _, _, _ = compare_pair(a, b)
    assert level == ""


def test_same_start_time_only_not_duplicate():
    """任务书明确：账本时间是人工录入，「不能只凭开始时间去重」。"""
    a = mk(order_no=None, start_time=datetime(2025, 11, 27, 12, 29),
           total_amount=10.0, energy_kwh=15.0)
    b = mk(order_no=None, start_time=datetime(2025, 11, 27, 12, 29),
           total_amount=20.0, energy_kwh=30.0)
    level, _, _, _ = compare_pair(a, b)
    assert level == ""


# ---------------------------------------------------------------------------
# 容差
# ---------------------------------------------------------------------------

def test_amount_within_tolerance():
    """金额差 0.01 属于四舍五入误差，应算相同。"""
    a = mk(order_no=None, total_amount=13.28)
    b = mk(order_no=None, total_amount=13.29)
    level, _, matched, _ = compare_pair(a, b)
    assert "total_amount" in matched
    assert level == SUSPECT


def test_amount_beyond_tolerance():
    """金额差 0.5 超出容差，不算相同。"""
    a = mk(order_no=None, total_amount=13.28)
    b = mk(order_no=None, total_amount=13.78)
    level, _, _, _ = compare_pair(a, b)
    assert level == ""


def test_energy_within_tolerance():
    """电量差 0.005 度属于精度误差，应算相同。"""
    a = mk(order_no=None, energy_kwh=18.0324)
    b = mk(order_no=None, energy_kwh=18.0374)
    level, _, matched, _ = compare_pair(a, b)
    assert "energy_kwh" in matched


# ---------------------------------------------------------------------------
# detect_duplicate：整体判定
# ---------------------------------------------------------------------------

def test_new_record_when_no_match():
    target = mk(order_no="2601010000000001", total_amount=99.99, energy_kwh=55.5)
    pool = [mk(id=1, order_no="2511273234547651")]
    res = detect_duplicate(target, pool)
    assert res.verdict == NEW
    assert not res.should_require_review


def test_unknown_when_all_key_fields_missing():
    """关键字段全缺 → unknown，必须人工判断。"""
    target = mk(order_no=None, total_amount=None, energy_kwh=None)
    res = detect_duplicate(target, [mk(id=1)])
    assert res.verdict == UNKNOWN
    assert res.should_require_review


def test_confirmed_requires_review():
    """confirmed 也必须人工审核（不得静默合并）。"""
    target = mk(order_no="2511273234547651")
    pool = [mk(id=243, order_no="2511273234547651")]
    res = detect_duplicate(target, pool)
    assert res.verdict == CONFIRMED
    assert res.should_require_review
    assert res.candidates[0].record_id == 243
    assert res.candidates[0].reasons


def test_suspect_requires_review():
    target = mk(order_no=None)
    pool = [mk(id=5, order_no=None)]
    res = detect_duplicate(target, pool)
    assert res.verdict == SUSPECT
    assert res.should_require_review


def test_result_carries_comparison_snapshot():
    """结果必须带双方字段快照，供人工对比（任务书要求）。"""
    target = mk(order_no="2511273234547651")
    pool = [mk(id=243, order_no="2511273234547651")]
    res = detect_duplicate(target, pool)
    c = res.candidates[0]
    d = c.as_dict()
    assert d["left"]["order_no"] == "2511273234547651"
    assert d["right"]["order_no"] == "2511273234547651"
    assert d["level"] == CONFIRMED


def test_no_deletion_recommendation():
    """结果必须只表达「判定」，不能带任何可执行的删除/合并动作字段。

    任务书 9.2：「所有疑似重复记录均需保留原图、OCR 结果和比较依据，
    不得静默删除。」所以返回值里不应出现 action/operation 这类会触发删除的键。
    """
    target = mk(order_no="2511273234547651")
    res = detect_duplicate(target, [mk(id=243, order_no="2511273234547651")])
    d = res.as_dict()

    # 不允许有指示「怎么处理」的动作字段
    forbidden_keys = {"action", "operation", "delete", "remove", "merge", "do"}
    assert not (forbidden_keys & set(d.keys()))
    for cand in d["candidates"]:
        assert not (forbidden_keys & set(cand.keys()))

    # 必须带人工审核标记（说明它只是判定，不是执行）
    assert d["should_require_review"] is True


# ---------------------------------------------------------------------------
# detect_duplicates_within：一次提交多张图时互相查
# ---------------------------------------------------------------------------

def test_duplicates_within_batch():
    """实测：同一次提交里可能含同一订单的两张截图。"""
    a = mk(order_no="2511273234547651", station_name=None)
    b = mk(order_no="2511273234547651")
    c = mk(order_no="2601010000000001", total_amount=50.0, energy_kwh=40.0)
    for i, x in enumerate((a, b, c)):
        x.file_name = f"img{i}.jpg"
    res = detect_duplicates_within([a, b, c], id_of=lambda o: o.file_name)
    assert res[0].verdict == CONFIRMED
    assert res[1].verdict == CONFIRMED
    assert res[2].verdict == NEW


# ---------------------------------------------------------------------------
# 端到端：解析 + 去重（用真实 OCR 文本）
# ---------------------------------------------------------------------------

REAL_ODD = """23.03
元
已支付
正常结算
费用信息
个人账户
23.03元
订单总额
电费
13.03元
服务费
10.00元
23.03元
实付金额
支付方式
微信小程序
充电信息
11月22日
11月22日
12:28起
54分钟
13:22止
SOC 0%
SOC达到100%
SOC 100%
合计充电电量
31.2594度kWh"""


def test_parse_then_dedup_end_to_end():
    """解析 → 去重全链路：同一文本解析两次应判为强重复。"""
    r1 = parse_generic_order(REAL_ODD, reference_date=date(2025, 11, 22))
    r2 = parse_generic_order(REAL_ODD, reference_date=date(2025, 11, 22))
    res = detect_duplicate(r1, [r2], id_of=lambda o: "other")
    # 两次解析都没有订单编号，走组合规则 → suspect
    assert res.verdict == SUSPECT
    assert res.should_require_review

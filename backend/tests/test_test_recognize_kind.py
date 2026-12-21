"""⚠ 2026-11-30：专用解析器已随 1.0 删除，`parser` 现在恒为 `generic`
（2.0 唯一的本地解析路径）。原来断言 `shihua` 的地方改成 `generic`。

`/test-recognize?kind=` 三种业务类型的解析测试（用户 2026-11-17）。

背景：新增记录弹窗要「传图 → OCR → 填表单」，所以测试接口必须能按
业务类型分别解析，不能只会猜充电版式。
"""

import pytest

from app.routers.ocr import _test_parse_preview


# ---------------------------------------------------------------------------
# charge：沿用猜版式
# ---------------------------------------------------------------------------

CHARGE_TEXT = """历史订单详情
充电单号
2611082907094553
费用信息
订单总额
15.54元
实付金额
15.54元
电费
10.26元
服务费
5.28元
合计充电电量
24.0490 度
充电场站
巳子未庚卯戌充电站
电桩编号
46017858529672921"""


def test_kind_charge_parses():
    r = _test_parse_preview(CHARGE_TEXT, kind="charge")
    assert r is not None
    assert r["parser"] == "generic"
    f = r["fields"]
    assert f["total_amount"] == pytest.approx(15.54)
    assert f["electricity_fee"] == pytest.approx(10.26)
    assert f["service_fee"] == pytest.approx(5.28)
    assert f["energy_kwh"] == pytest.approx(24.049)
    assert f["station_name"] == "巳子未庚卯戌充电站"


def test_kind_defaults_to_charge():
    """不传 kind 时按 charge 处理（保持向后兼容）。"""
    r = _test_parse_preview(CHARGE_TEXT)
    assert r is not None
    assert r["parser"] == "generic"


# ---------------------------------------------------------------------------
# monthly
# ---------------------------------------------------------------------------

MONTHLY_TEXT = """2026年11月
总里程 697.0 km
EV里程 228.0 km
总耗电 100.4 kW·h
总耗油 19.4 L
总费用 231.52 元
电费 76.17 元
燃油费 155.20 元"""


def test_kind_monthly_parses():
    r = _test_parse_preview(MONTHLY_TEXT, kind="monthly")
    assert r is not None
    assert r["parser"] == "monthly"
    f = r["fields"]
    assert f["year"] == 2026
    assert f["month"] == 11
    assert f["driving_mileage"] == pytest.approx(697.0)
    assert f["driving_energy_kwh"] == pytest.approx(100.4)
    assert f["fuel_consumption_l"] == pytest.approx(19.4)
    assert f["app_reference_cost"] == pytest.approx(231.52)
    assert f["app_electricity_fee"] == pytest.approx(76.17)
    assert f["app_fuel_fee"] == pytest.approx(155.20)


def test_kind_monthly_excludes_ledger_fields():
    """账本口径字段（充电量/充电金额/加油金额）截图读不到，不该返回。"""
    r = _test_parse_preview(MONTHLY_TEXT, kind="monthly")
    f = r["fields"]
    assert "charging_energy_kwh" not in f
    assert "charging_amount" not in f
    assert "fuel_amount" not in f


def test_kind_monthly_empty_text():
    r = _test_parse_preview("", kind="monthly")
    # 空文本解析器仍返回对象，但字段全空
    if r is not None:
        assert r["fields"] == {} or all(v is None for v in r["fields"].values())


# ---------------------------------------------------------------------------
# fuel
# ---------------------------------------------------------------------------

def test_kind_fuel_no_coords():
    """没有坐标时也要能跑（不会被 KeyError 打断）。"""
    r = _test_parse_preview("92号汽油\n金额 200.00\n升数 25.00", kind="fuel")
    # 无坐标时字段可能读不出，但**不能抛异常**、不能返回 None
    assert r is not None
    assert r["parser"] == "fuel"
    assert isinstance(r["fields"], dict)


def test_kind_fuel_flatten_box():
    """四点框 `box` 要被拍平成 x0/y0/x1/y1，否则 fuel_parser 内部 KeyError。"""
    lines = [
        {"text": "金额", "score": 0.9, "box": [[10, 20], [110, 20], [110, 60], [10, 60]]},
        {"text": "100.00", "score": 0.9, "box": [[120, 20], [240, 20], [240, 60], [120, 60]]},
    ]
    r = _test_parse_preview("金额\n100.00", kind="fuel", lines=lines)
    assert r is not None
    assert r["parser"] == "fuel"


def test_kind_fuel_empty_lines():
    r = _test_parse_preview("", kind="fuel")
    assert r is None or r["fields"] == {}


# ---------------------------------------------------------------------------
# 未知 kind 兜底
# ---------------------------------------------------------------------------

def test_unknown_kind_falls_back_to_charge():
    """未知 kind 走 charge 分支，不报错。"""
    r = _test_parse_preview(CHARGE_TEXT, kind="unknown_kind")
    assert r is not None
    assert r["parser"] == "generic"

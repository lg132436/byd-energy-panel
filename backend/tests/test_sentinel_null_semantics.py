"""哨兵耗电与充电量的「缺数据」语义（用户 2026-11-27）。

背景
====
用户报：「充电量(度)（charging_energy_kwh）没有数据的情况 不要自动计算
       哨兵耗电（sentinel_energy_kwh）。现在全是负数」

根因链条：
    1. `recalc_report` 用 `coalesce(sum(energy_kwh), 0.0)`
       → 没有充电明细时，`charging_energy_kwh` 被写成 **0**
    2. 哨兵耗电只判断「行驶耗电有没有值」
       → `0 - 279.7 = -279.7`
    3. 6 条月报全部得出负数，看着像「车在反向发电」

修正口径
========
    · 0 条充电明细  → charging_energy_kwh = None（没记录 ≠ 0 度）
    · 有明细合计为0 → charging_energy_kwh = 0.0（真实 0，保留）
    · 哨兵耗电要求**两个输入都有值**才算
    · 有数据时**仍允许负数**（动用电池存量是有业务含义的）
"""

from __future__ import annotations

from datetime import date, datetime

import pytest

from app.models import ChargingOrder, MonthlyReport
from app.services import monthly_recalc


def _report(session, *, year=2026, month=6, **kw) -> MonthlyReport:
    r = MonthlyReport(year=year, month=month, **kw)
    session.add(r)
    session.flush()
    return r


def _charge(session, *, d: date, kwh: float, amount: float = 100.0):
    session.add(ChargingOrder(
        charge_date=d, total_amount=amount, energy_kwh=kwh,
        duration_minutes=30.0,
    ))
    session.flush()


# ---------------------------------------------------------------------------
# 1. 没有明细时：电量留空，不发哨兵
# ---------------------------------------------------------------------------


def test_no_charges_leaves_energy_null(session):
    r = _report(session, driving_energy_kwh=279.7)
    monthly_recalc.recalc_report(session, r)

    assert r.charging_energy_kwh is None, "没充电记录不能记成 0 度"


def test_no_charges_sentinel_is_null_not_negative(session):
    """用户报的核心问题：不该算出 -279.7。"""
    r = _report(session, driving_energy_kwh=279.7)
    monthly_recalc.recalc_report(session, r)

    assert r.sentinel_energy_kwh is None
    assert r.sentinel_energy_kwh != -279.7


@pytest.mark.parametrize("drive", [10.2, 100.4, 279.7, 454.3])
def test_never_negative_when_no_charge_data(session, drive):
    """各种行驶耗电值都不能在「无充电数据」时算出负数。"""
    r = _report(session, driving_energy_kwh=drive)
    monthly_recalc.recalc_report(session, r)
    assert r.sentinel_energy_kwh is None


# ---------------------------------------------------------------------------
# 2. 有明细时：行为不变
# ---------------------------------------------------------------------------


def test_with_charges_sentinel_computed(session):
    """有充电明细 → 正常计算（充电量 − 行驶耗电）。"""
    _charge(session, d=date(2026, 6, 1), kwh=100.0)
    r = _report(session, driving_energy_kwh=60.0)
    monthly_recalc.recalc_report(session, r)

    assert r.charging_energy_kwh == pytest.approx(100.0)
    assert r.sentinel_energy_kwh == pytest.approx(40.0)


def test_real_negative_still_allowed(session):
    """**有数据**时仍允许负数（动用电池存量）。

    这条必须保留：不能因为「不许出现负数」就把真实的负值也抹掉。
    """
    _charge(session, d=date(2026, 7, 5), kwh=30.0)
    r = _report(session, month=7, driving_energy_kwh=80.0)
    monthly_recalc.recalc_report(session, r)

    assert r.charging_energy_kwh == pytest.approx(30.0)
    assert r.sentinel_energy_kwh == pytest.approx(-50.0)


def test_no_drive_energy_sentinel_null(session):
    """有充电量但没行驶耗电 → 也算不出。"""
    _charge(session, d=date(2026, 6, 1), kwh=100.0)
    r = _report(session, driving_energy_kwh=None)
    monthly_recalc.recalc_report(session, r)

    assert r.charging_energy_kwh == pytest.approx(100.0)
    assert r.sentinel_energy_kwh is None


# ---------------------------------------------------------------------------
# 3. 金额与电量分开处理（口径差异要守住）
# ---------------------------------------------------------------------------


def test_amounts_and_energy_both_null(session):
    """**2026-11-27 统一口径**：电量与金额都遵循「无明细 → NULL」。

    用户原话：
        「截图是0写0，截图没有就None。前端None全部显示为空白」

    所以不再有「金额特殊记 0」的例外 —— 那样界面上 0 与空白混杂，
    反而看不出哪些是「真没花钱」。
    """
    r = _report(session)
    monthly_recalc.recalc_report(session, r)

    assert r.charging_amount is None
    assert r.fuel_amount is None
    assert r.total_energy_cost is None
    assert r.charging_energy_kwh is None
    assert r.sentinel_energy_kwh is None


def test_zero_kwh_record_is_real_zero(session):
    """**有**一条充电记录但电量是 0 → 这是真实 0，不能变成 None。"""
    _charge(session, d=date(2026, 6, 1), kwh=0.0, amount=0.0)
    r = _report(session, driving_energy_kwh=10.0)
    monthly_recalc.recalc_report(session, r)

    assert r.charging_energy_kwh == 0.0, "有明细时 0 就是 0"
    assert r.sentinel_energy_kwh == pytest.approx(-10.0), "有数据时允许负数"


# ---------------------------------------------------------------------------
# 3b. 金额类：同样遵循「无明细 → None」
# ---------------------------------------------------------------------------


def test_charge_amount_null_when_no_charge_rows(session):
    """没有充电明细 → 充电金额留空（不是 0 元）。"""
    r = _report(session)
    monthly_recalc.recalc_report(session, r)
    assert r.charging_amount is None


def test_fuel_amount_null_when_no_fuel_rows(session):
    """没有加油明细 → 加油金额留空。"""
    r = _report(session)
    monthly_recalc.recalc_report(session, r)
    assert r.fuel_amount is None


def test_total_cost_null_when_both_sides_empty(session):
    """两边都没有明细 → 总费用留空（用户报的「还是显示 0」）。"""
    r = _report(session)
    monthly_recalc.recalc_report(session, r)
    assert r.total_energy_cost is None


def test_charge_amount_real_zero_kept(session):
    """有明细但金额为 0（活动抵扣后）→ 保留 0，不是 None。"""
    _charge(session, d=date(2026, 6, 1), kwh=10.0, amount=0.0)
    r = _report(session)
    monthly_recalc.recalc_report(session, r)

    assert r.charging_amount == 0.0, "有明细时 0 元要如实保留"
    assert r.total_energy_cost == 0.0, "单边有值 → 总费用算出 0"


def test_total_cost_with_charge_only(session):
    """只有充电明细 → 总费用 = 充电金额（加油按 0 计入）。"""
    _charge(session, d=date(2026, 6, 1), kwh=50.0, amount=100.0)
    r = _report(session)
    monthly_recalc.recalc_report(session, r)

    assert r.charging_amount == pytest.approx(100.0)
    assert r.fuel_amount is None
    assert r.total_energy_cost == pytest.approx(100.0)


# ---------------------------------------------------------------------------
# 4. 精度
# ---------------------------------------------------------------------------


def test_sentinel_no_float_tail(session):
    """哨兵耗电必须 round，不能留二进制尾巴（坑 7）。"""
    _charge(session, d=date(2026, 6, 1), kwh=253.5506)
    r = _report(session, driving_energy_kwh=100.4)
    monthly_recalc.recalc_report(session, r)

    assert r.sentinel_energy_kwh == pytest.approx(153.1506)
    assert "9999" not in repr(r.sentinel_energy_kwh)

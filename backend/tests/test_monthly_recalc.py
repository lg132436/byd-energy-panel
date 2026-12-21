"""月报派生字段自动重算测试。

字段分三类：

    ① 截图 OCR 获得（入库后不再动）
        年月 / 行驶里程 / HEV里程 / APP三费 / 驾驶时长 / 最长里程
        行驶耗电 / 行驶耗油

    ② 截图 OCR 后计算获得（入库后不再动）
        EV里程 = 行驶里程 − HEV里程

    ③ **明细相加**（必须随明细变化）
        充电量 / 充电金额 / 加油金额

    ④ **明细 + 截图计算**（必须随明细变化）
        油电总费用 / 哨兵耗电 / 百公里电耗 / 百公里油耗

本文件守住 ③④。
"""

from __future__ import annotations

from datetime import date, datetime

import pytest

from app.models import ChargingOrder, FuelOrder, MonthlyReport
from app.services import monthly_recalc


def _report(session, *, year=2026, month=6, **kw):
    r = MonthlyReport(year=year, month=month, **kw)
    session.add(r)
    session.flush()
    return r


def _charge(session, *, d: date, amount: float, kwh: float):
    o = ChargingOrder(
        charge_date=d, total_amount=amount, energy_kwh=kwh,
        duration_minutes=30.0,
    )
    session.add(o)
    session.flush()
    return o


def _fuel(session, *, d: datetime, amount: float, paid: float | None = None):
    f = FuelOrder(fuel_date=d, amount=amount, paid_amount=paid, volume_liters=10.0)
    session.add(f)
    session.flush()
    return f


# ---------------------------------------------------------------------------
# ③ 明细相加
# ---------------------------------------------------------------------------


def test_recalc_sums_charging_details(session):
    """★ 充电量 / 充电金额 = 该月充电明细之和。"""
    _charge(session, d=date(2026, 6, 1), amount=10.0, kwh=5.0)
    _charge(session, d=date(2026, 6, 15), amount=20.0, kwh=8.0)
    # 不在本月，不该被算进来
    _charge(session, d=date(2026, 7, 1), amount=99.0, kwh=99.0)

    r = _report(session)
    monthly_recalc.recalc_report(session, r)

    assert r.charging_amount == 30.0
    assert r.charging_energy_kwh == 13.0


def test_recalc_sums_fuel_details(session):
    """★ 加油金额 = 该月加油明细之和。"""
    _fuel(session, d=datetime(2026, 6, 5, 10, 0), amount=200.0)
    _fuel(session, d=datetime(2026, 6, 20, 10, 0), amount=150.0)
    _fuel(session, d=datetime(2026, 7, 1, 10, 0), amount=999.0)  # 不在本月

    r = _report(session)
    monthly_recalc.recalc_report(session, r)

    assert r.fuel_amount == 350.0


def test_empty_month_gives_zero(session):
    """没有明细时的口径（2026-11-27 统一）。

    用户口径：「截图/明细里有 0 → 记 0；压根没有数据 → NULL（显示空白）」。

    所以**电量与金额一视同仁**：0 条明细 → 全部 None。
      · 电量：没记录 ≠「充了 0 度」
      · 金额：没记录 ≠「花了 0 元」
      · 总费用：两边的没有 → None（不是 0）
    """
    r = _report(session)
    monthly_recalc.recalc_report(session, r)

    assert r.charging_amount is None, "没明细应留空，不能记成 0 元"
    assert r.charging_energy_kwh is None, "没明细应留空，不能记成 0 度"
    assert r.fuel_amount is None
    assert r.total_energy_cost is None
    # 连带：哨兵耗电也算不出来（充电量缺失）
    assert r.sentinel_energy_kwh is None


def test_one_side_only_still_sums(session):
    """只有一边有明细时，总费用仍要算出来（另一边按 0 计入）。"""
    _charge(session, d=date(2026, 6, 1), amount=100.0, kwh=50.0)

    r = _report(session, month=6)
    monthly_recalc.recalc_report(session, r)

    assert r.charging_amount == pytest.approx(100.0)
    assert r.fuel_amount is None, "没有加油明细 → 留空"
    assert r.total_energy_cost == pytest.approx(100.0), "总费用仍应算出"


def test_empty_month_sentinel_not_negative(session):
    """用户报的 bug：没有充电记录时，哨兵耗电不能算出负数。

    场景：只有行驶耗电（来自月报截图），没有充电明细。
    旧实现：`0 - 279.7 = -279.7` → 6 条月报全是负数。
    """
    r = _report(session, driving_energy_kwh=279.7)
    monthly_recalc.recalc_report(session, r)

    assert r.charging_energy_kwh is None
    assert r.sentinel_energy_kwh is None, (
        f"充电量缺失时不该算哨兵耗电，实际 {r.sentinel_energy_kwh}"
    )
    assert r.sentinel_energy_kwh != -279.7


# ---------------------------------------------------------------------------
# ④ 派生字段
# ---------------------------------------------------------------------------


def test_total_energy_cost(session):
    """★ 油电总费用 = 充电金额 + 加油金额。"""
    _charge(session, d=date(2026, 6, 1), amount=100.0, kwh=50.0)
    _fuel(session, d=datetime(2026, 6, 5, 10, 0), amount=200.0)

    r = _report(session)
    monthly_recalc.recalc_report(session, r)

    assert r.total_energy_cost == 300.0


def test_sentinel_energy(session):
    """★ 哨兵耗电 = 充电量 − 行驶耗电（允许负数）。"""
    _charge(session, d=date(2026, 6, 1), amount=100.0, kwh=100.0)

    r = _report(session, driving_energy_kwh=60.0)
    monthly_recalc.recalc_report(session, r)
    assert r.sentinel_energy_kwh == 40.0

    # 负数场景：行驶耗电大于充电量（用掉了电池里的存货）
    # 7 月也放一笔充电（30 度），行驶耗电 80 度 → 哨兵 = 30 - 80 = -50
    _charge(session, d=date(2026, 7, 5), amount=50.0, kwh=30.0)
    r2 = _report(session, month=7, driving_energy_kwh=80.0)
    monthly_recalc.recalc_report(session, r2)
    assert r2.sentinel_energy_kwh == -50.0


def test_avg_electric_consumption_not_recalculated(session):
    """★ 2026-11-27（用户）：百公里电耗**不由本模块重算**。

    用户原话：
        「avg_electric_consumption、avg_fuel_consumption 这两个不用覆盖，
          因为是 OCR 来的数据，不会随明细变化。
          ev_mileage、avg_electric_consumption 都只需要解析器算一次就够了」

    所以在这里塞一个值进去，重算后必须**原样保留**，不能被改掉或清空。
    """
    _charge(session, d=date(2026, 6, 1), amount=100.0, kwh=50.0)

    r = _report(session, driving_energy_kwh=100.4, ev_mileage=469.0,
                avg_electric_consumption=21.40725)
    monthly_recalc.recalc_report(session, r)

    assert r.avg_electric_consumption == pytest.approx(21.40725), (
        "解析器算好的值不该被重算覆盖"
    )


def test_avg_electric_consumption_not_invented(session):
    """值为空时也不能被重算填上（本模块不管这个字段）。"""
    _charge(session, d=date(2026, 6, 1), amount=100.0, kwh=50.0)

    r = _report(session, driving_energy_kwh=100.4, ev_mileage=469.0)
    monthly_recalc.recalc_report(session, r)

    assert r.avg_electric_consumption is None, "不该由重算凭空算出来"


def test_avg_fuel_consumption_not_recalculated(session):
    """★ 百公里油耗同理：解析器算一次，重算不碰。"""
    r = _report(session, fuel_consumption_l=19.4, hev_mileage=228.0,
                avg_fuel_consumption=8.50877)
    monthly_recalc.recalc_report(session, r)

    assert r.avg_fuel_consumption == pytest.approx(8.50877)


def test_ev_mileage_not_recalculated(session):
    """★ EV 里程也只由解析器算，重算不碰。"""
    r = _report(session, driving_mileage=697.0, hev_mileage=228.0,
                ev_mileage=469.0)
    monthly_recalc.recalc_report(session, r)

    assert r.ev_mileage == pytest.approx(469.0)


def test_zero_denominator_gives_null(session):
    """分母为 0 → 这两个字段保持解析器给的值（本模块不重算、不清空）。"""
    r = _report(session, driving_energy_kwh=10.0, ev_mileage=0.0,
                fuel_consumption_l=5.0, hev_mileage=0.0)
    monthly_recalc.recalc_report(session, r)

    # 本模块不再管这两个字段，所以它们是"没被赋值"的 None
    assert r.avg_electric_consumption is None
    assert r.avg_fuel_consumption is None


def test_missing_numerator_gives_null(session):
    """分子缺失（截图没读到）→ 派生值也 NULL。"""
    r = _report(session, ev_mileage=100.0, hev_mileage=100.0)  # 没有耗电/耗油
    monthly_recalc.recalc_report(session, r)

    assert r.avg_electric_consumption is None
    assert r.avg_fuel_consumption is None
    assert r.sentinel_energy_kwh is None  # 充电量有，但行驶耗电没有


# ---------------------------------------------------------------------------
# ①② 不该被碰
# ---------------------------------------------------------------------------


def test_screenshot_fields_untouched(session):
    """★ 截图类字段和 EV里程 必须原样保留，重算不许覆盖。"""
    _charge(session, d=date(2026, 6, 1), amount=100.0, kwh=50.0)

    r = _report(
        session,
        driving_mileage=697.0, ev_mileage=469.0, hev_mileage=228.0,
        app_reference_cost=231.52, app_electricity_fee=76.17,
        app_fuel_fee=155.2, driving_duration_hours=39.5,
        max_trip_km=460.6, driving_energy_kwh=100.4,
        fuel_consumption_l=19.4,
    )
    monthly_recalc.recalc_report(session, r)

    assert r.driving_mileage == 697.0
    assert r.ev_mileage == 469.0
    assert r.hev_mileage == 228.0
    assert r.app_reference_cost == pytest.approx(231.52)
    assert r.app_electricity_fee == pytest.approx(76.17)
    assert r.app_fuel_fee == pytest.approx(155.2)
    assert r.driving_duration_hours == pytest.approx(39.5)
    assert r.max_trip_km == pytest.approx(460.6)
    assert r.driving_energy_kwh == pytest.approx(100.4)
    assert r.fuel_consumption_l == pytest.approx(19.4)


# ---------------------------------------------------------------------------
# 边界
# ---------------------------------------------------------------------------


def test_recalc_month_missing_report(session):
    """该月没有月报 → 什么都不做，返回 None。"""
    assert monthly_recalc.recalc_month(session, 2026, 12) is None


def test_recalc_for_date_none(session):
    """日期为空 → 返回 None，不炸。"""
    assert monthly_recalc.recalc_for_date(session, None) is None


def test_recalc_month_finds_and_updates(session):
    _charge(session, d=date(2026, 6, 10), amount=50.0, kwh=25.0)
    _report(session)
    session.commit()

    out = monthly_recalc.recalc_month(session, 2026, 6)
    assert out is not None
    assert "charging_amount" in out["changed"]


def test_changed_list_reports_only_differences(session):
    """第二次重算时数值没变 → changed 为空（幂等）。"""
    _charge(session, d=date(2026, 6, 10), amount=50.0, kwh=25.0)
    r = _report(session)
    session.commit()

    first = monthly_recalc.recalc_report(session, r)
    session.commit()
    assert first["changed"], "第一次应该有变化"

    second = monthly_recalc.recalc_report(session, r)
    assert second["changed"] == [], "第二次不该有变化"


def test_recalc_all(session):
    """重算全部月报。"""
    _charge(session, d=date(2026, 6, 1), amount=10.0, kwh=5.0)
    _charge(session, d=date(2026, 7, 1), amount=20.0, kwh=10.0)
    _report(session, month=6)
    _report(session, month=7)
    session.commit()

    out = monthly_recalc.recalc_all(session)
    assert len(out) == 2
    assert out[0]["month"] == 6
    assert out[1]["month"] == 7


def test_boundary_days_included(session):
    """月初和月末那天都算进本月。"""
    _charge(session, d=date(2026, 6, 1), amount=10.0, kwh=1.0)    # 月初
    _charge(session, d=date(2026, 6, 30), amount=20.0, kwh=2.0)   # 月末
    _charge(session, d=date(2026, 5, 31), amount=99.0, kwh=99.0)  # 上月末，不算
    _charge(session, d=date(2026, 7, 1), amount=99.0, kwh=99.0)   # 下月初，不算

    r = _report(session)
    monthly_recalc.recalc_report(session, r)

    assert r.charging_amount == 30.0
    assert r.charging_energy_kwh == 3.0


def test_december_boundary(session):
    """12 月的月末要算到 12-31（不能跨年算错）。"""
    _charge(session, d=date(2026, 12, 31), amount=10.0, kwh=1.0)
    _charge(session, d=date(2027, 1, 1), amount=99.0, kwh=99.0)

    r = _report(session, month=12)
    monthly_recalc.recalc_report(session, r)

    assert r.charging_amount == 10.0


# ---------------------------------------------------------------------------
# 加油金额口径（用户 2026-11-25 明确）
# ---------------------------------------------------------------------------


def test_fuel_uses_paid_when_present(session):
    """★ 有实付（paid_amount）就按实付算。"""
    _fuel(session, d=datetime(2026, 6, 5, 10, 0), amount=200.0, paid=191.87)

    r = _report(session)
    monthly_recalc.recalc_report(session, r)

    assert r.fuel_amount == 191.87
    assert r.total_energy_cost == 191.87


def test_fuel_falls_back_to_amount(session):
    """★ 没有实付就用机显金额（加油照片拍不到实付，自动入库只填 amount）。"""
    _fuel(session, d=datetime(2026, 6, 5, 10, 0), amount=100.0)          # paid 为空
    _fuel(session, d=datetime(2026, 6, 20, 10, 0), amount=100.0, paid=95.93)

    r = _report(session)
    monthly_recalc.recalc_report(session, r)

    # 100（无实付，用机显） + 95.93（有实付，用实付） = 195.93
    assert r.fuel_amount == pytest.approx(195.93)


def test_fuel_zero_paid_is_treated_as_missing(session):
    """★ 实付为 0 也算「没填」，回退机显金额。

    历史数据里有 paid_amount=0 的记录（不是 NULL）。0 元加油不现实，
    那只是"还没填"。用 12 个月的历史月报反推验证过这个口径。
    """
    _fuel(session, d=datetime(2026, 6, 5, 10, 0), amount=200.0, paid=0.0)

    r = _report(session)
    monthly_recalc.recalc_report(session, r)

    assert r.fuel_amount == 200.0


# ---------------------------------------------------------------------------
# 金额不能带浮点尾巴（用户 2026-11-26）
#
# 真实事故：2026-03 三笔加油实付 96.05 + 96.33 + 192.67
# 在 IEEE754 里等于 385.04999999999995（14 位小数），
# 直接存进 fuel_amount 后月报显示 385.04999999999995，
# total_energy_cost 变成 616.5799999999999。
# ---------------------------------------------------------------------------


def test_fuel_amount_has_no_float_tail(session):
    """★ 加油金额必须是 2 位，不能有 385.04999999999995 这种尾巴。"""
    for d, amt, paid in (
        (datetime(2026, 3, 7, 10, 0), 100.0, 96.05),
        (datetime(2026, 3, 9, 10, 0), 100.0, 96.33),
        (datetime(2026, 3, 23, 10, 0), 200.0, 192.67),
    ):
        _fuel(session, d=d, amount=amt, paid=paid)

    r = _report(session, month=3)
    monthly_recalc.recalc_report(session, r)

    assert r.fuel_amount == 385.05, f"实际 {r.fuel_amount!r}"
    # 用 repr 判位数：385.04999999999995 会被 round 成 385.05
    assert "9999" not in repr(r.fuel_amount), f"带浮点尾巴：{r.fuel_amount!r}"


def test_total_energy_cost_has_no_float_tail(session):
    """★ 油电总费用同样不能带尾巴。"""
    _charge(session, d=date(2026, 3, 1), amount=231.53, kwh=296.1161)
    for d, amt, paid in (
        (datetime(2026, 3, 7, 10, 0), 100.0, 96.05),
        (datetime(2026, 3, 9, 10, 0), 100.0, 96.33),
        (datetime(2026, 3, 23, 10, 0), 200.0, 192.67),
    ):
        _fuel(session, d=d, amount=amt, paid=paid)

    r = _report(session, month=3)
    monthly_recalc.recalc_report(session, r)

    assert r.total_energy_cost == 616.58, f"实际 {r.total_energy_cost!r}"
    assert "9999" not in repr(r.total_energy_cost)


def test_charging_amount_rounded_to_2(session):
    """充电金额也 round 到 2 位。"""
    for i in range(3):
        _charge(session, d=date(2026, 3, 1 + i), amount=10.01, kwh=1.0)

    r = _report(session, month=3)
    monthly_recalc.recalc_report(session, r)

    assert r.charging_amount == 30.03, f"实际 {r.charging_amount!r}"


def test_sentinel_has_no_float_tail(session):
    """★ 哨兵耗电同样不能有 15 位尾巴（上一轮修过一次，这里守住）。"""
    _charge(session, d=date(2026, 3, 1), amount=100.0, kwh=253.5506)

    r = _report(session, month=3, driving_energy_kwh=100.4)
    monthly_recalc.recalc_report(session, r)

    assert r.sentinel_energy_kwh == 153.1506, f"实际 {r.sentinel_energy_kwh!r}"
    assert "9999" not in repr(r.sentinel_energy_kwh)


def test_all_derived_fields_respect_decimals(session):
    """★ 一次性检查：电量类 ≤ 5 位、金额类 ≤ 2 位。"""
    from decimal import Decimal

    _charge(session, d=date(2026, 3, 1), amount=231.53, kwh=296.1161)
    for d, amt, paid in (
        (datetime(2026, 3, 7, 10, 0), 100.0, 96.05),
        (datetime(2026, 3, 9, 10, 0), 100.0, 96.33),
        (datetime(2026, 3, 23, 10, 0), 200.0, 192.67),
    ):
        _fuel(session, d=d, amount=amt, paid=paid)

    r = _report(
        session, month=3,
        driving_energy_kwh=176.9, ev_mileage=857.9,
        fuel_consumption_l=50.0, hev_mileage=568.0,
    )
    monthly_recalc.recalc_report(session, r)

    def dp(v):
        return max(0, -Decimal(repr(v)).as_tuple().exponent) if v is not None else 0

    # 金额类：≤ 2 位
    for f in ("charging_amount", "fuel_amount", "total_energy_cost"):
        v = getattr(r, f)
        assert dp(v) <= 2, f"{f} 有 {dp(v)} 位小数：{v!r}"
    # 电量类：≤ 5 位
    for f in ("charging_energy_kwh", "sentinel_energy_kwh",
              "avg_electric_consumption", "avg_fuel_consumption"):
        v = getattr(r, f)
        assert dp(v) <= 5, f"{f} 有 {dp(v)} 位小数：{v!r}"

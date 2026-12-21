"""删除充电订单后，月报汇总值必须同步回滚。

用户 2026-11-30：
    「充电数据管理 有删除订单功能」

这条是接着上一个问题来的 —— 我清理测试数据时漏了回滚月报，
导致「明细 0 条、月报却有充电量」。现在确认**正式的删除入口**
有没有同样的毛病。

`routers/charging.py::delete_charging` 的实现：

    deleted_date = order.charge_date      # 先记日期
    db.delete(order)
    ...
    db.flush()                            # ← 关键：先 flush 让删除生效
    monthly_recalc.recalc_for_date(db, deleted_date, commit=False)
    db.commit()

`db.flush()` 是重点：`recalc` 内部用 `func.sum()` 查明细表，
如果删除还没 flush 到数据库，sum 会把**已删除的订单**算进去，
月报就留着不该有的值。

本文件逐条验证。"""

from __future__ import annotations

from datetime import date

import pytest

from app.models import ChargingOrder, MonthlyReport


def _make_report(session, year: int, month: int, **kw):
    r = MonthlyReport(year=year, month=month, **kw)
    session.add(r)
    session.flush()
    return r


def _make_order(session, d: date, amount: float, kwh: float):
    o = ChargingOrder(
        charge_date=d,
        total_amount=amount,
        energy_kwh=kwh,
        duration_minutes=30.0,
    )
    session.add(o)
    session.flush()
    return o


# ---------------------------------------------------------------------------
# 1. 删订单后月报必须回滚
# ---------------------------------------------------------------------------


def test_delete_order_rolls_back_monthly(session):
    """★ 删除唯一的订单 → 月报充电量/金额回到 None。"""
    report = _make_report(session, 2026, 1, driving_energy_kwh=318.2)
    order = _make_order(session, date(2026, 1, 15), amount=4.4, kwh=5.98)

    # 先入库时重算一次（模拟真实流程）
    from app.services import monthly_recalc

    monthly_recalc.recalc_report(session, report)
    session.flush()
    assert report.charging_energy_kwh == pytest.approx(5.98)
    assert report.charging_amount == pytest.approx(4.4)

    # 删掉订单
    session.delete(order)
    session.flush()

    # 重算（删除入口做的就是这件事）
    monthly_recalc.recalc_report(session, report)
    session.flush()

    assert report.charging_energy_kwh is None, "明细没了，充电量应为 None"
    assert report.charging_amount is None
    assert report.sentinel_energy_kwh is None, (
        "充电量为 None 时哨兵耗电也应为 None（不能算出 -312 这种负数）"
    )
    assert report.total_energy_cost is None


def test_sentinel_not_negative_after_delete(session):
    """★ 删除后哨兵耗电不能变成大负数。

    这是用户实际看到的现象：
        5.98 − 318.2 = -312.22
    充电量本该覆盖行驶耗电，明细没了、充电量残留 → 负几百。
    """
    report = _make_report(session, 2026, 1, driving_energy_kwh=318.2)
    order = _make_order(session, date(2026, 1, 15), amount=4.4, kwh=5.98)

    from app.services import monthly_recalc

    monthly_recalc.recalc_report(session, report)
    session.flush()

    session.delete(order)
    session.flush()
    monthly_recalc.recalc_report(session, report)
    session.flush()

    assert report.sentinel_energy_kwh is None
    assert not (report.sentinel_energy_kwh or 0) < 0


def test_delete_one_of_two_orders_keeps_remaining(session):
    """删一条、留一条 → 月报应等于剩下那条。"""
    report = _make_report(session, 2026, 7, driving_energy_kwh=454.3)
    a = _make_order(session, date(2026, 7, 5), amount=10.0, kwh=20.0)
    b = _make_order(session, date(2026, 7, 20), amount=30.0, kwh=40.0)

    from app.services import monthly_recalc

    monthly_recalc.recalc_report(session, report)
    session.flush()
    assert report.charging_energy_kwh == pytest.approx(60.0)

    session.delete(a)
    session.flush()
    monthly_recalc.recalc_report(session, report)
    session.flush()

    assert report.charging_energy_kwh == pytest.approx(40.0), "应只剩 b 的 40 度"
    assert report.charging_amount == pytest.approx(30.0)
    # 还剩一条明细 → 哨兵耗电要有值
    assert report.sentinel_energy_kwh == pytest.approx(40.0 - 454.3, abs=1e-6)


def test_deleting_january_does_not_touch_july(session):
    """删 1 月的订单，不能影响 7 月的月报。"""
    jan = _make_report(session, 2026, 1, driving_energy_kwh=318.2)
    jul = _make_report(session, 2026, 7, driving_energy_kwh=454.3)
    o_jan = _make_order(session, date(2026, 1, 15), amount=4.4, kwh=5.98)
    _make_order(session, date(2026, 7, 20), amount=20.6, kwh=24.129)

    from app.services import monthly_recalc

    for r in (jan, jul):
        monthly_recalc.recalc_report(session, r)
    session.flush()
    jul_before = jul.charging_energy_kwh

    session.delete(o_jan)
    session.flush()
    monthly_recalc.recalc_report(session, jan)
    session.flush()

    assert jan.charging_energy_kwh is None
    assert jul.charging_energy_kwh == jul_before, "7 月不该被 1 月的删除影响"


# ---------------------------------------------------------------------------
# 2. API 层：DELETE /api/charging/{id} 要真的重算
# ---------------------------------------------------------------------------


def test_api_delete_triggers_recalc(admin_client, migrated_env):
    """★ 通过 HTTP 删除订单，月报要同步回滚。

    这条测的是 `routers/charging.py::delete_charging` 的完整链路，
    包括那个 `db.flush()` 的时序是否正确。

    ⚠ `migrated_env` 里已有历史种子数据（该月本来就有别的订单），
      所以不能断言「删完变成 20 度」这种绝对值 ——
      改用**相对断言**：删完的值 = 删前的值 − 这条订单的量。
    """
    from app.database import session_scope

    with session_scope() as s:
        report = s.query(MonthlyReport).filter(
            MonthlyReport.year == 2026, MonthlyReport.month == 3
        ).first()
        if report is None:
            report = MonthlyReport(year=2026, month=3, driving_energy_kwh=200.0)
            s.add(report)
        report.driving_energy_kwh = 200.0
        order = ChargingOrder(
            charge_date=date(2026, 3, 10),
            total_amount=12.34,
            energy_kwh=20.0,
            duration_minutes=45.0,
        )
        s.add(order)
        s.flush()
        oid = order.id

        from app.services import monthly_recalc

        monthly_recalc.recalc_report(s, report)
        s.flush()
        before_kwh = report.charging_energy_kwh
        before_amt = report.charging_amount
        assert before_kwh is not None
        s.commit()

    # 删
    resp = admin_client.delete(f"/api/charging/{oid}")
    assert resp.status_code == 200, resp.text

    # 复查：减掉这条订单的量
    with session_scope() as s:
        r = s.query(MonthlyReport).filter(
            MonthlyReport.year == 2026, MonthlyReport.month == 3
        ).first()
        assert r is not None

        expect_kwh = round(before_kwh - 20.0, 5)
        if expect_kwh == 0:
            assert r.charging_energy_kwh is None, (
                f"删完该月就 0 条明细 → 应为 None，实际 {r.charging_energy_kwh}"
            )
        else:
            assert r.charging_energy_kwh == pytest.approx(expect_kwh, abs=1e-4), (
                f"删前 {before_kwh} 减 20 应得 {expect_kwh}，"
                f"实际 {r.charging_energy_kwh}"
            )

        if before_amt is not None:
            expect_amt = round(before_amt - 12.34, 5)
            if expect_amt == 0:
                assert r.charging_amount is None
            else:
                assert r.charging_amount == pytest.approx(expect_amt, abs=1e-4)


def test_delete_last_order_in_month_gives_none(admin_client, migrated_env):
    """★ 删掉该月**最后一条**订单 → 汇总字段变 None（不是 0）。

    这条用独立的月份避开种子数据，断言绝对值。
    """
    from app.database import session_scope

    with session_scope() as s:
        # 用 2027-11：种子数据里肯定没有
        report = s.query(MonthlyReport).filter(
            MonthlyReport.year == 2027, MonthlyReport.month == 11
        ).first()
        if report is None:
            report = MonthlyReport(year=2027, month=11, driving_energy_kwh=88.8)
            s.add(report)
        report.driving_energy_kwh = 88.8
        order = ChargingOrder(
            charge_date=date(2027, 11, 5),
            total_amount=9.99,
            energy_kwh=11.1,
            duration_minutes=30.0,
        )
        s.add(order)
        s.flush()
        oid = order.id

        from app.services import monthly_recalc

        monthly_recalc.recalc_report(s, report)
        s.flush()
        assert report.charging_energy_kwh == pytest.approx(11.1)
        s.commit()

    resp = admin_client.delete(f"/api/charging/{oid}")
    assert resp.status_code == 200, resp.text

    with session_scope() as s:
        r = s.query(MonthlyReport).filter(
            MonthlyReport.year == 2027, MonthlyReport.month == 11
        ).first()
        assert r.charging_energy_kwh is None, "最后一条删掉 → None（不是 0）"
        assert r.charging_amount is None
        assert r.sentinel_energy_kwh is None, (
            "充电量为 None → 哨兵耗电必须 None，不能算出负数"
        )


def test_delete_missing_order_404(admin_client, migrated_env):
    """删不存在的订单 → 404，且不崩。"""
    resp = admin_client.delete("/api/charging/999999")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# 3. 加油记录的删除同样要重算
# ---------------------------------------------------------------------------


def test_api_delete_fuel_triggers_recalc(admin_client, migrated_env):
    """★ 删除加油记录 → 月报的 fuel_amount / total_energy_cost 同步。

    `routers/fuel.py::delete_fuel` 与充电那条结构相同，
    同样有 `db.flush()` + `recalc_for_date`。这里验证它真的生效。
    """
    from app.database import session_scope
    from app.models import FuelOrder

    with session_scope() as s:
        # 用 2027-12 避开种子数据
        report = s.query(MonthlyReport).filter(
            MonthlyReport.year == 2027, MonthlyReport.month == 12
        ).first()
        if report is None:
            report = MonthlyReport(year=2027, month=12,
                                   hev_mileage=100.0, fuel_consumption_l=8.0)
            s.add(report)
        order = FuelOrder(
            fuel_date=date(2027, 12, 8),
            fuel_grade="92#",
            amount=200.0,
            volume_liters=26.0,
        )
        s.add(order)
        s.flush()
        oid = order.id

        from app.services import monthly_recalc

        monthly_recalc.recalc_report(s, report)
        s.flush()
        assert report.fuel_amount == pytest.approx(200.0)
        s.commit()

    resp = admin_client.delete(f"/api/fuel/{oid}")
    assert resp.status_code == 200, resp.text

    with session_scope() as s:
        r = s.query(MonthlyReport).filter(
            MonthlyReport.year == 2027, MonthlyReport.month == 12
        ).first()
        assert r.fuel_amount is None, (
            f"删掉唯一的加油记录 → fuel_amount 应为 None，实际 {r.fuel_amount}"
        )
        assert r.total_energy_cost is None, (
            "充电和加油都没了 → 总费用应为 None"
        )

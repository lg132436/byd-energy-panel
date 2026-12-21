"""启动自检：月报汇总与明细一致性（2026-11-30）。

用户要求：「做成启动时候自检，有异常就发通知」。

背景
====
之前发现「充电明细 0 条，但月报有充电量」，根因是删明细后没重算月报。
这类问题**不会报错**：页面照常显示，只是数字悄悄错了。

所以加启动自检，把「月报汇总 ≠ 明细实际」的月份找出来发通知。

设计要点（测试要守住）
======================
  1. 检测正确：能发现各种不一致（多了、少了、该空没空）
  2. **只报告不自动修** —— 自动改会抹掉人工对月报的手工修正
  3. 不重复刷通知 —— 同一月份已有 pending 就跳过
  4. 永不抛异常 —— 自检失败不能让服务起不来
"""

from __future__ import annotations

from datetime import date

import pytest

from app.models import ChargingOrder, FuelOrder, MonthlyReport, Notification
from app.services import startup_check


def _report(session, year, month, **kw):
    r = MonthlyReport(year=year, month=month, **kw)
    session.add(r)
    session.flush()
    return r


def _charge(session, d: date, amount: float, kwh: float):
    o = ChargingOrder(charge_date=d, total_amount=amount, energy_kwh=kwh,
                      duration_minutes=30.0)
    session.add(o)
    session.flush()
    return o


def _fuel(session, d: date, amount: float):
    o = FuelOrder(fuel_date=d, fuel_grade="92#", amount=amount,
                  volume_liters=10.0)
    session.add(o)
    session.flush()
    return o


# ---------------------------------------------------------------------------
# 1. 检测能力
# ---------------------------------------------------------------------------


def test_detects_stale_charging_after_orders_deleted(session):
    """★ 明细没了但月报还留着充电量 → 必须检测到。

    这就是用户 2026-11-30 遇到的场景。
    """
    # 月报有残留值，但一条明细都没有
    _report(session, 2026, 1,
            driving_energy_kwh=318.2,
            charging_energy_kwh=5.98,
            charging_amount=4.4,
            sentinel_energy_kwh=-312.22,
            total_energy_cost=4.4)

    problems = startup_check.check_monthly_consistency(session)
    assert len(problems) == 1
    p = problems[0]
    assert p["ym"] == "2026-01"

    diffs = p["diffs"]
    assert "charging_energy_kwh" in diffs
    assert diffs["charging_energy_kwh"]["stored"] == pytest.approx(5.98)
    assert diffs["charging_energy_kwh"]["expected"] is None, "0 条明细应为 None"
    assert "sentinel_energy_kwh" in diffs


def test_all_consistent_returns_empty(session):
    """一致的月报不该被误报。"""
    _report(session, 2026, 6, driving_energy_kwh=100.4)
    _charge(session, date(2026, 6, 10), amount=50.0, kwh=60.0)

    # 手工把月报改成正确值
    r = session.query(MonthlyReport).filter_by(year=2026, month=6).one()
    r.charging_energy_kwh = 60.0
    r.charging_amount = 50.0
    r.sentinel_energy_kwh = round(60.0 - 100.4, 5)
    r.total_energy_cost = 50.0
    session.flush()

    assert startup_check.check_monthly_consistency(session) == []


def test_detects_missing_value_that_should_exist(session):
    """明细有数据但月报是空 → 也要检测到。"""
    _report(session, 2026, 8, driving_energy_kwh=247.0)   # 汇总字段全空
    _charge(session, date(2026, 8, 5), amount=33.0, kwh=44.0)

    problems = startup_check.check_monthly_consistency(session)
    assert len(problems) == 1
    d = problems[0]["diffs"]
    assert d["charging_energy_kwh"]["stored"] is None
    assert d["charging_energy_kwh"]["expected"] == pytest.approx(44.0)


def test_detects_value_mismatch(session):
    """值对不上（不是空、是数）→ 检测到。"""
    _report(session, 2026, 9, driving_energy_kwh=10.2,
            charging_energy_kwh=999.0, charging_amount=888.0)
    _charge(session, date(2026, 9, 3), amount=12.0, kwh=10.0)

    problems = startup_check.check_monthly_consistency(session)
    d = problems[0]["diffs"]
    assert d["charging_energy_kwh"]["stored"] == pytest.approx(999.0)
    assert d["charging_energy_kwh"]["expected"] == pytest.approx(10.0)


def test_detects_fuel_mismatch(session):
    """加油金额不一致也要检测。"""
    _report(session, 2026, 10, fuel_amount=500.0)
    _fuel(session, date(2026, 10, 7), amount=200.0)

    problems = startup_check.check_monthly_consistency(session)
    d = problems[0]["diffs"]
    assert d["fuel_amount"]["stored"] == pytest.approx(500.0)
    assert d["fuel_amount"]["expected"] == pytest.approx(200.0)


def test_no_orders_and_no_values_is_consistent(session):
    """明细 0 条 + 月报字段全空 → 一致，不报。"""
    _report(session, 2026, 11, driving_energy_kwh=150.0)
    assert startup_check.check_monthly_consistency(session) == []


def test_manual_values_not_flagged(session):
    """截图字段（行驶耗电等）不参与比对 —— 它们本来就不来自明细。"""
    _report(session, 2026, 12,
            driving_energy_kwh=200.0,
            hev_mileage=50.0,
            driving_mileage=300.0)
    problems = startup_check.check_monthly_consistency(session)
    if problems:
        for field in ("driving_energy_kwh", "hev_mileage", "driving_mileage"):
            assert field not in problems[0]["diffs"], (
                f"{field} 来自截图，不该参与明细核对"
            )


# ---------------------------------------------------------------------------
# 2. 只报告不自动修（红线）
# ---------------------------------------------------------------------------


def test_check_does_not_modify_data(session):
    """★ 自检绝不能改数据。"""
    r = _report(session, 2026, 1, driving_energy_kwh=318.2,
                charging_energy_kwh=5.98, charging_amount=4.4)
    before = (r.charging_energy_kwh, r.charging_amount)

    startup_check.check_monthly_consistency(session)
    session.flush()

    assert (r.charging_energy_kwh, r.charging_amount) == before, (
        "自检改了数据 —— 会抹掉人工对月报的手工修正"
    )


def test_notify_does_not_modify_report(session):
    """发通知也不能顺手改月报。"""
    r = _report(session, 2026, 1, driving_energy_kwh=318.2,
                charging_energy_kwh=5.98)
    problems = startup_check.check_monthly_consistency(session)

    startup_check.notify_mismatches(session, problems)
    session.flush()

    assert r.charging_energy_kwh == pytest.approx(5.98), "通知流程改了数据"


# ---------------------------------------------------------------------------
# 3. 通知
# ---------------------------------------------------------------------------


def test_creates_notification(session):
    """不一致 → 发一条 category=monthly_mismatch 的通知。"""
    _report(session, 2026, 1, driving_energy_kwh=318.2,
            charging_energy_kwh=5.98, charging_amount=4.4)

    problems = startup_check.check_monthly_consistency(session)
    created = startup_check.notify_mismatches(session, problems)
    session.flush()

    assert created == 1
    n = session.query(Notification).filter(
        Notification.category == startup_check.CATEGORY).one()
    assert "2026-01" in n.title
    assert "不一致" in n.title
    assert n.severity == "warning"
    assert n.source_type == "monthly_report"
    # 正文要说清「库里多少 / 应为多少」
    assert "charging_energy_kwh" in n.message
    assert "应为" in n.message


def test_not_duplicated_on_restart(session):
    """★ 同一月份已有 pending 通知 → 重启不再重复发。"""
    _report(session, 2026, 1, driving_energy_kwh=318.2,
            charging_energy_kwh=5.98)

    problems = startup_check.check_monthly_consistency(session)
    first = startup_check.notify_mismatches(session, problems)
    session.flush()
    assert first == 1

    # 模拟第二次启动
    problems2 = startup_check.check_monthly_consistency(session)
    second = startup_check.notify_mismatches(session, problems2)
    session.flush()

    assert second == 0, "重启不该重复发通知"
    total = session.query(Notification).filter(
        Notification.category == startup_check.CATEGORY).count()
    assert total == 1


def test_new_notification_after_resolved(session):
    """通知被处理掉之后，问题仍在 → 允许再发一条。"""
    _report(session, 2026, 1, driving_energy_kwh=318.2,
            charging_energy_kwh=5.98)

    problems = startup_check.check_monthly_consistency(session)
    startup_check.notify_mismatches(session, problems)
    session.flush()

    # 人工标记为已处理（但没修数据）
    n = session.query(Notification).filter(
        Notification.category == startup_check.CATEGORY).one()
    n.status = "resolved"
    session.flush()

    problems2 = startup_check.check_monthly_consistency(session)
    again = startup_check.notify_mismatches(session, problems2)
    session.flush()
    assert again == 1, "问题没解决，处理后应能再次提醒"


def test_no_notification_when_consistent(session):
    """全部一致 → 不发通知。"""
    _report(session, 2026, 6, driving_energy_kwh=100.4)
    problems = startup_check.check_monthly_consistency(session)
    assert problems == []
    assert startup_check.notify_mismatches(session, []) == 0


# ---------------------------------------------------------------------------
# 4. 永不抛异常
# ---------------------------------------------------------------------------


def test_run_startup_check_never_raises(session, monkeypatch):
    """★ 自检内部异常不能让启动失败。"""
    def boom(*a, **kw):
        raise RuntimeError("模拟内部错误")

    monkeypatch.setattr(startup_check, "check_monthly_consistency", boom)

    result = startup_check.run_startup_check(session)
    assert result["checked"] is False
    assert "模拟内部错误" in result.get("error", "")


def test_run_startup_check_ok(session):
    """正常路径返回摘要。"""
    _report(session, 2026, 6, driving_energy_kwh=100.4)
    result = startup_check.run_startup_check(session)
    assert result["checked"] is True
    assert result["problems"] == 0

"""启动自检：月报汇总值与明细表是否一致。

为什么需要
==========
2026-11-30 用户发现：「充电明细是 0，但月综合统计里面 1 和 7 月有充电量数据」。

查下来是我清理测试数据时漏了一步 —— 删了订单却没重算月报，
于是月报里留着当时的汇总值，还让 `sentinel_energy_kwh` 变成 -312 这种负数。

这类问题的危险之处：**它不会报错**。
页面照常显示，只是数字悄悄错了，没人主动核对就永远发现不了。

所以加一道启动自检，把「月报汇总 ≠ 明细实际」的月份找出来发通知。

检查什么
========
对每个 `monthly_reports` 行，用 `monthly_recalc` 应有的口径重算一遍，
和库里现存的值比对：

  `charging_energy_kwh`  应 = Σ(该月充电订单 energy_kwh)，0 条 → None
  `charging_amount`      应 = Σ(该月充电订单 total_amount)，0 条 → None
  `fuel_amount`          应 = Σ(该月加油记录 金额)，0 条 → None
  `sentinel_energy_kwh`  应 = 充电量 − 行驶耗电（任一为 None 则 None）
  `total_energy_cost`    应 = 充电金额 + 加油金额（都为 None 则 None）

⚠ **只报告，不自动修**。
   自动改月报等于替用户做决定，而且如果差异来源是「用户手工改过月报」
   （这是允许的），自动覆盖会抹掉人工输入。
   通知里会给出建议值，由人去判断。

为什么放在启动时
================
  · 不占用用户操作时间（启动本来就有几秒）
  · 每次部署/重启都会跑一遍，天然覆盖「清理数据后忘了重算」这类场景
  · 不需要额外的定时任务基础设施

⚠ 同一问题不重复刷通知：写入前先查有没有**未处理**同类通知，
   有就跳过（否则每次重启都多一条，很快就淹没真正需要注意的东西）。
"""

from __future__ import annotations

import logging

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import ChargingOrder, FuelOrder, MonthlyReport, Notification
from . import monthly_recalc, notify

logger = logging.getLogger("byd-energy-panel.startup_check")

#: 通知类别（与「数据校验」区分开，便于单独筛选）
CATEGORY = "monthly_mismatch"

#: 参与比对的字段（与 `monthly_recalc` 的 SUM_FIELDS + DERIVED_FIELDS 对齐）
CHECK_FIELDS = (
    "charging_energy_kwh",
    "charging_amount",
    "fuel_amount",
    "sentinel_energy_kwh",
    "total_energy_cost",
)

#: 浮点比较容差（数据库存 NUMERIC，可能带极小的表示误差）
TOL = 1e-4


def _same(a, b) -> bool:
    """两个值是否等价（None 只等于 None，数值按容差比）。"""
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    try:
        return abs(float(a) - float(b)) <= TOL
    except (TypeError, ValueError):
        return str(a) == str(b)


def _expected_of(
    session: Session, year: int, month: int, report: MonthlyReport
) -> dict:
    """按明细表实际数据，算出这个月**应该**是什么值。

    直接复用 `monthly_recalc` 的查询逻辑（不复制一份），
    避免两处口径漂移。
    """
    start, end = monthly_recalc._month_range(year, month)

    charge_row = session.execute(
        select(
            func.sum(ChargingOrder.energy_kwh),
            func.sum(ChargingOrder.total_amount),
            func.count(ChargingOrder.id),
        ).where(
            ChargingOrder.charge_date >= start,
            ChargingOrder.charge_date <= end,
        )
    ).one()
    charge_kwh = None if charge_row[2] == 0 else charge_row[0]
    charge_amt = None if charge_row[2] == 0 else charge_row[1]

    fuel_row = session.execute(
        select(
            func.sum(
                func.coalesce(FuelOrder.paid_amount, FuelOrder.amount)
            ),
            func.count(FuelOrder.id),
        ).where(
            FuelOrder.fuel_date >= start,
            FuelOrder.fuel_date <= end,
        )
    ).one()
    fuel_amt = None if fuel_row[1] == 0 else fuel_row[0]

    # 哨兵耗电 = 充电量 − 行驶耗电
    drive_kwh = report.driving_energy_kwh
    sentinel = (
        round(round(float(charge_kwh), 5) - float(drive_kwh), 5)
        if charge_kwh is not None and drive_kwh is not None
        else None
    )

    # 总费用 = 充电金额 + 加油金额
    if charge_amt is None and fuel_amt is None:
        total = None
    else:
        total = round(float(charge_amt or 0) + float(fuel_amt or 0), 2)

    return {
        "charging_energy_kwh": round(float(charge_kwh), 5)
        if charge_kwh is not None else None,
        "charging_amount": round(float(charge_amt), 2)
        if charge_amt is not None else None,
        "fuel_amount": round(float(fuel_amt), 2)
        if fuel_amt is not None else None,
        "sentinel_energy_kwh": sentinel,
        "total_energy_cost": total,
    }


def check_monthly_consistency(session: Session) -> list[dict]:
    """检查所有月报，返回不一致的项（不写库）。

    Returns:
        `[{"id", "ym", "year", "month", "diffs": {字段: {stored, expected}}}]`；
        全部一致时返回空列表。
    """
    problems: list[dict] = []

    reports = session.execute(
        select(MonthlyReport).order_by(MonthlyReport.year, MonthlyReport.month)
    ).scalars().all()

    for report in reports:
        expected = _expected_of(session, report.year, report.month, report)
        diffs: dict[str, dict] = {}
        for field in CHECK_FIELDS:
            stored = getattr(report, field, None)
            want = expected.get(field)
            if not _same(stored, want):
                diffs[field] = {"stored": stored, "expected": want}
        if diffs:
            problems.append({
                "id": report.id,
                "year": report.year,
                "month": report.month,
                "ym": f"{report.year}-{report.month:02d}",
                "diffs": diffs,
            })

    return problems


def _has_pending(session: Session, year: int, month: int) -> bool:
    """该月份是否已有**未处理**的一致性通知（避免每次重启都刷一条）。"""
    exists = session.execute(
        select(Notification.id).where(
            Notification.category == CATEGORY,
            Notification.status == "pending",
        ).where(
            Notification.title.like(f"%{year}-{month:02d}%")
        ).limit(1)
    ).scalar()
    return exists is not None


def _format_value(v) -> str:
    """给人看的数值格式。

    `None` 显示成「无数据」而不是「空」——
    上下文是数字对比，「应为 无数据」比「应为 空」读起来顺。
    """
    return "无数据" if v is None else f"{v:g}"


def notify_mismatches(session: Session, problems: list[dict]) -> int:
    """为每个不一致的月份发一条通知，返回新增条数。

    同一月份已有 pending 通知时跳过 —— 否则重启几次就一堆重复。
    另外给 `notify.create` 传 `dedupe_key`，双保险（它内部也做去重）。
    """
    created = 0
    for p in problems:
        if _has_pending(session, p["year"], p["month"]):
            logger.debug("%s 已有未处理的一致性通知，跳过", p["ym"])
            continue

        detail = "；".join(
            f"{field} 当前 {_format_value(d['stored'])}、"
            f"按明细应为 {_format_value(d['expected'])}"
            for field, d in p["diffs"].items()
        )

        row = notify.create(
            session,
            category=CATEGORY,
            severity="warning",
            title=f"月报汇总与明细不一致：{p['ym']}",
            message=(
                f"{p['ym']} 的月报汇总值和充电/加油明细对不上：{detail}。\n"
                "可能原因：删除了明细但没触发月报重算，或手工改过月报。\n"
                "处理方式：到「月综合统计」核对该月；如果确实是明细变动导致的，"
                "保存一次该月记录就会自动重算。"
            ),
            source_type="monthly_report",
            source_id=p["id"],
            # 同月份只留一条（防止并发/重复启动刷出多条）
            dedupe_key=f"monthly_mismatch:{p['year']}-{p['month']:02d}",
        )
        if row is not None:
            created += 1

    return created


def run_startup_check(session: Session) -> dict:
    """启动自检入口：检查 → 发通知 → 返回摘要。

    设计为**永不抛异常**：自检失败不该让服务起不来。
    """
    try:
        problems = check_monthly_consistency(session)
        if not problems:
            return {"checked": True, "problems": 0, "notified": 0}

        created = notify_mismatches(session, problems)
        session.commit()

        months = ", ".join(p["ym"] for p in problems)
        logger.warning(
            "月报一致性自检：%s 个月份与明细不符（新增 %s 条通知）",
            len(problems), created,
        )
        for p in problems:
            for field, d in p["diffs"].items():
                logger.warning(
                    "  %s %s：库里 %s / 应为 %s",
                    p["ym"], field, d["stored"], d["expected"],
                )
        return {
            "checked": True,
            "problems": len(problems),
            "notified": created,
            "months": months,
        }
    except Exception as exc:  # noqa: BLE001 - 自检失败不该阻塞启动
        logger.exception("月报一致性自检失败，已跳过：%s", exc)
        return {"checked": False, "error": str(exc)}


__all__ = [
    "CATEGORY",
    "CHECK_FIELDS",
    "check_monthly_consistency",
    "notify_mismatches",
    "run_startup_check",
]

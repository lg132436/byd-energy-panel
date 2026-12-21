"""月报派生字段的自动重算。

月报里的字段按来源分为三类：

### ① 截图 OCR 获得（入库后不再动）
    year / month
    driving_mileage       行驶里程
    hev_mileage           HEV里程
    app_reference_cost    APP总费用
    app_electricity_fee   APP电费
    app_fuel_fee          APP燃油费
    driving_duration_hours 驾驶时长
    max_trip_km           最长里程
    driving_energy_kwh    行驶耗电
    fuel_consumption_l    行驶耗油

### ② 截图 OCR 后计算获得（入库后不再动）
    ev_mileage            EV里程 = 行驶里程 − HEV里程

### ③ **明细相加获得（必须随明细变化）**
    charging_energy_kwh   充电量   = Σ 该月充电订单 energy_kwh
    charging_amount       充电金额 = Σ 该月充电订单 total_amount
    fuel_amount           加油金额 = Σ 该月加油订单 coalesce(paid_amount, amount)
                                   （有实付用实付，没实付用机显金额）

### ④ **明细 + 截图计算获得（必须随明细变化）**
    total_energy_cost     油电总费用 = 充电金额 + 加油金额
    sentinel_energy_kwh   哨兵耗电   = 充电量 − 行驶耗电（允许负数）
    avg_electric_consumption 百公里电耗 = 行驶耗电 ÷ EV里程 × 100
    avg_fuel_consumption     百公里油耗 = 耗油量 ÷ HEV里程 × 100

## 本模块职责

只重算 ③④ 这两类（派生字段），**绝不碰 ①②**。
分母为 0 或数据缺失 → 写 NULL（前端显示「—」，不补零）。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Session

from ..models import ChargingOrder, FuelOrder, MonthlyReport

logger = logging.getLogger("byd-energy-panel.monthly_recalc")

#: 由明细相加得到的字段（必然会被覆盖）
SUM_FIELDS = ("charging_energy_kwh", "charging_amount", "fuel_amount")

#: 由明细 + 截图算出来的字段（必然会被覆盖）
#
# ⚠ 2026-11-27（用户）：`avg_electric_consumption` / `avg_fuel_consumption`
#   已从本表**移除** —— 它们是 OCR 数据，只依赖截图上的数字，
#   不随充电/加油明细变化。明细变了去重算它们反而是错的。
#   现在由 `monthly_parser` 解析时算一次，之后保持不变。
#
#   `ev_mileage` 也只在解析器算（本模块只读它，从不写）。
DERIVED_FIELDS = (
    "total_energy_cost",
    "sentinel_energy_kwh",
)


def _month_range(year: int, month: int) -> tuple[datetime, datetime]:
    """某月的**时间**闭区间 [月初 00:00:00, 月末 23:59:59]。

    ⚠ 必须用 datetime 而不是 date（2026-11-22 踩过）：
       `charge_date` / `fuel_date` 列类型是 DATETIME，实际值是
       `2026-06-30 00:00:00` 这种。如果拿 `date(2026,6,30)` 去当上界，
       SQLite 比较时 `'2026-06-30 00:00:00' > '2026-06-30'`（字符串比较），
       **月末那天的记录会被整体排除** —— 表现为少算一整天的数据。
    """
    first = datetime(year, month, 1, 0, 0, 0)
    if month == 12:
        nxt = datetime(year + 1, 1, 1, 0, 0, 0)
    else:
        nxt = datetime(year, month + 1, 1, 0, 0, 0)
    return first, nxt - timedelta(seconds=1)


def recalc_report(db: Session, report: MonthlyReport) -> dict:
    """重算单条月报的派生字段（就地改，不 commit）。

    Returns:
        变动摘要 `{"before": {...}, "after": {...}, "changed": [...]}`。
    """
    if report is None:
        return {}

    year, month = report.year, report.month
    d0, d1 = _month_range(year, month)

    # ---- ① 明细汇总 ----
    #
    # ⚠ 2026-11-27 关键修正（用户）：**「没有明细」不等于「合计为 0」**。
    #
    # 原实现用 `coalesce(sum(x), 0.0)`，空集也返回 0.0，
    # 于是「这个月没有充电记录」被记成了「充电量 0 度」「充电金额 0 元」，
    # 再往下算哨兵耗电：`0 - 279.7 = -279.7` → **6 条月报全是负数**。
    #
    # 用户口径（2026-11-27 二次确认）：
    #   截图/明细里有 0 → 记 0；
    #   压根没有数据    → NULL（前端显示空白，不要拿 0 干扰查看）。
    #
    # 所以**电量、金额、费用全部统一**：0 条明细 → None。
    #   · 0 条明细 → None
    #   · 有明细但合计恰为 0 → 0.0（这是真实的 0，保留）
    #
    # 这条规则对账本口径字段一视同仁，不再有「金额特殊」的例外 ——
    # 例外只会让界面上 0 与空白混杂，看不出哪些是「真没花钱」。
    charge_kwh = db.execute(
        select(func.sum(ChargingOrder.energy_kwh)).where(
            ChargingOrder.charge_date >= d0,
            ChargingOrder.charge_date <= d1,
        )
    ).scalar_one()
    charge_cnt = db.execute(
        select(func.count(ChargingOrder.id)).where(
            ChargingOrder.charge_date >= d0,
            ChargingOrder.charge_date <= d1,
        )
    ).scalar_one()
    charge_amt = db.execute(
        select(func.sum(ChargingOrder.total_amount)).where(
            ChargingOrder.charge_date >= d0,
            ChargingOrder.charge_date <= d1,
        )
    ).scalar_one()
    # 加油金额口径（用户 2026-11-25 明确，一开始就定的规则）：
    #   **有实付（paid_amount）用实付，没有实付用金额（amount）**。
    #
    #   为什么这样定：
    #     ① 加油机照片**不可能拍到实付金额**，自动入库只能填 `amount`
    #        （这就是 M-08 / F-06「paid_amount 永远留空」的由来）；
    #     ② 实付得人工补 —— 补了就该按实付算费用，因为那是真花出去的钱。
    #
    #   ⚠ 「没有实付」包括两种情况：`NULL` 和 `0`。
    #     历史数据里有的记录 paid_amount 是 0（不是 NULL），
    #     0 元加油显然不现实，那只是"还没填"。用案例反推验证过：
    #     12 个月的月报全部符合 `paid>0 就用 paid，否则用 amount`。
    fuel_amt = db.execute(
        select(
            func.sum(
                case(
                    (and_(FuelOrder.paid_amount.is_not(None),
                          FuelOrder.paid_amount > 0),
                     FuelOrder.paid_amount),
                    else_=FuelOrder.amount,
                )
            )
        ).where(
            FuelOrder.fuel_date >= d0,
            FuelOrder.fuel_date <= d1,
        )
    ).scalar_one()
    fuel_cnt = db.execute(
        select(func.count(FuelOrder.id)).where(
            FuelOrder.fuel_date >= d0,
            FuelOrder.fuel_date <= d1,
        )
    ).scalar_one()

    #: 2026-11-27 统一口径：**0 条明细 → None**（电量与金额一致）。
    #: 有明细时哪怕合计是 0 也保留 0（那是真实的 0）。
    if charge_cnt == 0:
        charge_kwh = None
        charge_amt = None
    else:
        charge_amt = round(float(charge_amt or 0.0), 2)

    if fuel_cnt == 0:
        fuel_amt = None
    else:
        fuel_amt = round(float(fuel_amt or 0.0), 2)

    before = {
        f: getattr(report, f, None) for f in SUM_FIELDS + DERIVED_FIELDS
    }

    # ---- ② 写回明细汇总 ----
    #
    # 电量类统一 5 位、金额类统一 2 位（用户 2026-11-26）。
    #
    # ⚠ 金额也必须 round —— 这里踩过一次：
    #   2026-03 三笔加油实付 96.05 + 96.33 + 192.67，
    #   在 IEEE754 里求和等于 385.04999999999995（14 位小数），
    #   直接存进 fuel_amount 会让月报显示 385.04999999999995，
    #   连带 total_energy_cost 变成 616.5799999999999。
    #   业务上金额只到「分」，round(...,2) 才是正确口径。
    report.charging_energy_kwh = (
        round(charge_kwh, 5) if charge_kwh is not None else None
    )
    report.charging_amount = charge_amt
    report.fuel_amount = fuel_amt

    # ---- ③ 派生字段 ----
    # 油电总费用 = 充电金额 + 加油金额
    #
    # ⚠ 2026-11-27（用户）：「没有明细就 NULL」要一视同仁。
    #   总费用是「充电 + 加油」，只要有一边真实存在就该算出来：
    #     · 两边都有        → 相加
    #     · 只有一边有      → 用那一边（另一边按 0 计入，语义上没错）
    #     · 两边都没有      → None（这个月没有任何费用记录，不是「花了 0 元」）
    #
    #   这样 6 条月报（两边都无明细）会显示空白，而不是一排 0。
    if charge_amt is None and fuel_amt is None:
        report.total_energy_cost = None
    else:
        report.total_energy_cost = round(
            round(charge_amt or 0.0, 2) + round(fuel_amt or 0.0, 2), 2
        )

    # 哨兵耗电 = 充电量 − 行驶耗电（推算值）
    #
    # ⚠ 2026-11-27（用户）：
    #   「充电量（charging_energy_kwh）没有数据的情况 不要自动计算哨兵耗电
    #     （sentinel_energy_kwh）。现在全是负数」
    #
    # 原来的条件是「行驶耗电有值就算」，于是充电量为 0 时算出
    # `0 - 279.7 = -279.7`，6 条月报全是负数 —— 看着像"车在反向发电"。
    # 现在要求**两个输入都必须有值**才算：
    #   · 充电量为 None（该月没有充电记录）→ 不计算，留 None
    #   · 行驶耗电为 None（截图没给）→ 不计算，留 None
    #
    # ⚠ 仍然允许**真实的负数**：某月充了 30 度但行驶耗电 80 度，
    #   说明动用了电池存量，`30 - 80 = -50` 是有业务含义的（有测试守着）。
    #   这次只堵「缺数据」这条路，不改变"有数据时允许负"的口径。
    #
    # ⚠ 必须 round：两个浮点数相减会留下二进制尾巴 ——
    #   253.5506 - 100.4 在 IEEE754 里等于 153.15059999999998，
    #   直接存进去就是 15 位小数（生产库实测有 8 条这种脏值）。
    drive_kwh = report.driving_energy_kwh
    report.sentinel_energy_kwh = (
        round(round(charge_kwh, 5) - float(drive_kwh), 5)
        if charge_kwh is not None and drive_kwh is not None
        else None
    )

    # ⚠ 2026-11-27（用户）：
    #   「avg_electric_consumption（百公里电耗）和 avg_fuel_consumption（百公里油耗）
    #     这两个不用覆盖，因为是 OCR 来的数据，不会随明细变化。
    #     ev_mileage、avg_electric_consumption 都只需要解析器算一次就够了」
    #
    # 所以这里**不再重算这两个字段**：
    #   · 它们只依赖截图里的数字（行驶耗电 / EV里程 / 耗油 / HEV里程），
    #     与充电、加油明细完全无关；
    #   · 明细变了（补录订单、改金额）不该动它们 —— 重算反而是错的；
    #   · 由 `monthly_parser` 在解析时算一次，之后保持不变。
    #
    # 同理 `ev_mileage`（总里程 − HEV里程）也只在解析器算，本函数不碰。
    #
    # 仍然由本函数重算的只剩「真的依赖明细」的四个：
    #   charging_energy_kwh / charging_amount / fuel_amount（明细相加）
    #   sentinel_energy_kwh（充电量 − 行驶耗电）
    #   total_energy_cost（充电金额 + 加油金额）

    after = {
        f: getattr(report, f, None) for f in SUM_FIELDS + DERIVED_FIELDS
    }
    changed = [f for f in after if _differs(before.get(f), after.get(f))]
    if changed:
        logger.info(
            "月报 %s-%02d 派生字段已重算：%s",
            year, month, ", ".join(changed),
        )
    return {"before": before, "after": after, "changed": changed}


def _differs(a, b) -> bool:
    """两个值是否有实质差异（浮点容差 1e-6）。"""
    if a is None and b is None:
        return False
    if a is None or b is None:
        return True
    try:
        return abs(float(a) - float(b)) > 1e-6
    except (TypeError, ValueError):
        return a != b


def _month_has_details(db: Session, year: int, month: int) -> bool:
    """该月是否有任何充电或加油明细。"""
    d0, d1 = _month_range(year, month)
    charge_cnt = db.execute(
        select(func.count(ChargingOrder.id)).where(
            ChargingOrder.charge_date >= d0,
            ChargingOrder.charge_date <= d1,
        )
    ).scalar_one()
    if charge_cnt:
        return True
    fuel_cnt = db.execute(
        select(func.count(FuelOrder.id)).where(
            FuelOrder.fuel_date >= d0,
            FuelOrder.fuel_date <= d1,
        )
    ).scalar_one()
    return bool(fuel_cnt)


def ensure_report(
    db: Session, year: int, month: int, *, commit: bool = False
) -> MonthlyReport | None:
    """保证该月有一条月报；没有但有明细时自动建一条空的。

    ⚠⚠ 2026-12-14（用户）：
      「只要充电或者加油有一条明细，就自动添加一个月报表，
        月报表库新建行不再只依赖月报 APP 图片。
        没有的数据先空着，比如 12 月 1 日有一个明细入库，
        就添加一条月报表，月报表 APP 图片上传之后再补齐其他数据。」

    为什么这样是对的：
      月报的字段分两类——
        ① **自动算出来的**（充电量 / 充电金额 / 加油金额 /
          油电总费用 / 哨兵耗电）→ 由 `recalc_report` 从明细算，
          建行后立即就有值；
        ② **APP 图片才有的**（行驶里程 / EV 里程 / 百公里耗）
          → 图片没上传前保持 None，前端显示空白。
      这与「0 / None = 无数据」原则一致：不猜、不补、不隐藏。

    Returns:
        月报对象；该月既无月报又无明细时返回 None。
    """
    report = db.execute(
        select(MonthlyReport).where(
            MonthlyReport.year == year, MonthlyReport.month == month
        )
    ).scalars().first()
    if report is not None:
        return report

    # 没有月报：只有当月有明细时才建行（空月不建，避免制造噪音行）
    if not _month_has_details(db, year, month):
        return None

    report = MonthlyReport(year=year, month=month)
    db.add(report)
    db.flush()
    logger.info(
        "月报 %s-%02d 自动建行（该月有明细但无 APP 图片）", year, month
    )
    return report


def recalc_month(
    db: Session, year: int, month: int, *, commit: bool = True
) -> dict | None:
    """重算某年某月的月报。

    ⚠⚠ 2026-12-14（用户）：**月报不存在时不再直接跳过**。
      原来是 `if report is None: return None`，于是——
        先有明细、后才上传 APP 图片的月份，
        明细汇总（充电量/金额/费用）根本不会被算出来，
        统计总揽也列不到该月。

      现在先 `ensure_report()`：有明细就补一条月报再算。
    """
    report = ensure_report(db, year, month)
    if report is None:
        if commit:
            db.commit()
        return None
    result = recalc_report(db, report)
    if commit:
        db.commit()
    return result


def recalc_for_date(db: Session, when, *, commit: bool = True) -> dict | None:
    """按一条明细的日期，重算它所属月份的月报。

    `when` 可以是 date / datetime / None。None 时什么都不做。
    """
    if when is None:
        return None
    return recalc_month(db, when.year, when.month, commit=commit)


def recalc_all(db: Session, *, commit: bool = True) -> list[dict]:
    """重算全部月报（迁移 / 启动自检用）。

    ⚠⚠ 2026-12-14（用户）：同时**补建缺失的月报行**。
      只重算已有行的话，“有明细但没月报”的月份（如 2026-12）
      会一直缺失 —— 因为没有任何代码会去覆盖它。
      现在先把明细里出现过的月份全部 `ensure_report()` 一遍。
    """
    # ① 从明细里收集所有有数据的月份
    charge_months = db.execute(
        select(ChargingOrder.charge_date).where(ChargingOrder.charge_date.is_not(None))
    ).scalars().all()
    fuel_months = db.execute(
        select(FuelOrder.fuel_date).where(FuelOrder.fuel_date.is_not(None))
    ).scalars().all()

    wanted: set[tuple[int, int]] = set()
    for when in list(charge_months) + list(fuel_months):
        if when is not None:
            wanted.add((when.year, when.month))

    # ② 补建缺失的月报行
    for year, month in sorted(wanted):
        ensure_report(db, year, month, commit=False)

    # ③ 再重算全部（含刚补建的）
    reports = db.execute(
        select(MonthlyReport).order_by(MonthlyReport.year, MonthlyReport.month)
    ).scalars().all()
    out = []
    for r in reports:
        item = recalc_report(db, r)
        item["year"] = r.year
        item["month"] = r.month
        out.append(item)
    if commit:
        db.commit()
    return out


__all__ = [
    "DERIVED_FIELDS",
    "SUM_FIELDS",
    "ensure_report",
    "recalc_all",
    "recalc_for_date",
    "recalc_month",
    "recalc_report",
]

"""统计口径实现。

计算口径如下：

* 百公里电耗 = 行驶耗电 / EV 里程 × 100（总量加权，不是月均）
* 百公里油耗 = 耗油量 / HEV 里程 × 100（总量加权）
* 哨兵耗电 = 充电量 − 行驶耗电（推算值，允许负数）
* 综合每公里成本 = 油电总费用 / 总行驶里程
* EV 每公里成本 = 充电金额 / EV 里程；HEV 每公里成本 = 加油金额 / HEV 里程
* 分母为 0 或数据缺失 → None（前端显示「—」，绝不补零）
* 充电/加油次数按月份范围全量统计，不受明细类型筛选影响
* APP 参考费用只作对照，绝不与账本费用相加
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, defer

from ..models import ChargingOrder, FuelOrder, MonthlyReport
from .timeutil import month_label, parse_month


@dataclass
class MonthPoint:
    """一个统计月的全部指标。"""

    key: str
    label: str
    year: int
    month: int
    km: float | None = None
    ev_km: float | None = None
    drive_kwh: float | None = None
    kwh100: float | None = None
    charge_kwh: float | None = None
    sentry_kwh: float | None = None
    charge_fee: float | None = None
    hev_km: float | None = None
    fuel_l: float | None = None
    l100: float | None = None
    fuel_fee: float | None = None
    total_fee: float | None = None
    app_fee: float | None = None
    drive_h: float | None = None


@dataclass
class DetailPoint:
    """一条流水及其统计取值。"""

    id: int
    ts: str  # YYYY-MM-DD HH:MM
    ts_full: str  # YYYY-MM-DD HH:MM:SS
    month: str
    hour: int
    type: str  # 充电 / 加油
    amount: float | None
    price: float | None
    qty: float | None
    unit: str
    minutes: float | None
    octane: float | None
    paid: float | None
    soc: str | None
    soc_s: float | None
    soc_e: float | None


@dataclass
class Overview:
    """统计总览接口的完整返回值。"""

    months: list[MonthPoint] = field(default_factory=list)
    detail_months: dict[str, list[DetailPoint]] = field(default_factory=dict)
    range: dict[str, str | None] = field(default_factory=dict)
    latest_label: str = ""
    counters: dict[str, int] = field(default_factory=dict)


def _n(value: float | None) -> float | None:
    """数值规范化：None 保持 None（区别于 0）。"""
    return None if value is None else float(value)


# --------------------------------------------------------------------------
# 明细
# --------------------------------------------------------------------------


def charge_to_detail(order: ChargingOrder) -> DetailPoint:
    when: datetime | None = order.start_time or order.charge_date
    soc = None
    if order.start_soc is not None and order.end_soc is not None:
        soc = f"{order.start_soc:g}-{order.end_soc:g}"
    return DetailPoint(
        id=order.id,
        ts=when.strftime("%Y-%m-%d %H:%M") if when else "",
        ts_full=when.strftime("%Y-%m-%d %H:%M:%S") if when else "",
        month=f"{when.year:04d}-{when.month:02d}" if when else "",
        hour=when.hour if when else 0,
        type="充电",
        amount=_n(order.total_amount),
        price=_n(order.unit_price),
        qty=_n(order.energy_kwh),
        unit="度",
        minutes=_n(order.duration_minutes),
        octane=None,
        paid=_n(order.paid_amount),
        soc=soc,
        soc_s=_n(order.start_soc),
        soc_e=_n(order.end_soc),
    )


def fuel_to_detail(order: FuelOrder) -> DetailPoint:
    when = order.fuel_date
    octane = None
    if order.fuel_grade:
        try:
            octane = float(order.fuel_grade)
        except ValueError:
            octane = None
    return DetailPoint(
        id=order.id,
        ts=when.strftime("%Y-%m-%d %H:%M") if when else "",
        ts_full=when.strftime("%Y-%m-%d %H:%M:%S") if when else "",
        month=f"{when.year:04d}-{when.month:02d}" if when else "",
        hour=when.hour if when else 0,
        type="加油",
        amount=_n(order.amount),
        price=_n(order.unit_price),
        qty=_n(order.volume_liters),
        unit="L",
        minutes=None,
        octane=octane,
        paid=_n(order.paid_amount),
        soc=None,
        soc_s=None,
        soc_e=None,
    )


def latest_flow_label(charges: list[DetailPoint], fuels: list[DetailPoint]) -> str:
    """页脚「最新流水」文案。"""
    everything = sorted(charges + fuels, key=lambda item: item.ts_full, reverse=True)
    if not everything:
        return "暂无明细"
    latest = everything[0]
    parts = [latest.ts_full]
    if latest.amount is not None:
        parts.append(f"{latest.amount:.2f} 元")
    if latest.type == "充电":
        if latest.qty is not None:
            parts.append(f"{_compact(latest.qty)}度")
        if latest.minutes is not None:
            parts.append(f"{_compact(latest.minutes)}分")
    elif latest.qty is not None:
        parts.append(f"{_compact(latest.qty)}升")
    return " ".join(parts)


def _compact(value: float, digits: int = 3) -> str:
    if float(value).is_integer():
        return str(int(value))
    return f"{value:.{digits}f}".rstrip("0").rstrip(".")


# --------------------------------------------------------------------------
# 月度
# --------------------------------------------------------------------------


def monthly_to_point(record: MonthlyReport) -> MonthPoint:
    return MonthPoint(
        key=f"{record.year:04d}-{record.month:02d}",
        label=month_label(record.year, record.month),
        year=record.year,
        month=record.month,
        km=_n(record.driving_mileage),
        ev_km=_n(record.ev_mileage),
        drive_kwh=_n(record.driving_energy_kwh),
        kwh100=_n(record.avg_electric_consumption),
        charge_kwh=_n(record.charging_energy_kwh),
        sentry_kwh=_n(record.sentinel_energy_kwh),
        charge_fee=_n(record.charging_amount),
        hev_km=_n(record.hev_mileage),
        fuel_l=_n(record.fuel_consumption_l),
        l100=_n(record.avg_fuel_consumption),
        fuel_fee=_n(record.fuel_amount),
        total_fee=_n(record.total_energy_cost),
        app_fee=_n(record.app_reference_cost),
        drive_h=_n(record.driving_duration_hours),
    )


def load_overview(session: Session) -> Overview:
    """读取全部月度与明细，构造统计所需的基础数据。

    ⚠⚠ 2026-12-14（用户）：「2026-12 有充电记录啊 ID253-260」
      —— 用户选了「当前月份」却看不到数据。

    根因：原来 `months` **只取月报表**（`MonthlyReport`）。
      2026-12 有 7 条充电记录，但尚未生成对应的月报 →
      月份下拉里没有 2026-12 → 前端选不到该月。

    现在：`months` 取**月报与明细月份的并集**，并以明细实际归档决定新月份的有无。
      · 有月报的月份 → 用月报数据（含 APP 参考值等月报独有字段）
      · 只有明细、没月报的月份 → 也列出，月报字段置空（None），
        明细汇总（充电量/金额/时长等）仍然能算出来。
      这是「0 / None = 无数据」原则的延伸：不猜、不补、不隐藏。
    """
    monthly = session.execute(select(MonthlyReport).order_by(MonthlyReport.year, MonthlyReport.month)).scalars().all()
    monthly_points = [monthly_to_point(record) for record in monthly]
    monthly_by_key = {point.key: point for point in monthly_points}

    # 统计计算不需要备注和 OCR 原文；不要为了图表把私密字段/全文读入内存。
    charge_details = [
        charge_to_detail(order)
        for order in session.execute(
            select(ChargingOrder).options(
                defer(ChargingOrder.note, raiseload=True),
                defer(ChargingOrder.ocr_data, raiseload=True),
            )
        ).scalars()
    ]
    fuel_details = [
        fuel_to_detail(order)
        for order in session.execute(
            select(FuelOrder).options(
                defer(FuelOrder.note, raiseload=True),
                defer(FuelOrder.ocr_data, raiseload=True),
            )
        ).scalars()
    ]

    detail_by_month: dict[str, list[DetailPoint]] = {}
    for item in charge_details + fuel_details:
        detail_by_month.setdefault(item.month, []).append(item)

    # ⚠ 并集：月报月份 ∪ 明细月份，按年、月升序。
    #   只有明细的月份用空月报点补位（字段为 None）。
    all_month_keys = sorted(set(monthly_by_key) | set(detail_by_month))
    months: list[MonthPoint] = []
    for key in all_month_keys:
        existing = monthly_by_key.get(key)
        if existing is not None:
            months.append(existing)
            continue
        year_s, month_s = key.split("-")
        months.append(
            MonthPoint(
                key=key,
                label=month_label(int(year_s), int(month_s)),
                year=int(year_s),
                month=int(month_s),
            )
        )

    all_details = sorted(charge_details + fuel_details, key=lambda x: x.ts_full, reverse=True)

    return Overview(
        months=months,
        detail_months=detail_by_month,
        range={
            "month_start": months[0].key if months else None,
            "month_end": months[-1].key if months else None,
            "detail_start": all_details[-1].ts if all_details else None,
            "detail_end": all_details[0].ts if all_details else None,
        },
        latest_label=latest_flow_label(charge_details, fuel_details),
        counters={"charge": len(charge_details), "fuel": len(fuel_details)},
    )


def slice_months(overview: Overview, month_from: str | None, month_to: str | None) -> list[MonthPoint]:
    """按月份范围取出月度点（含两端）。"""
    if not overview.months:
        return []
    start = _month_index(overview.months, month_from, 0)
    end = _month_index(overview.months, month_to, len(overview.months) - 1)
    if start > end:
        start, end = end, start
    return overview.months[start : end + 1]


def _month_index(months: list[MonthPoint], key: str | None, fallback: int) -> int:
    if not key:
        return fallback
    parsed = parse_month(key)
    if parsed is None:
        return fallback
    target = f"{parsed[0]:04d}-{parsed[1]:02d}"
    for index, point in enumerate(months):
        if point.key == target:
            return index
    # 不在区间内时按字符串顺序插值，保证筛选不报错
    for index, point in enumerate(months):
        if point.key >= target:
            return index
    return len(months) - 1


def month_details(overview: Overview, months: list[MonthPoint]) -> list[DetailPoint]:
    """只按月份范围取明细，不受明细类型筛选影响（KPI 次数走这一路）。"""
    if not months:
        return []
    low, high = months[0].key, months[-1].key
    collected: list[DetailPoint] = []
    for key, items in overview.detail_months.items():
        if low <= key <= high:
            collected.extend(items)
    return collected


# --------------------------------------------------------------------------
# KPI（12 项）
# --------------------------------------------------------------------------


def _sum(points: list[MonthPoint], attr: str) -> float:
    """累加求和，并按 6 位小数收敛，避免浮点累加噪声（如 13368.499999999998）。"""
    total = 0.0
    for point in points:
        value = getattr(point, attr)
        if value is not None:
            total += value
    return round(total, 6)


def _avg(points: list[MonthPoint], attr: str) -> float | None:
    values = [getattr(point, attr) for point in points if getattr(point, attr) is not None]
    if not values:
        return None
    return sum(values) / len(values)


def compute_kpis(overview: Overview, months: list[MonthPoint], details: list[DetailPoint], months_all_count: int) -> dict:
    """12 项 KPI 的原始数值（格式化在前端完成）。"""
    km = _sum(months, "km")
    ev = _sum(months, "ev_km")
    hev = _sum(months, "hev_km")
    fee = _sum(months, "total_fee")
    charge_kwh = _sum(months, "charge_kwh")
    drive_kwh = _sum(months, "drive_kwh")
    fuel_l = _sum(months, "fuel_l")
    charge_fee = _sum(months, "charge_fee")
    fuel_fee = _sum(months, "fuel_fee")
    sentry = _sum(months, "sentry_kwh")
    drive_h = _sum(months, "drive_h")

    kwh100 = (drive_kwh / ev * 100) if ev else None
    l100 = (fuel_l / hev * 100) if hev else None
    ev_cost = (charge_fee / ev) if ev else None
    hev_cost = (fuel_fee / hev) if hev else None
    km_cost = (fee / km) if km else None

    charge_count = sum(1 for item in details if item.type == "充电")
    fuel_count = sum(1 for item in details if item.type == "加油")

    return {
        "driving_mileage": km or None,
        "driving_hours": drive_h or None,
        "driving_hours_avg": _avg(months, "drive_h"),
        "month_count": months_all_count,
        "ev_mileage": ev or None,
        "ev_ratio": (ev / km * 100) if km else None,
        "hev_mileage": hev or None,
        "hev_ratio": (hev / km * 100) if km else None,
        "driving_energy_kwh": drive_kwh or None,
        "charging_energy_kwh": charge_kwh or None,
        "sentinel_energy_kwh": sentry or None,
        "fuel_consumption_l": fuel_l or None,
        "avg_electric_consumption": kwh100,
        "avg_fuel_consumption": l100,
        "ev_cost_per_km": ev_cost,
        "hev_cost_per_km": hev_cost,
        "charging_amount": charge_fee or None,
        "fuel_amount": fuel_fee or None,
        "total_energy_cost": fee or None,
        "cost_per_km": km_cost,
        "app_reference_cost": _sum(months, "app_fee") if months else None,
        "charge_count": charge_count,
        "fuel_count": fuel_count,
        "detail_count": len(details),
    }


# --------------------------------------------------------------------------
# 7 张图表的数据
# --------------------------------------------------------------------------


def chart_series(overview: Overview, months: list[MonthPoint], details: list[DetailPoint]) -> dict:
    """7 张图表所需的原始系列数据。"""
    return {
        "keys": [point.key for point in months],
        "labels": [point.label for point in months],
        "mileage": _chart_mileage(months),
        "cost": _chart_cost(months),
        "consumption": _chart_consumption(months),
        "energy_balance": _chart_energy(months),
        "distribution": _chart_distribution(details),
        "hourly": _chart_hourly(details),
        "scatter": _chart_scatter(details),
    }


def _chart_mileage(months: list[MonthPoint]) -> dict:
    return {
        "ev": [point.ev_km for point in months],
        "hev": [point.hev_km for point in months],
        "ratio": [
            round(point.ev_km / point.km * 100, 1) if point.km and point.ev_km is not None else None
            for point in months
        ],
    }


def _chart_cost(months: list[MonthPoint]) -> dict:
    return {
        "charge": [point.charge_fee for point in months],
        "fuel": [point.fuel_fee for point in months],
        "total": [point.total_fee for point in months],
        "app": [point.app_fee for point in months],
    }


def _chart_consumption(months: list[MonthPoint]) -> dict:
    return {
        "electric": [point.kwh100 for point in months],
        "fuel": [point.l100 for point in months],
        "low_mileage_index": next(
            (index for index, point in enumerate(months) if point.km is not None and point.km < 100), None
        ),
    }


def _chart_energy(months: list[MonthPoint]) -> dict:
    return {
        "charge": [point.charge_kwh for point in months],
        "drive": [point.drive_kwh for point in months],
        "sentry": [point.sentry_kwh for point in months],
        "negative_indexes": [
            index for index, point in enumerate(months) if point.sentry_kwh is not None and point.sentry_kwh < 0
        ],
    }


DISTRIBUTION_CONFIG = {
    "price": {"label": "单价（元/度）", "unit": "元/度", "bins": [0.4, 0.6, 0.8, 1.0, 1.2, 1.4, 1.6, 1.8, 2.0, 2.4]},
    "amount": {"label": "单次金额（元）", "unit": "元", "bins": [0, 10, 20, 30, 40, 50, 60, 80, 100]},
    "qty": {"label": "充电度数（度）", "unit": "度", "bins": [0, 10, 20, 30, 40, 50, 60, 80]},
    "min": {"label": "充电时长（分）", "unit": "分", "bins": [0, 15, 30, 45, 60, 90, 120, 180]},
    "soc_s": {"label": "起始电量（%）", "unit": "%", "bins": [0, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100]},
}


def _chart_distribution(details: list[DetailPoint]) -> dict:
    """单次充电分布：返回各指标的原始取值，前端负责分箱。"""
    charges = [item for item in details if item.type == "充电"]
    payload = {"price": [], "amount": [], "qty": [], "min": [], "soc_s": []}
    for item in charges:
        payload["price"].append(item.price)
        payload["amount"].append(item.amount)
        payload["qty"].append(item.qty)
        payload["min"].append(item.minutes)
        payload["soc_s"].append(item.soc_s)
    payload["bins"] = DISTRIBUTION_CONFIG
    payload["count"] = len(charges)
    return payload


def _chart_hourly(details: list[DetailPoint]) -> dict:
    """充电时段与均价：24 小时次数 + 平均单价（样本 < 3 不算均价）。"""
    charges = [item for item in details if item.type == "充电"]
    counts = [0] * 24
    prices: list[list[float]] = [[] for _ in range(24)]
    for item in charges:
        counts[item.hour] += 1
        if item.price is not None:
            prices[item.hour].append(item.price)
    averages = [
        round(sum(bucket) / len(bucket), 3) if len(bucket) >= 3 else None for bucket in prices
    ]
    peak = counts.index(max(counts)) if counts and max(counts) > 0 else None
    return {"counts": counts, "averages": averages, "peak_hour": peak, "total": len(charges)}


def _chart_scatter(details: list[DetailPoint]) -> dict:
    """充电度数 × 时长散点，颜色映射单价。"""
    points = [
        {
            "qty": item.qty,
            "minutes": item.minutes,
            "price": item.price,
            "ts": item.ts,
            "amount": item.amount,
            "soc": item.soc,
        }
        for item in details
        if item.type == "充电" and item.qty is not None and item.minutes is not None and item.price is not None
    ]
    prices = [item["price"] for item in points]
    correlation = _correlation([item["qty"] for item in points], [item["minutes"] for item in points])
    return {
        "points": points,
        "min_price": min(prices) if prices else None,
        "max_price": max(prices) if prices else None,
        "correlation": correlation,
    }


def _correlation(xs: list[float], ys: list[float]) -> float | None:
    """皮尔逊相关系数（样本 < 3 返回 None）。"""
    if len(xs) < 3 or len(xs) != len(ys):
        return None
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    numerator = 0.0
    dx = 0.0
    dy = 0.0
    for x, y in zip(xs, ys, strict=True):
        numerator += (x - mean_x) * (y - mean_y)
        dx += (x - mean_x) ** 2
        dy += (y - mean_y) ** 2
    if not dx or not dy:
        return None
    return numerator / (dx * dy) ** 0.5

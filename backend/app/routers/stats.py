"""统计总览接口：12 项 KPI + 7 张图表的原始数据。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..deps import get_db
from ..schemas import StatsOverviewOut
from ..services import stats_service as svc
from ..services.timeutil import parse_month

router = APIRouter(prefix="/api/stats", tags=["统计"])


@router.get("/overview", response_model=StatsOverviewOut, summary="统计总览（KPI + 图表数据）")
def overview(
    db: Session = Depends(get_db),
    month_from: str | None = Query(None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$", description="起始月 YYYY-MM"),
    month_to: str | None = Query(None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$", description="结束月 YYYY-MM"),
):
    for key in (month_from, month_to):
        if key and parse_month(key) is None:
            raise HTTPException(status_code=422, detail=f"月份格式应为 YYYY-MM：{key}")

    data = svc.load_overview(db)
    months = svc.slice_months(data, month_from, month_to)
    details = svc.month_details(data, months)

    return {
        "months": months,
        "all_months": [point.key for point in data.months],
        "selected": {"from": months[0].key if months else None, "to": months[-1].key if months else None},
        "kpis": svc.compute_kpis(data, months, details, len(months)),
        "charts": svc.chart_series(data, months, details),
        "counters": data.counters,
        "range": data.range,
        "latest_label": data.latest_label,
    }


@router.get("/months", summary="可用月份列表与数据范围")
def months(db: Session = Depends(get_db)):
    data = svc.load_overview(db)
    return {
        "months": [
            {"key": point.key, "label": point.label, "year": point.year, "month": point.month}
            for point in data.months
        ],
        "range": data.range,
        "latest_label": data.latest_label,
        "counters": data.counters,
    }

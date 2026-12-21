"""CSV 导出接口。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..deps import get_db, parse_date_end, parse_date_start
from ..models import ChargingOrder, FuelOrder, MonthlyReport
from ..services import csv_service as csv_svc
from .admin import require_admin

# 导出含订单号 / 站点 / 备注等非公开字段，整组只供管理后台使用。
router = APIRouter(
    prefix="/api", tags=["CSV 导出"], dependencies=[Depends(require_admin)],
)


def _stream(header: list[str], rows) -> StreamingResponse:
    filename = "export.csv"
    return StreamingResponse(
        csv_svc.build_csv(header, rows),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/charging/export.csv", summary="导出充电订单 CSV")
def export_charging(
    db: Session = Depends(get_db),
    date_from: str | None = Query(None),
    date_to: str | None = Query(None),
):
    stmt = select(ChargingOrder)
    if date_from:
        stmt = stmt.where(ChargingOrder.charge_date >= parse_date_start(date_from))
    if date_to:
        stmt = stmt.where(ChargingOrder.charge_date <= parse_date_end(date_to))
    stmt = stmt.order_by(ChargingOrder.charge_date.desc(), ChargingOrder.id.desc())
    rows = (csv_svc.charging_row(order) for order in db.execute(stmt).scalars())
    return _stream(csv_svc.CHARGING_HEADER, rows)


@router.get("/fuel/export.csv", summary="导出加油记录 CSV")
def export_fuel(
    db: Session = Depends(get_db),
    date_from: str | None = Query(None),
    date_to: str | None = Query(None),
):
    stmt = select(FuelOrder)
    if date_from:
        stmt = stmt.where(FuelOrder.fuel_date >= parse_date_start(date_from))
    if date_to:
        stmt = stmt.where(FuelOrder.fuel_date <= parse_date_end(date_to))
    stmt = stmt.order_by(FuelOrder.fuel_date.desc(), FuelOrder.id.desc())
    rows = (csv_svc.fuel_row(order) for order in db.execute(stmt).scalars())
    return _stream(csv_svc.FUEL_HEADER, rows)


@router.get("/monthly/export.csv", summary="导出月综合统计 CSV")
def export_monthly(db: Session = Depends(get_db)):
    stmt = select(MonthlyReport).order_by(MonthlyReport.year, MonthlyReport.month)
    rows = (csv_svc.monthly_row(report) for report in db.execute(stmt).scalars())
    return _stream(csv_svc.MONTHLY_HEADER, rows)


@router.get("/transactions/export.csv", summary="导出全部明细流水 CSV")
def export_transactions(
    db: Session = Depends(get_db),
    date_from: str | None = Query(None),
    date_to: str | None = Query(None),
    record_type: str | None = Query(None, pattern="^(charge|fuel)$"),
):
    where: list[str] = []
    params: dict = {}
    if date_from:
        where.append("record_date >= :date_from")
        params["date_from"] = date_from
    if date_to:
        where.append("record_date <= :date_to")
        params["date_to"] = f"{date_to} 23:59:59"
    if record_type:
        where.append("record_type = :record_type")
        params["record_type"] = record_type
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    result = db.execute(
        text(f"SELECT * FROM v_all_transactions{clause} ORDER BY record_date DESC, record_type, source_id"),
        params,
    ).mappings()
    rows = (csv_svc.transaction_row(dict(row)) for row in result)
    return _stream(csv_svc.TRANSACTION_HEADER, rows)

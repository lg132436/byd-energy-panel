"""月综合统计接口。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..deps import Pagination, get_db, pagination
from ..models import ChargingOrder, FuelOrder, MonthlyReport
from ..schemas import MonthlyPage, MonthlyReportCreate, MonthlyReportOut, MonthlyReportUpdate
from ..services import audit_log, image_link, monthly_recalc, notify
from ..services import privacy
from ..services.timeutil import now_local
from .admin import require_admin
from datetime import datetime

router = APIRouter(prefix="/api/monthly", tags=["月综合统计"])


def _app_fee_check(report: MonthlyReport) -> dict:
    """APP 三项费用录入情况（**不做内部校验**）。

    用户 2026-11-13 明确：
      月报上的金额是 APP 估算值，只用于写入
      `app_electricity_fee` / `app_fuel_fee` / `app_reference_cost` 三个字段做参考，
      **不校验"电费 + 燃油费 = APP 总费用"**。
    实测 2026-06 三者相加差 0.15 元（APP 自身四舍五入或 OCR 误差），
    这类差异属于月报本身的特性，不该当成错误提示给用户。

    因此这里只回答"录了几个值"，不再给出 match/mismatch 判定。
    """
    filled = [
        name for name, value in (
            ("APP 电费", report.app_electricity_fee),
            ("APP 燃油费", report.app_fuel_fee),
            ("APP 总费用", report.app_reference_cost),
        ) if value is not None
    ]
    if not filled:
        return {
            "status": "empty",
            "message": "APP 三项费用尚未录入",
            "filled": [],
        }
    return {
        "status": "recorded",
        "message": "已录入：" + "、".join(filled) + "（仅作参考，不做内部校验）",
        "filled": filled,
    }


# ⚠⚠ 2026-12-14（用户）：去掉 response_model，否则 image_name / image_hash 会被补回。
@router.get("", summary="月综合统计列表")
def list_monthly(
    db: Session = Depends(get_db),
    page: Pagination = Depends(pagination),
    year: int | None = Query(None, description="按年份筛选"),
    month: int | None = Query(None, ge=1, le=12, description="按月份筛选"),
    sort_dir: str = Query("desc", pattern="^(asc|desc)$"),
    sort_by: str = Query("year", description="排序字段"),
    # ⚠ 2026-12-14（用户）：隐私过滤
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
):
    stmt = select(MonthlyReport)
    if year is not None:
        stmt = stmt.where(MonthlyReport.year == year)
    if month is not None:
        stmt = stmt.where(MonthlyReport.month == month)
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    # 全表条数（不叠加年份/月份筛选）：顶部横幅「共 N 个月」用它
    grand_total = db.execute(select(func.count()).select_from(MonthlyReport)).scalar_one()

    allowed = {
        "id": MonthlyReport.id,
        "year": MonthlyReport.year,
        "month": MonthlyReport.month,
        "driving_mileage": MonthlyReport.driving_mileage,
        "ev_mileage": MonthlyReport.ev_mileage,
        "driving_energy_kwh": MonthlyReport.driving_energy_kwh,
        "avg_electric_consumption": MonthlyReport.avg_electric_consumption,
        "charging_energy_kwh": MonthlyReport.charging_energy_kwh,
        "sentinel_energy_kwh": MonthlyReport.sentinel_energy_kwh,
        "charging_amount": MonthlyReport.charging_amount,
        "hev_mileage": MonthlyReport.hev_mileage,
        "fuel_consumption_l": MonthlyReport.fuel_consumption_l,
        "avg_fuel_consumption": MonthlyReport.avg_fuel_consumption,
        "fuel_amount": MonthlyReport.fuel_amount,
        "total_energy_cost": MonthlyReport.total_energy_cost,
        "app_reference_cost": MonthlyReport.app_reference_cost,
        "app_electricity_fee": MonthlyReport.app_electricity_fee,
        "app_fuel_fee": MonthlyReport.app_fuel_fee,
        "driving_duration_hours": MonthlyReport.driving_duration_hours,
        # APP 月报「最长行驶里程」（用户 2026-11-15 新增；仅展示，不参与 KPI）
        "max_trip_km": MonthlyReport.max_trip_km,
    }
    column = allowed.get(sort_by, MonthlyReport.year)
    direction = column.desc() if sort_dir == "desc" else column.asc()

    # 排序补充键：任何列排序后都再按（年, 月）定序，保证同值行顺序稳定、月份有序
    tie_break = (
        [MonthlyReport.year.desc(), MonthlyReport.month.desc()]
        if sort_dir == "desc"
        else [MonthlyReport.year.asc(), MonthlyReport.month.asc()]
    )
    if sort_by == "year":
        # 按年排序时，月份方向跟着年走，避免"年降序但月升序"的错位
        tie_break = (
            [MonthlyReport.month.desc()] if sort_dir == "desc" else [MonthlyReport.month.asc()]
        )

    stmt = stmt.order_by(direction, *tie_break).offset(page.offset).limit(page.page_size)
    items = db.execute(stmt).scalars().all()
    missing_image_ids = [
        item.id
        for item in items
        if getattr(item, "image_name", None)
        and not image_link.image_exists(db, "monthly_report", item.image_name)
    ]
    # ⚠ 2026-12-14：前台只给公开字段（月报本身无敏感字段，这里保持一致性）
    if not privacy.is_admin_request(x_admin_token):
        items = [privacy.public_view(i, privacy.MONTHLY_PUBLIC_FIELDS) for i in items]
    return {
        "items": items,
        "meta": page.meta(total, grand_total),
        "image_missing_ids": missing_image_ids,
    }


@router.get("/years", summary="已存在的年份列表")
def list_years(db: Session = Depends(get_db)):
    rows = db.execute(select(MonthlyReport.year).distinct().order_by(MonthlyReport.year)).scalars().all()
    return {"items": list(rows)}


@router.post(
    "",
    response_model=MonthlyReportOut,
    summary="新增月综合记录（管理后台）",
    dependencies=[Depends(require_admin)],
)
def create_monthly(payload: MonthlyReportCreate, db: Session = Depends(get_db)):
    clash = db.execute(
        select(MonthlyReport).where(
            MonthlyReport.year == payload.year,
            MonthlyReport.month == payload.month,
        )
    ).scalar_one_or_none()
    if clash is not None:
        raise HTTPException(
            status_code=409, detail=f"{payload.year}-{payload.month:02d} 已存在月综合记录"
        )
    report = MonthlyReport(**payload.model_dump(exclude_unset=True))
    db.add(report)
    db.flush()

    # 用户 2026-11-22：从明细汇总的字段（充电量/充电金额/加油金额）
    # 和派生字段（哨兵耗电/百公里电耗/百公里油耗/油电总费用）必须按当前明细算出来，
    # 不能依赖人工填或历史值。
    monthly_recalc.recalc_report(db, report)

    db.commit()
    db.refresh(report)

    # 月报补齐后，把「该月尚无月度汇总」的提醒自动归档，不需要人工再点一次
    if notify.resolve_month_pending(db, report.year, report.month):
        db.commit()
    audit_log.log_record_created(
        "月报", report.id, source="手动新增",
        when=f"{report.year:04d}-{report.month:02d}",
    )
    return report


@router.get("/{report_id}", summary="月综合统计详情")
def get_monthly(
    report_id: int,
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
    db: Session = Depends(get_db),
):
    report = db.get(MonthlyReport, report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="月综合记录不存在")
    if not privacy.is_admin_request(x_admin_token):
        return privacy.public_view(report, privacy.MONTHLY_PUBLIC_FIELDS)
    return report


@router.get("/{report_id}/ocr-text", summary="该月报的 OCR 原文（编辑页展示用）", dependencies=[Depends(require_admin)])
def get_monthly_ocr_text(report_id: int, db: Session = Depends(get_db)):
    """返回这张月报入库时落下的 OCR 原文，供编辑页对照。

    用户 2026-11-27：
        「给月报编辑页面 form 下面添加原文显示」
        「入库时写入 ocr_data，接口读 monthly_reports.ocr_data
          没有 → 空串 + 说明。不要搞 ocr_text_cache.raw_text 那多余的动作」

    ⚠ 2026-12-01：实现已抽到 `services/ocr_text.py`，
      与充电 / 加油共用同一套逻辑（三处行为必须一致）。

    为什么不把原文塞进 `MonthlyReportOut`：
      · 那个模型被列表、详情、新增、编辑多处复用，
        加个大字段会让列表接口也背上几 KB 原文；
      · 原文只在「打开编辑弹窗」时需要，按需取更合适。
    """
    from ..services.ocr_text import evidence_lines, ocr_text_payload

    payload = ocr_text_payload(db, "monthly_report", report_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="月综合记录不存在")
    # 行号反查供前端「悬停字段行 → 高亮原文行」（用户 2026-12-01）
    payload["evidence_lines"] = evidence_lines(db, "monthly_report", report_id)
    return payload


@router.get("/{report_id}/check", summary="APP 费用核对结果")
def check_monthly(report_id: int, db: Session = Depends(get_db)):
    report = db.get(MonthlyReport, report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="月综合记录不存在")
    return _app_fee_check(report)


@router.patch(
    "/{report_id}",
    response_model=MonthlyReportOut,
    summary="编辑月综合统计（管理后台）",
    dependencies=[Depends(require_admin)],
)
def update_monthly(report_id: int, payload: MonthlyReportUpdate, db: Session = Depends(get_db)):
    report = db.get(MonthlyReport, report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="月综合记录不存在")

    changes = payload.model_dump(exclude_unset=True)
    # (year, month) 唯一：改年月时先检查冲突
    new_year = changes.get("year", report.year)
    new_month = changes.get("month", report.month)
    if (new_year, new_month) != (report.year, report.month):
        clash = db.execute(
            select(MonthlyReport).where(
                MonthlyReport.year == new_year,
                MonthlyReport.month == new_month,
                MonthlyReport.id != report.id,
            )
        ).scalar_one_or_none()
        if clash is not None:
            raise HTTPException(status_code=409, detail=f"{new_year}-{new_month:02d} 已存在月综合记录")

    for field, value in changes.items():
        setattr(report, field, value)
    report.updated_at = now_local()

    # 用户 2026-11-22：
    #   截图类字段（行驶耗电 / EV里程 / HEV里程 / 耗油量）一旦被人工改动，
    #   由它们算出来的派生字段（哨兵耗电 / 百公里电耗 / 百公里油耗）必须跟着变。
    #   同时把「明细汇总」类字段也按当前明细刷新一遍 —— 这两类都归本模块管。
    db.flush()
    monthly_recalc.recalc_report(db, report)

    db.commit()
    db.refresh(report)
    # 改年月后，新月份若也有「尚无月度汇总」的提醒，一并归档
    if notify.resolve_month_pending(db, report.year, report.month):
        db.commit()
    audit_log.log_record_updated("月报", report.id, fields=changes.keys())
    return report


@router.get("/{report_id}/transactions", summary="查看该月的明细流水")
def month_transactions(report_id: int, db: Session = Depends(get_db)):
    """把某个月的充电 / 加油明细取出来，便于核对月综合记录来源。"""
    report = db.get(MonthlyReport, report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="月综合记录不存在")
    lower = datetime(report.year, report.month, 1)
    upper = datetime(report.year + (report.month // 12), (report.month % 12) + 1, 1)

    charges = db.execute(
        select(ChargingOrder)
        .where(ChargingOrder.charge_date >= lower, ChargingOrder.charge_date < upper)
        .order_by(ChargingOrder.start_time)
    ).scalars().all()
    fuels = db.execute(
        select(FuelOrder)
        .where(FuelOrder.fuel_date >= lower, FuelOrder.fuel_date < upper)
        .order_by(FuelOrder.fuel_date)
    ).scalars().all()

    return {
        "month": f"{report.year:04d}-{report.month:02d}",
        "charges": [
            {
                "id": item.id,
                "start_time": item.start_time,
                "total_amount": item.total_amount,
                "energy_kwh": item.energy_kwh,
                "unit_price": item.unit_price,
                "duration_minutes": item.duration_minutes,
            }
            for item in charges
        ],
        "fuels": [
            {
                "id": item.id,
                "fuel_date": item.fuel_date,
                "fuel_grade": item.fuel_grade,
                "amount": item.amount,
                "paid_amount": item.paid_amount,
                "volume_liters": item.volume_liters,
            }
            for item in fuels
        ],
        "totals": {
            "charge_count": len(charges),
            "charge_amount": round(sum(item.total_amount or 0.0 for item in charges), 2),
            "charge_kwh": round(sum(item.energy_kwh or 0.0 for item in charges), 6),
            "fuel_count": len(fuels),
            # 实付有值取实付，否则取金额
            "fuel_amount": round(
                sum(
                    item.paid_amount if item.paid_amount is not None else (item.amount or 0.0)
                    for item in fuels
                ),
                2,
            ),
        },
    }


@router.delete(
    "/{report_id}",
    summary="删除月综合记录（管理后台）",
    dependencies=[Depends(require_admin)],
)
def delete_monthly(report_id: int, db: Session = Depends(get_db)):
    report = db.get(MonthlyReport, report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="月综合记录不存在")
    deleted_when = f"{report.year:04d}-{report.month:02d}"
    db.delete(report)
    db.commit()
    audit_log.log_record_deleted("月报", report_id, when=deleted_when)
    return {"deleted": report_id}

# ---- 图片关联（用户 2026-11-22）----
# 编辑页打开时自动显示图片、支持更换图片。
from .image_routes import make_image_routes as _make_image_routes
_make_image_routes(
    router,
    biz="monthly_report",
    id_param="record_id",
    id_field="id",
    model=MonthlyReport,
)

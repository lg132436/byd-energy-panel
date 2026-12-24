"""加油记录接口。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.orm import Session

from ..deps import Pagination, get_db, pagination, parse_date_end, parse_date_start
from ..models import FuelOrder
from ..schemas import FuelOrderCreate, FuelOrderOut, FuelOrderUpdate, FuelPage
from ..services import audit_log, image_link, monthly_recalc, notify
from ..services import privacy
from ..services.timeutil import now_local
from .admin import require_admin

router = APIRouter(prefix="/api/fuel", tags=["加油记录"])


def _derived_unit_price(
    paid_amount: float | None,
    amount: float | None,
    volume_liters: float | None,
) -> float | None:
    """按口径推导加油单价（元/L）。

    口径（用户 2026-11-14 明确 + 历史 19 条数据全部吻合）：
      * **有实付就用实付**：unit_price = paid_amount / volume_liters
        （历史 14 条有实付的记录，14/14 完全吻合）
      * 实付为空才回落到金额：unit_price = amount / volume_liters
        （历史 5 条无实付的记录，5/5 完全吻合）

    为什么必须优先用实付：本项目加油记录里 amount（挂牌金额）与 paid_amount
    （实付金额）19/19 条都不相等（有优惠），用 amount 算出的单价是错的，
    且会影响月度加油费用统计。

    实现已抽到 `services.fuel_pricing.derive_unit_price`：
    目录监控在**服务层**写入加油记录，必须与这里用同一份口径，
    否则「后台编辑」和「自动入库」两套单价算法迟早漂移。
    """
    from ..services.fuel_pricing import derive_unit_price

    return derive_unit_price(paid_amount, amount, volume_liters)


# ⚠⚠ 2026-12-14（用户）：去掉 response_model，否则 Pydantic 会把剔掉的
#   note / ocr_data / image_name 又补回响应里（实测泄漏）。
@router.get("", summary="加油记录列表（分页 / 筛选 / 排序）")
def list_fuel(
    db: Session = Depends(get_db),
    page: Pagination = Depends(pagination),
    date_from: str | None = Query(None, description="开始日期 YYYY-MM-DD"),
    date_to: str | None = Query(None, description="结束日期 YYYY-MM-DD"),
    grade: str | None = Query(None, description="油品标号，例如 92 / 95"),
    keyword: str | None = Query(None, description="关键字：备注 / 原始数据 / 油品标号"),
    amount_min: float | None = Query(None, ge=0),
    amount_max: float | None = Query(None, ge=0),
    liters_min: float | None = Query(None, ge=0),
    liters_max: float | None = Query(None, ge=0),
    record_id: int | None = Query(None, alias="id", description="按记录 ID 精确筛选（通知定位用）"),
    sort_by: str = Query("fuel_date", description="排序字段"),
    sort_dir: str = Query("desc", pattern="^(asc|desc)$"),
    # ⚠ 2026-12-14（用户）：隐私过滤（前台不带 token → 只返回公开字段）
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
):
    # ⚠ 2026-12-17（用户）：前台 keyword 不能匹配隐藏字段（note / ocr_data）。
    #   公开请求只允许在公开白名单字段上搜索，管理员保持完整搜索。
    is_admin = privacy.is_admin_request(x_admin_token)
    stmt = select(FuelOrder)
    if record_id is not None:
        stmt = stmt.where(FuelOrder.id == record_id)
    if date_from:
        stmt = stmt.where(FuelOrder.fuel_date >= parse_date_start(date_from))
    if date_to:
        stmt = stmt.where(FuelOrder.fuel_date <= parse_date_end(date_to))
    if grade:
        stmt = stmt.where(FuelOrder.fuel_grade == grade)
    if keyword:
        like = f"%{keyword}%"
        if is_admin:
            stmt = stmt.where(
                or_(
                    FuelOrder.note.like(like),
                    FuelOrder.ocr_data.like(like),
                    FuelOrder.fuel_grade.like(like),
                )
            )
        else:
            # 前台只能命中公开字段（油品标号 / 金额 / 升数 / 日期等）
            stmt = stmt.where(
                or_(
                    *(
                        cast(getattr(FuelOrder, name), String).like(like)
                        for name in sorted(privacy.FUEL_PUBLIC_FIELDS)
                    )
                )
            )
    if amount_min is not None:
        stmt = stmt.where(FuelOrder.amount >= amount_min)
    if amount_max is not None:
        stmt = stmt.where(FuelOrder.amount <= amount_max)
    if liters_min is not None:
        stmt = stmt.where(FuelOrder.volume_liters >= liters_min)
    if liters_max is not None:
        stmt = stmt.where(FuelOrder.volume_liters <= liters_max)

    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    # 全表条数（不叠加筛选）：顶部横幅「共 N 条加油记录」用它
    grand_total = db.execute(select(func.count()).select_from(FuelOrder)).scalar_one()
    # 当前筛选结果的金额 / 升数汇总（手机端顶部汇总条用）。
    # 金额口径与月报 / 总览一致：有实付用实付（COALESCE），没有才回落到金额。
    # ⚠ 放顶层不动 meta；无匹配行时 SUM 为 None → 前端显示空白。
    filtered = stmt.subquery()
    summary_row = db.execute(
        select(
            func.sum(func.coalesce(filtered.c.paid_amount, filtered.c.amount)),
            func.sum(filtered.c.volume_liters),
        )
    ).one()

    allowed = {
        "fuel_date": FuelOrder.fuel_date,
        "id": FuelOrder.id,
        "fuel_grade": FuelOrder.fuel_grade,
        "amount": FuelOrder.amount,
        "paid_amount": FuelOrder.paid_amount,
        "volume_liters": FuelOrder.volume_liters,
        "unit_price": FuelOrder.unit_price,
    }
    column = allowed.get(sort_by, FuelOrder.fuel_date)
    order_clause = column.desc() if sort_dir == "desc" else column.asc()
    stmt = stmt.order_by(order_clause, FuelOrder.id.desc()).offset(page.offset).limit(page.page_size)

    items = db.execute(stmt).scalars().all()
    # 与充电列表同口径：image_name 有但源文件丢了的不把「原图」按钮当可用。
    missing_image_ids = [
        item.id
        for item in items
        if getattr(item, "image_name", None)
        and not image_link.image_exists(db, "fuel_order", item.image_name)
    ]
    # ⚠ 2026-12-14：前台只给公开字段（备注 / OCR 原文等不返回）
    if not is_admin:
        items = [privacy.public_view(i, privacy.FUEL_PUBLIC_FIELDS) for i in items]
    return {
        "items": items,
        "meta": page.meta(total, grand_total),
        "image_missing_ids": missing_image_ids,
        "summary": {
            "total_amount": summary_row[0],
            "volume_liters": summary_row[1],
        },
    }


@router.get("/grades", summary="已使用的油品标号列表")
def list_grades(db: Session = Depends(get_db)):
    rows = db.execute(
        select(FuelOrder.fuel_grade).where(FuelOrder.fuel_grade.is_not(None)).distinct()
    ).scalars().all()
    return {"items": sorted(item for item in rows if item)}


@router.post(
    "",
    response_model=FuelOrderOut,
    summary="新增加油记录（管理后台）",
    dependencies=[Depends(require_admin)],
)
def create_fuel(payload: FuelOrderCreate, db: Session = Depends(get_db)):
    order = FuelOrder(**payload.model_dump(exclude_unset=True))
    # 单价是派生值，永远由后端按实付/加油量算，忽略前端传上来的 unit_price
    order.unit_price = _derived_unit_price(order.paid_amount, order.amount, order.volume_liters)
    db.add(order)
    db.flush()   # 先落库，重算时汇总才包含这条

    # 明细变了 → 该月的月报派生字段要跟着变（用户 2026-11-22）
    monthly_recalc.recalc_for_date(db, order.fuel_date, commit=False)

    db.commit()
    db.refresh(order)
    audit_log.log_record_created(
        "加油记录", order.id, source="手动新增",
        when=order.fuel_date, amount=order.amount,
    )
    return order


@router.get("/{fuel_id}", summary="加油记录详情")
def get_fuel(
    fuel_id: int,
    db: Session = Depends(get_db),
    # ⚠ 2026-12-14（用户）：隐私过滤
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
):
    order = db.get(FuelOrder, fuel_id)
    if order is None:
        raise HTTPException(status_code=404, detail="加油记录不存在")
    if not privacy.is_admin_request(x_admin_token):
        return privacy.public_view(order, privacy.FUEL_PUBLIC_FIELDS)
    return order


@router.get("/{fuel_id}/ocr-text", summary="该加油记录的 OCR 原文（编辑页展示用）", dependencies=[Depends(require_admin)])
def get_fuel_ocr_text(fuel_id: int, db: Session = Depends(get_db)):
    """返回这条加油记录入库时落下的 OCR 原文。

    数据来源唯一：`fuel_orders.ocr_data`（入库快照）。
    `evidence_lines` 供前端「悬停字段行 → 高亮原文行」。
    """
    from ..services.ocr_text import evidence_lines, ocr_text_payload

    payload = ocr_text_payload(db, "fuel_order", fuel_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="加油记录不存在")
    payload["evidence_lines"] = evidence_lines(db, "fuel_order", fuel_id)
    return payload


@router.patch(
    "/{fuel_id}",
    response_model=FuelOrderOut,
    summary="编辑加油记录（管理后台）",
    dependencies=[Depends(require_admin)],
)
def update_fuel(fuel_id: int, payload: FuelOrderUpdate, db: Session = Depends(get_db)):
    order = db.get(FuelOrder, fuel_id)
    if order is None:
        raise HTTPException(status_code=404, detail="加油记录不存在")

    # 记下改动前的日期：改到别的月时旧月份也要重算
    old_date = order.fuel_date

    changes = payload.model_dump(exclude_unset=True)
    # 单价不允许前端直接改：它由「实付 ÷ 加油量」派生。
    # 用户 2026-11-14 反馈：改了实付后单价没跟着变，就是这里缺了重算。
    changes.pop("unit_price", None)
    for field, value in changes.items():
        setattr(order, field, value)

    # 只要实付/金额/加油量任一变了，就按最终值重算单价。
    # 三个字段都没动时也重算一次：历史数据里可能存在口径不一致的旧值，
    # 这里保持幂等，不会把正确的值改错。
    order.unit_price = _derived_unit_price(order.paid_amount, order.amount, order.volume_liters)

    order.updated_at = now_local()
    db.flush()

    # 明细变了 → 重算月报；日期可能改到别的月，两个月份都要算
    monthly_recalc.recalc_for_date(db, old_date, commit=False)
    monthly_recalc.recalc_for_date(db, order.fuel_date, commit=False)

    db.commit()
    db.refresh(order)
    audit_log.log_record_updated("加油记录", order.id, fields=changes.keys())
    return order


@router.delete(
    "/{fuel_id}",
    summary="删除加油记录（管理后台）",
    dependencies=[Depends(require_admin)],
)
def delete_fuel(fuel_id: int, db: Session = Depends(get_db)):
    order = db.get(FuelOrder, fuel_id)
    if order is None:
        raise HTTPException(status_code=404, detail="加油记录不存在")
    deleted_date = order.fuel_date
    deleted_amount = order.amount
    db.delete(order)
    resolved = notify.mark_resolved_for_record(
        db, "fuel_order", fuel_id, "关联的加油记录已被删除，通知自动归档。"
    )
    db.flush()
    # 明细少了 → 该月月报派生字段要重算（用户 2026-11-22）
    monthly_recalc.recalc_for_date(db, deleted_date, commit=False)
    db.commit()
    audit_log.log_record_deleted(
        "加油记录", fuel_id, when=deleted_date, amount=deleted_amount,
    )
    return {"deleted": fuel_id, "archived_notifications": resolved}

# ---- 图片关联（用户 2026-11-22）----
# 编辑页打开时自动显示图片、支持更换图片。
from .image_routes import make_image_routes as _make_image_routes
_make_image_routes(
    router,
    biz="fuel_order",
    id_param="record_id",
    id_field="id",
    model=FuelOrder,
)

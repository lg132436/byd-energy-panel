"""统一明细流水接口：全部查询走 v_all_transactions 视图。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Query
from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from ..deps import Pagination, get_db, pagination
from ..services import privacy
from ..models import ChargingOrder, FuelOrder
from ..schemas import TransactionOut, TransactionPage

router = APIRouter(prefix="/api/transactions", tags=["统一明细"])

VIEW = "v_all_transactions"


def _view_columns():
    """视图列（顺序与 database.ALL_TRANSACTIONS_VIEW 一致）。"""
    return (
        "record_type",
        "source_id",
        "record_date",
        "start_time",
        "end_time",
        "description",
        "amount",
        "paid_amount",
        "electricity_fee",
        "service_fee",
        "quantity",
        "quantity_unit",
        "unit_price",
        "duration_minutes",
        "note",
        "start_soc",
        "end_soc",
        "soc_delta",
    )


@router.get("", summary="全部明细流水（充电 + 加油，按日期倒序）")
def list_transactions(
    db: Session = Depends(get_db),
    page: Pagination = Depends(pagination),
    date_from: str | None = Query(None, description="开始日期 YYYY-MM-DD"),
    date_to: str | None = Query(None, description="结束日期 YYYY-MM-DD"),
    record_type: str | None = Query(None, pattern="^(charge|fuel)$", description="charge / fuel"),
    keyword: str | None = Query(None, description="关键字：说明 / 备注"),
    amount_min: float | None = Query(None, ge=0),
    amount_max: float | None = Query(None, ge=0),
    sort_by: str = Query("record_date", description="排序字段"),
    sort_dir: str = Query("desc", pattern="^(asc|desc)$"),
    # ⚠ 2026-12-14（用户）：隐私过滤（前台不带 token → 只返回公开字段）
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
):
    # ⚠ 2026-12-17（用户）：「前台搜索关键字 石化 7kw 还能出结果，这些都是前台隐藏的字段」
    #   公开请求的 keyword 只能匹配公开白名单字段（description 等），
    #   不能再匹配隐藏的 note；按 note 排序也只限管理员。
    is_admin = privacy.is_admin_request(x_admin_token)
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
    if keyword:
        if is_admin:
            where.append("(IFNULL(description,'') LIKE :kw OR IFNULL(note,'') LIKE :kw)")
        else:
            # 公开字段的文本化匹配（description = 加油油品标号；其它为日期/数值/SOC 等）
            public_search = " OR ".join(
                f"IFNULL(CAST({name} AS TEXT), '') LIKE :kw"
                for name in sorted(privacy.TRANSACTION_PUBLIC_FIELDS)
            )
            where.append(f"({public_search})")
        params["kw"] = f"%{keyword}%"
    if amount_min is not None:
        where.append("amount >= :amount_min")
        params["amount_min"] = amount_min
    if amount_max is not None:
        where.append("amount <= :amount_max")
        params["amount_max"] = amount_max

    clause = (" WHERE " + " AND ".join(where)) if where else ""
    direction = "DESC" if sort_dir == "desc" else "ASC"

    allowed = {
        "record_date",
        "record_type",
        "description",
        "amount",
        "paid_amount",
        "electricity_fee",
        "service_fee",
        "quantity",
        "unit_price",
        "duration_minutes",
        "note",
    }
    column = sort_by if sort_by in allowed else "record_date"
    if not is_admin:
        # note 是隐藏字段；按它排序会泄漏备注的顺序信息
        if column == "note":
            column = "record_date"

    total = db.execute(text(f"SELECT COUNT(*) FROM {VIEW}{clause}"), params).scalar_one()

    # 充电 / 加油各自的条数（**同一筛选条件下**），用于分页条那行
    # 「当前筛选 充电 X 条、加油 Y 条、共 Z 条」
    type_rows = db.execute(
        text(f"SELECT record_type, COUNT(*) AS cnt FROM {VIEW}{clause} GROUP BY record_type"),
        params,
    ).mappings().all()
    type_counts = {row["record_type"]: row["cnt"] for row in type_rows}

    # 全量条数（**不带任何筛选**），用于页面顶部横幅
    # 「充电 N 条、加油 M 条、共 T 条」——横幅必须始终显示全部，不随筛选变化
    grand_total = db.execute(text(f"SELECT COUNT(*) FROM {VIEW}")).scalar_one()
    grand_rows = db.execute(
        text(f"SELECT record_type, COUNT(*) AS cnt FROM {VIEW} GROUP BY record_type")
    ).mappings().all()
    grand_counts = {row["record_type"]: row["cnt"] for row in grand_rows}

    rows = db.execute(
        text(
            f"SELECT * FROM {VIEW}{clause} "
            f"ORDER BY {column} {direction}, record_date {direction}, record_type, source_id {direction} "
            "LIMIT :limit OFFSET :offset"
        ),
        {**params, "limit": page.page_size, "offset": page.offset},
    ).mappings().all()

    items = [dict(row) for row in rows]
    # ⚠ 2026-12-14：前台剔除备注等敏感字段
    if not is_admin:
        items = [privacy.public_view(i, privacy.TRANSACTION_PUBLIC_FIELDS) for i in items]
    return {
        "items": items,
        "meta": page.meta(total, grand_total),
        "type_counts": {
            "charge": type_counts.get("charge", 0),
            "fuel": type_counts.get("fuel", 0),
            "total": total,
        },
        "grand_type_counts": {
            "charge": grand_counts.get("charge", 0),
            "fuel": grand_counts.get("fuel", 0),
            "total": grand_total,
        },
    }


@router.get("/summary", summary="按月份 × 业务类型汇总")
def transactions_summary(
    db: Session = Depends(get_db),
    date_from: str | None = Query(None),
    date_to: str | None = Query(None),
):
    where: list[str] = []
    params: dict = {}
    if date_from:
        where.append("record_date >= :date_from")
        params["date_from"] = date_from
    if date_to:
        where.append("record_date <= :date_to")
        params["date_to"] = f"{date_to} 23:59:59"
    clause = (" WHERE " + " AND ".join(where)) if where else ""

    rows = db.execute(
        text(
            "SELECT strftime('%Y-%m', record_date) AS month, "
            "record_type, COUNT(*) AS record_count, "
            "SUM(amount) AS total_amount, SUM(quantity) AS total_quantity "
            f"FROM {VIEW}{clause} "
            "GROUP BY month, record_type ORDER BY month"
        ),
        params,
    ).mappings().all()
    return {"items": [dict(row) for row in rows]}


@router.get("/{record_type}/{source_id}", summary="统一流水中的单条详情（含原始数据）")
def get_transaction(
    record_type: str,
    source_id: int,
    db: Session = Depends(get_db),
    # ⚠ 2026-12-14：前台不带 token → 只返回公开字段
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
):
    """返回统一视图字段 + 原始业务记录（含 ocr_data），便于核对。"""
    from fastapi import HTTPException

    if record_type not in {"charge", "fuel"}:
        raise HTTPException(status_code=400, detail="record_type 只能是 charge 或 fuel")

    row = db.execute(
        text(f"SELECT * FROM {VIEW} WHERE record_type = :rt AND source_id = :sid"),
        {"rt": record_type, "sid": source_id},
    ).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="记录不存在")

    if record_type == "charge":
        order = db.get(ChargingOrder, source_id)
    else:
        order = db.get(FuelOrder, source_id)
    if order is None:
        raise HTTPException(status_code=404, detail="原始记录不存在")

    # ⚠⚠ 2026-12-14（用户）：「前台 全部明细 流水详情 还是会有敏感信息。」
    #
    #   根因：原来用 `order.__table__.columns` 遍历**整张表的所有列**，
    #   把 station_name / note / ocr_data / order_no / charger_id / image_name 全返回了。
    #   前台详情弹窗还用 `v-for="(value, key) in detail.order"` 全部渲染，
    #   所以只要接口返回就会被显示。
    #
    #   现在：前台按白名单剔除；后台（带有效 token）保留完整字段。
    full = {
        column.name: getattr(order, column.name) for column in order.__table__.columns
    }
    transaction = dict(row)
    if not privacy.is_admin_request(x_admin_token):
        allowed = (
            privacy.CHARGING_PUBLIC_FIELDS
            if record_type == "charge"
            else privacy.FUEL_PUBLIC_FIELDS
        )
        full = {k: v for k, v in full.items() if k in allowed}
        transaction = privacy.public_view(transaction, privacy.TRANSACTION_PUBLIC_FIELDS)

    return {
        "transaction": transaction,
        "order": full,
    }

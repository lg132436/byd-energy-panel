"""通知中心接口。"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..deps import Pagination, get_db, pagination
from ..models import Notification
from ..schemas import NotificationOut, NotificationPage, NotificationUpdate
from ..services import notify
from ..services.timeutil import now_local
from .admin import require_admin

router = APIRouter(prefix="/api/notifications", tags=["通知中心"])


def require_backend_view(
    audience: str,
    include_ocr: bool,
    x_admin_token: str | None,
    db: Session,
) -> None:
    """前台固定白名单；扩大范围必须出示有效令牌，不能靠 URL 参数提权。"""
    if audience == "front" and not include_ocr:
        return
    if x_admin_token is None:
        raise HTTPException(status_code=401, detail="需要先登录管理后台")
    require_admin(x_admin_token=x_admin_token, db=db)


@router.get("", response_model=NotificationPage, summary="通知列表（按状态 / 类别 / 严重程度筛选）")
def list_notifications(
    db: Session = Depends(get_db),
    page: Pagination = Depends(pagination),
    status: str | None = Query(None, description="pending / processing / resolved / ignored"),
    category: str | None = Query(None),
    severity: str | None = Query(None, description="info / warning / error"),
    keyword: str | None = Query(None, description="标题 / 说明关键字"),
    date_from: str | None = Query(None, description="发生时间起 YYYY-MM-DD"),
    date_to: str | None = Query(None, description="发生时间止 YYYY-MM-DD"),
    audience: str = Query("front", pattern="^(front|all)$", description="front=前台可见；all=含仅后台提醒"),
    include_ocr: bool = Query(
        False,
        description="是否包含「OCR 异常管理」专管的 9 类。默认 False —— "
                    "那些异常在 OCR 异常管理里逐条处理，这里不重复显示（用户 2026-11-18）",
    ),
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
):
    require_backend_view(audience, include_ocr, x_admin_token, db)
    stmt = select(Notification)
    if audience == "front":
        # 默认按前台视角过滤：像「月度待结算」这种只在后台提醒的类别不出现
        stmt = stmt.where(notify.front_visible_filter())
    elif not include_ocr:
        # 后台视角：除非显式要，否则也排除 OCR 异常管理专管的类别
        stmt = stmt.where(notify.ocr_only_filter())
    if status:
        stmt = stmt.where(Notification.status == status)
    if category:
        stmt = stmt.where(Notification.category == category)
    if severity:
        stmt = stmt.where(Notification.severity == severity)
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(Notification.title.like(like) | Notification.message.like(like))
    if date_from:
        try:
            parsed_from = datetime.fromisoformat(date_from)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="日期格式应为 YYYY-MM-DD") from exc
        stmt = stmt.where(Notification.created_at >= parsed_from)
    if date_to:
        try:
            parsed_to = datetime.fromisoformat(f"{date_to} 23:59:59")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="日期格式应为 YYYY-MM-DD") from exc
        stmt = stmt.where(Notification.created_at <= parsed_to)

    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()

    # 「共 N 条」= 当前可见范围内的总数（不叠加状态/关键字等筛选）。
    #
    # ⚠ 2026-11-22 修 bug：原来这里写的是 `count(*) FROM notifications`，
    #   统计**整张表**，没考虑可见性过滤。于是页面显示
    #   「当前筛选 3 条、共 14 条」—— 而 14 里含 11 条 OCR 异常，
    #   它们根本不在这页显示（由「OCR 异常管理」专管），数字自相矛盾。
    #
    #   现在改成：套用和列表相同的**可见性**条件（audience / include_ocr），
    #   但不套用「状态 / 分类 / 关键字 / 日期」这些用户筛选，
    #   这样「共 N 条」才是"这一页总共能看到多少条"。
    grand_stmt = select(func.count()).select_from(Notification)
    if audience == "front":
        grand_stmt = grand_stmt.where(notify.front_visible_filter())
    elif not include_ocr:
        grand_stmt = grand_stmt.where(notify.ocr_only_filter())
    grand_total = db.execute(grand_stmt).scalar_one()

    stmt = stmt.order_by(Notification.created_at.desc(), Notification.id.desc())
    stmt = stmt.offset(page.offset).limit(page.page_size)
    items = db.execute(stmt).scalars().all()
    return {"items": items, "meta": page.meta(total, grand_total)}


@router.get("/summary", summary="通知统计（未处理数量等）")
def summary(
    db: Session = Depends(get_db),
    audience: str = Query("front", pattern="^(front|all)$", description="front=前台可见；all=含仅后台提醒"),
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
):
    """统计口径必须与列表一致：排除 OCR 异常管理专管的 9 类。

    否则侧边栏角标会把「OCR 异常」也算进「通知与异常」，
    两个菜单重复计数（用户 2026-11-17 已经因为这个问题修过一次）。
    """
    require_backend_view(audience, False, x_admin_token, db)
    scope = (
        [notify.ocr_only_filter()]
        if audience == "all"
        else [notify.front_visible_filter()]
    )
    rows = db.execute(
        select(Notification.status, func.count(Notification.id)).where(*scope).group_by(Notification.status)
    ).all()
    by_status = {status: count for status, count in rows}
    categories = db.execute(
        select(Notification.category, func.count(Notification.id)).where(*scope).group_by(Notification.category)
    ).all()
    severities = db.execute(
        select(Notification.severity, func.count(Notification.id)).where(*scope).group_by(Notification.severity)
    ).all()
    return {
        "pending": by_status.get(notify.STATUS_PENDING, 0),
        "processing": by_status.get(notify.STATUS_PROCESSING, 0),
        "resolved": by_status.get(notify.STATUS_RESOLVED, 0),
        "ignored": by_status.get(notify.STATUS_IGNORED, 0),
        "total": sum(by_status.values()),
        "by_status": by_status,
        "by_category": {category: count for category, count in categories},
        "by_severity": {severity: count for severity, count in severities},
    }


@router.get("/categories", summary="已存在的通知类别")
def categories(
    db: Session = Depends(get_db),
    audience: str = Query("front", pattern="^(front|all)$", description="front=前台可见；all=含仅后台提醒"),
    include_ocr: bool = Query(False),
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
):
    require_backend_view(audience, include_ocr, x_admin_token, db)
    stmt = select(Notification.category).distinct()
    if audience == "front":
        stmt = stmt.where(notify.front_visible_filter())
    elif not include_ocr:
        # 后台视角：同样排除 OCR 异常管理专管的类别，下拉框不出现用不到的类别
        stmt = stmt.where(notify.ocr_only_filter())
    rows = db.execute(stmt).scalars().all()
    return {"items": sorted(rows)}


@router.get(
    "/{notification_id}",
    response_model=NotificationOut,
    summary="通知详情（管理后台）",
    dependencies=[Depends(require_admin)],
)
def get_notification(notification_id: int, db: Session = Depends(get_db)):
    item = db.get(Notification, notification_id)
    if item is None:
        raise HTTPException(status_code=404, detail="通知不存在")
    return item


@router.patch(
    "/{notification_id}",
    response_model=NotificationOut,
    summary="处理通知（处理中 / 已处理 / 已忽略，管理后台）",
    dependencies=[Depends(require_admin)],
)
def update_notification(notification_id: int, payload: NotificationUpdate, db: Session = Depends(get_db)):
    item = db.get(Notification, notification_id)
    if item is None:
        raise HTTPException(status_code=404, detail="通知不存在")

    changes = payload.model_dump(exclude_unset=True)
    if "status" in changes and changes["status"]:
        new_status = changes["status"]
        item.status = new_status
        # 离开「未处理 / 处理中」时记录处理完成时间；回到未处理时清空
        if new_status in (notify.STATUS_RESOLVED, notify.STATUS_IGNORED):
            item.resolved_at = now_local()
        elif new_status in (notify.STATUS_PENDING, notify.STATUS_PROCESSING):
            item.resolved_at = None
    if "resolution_note" in changes:
        item.resolution_note = changes["resolution_note"]

    db.commit()
    db.refresh(item)
    return item


@router.delete(
    "/{notification_id}",
    summary="删除通知（管理后台）",
    dependencies=[Depends(require_admin)],
)
def delete_notification(notification_id: int, db: Session = Depends(get_db)):
    """永久删除一条通知（用户 2026-11-15 要求）。

    ⚠ 只删通知，**不动任何业务数据**。
    通知与业务记录通过 `source_type` / `source_id` 弱关联，
    删掉通知不会影响 charging_orders / fuel_orders / monthly_reports。

    通知本身是「提醒」而非账本数据，删除属正常运维操作，
    与「不删除业务记录」的保护规则不冲突。
    """
    item = db.get(Notification, notification_id)
    if item is None:
        raise HTTPException(status_code=404, detail="通知不存在")

    info = {
        "id": item.id,
        "category": item.category,
        "title": item.title,
        "source_type": item.source_type,
        "source_id": item.source_id,
    }
    db.delete(item)
    db.commit()
    return {"deleted": True, "notification": info}

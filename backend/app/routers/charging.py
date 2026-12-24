"""充电订单接口。"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.orm import Session

from ..deps import Pagination, get_db, pagination, parse_date_end, parse_date_start
from ..models import ChargingOrder
from ..schemas import ChargingOrderCreate, ChargingOrderOut, ChargingOrderUpdate, ChargingPage
from ..services import audit_log, image_link, monthly_recalc, notify
from ..services import privacy
from ..services.timeutil import now_local
from .admin import require_admin

router = APIRouter(prefix="/api/charging", tags=["充电订单"])


def _derived_unit_price(order: ChargingOrder) -> float | None:
    """按口径推导充电单价（元/度）。

    口径
    ----
    编辑充电记录修改 paid_amount 后同步更新单价（unit_price），按 paid_amount / energy_kwh 计算。

    规则：
      * **有 paid_amount** → unit_price = paid_amount / energy_kwh
        （paid_amount 是人工填写的实付，代表真实支付，优先）
      * **paid_amount 为空** → 回落到 total_amount / energy_kwh
      * 电量为空或 0 → 返回 None（不做猜测，也不产生除零）

    为什么优先 paid_amount 而不是 total_amount：
      加油站有优惠，「订单总额」是挂牌价、「实付」才是真实支出。
      充电场景同理：OCR 写入 total_amount 后，人工核对时填入真实实付，
      此时单价应立刻跟随实付更新，否则会和费用统计口径不一致。
    """
    kwh = order.energy_kwh
    if not kwh:
        return None
    source = order.paid_amount if order.paid_amount is not None else order.total_amount
    if source is None:
        return None
    try:
        return round(float(source) / float(kwh), 5)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _derived_soc_delta(order: ChargingOrder) -> float | None:
    """按口径推导 SOC 增量（%）。

    口径（与解析器一致）
    -------------------
    `soc_delta = end_soc − start_soc`，保留 2 位小数（SOC_2 精度）。

    为什么需要这个函数（用户 2026-12-03）
    ------------------------------------
    > 「编辑充电订单 开始 SOC（start_soc） 结束 SOC（end_soc） 后
    >   没有自动重算 SOC 增量（soc_delta）」

    原来 PATCH 只重算 `unit_price`，`soc_delta` 是死值：
    改完开始/结束 SOC 后，详情页三个数自相矛盾
    （例如 start=28 end=100 但 delta 还显示 72 或干脆是 None）。

    ⚠ 算不出来就返回 None，**绝不写 0**：
      「没有数据」和「增量为 0」是两回事（项目红线）。
      只有一个 SOC 有值时也返回 None —— 缺一半条件算不出差值。
    """
    start = order.start_soc
    end = order.end_soc
    if start is None or end is None:
        return None
    try:
        return round(float(end) - float(start), 2)
    except (TypeError, ValueError):
        return None


def derive_duration_minutes(
    start_time: datetime | None,
    end_time: datetime | None,
) -> float | None:
    """由起止时间推导充电时长（分钟），2 位小数。

    用户 2026-12-08：
        「处理异常 · 充电订单 #27 处理页面 输入开始和结束时间之后不会自己计算充电时长。」
        「编辑充电记录 #7 订单编辑页面也不会自己计算充电时长。」

    口径与解析器一致（`generic_charging_parser` 第 1959 行）：
        `duration = (end_time − start_time).total_seconds() / 60`
    保留 2 位小数（NUMERIC(12,2)）。

    ⚠ 三条边界（都对应用户明确的红线，不能含糊）：

    **① 缺任一 → None**，绝不编造 0。
      「没数据」和「充了 0 分钟」是两回事。

    **② 跨夜要能算对**：
      `2026-12-05 23:40 → 2026-12-06 00:30` 应得 50 分钟。
      因为前后都是完整 datetime（含日期），相减天然正确，
      不需要像「只有时分」那样特判跨夜。

    **③ end ≤ start 且差值绝对值很大 → 返回 None**：
      截图里常见的脏输入是把结束时间填成了开始时间之前（手误或 OCR 错位）。
      如果差值超过 -24 小时，说明大概率是**日期填错**而不是真的负数，
      这时不猜、返回 None，让界面自己暴露问题（时长留空）。
      小范围的负值（如 -5 分钟）留着 —— 那是真实数据问题，该被看见。

    Returns:
        分钟数（float, 2 位小数）；算不出来返回 None。

    ⚠ 2026-12-10（用户报「时长计算结果会偏移，每次都不一样。比如 ID259
        一会 0.9 一会 1。把精度提高到 *.00」）：

        后端计算其实是**稳定**的（实测连算 10 次都是 0.92）——
        真正的抖动在**前端显示**：`fmtDuration()` 用 `nf0`（0 位小数）
        格式化分钟数，于是
            0.92 → "1"
            0.4  → "0"
        同一份数据在不同位置（表格 / 编辑框 / 详情）显示不同。

        已在 `format.js::fmtDuration` 统一改成 2 位小数。

        但这里也顺手把计算方式改严谨：
        用 `total_seconds()` 得到浮点秒，再 `round` 到 2 位 ——
        浮点除法（`/60.0`）在 0.005 边界上可能出 0.9166666666666666
        这类无限小数，虽然 round 后一样，但先转成整数秒再算更直观、
        也避免将来提高精度时踩浮点尾巴。
    """
    if start_time is None or end_time is None:
        return None
    try:
        delta = end_time - start_time
    except (TypeError, ValueError):
        return None

    # 先取整到秒，再算分钟：避免微秒级的浮点尾巴影响舍入
    total_seconds = round(delta.total_seconds())
    minutes = total_seconds / 60.0

    # ⚠⚠ 负值一律拒绝（2026-12-10 用户纠正）：
    #
    #   用户原话：「充电时间不可能是负数」——
    #   完全正确。原来写 `minutes < -1440`（超过一天才放弃）、
    #   后来改成 `< -60`，**两个都是错的**：
    #   充电时长在物理上不存在负值，任何一个负数都说明
    #   「起止时间至少有一个录错了」，不该被当成可用的时长。
    #
    #   所以这里直接 `< 0` 就返回 None。
    #   `duration_minutes` 是 NOT NULL 列，调用方拿到 None 时会保留原值
    #   （见 `update_charging`），不会插空 —— 但**绝不会写入负数**。
    if minutes < 0:
        return None
    return round(minutes, 2)


# ⚠⚠ 2026-12-14（用户）：**去掉 response_model**。
#   Pydantic 会按模型定义强制输出**所有**字段，
#   包括我们在接口里剔掉的 station_name / note / ocr_data。
#   实测就是这样泄漏的：字典里没有，但响应里出现了（值为 null）。
#   去掉模型后直接返回字典，过滤才真正生效。
@router.get("", summary="充电订单列表（分页 / 筛选 / 排序）")
def list_charging(
    db: Session = Depends(get_db),
    page: Pagination = Depends(pagination),
    date_from: str | None = Query(None, description="开始日期 YYYY-MM-DD"),
    date_to: str | None = Query(None, description="结束日期 YYYY-MM-DD"),
    station: str | None = Query(None, description="充电站名称（模糊匹配）"),
    order_no: str | None = Query(None, description="订单编号（模糊匹配）"),
    keyword: str | None = Query(None, description="关键字：备注 / 原始数据 / 订单编号 / 充电站"),
    amount_min: float | None = Query(None, ge=0),
    amount_max: float | None = Query(None, ge=0),
    kwh_min: float | None = Query(None, ge=0),
    kwh_max: float | None = Query(None, ge=0),
    price_min: float | None = Query(None, ge=0),
    price_max: float | None = Query(None, ge=0),
    record_id: int | None = Query(None, alias="id", description="按记录 ID 精确筛选（通知定位用）"),
    sort_by: str = Query("charge_date", description="排序字段"),
    sort_dir: str = Query("desc", pattern="^(asc|desc)$"),
    # ⚠ 2026-12-14（用户）：隐私过滤。
    #   前台（公开页面）不带 token → 只返回白名单字段；
    #   后台（登录后）带有效 token → 返回完整字段（编辑需要）。
    #   同一个接口被前后台共用，只能这样区分。
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
):
    # ⚠ 2026-12-17（用户）：「前台 m-inp 搜索关键字 石化 7kw 还是能出结果，
    #   这些都是前台隐藏的字段，这算不算BUG？」
    #   算 —— 字段虽然不再返回，但 keyword / station / order_no 仍拿隐藏字段做 SQL 筛选，
    #   相当于给了一个「搜索预言机」：能拿关键词反推站名/订单号/备注/OCR 原文。
    #   公开请求（无有效管理员令牌）只能用公开字段筛选和排序；后台保持原行为。
    is_admin = privacy.is_admin_request(x_admin_token)
    stmt = select(ChargingOrder)
    if record_id is not None:
        stmt = stmt.where(ChargingOrder.id == record_id)
    if date_from:
        stmt = stmt.where(ChargingOrder.charge_date >= parse_date_start(date_from))
    if date_to:
        stmt = stmt.where(ChargingOrder.charge_date <= parse_date_end(date_to))
    if is_admin and station:
        stmt = stmt.where(ChargingOrder.station_name.like(f"%{station}%"))
    if is_admin and order_no:
        stmt = stmt.where(ChargingOrder.order_no.like(f"%{order_no}%"))
    if keyword:
        like = f"%{keyword}%"
        if is_admin:
            stmt = stmt.where(
                or_(
                    ChargingOrder.note.like(like),
                    ChargingOrder.ocr_data.like(like),
                    ChargingOrder.order_no.like(like),
                    ChargingOrder.station_name.like(like),
                )
            )
        else:
            # 前台：仅在公开可见字段上匹配（日期/时间/金额/电量/SOC 等），
            # 隐藏字段（备注 / OCR 原文 / 订单号 / 站名）绝不能被命中。
            stmt = stmt.where(
                or_(
                    *(
                        cast(getattr(ChargingOrder, name), String).like(like)
                        for name in sorted(privacy.CHARGING_PUBLIC_FIELDS)
                    )
                )
            )
    if amount_min is not None:
        stmt = stmt.where(ChargingOrder.total_amount >= amount_min)
    if amount_max is not None:
        stmt = stmt.where(ChargingOrder.total_amount <= amount_max)
    if kwh_min is not None:
        stmt = stmt.where(ChargingOrder.energy_kwh >= kwh_min)
    if kwh_max is not None:
        stmt = stmt.where(ChargingOrder.energy_kwh <= kwh_max)
    if price_min is not None:
        stmt = stmt.where(ChargingOrder.unit_price >= price_min)
    if price_max is not None:
        stmt = stmt.where(ChargingOrder.unit_price <= price_max)

    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    # 全表条数（不叠加任何筛选条件）：页面顶部横幅「共 N 条充电订单」要用它，
    # 否则筛选后横幅数字会跟着变小（用户 2026-11-14 报的 bug）。
    grand_total = db.execute(select(func.count()).select_from(ChargingOrder)).scalar_one()
    # 当前筛选结果的金额 / 电量汇总（手机端顶部汇总条用）。
    # ⚠ 放在顶层，不动 meta（已有测试对 meta 做精确断言）；
    #   无匹配行或对应字段全为空时 SUM 返回 None，前端显示空白而不是 0。
    filtered = stmt.subquery()
    summary_row = db.execute(
        select(
            func.sum(filtered.c.total_amount),
            func.sum(filtered.c.energy_kwh),
        )
    ).one()

    allowed = {
        "charge_date": ChargingOrder.charge_date,
        "id": ChargingOrder.id,
        "order_no": ChargingOrder.order_no,
        "start_time": ChargingOrder.start_time,
        "end_time": ChargingOrder.end_time,
        "station_name": ChargingOrder.station_name,
        "total_amount": ChargingOrder.total_amount,
        "electricity_fee": ChargingOrder.electricity_fee,
        "service_fee": ChargingOrder.service_fee,
        "paid_amount": ChargingOrder.paid_amount,
        "energy_kwh": ChargingOrder.energy_kwh,
        "unit_price": ChargingOrder.unit_price,
        "duration_minutes": ChargingOrder.duration_minutes,
        "start_soc": ChargingOrder.start_soc,
        "end_soc": ChargingOrder.end_soc,
        "soc_delta": ChargingOrder.soc_delta,
        # ⚠ 2026-12-02：`layout_rule` 排序已移除（字段随识别规则一起删了）
    }
    if not is_admin:
        # 按隐藏字段排序同样能泄漏顺序信息 → 前台只允许按公开字段排序
        allowed.pop("order_no", None)
        allowed.pop("station_name", None)
    column = allowed.get(sort_by, ChargingOrder.charge_date)
    order_clause = column.desc() if sort_dir == "desc" else column.asc()
    stmt = stmt.order_by(order_clause, ChargingOrder.id.desc()).offset(page.offset).limit(page.page_size)

    items = db.execute(stmt).scalars().all()
    # image_name 非空不等于源文件还在：把「有关联但文件已丢失」的 id 告诉前端，
    # 避免原图按钮亮着、一点才报 404（用户 2026-12-20 #261）。
    missing_image_ids = [
        item.id
        for item in items
        if getattr(item, "image_name", None)
        and not image_link.image_exists(db, "charge_order", item.image_name)
    ]
    # ⚠ 2026-12-14：前台只给公开字段，后台给完整字段
    if not is_admin:
        items = [privacy.public_view(item, privacy.CHARGING_PUBLIC_FIELDS) for item in items]
    return {
        "items": items,
        "meta": page.meta(total, grand_total),
        "image_missing_ids": missing_image_ids,
        "summary": {
            "total_amount": summary_row[0],
            "energy_kwh": summary_row[1],
        },
    }


@router.post(
    "",
    response_model=ChargingOrderOut,
    summary="新增充电订单（管理后台）",
    dependencies=[Depends(require_admin)],
)
def create_charging(payload: ChargingOrderCreate, db: Session = Depends(get_db)):
    order = ChargingOrder(**payload.model_dump(exclude_unset=True))
    # 前端可能只填了 start_time，补出只保留日期的 charge_date
    if order.start_time is not None and order.charge_date is None:
        order.charge_date = datetime.combine(order.start_time.date(), datetime.min.time())
    elif order.charge_date is not None and order.start_time is not None:
        order.start_time = datetime.combine(order.charge_date.date(), order.start_time.time())

    # SOC 增量：新增时也要算（用户 2026-12-03）
    #
    # 原来只有编辑接口算，新增全靠前端传 —— 但前端表单里**没有 soc_delta 输入框**
    # （它是派生值，不该让人手填）。所以手动新增的记录 soc_delta 永远是 NULL。
    # 口径与解析器/编辑接口一致：end_soc − start_soc，2 位小数。
    order.soc_delta = _derived_soc_delta(order)

    # 充电时长：新增同理（用户 2026-12-08）
    #
    # ⚠ 只在「前端没传 duration_minutes」时才推导：
    #   前端表单里**有时长输入框**（用户可以手填原文上的值），
    #   那个值比按起止时间算的更权威 —— 不能覆盖掉。
    if order.duration_minutes is None:
        derived_dur = derive_duration_minutes(order.start_time, order.end_time)
        if derived_dur is not None:
            order.duration_minutes = derived_dur

    db.add(order)
    db.flush()   # 先落库，重算时汇总才包含这条

    # 明细变了 → 该月的月报派生字段必须跟着变（用户 2026-11-22）
    monthly_recalc.recalc_for_date(db, order.charge_date, commit=False)

    db.commit()
    db.refresh(order)
    audit_log.log_record_created(
        "充电订单", order.id, source="手动新增",
        when=order.charge_date, amount=order.total_amount,
        energy_kwh=order.energy_kwh,
    )
    return order


@router.get("/{order_id}", summary="充电订单详情")
def get_charging(
    order_id: int,
    db: Session = Depends(get_db),
    # ⚠ 2026-12-14（用户）：隐私过滤（同列表接口）
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
):
    order = db.get(ChargingOrder, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="充电订单不存在")
    if not privacy.is_admin_request(x_admin_token):
        return privacy.public_view(order, privacy.CHARGING_PUBLIC_FIELDS)
    return order


@router.get("/{order_id}/ocr-text", summary="该订单的 OCR 原文（编辑页展示用）", dependencies=[Depends(require_admin)])
def get_charging_ocr_text(order_id: int, db: Session = Depends(get_db)):
    """返回这张订单入库时落下的 OCR 原文，供编辑弹窗左栏对照。

    ⚠ 2026-12-01（用户）：「充电订单详情 弹窗 原始数据（ocr_data） 显示空白」

    根因不是数据缺失，而是：
      ① 后端**没有**这个接口（只有月报有）
      ② 前端 `showOcrText` 被写死成 `kind === "monthly"`
      ③ `charging_ingest._fields_to_order` 没把原文带出来 → ocr_data 一直为 NULL

    数据来源唯一：`charging_orders.ocr_data`（入库快照）。
    不回退读 `ocr_text_cache` —— 那是可清理的中间产物。

    `evidence_lines` 给前端做「悬停字段行 → 高亮原文行」用（用户 2026-12-01）。
    """
    from ..services.ocr_text import evidence_lines, ocr_text_payload

    payload = ocr_text_payload(db, "charge_order", order_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="充电订单不存在")
    payload["evidence_lines"] = evidence_lines(db, "charge_order", order_id)
    return payload


@router.patch(
    "/{order_id}",
    response_model=ChargingOrderOut,
    summary="编辑充电订单（管理后台）",
    dependencies=[Depends(require_admin)],
)
def update_charging(order_id: int, payload: ChargingOrderUpdate, db: Session = Depends(get_db)):
    order = db.get(ChargingOrder, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="充电订单不存在")

    # 记下改动前的日期：如果日期被改到别的月，旧月份也要重算
    old_date = order.charge_date

    changes = payload.model_dump(exclude_unset=True)
    # 单价不允许前端直接改：它由「实付 ÷ 电量」派生。
    # 用户 2026-11-14：「修改 paid_amount 点确定后同步更新单价（unit_price），
    # paid_amount 除以 energy_kwh。这一点在编辑加油记录已经实现。」
    changes.pop("unit_price", None)
    for field, value in changes.items():
        setattr(order, field, value)

    # charge_date 与 start_time 保持一致：只改其中一个时自动对齐日期部分
    if "start_time" in changes and "charge_date" not in changes and order.start_time:
        order.charge_date = datetime.combine(order.start_time.date(), datetime.min.time())
    if "charge_date" in changes and "start_time" not in changes and order.charge_date and order.start_time:
        order.start_time = datetime.combine(order.charge_date.date(), order.start_time.time())

    # 单价重算：paid_amount 优先，缺失时回落到 total_amount（口径见 _derived_unit_price）
    order.unit_price = _derived_unit_price(order)

    # SOC 增量重算（用户 2026-12-03）：
    #   「编辑充电订单 开始 SOC（start_soc） 结束 SOC（end_soc） 后
    #     没有自动重算 SOC 增量（soc_delta）」
    #
    # 原来只有 `unit_price` 会被重算，`soc_delta` 完全没处理 ——
    # 改完 start_soc / end_soc 后 soc_delta 还是旧值，界面上三个数自相矛盾。
    #
    # 口径与解析器一致（`generic_charging_parser` 第 1752 行）：
    #   `soc_delta = end_soc - start_soc`
    #
    # ⚠ 两个都为 None 时保持 None（不编造 0）：
    #   数据缺失就是缺失，写 0 会让人误以为「确实是 0 增量」。
    #   只有一个有值时也算不出来 → None。
    order.soc_delta = _derived_soc_delta(order)

    # 充电时长重算（用户 2026-12-08）：
    #   「编辑充电记录 #7 订单编辑页面也不会自己计算充电时长。」
    #
    # 起止时间任一被改，就按时长 = end − start 重算。
    #
    # ⚠ 只在「起止时间被改动」时重算，不无条件覆盖：
    #   有些记录是从截图里**直接读到**「充电时长：56分钟」的，
    #   那个值是原文事实；起止时间只是刻度的近似（截图可能只精确到分）。
    #   用户只改别的字段（如备注）时，不该把原文里更准确的值算没了。
    #
    # ⚠⚠ 算不出来时**保留原值**，不能写 None：
    #   `duration_minutes` 是 NOT NULL 列（核心四字段之一），
    #   写 None 会直接 IntegrityError → 接口 500。
    #   实测场景：用户把起止时间都清空 → derive 返回 None → 插库报错。
    if "start_time" in changes or "end_time" in changes:
        derived_dur = derive_duration_minutes(order.start_time, order.end_time)
        if derived_dur is not None:
            order.duration_minutes = derived_dur
        # derived_dur is None → 保持原值（不清空）。

    order.updated_at = now_local()
    db.flush()

    # 明细变了 → 重算月报派生字段。
    # ⚠ 日期可能被改到别的月，所以「改之前」和「改之后」两个月份都要重算。
    monthly_recalc.recalc_for_date(db, old_date, commit=False)
    monthly_recalc.recalc_for_date(db, order.charge_date, commit=False)

    db.commit()
    db.refresh(order)
    audit_log.log_record_updated("充电订单", order.id, fields=changes.keys())
    return order


@router.delete(
    "/{order_id}",
    summary="删除充电订单（管理后台）",
    dependencies=[Depends(require_admin)],
)
def delete_charging(order_id: int, db: Session = Depends(get_db)):
    order = db.get(ChargingOrder, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="充电订单不存在")
    # 删除前先记下日期，删完要重算那个月
    deleted_date = order.charge_date
    deleted_amount = order.total_amount
    deleted_energy_kwh = order.energy_kwh

    db.delete(order)
    # 关联通知保留，并标注为已处理，避免同一问题一直挂着
    resolved = notify.mark_resolved_for_record(
        db, "charging_order", order_id, "关联的充电订单已被删除，通知自动归档。"
    )
    db.flush()
    # 明细少了 → 该月月报派生字段要重算（用户 2026-11-22）
    monthly_recalc.recalc_for_date(db, deleted_date, commit=False)

    db.commit()
    audit_log.log_record_deleted(
        "充电订单", order_id, when=deleted_date, amount=deleted_amount,
        energy_kwh=deleted_energy_kwh,
    )
    return {"deleted": order_id, "archived_notifications": resolved}

# ---- 图片关联（用户 2026-11-22）----
# 编辑页打开时自动显示图片、支持更换图片。
from .image_routes import make_image_routes as _make_image_routes
_make_image_routes(
    router,
    biz="charge_order",
    id_param="record_id",
    id_field="id",
    model=ChargingOrder,
)

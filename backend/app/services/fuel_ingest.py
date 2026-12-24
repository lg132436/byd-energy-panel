"""加油记录入库：把一张加油机照片的 OCR 结果安全写入 `fuel_orders`。

规则（F-06 / F-07 / F-08，口径全部经用户确认，权威出处就是下面的清单）
--------------------------------------------------------
* **F-06 只写 4 个字段**：`amount` / `volume_liters` / `fuel_grade` / `fuel_date`。
  `paid_amount` **恒为 NULL**（加油机不会显示优惠后的实付，绝不推算）；
  `unit_price` 不取机显牌价，按 M-08 由 `services.fuel_pricing` 反算。
* **F-07 时间取值**：EXIF `DateTimeOriginal` 优先，没有才退回文件名
  `IMG_/VID_YYYYMMDD_HHMMSS`；两条路都取不到 → **不入库**、发通知，交人工。
  绝不退回文件修改时间或当前时间。
* **F-08 闸门**：三行数字都要读到；`金额 ≈ 单价 × 油量`
  容差 `0.005 × 油量 + 0.02`；标号读到必须在 {92,95,98}，读不到可留 NULL。
* **F-08 ⑤ 判重**：必须带照片时间，且**不能信任库内时间**
  （历史 19 条里有 5 条 `fuel_date` 是 `00:00:00` 占位，还有 2 条库时间反而晚于拍照）。
  候选 = 同一天 + 金额相等 + 升数差 < 0.005；
  命中后若库内时间是占位或与照片差 > 3 小时，按 F-08 回填照片时间。

与充电订单一样，本模块**只负责**「一条已解析的记录 → 写库 / 拒写 + 发通知」，
不做 OCR、不做文件读取。
"""

from __future__ import annotations

import logging

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import FuelOrder, ImageRecord
from ..services import audit_log, fuel_parser, monthly_recalc, notify, ocr_cache
from ..services.fuel_pricing import derive_unit_price
from ..services.timeutil import now_local

#: 入库结局
WRITTEN = "written"                    # 已写入正式表
ALREADY_DONE = "already_done"          # 幂等：这张图之前已入过库
DUPLICATE = "duplicate"                # 命中已有记录（按 F-08 ⑤ 判定为同一次加油）
REJECTED_PARSE = "rejected_parse"      # 没有 OCR 文本 / 解析不出
REJECTED_FIELDS = "rejected_fields"    # 三行数字没读全，或自校验不通过
REJECTED_TIME = "rejected_time"        # 照片时间无法确定（F-07 ③）
NEEDS_REVIEW = "needs_review"          # 多条候选无法区分，转人工
ERROR = "error"                        # 异常

TASK_TYPE = "ocr_ingest_fuel"
BUSINESS_TYPE = "fuel_order"

#: 判重时「同日」的窗口（照片日期当天）
SAME_DAY_AMOUNT_TOLERANCE = 0.005      # 升数差阈值（F-08 ⑤）
BACKFILL_TIME_THRESHOLD = timedelta(hours=3)   # 库内时间与照片差超过它 → 回填


@dataclass
class FuelIngestResult:
    """一次加油入库尝试的完整结果。"""

    status: str
    image_id: int
    record_id: int | None = None
    message: str = ""
    fields: dict = field(default_factory=dict)
    notification_id: int | None = None
    warnings: list[str] = field(default_factory=list)
    time_backfilled: bool = False

    @property
    def ok(self) -> bool:
        return self.status in (WRITTEN, ALREADY_DONE, DUPLICATE)

    def as_dict(self) -> dict:
        return {
            "status": self.status,
            "ok": self.ok,
            "image_id": self.image_id,
            "record_id": self.record_id,
            "message": self.message,
            "fields": self.fields,
            "notification_id": self.notification_id,
            "warnings": self.warnings,
            "time_backfilled": self.time_backfilled,
        }


# ---------------------------------------------------------------------------
# 内部工具
# ---------------------------------------------------------------------------


def latest_ocr_text(db: Session, image_id: int) -> str | None:
    """取这张图的 OCR 全文。

    2026-11-22：改读 `ocr_text_cache`（键是文件名），不再读 `ocr_results`。
    """
    record = db.get(ImageRecord, image_id)
    if record is None:
        return None
    return ocr_cache.get_text(db, record.file_name)


def latest_ocr_lines(db: Session, image_id: int) -> list[dict]:
    """取最近一次 OCR 的行（带坐标），供解析器做锚点定位。

    2026-11-22：改读 `ocr_text_cache.parsed_json`。
    """
    record = db.get(ImageRecord, image_id)
    if record is None:
        return []
    return ocr_cache.get_lines(db, record.file_name)



def already_ingested(db: Session, image_id: int) -> int | None:
    """这张图已入库则返回加油记录 id，否则 None。

    **2026-11-22 改造**：不再依赖 `processing_tasks`，改查 `fuel_orders.image_hash`。
    用户原话：「订单表已有哈希」——哈希就是天然的业务记录指针。
    """
    if not image_id:
        return None
    img = db.get(ImageRecord, image_id)
    if img is None or not img.file_hash:
        return None

    return db.execute(
        select(FuelOrder.id)
        .where(FuelOrder.image_hash == img.file_hash)
        .order_by(FuelOrder.id.desc())
        .limit(1)
    ).scalar_one_or_none()


def _mark_task(
    db: Session,
    image_id: int,
    status: str,
    *,
    business_id: int | None = None,
    error: str | None = None,
) -> None:
    """记录处理状态（用户 2026-11-22：只写 image_records.status）。

    不再写 `processing_tasks`（那张表要移除）。
    `business_id` 参数保留是为了兼容调用方签名，
    实际上「入到哪条记录」现在由 `fuel_orders.image_hash` 表达。
    """
    if error:
        logger.info("图片 #%s 处理状态 %s：%s", image_id, status, error)
    _sync_image_status(db, image_id, status)


def _sync_image_status(db: Session, image_id: int | None, task_status: str) -> None:
    """把任务状态同步到 `image_records.status`（用户 2026-11-22）。"""
    if not image_id:
        return
    img = db.get(ImageRecord, image_id)
    if img is None:
        return
    if task_status == "done":
        img.status = "ingested"
    elif task_status == "pending_review":
        img.status = "pending_review"
    elif task_status in ("failed", "skipped"):
        if img.status != "ingested":
            img.status = "failed"


def _notify(
    db: Session,
    *,
    category: str,
    severity: str,
    title: str,
    message: str,
    source_id: int | None,
    status: str | None = None,
) -> int | None:
    """写一条通知（不提交，由调用方统一 commit）。失败不影响主流程。

    Args:
        status: 指定通知状态。默认 `pending`（等待人工处理）；
                传 `ignored` 表示"只留痕、不需要处理"
                （例：这张图此前已入库，本次跳过）。
    """
    try:
        row = notify.create(
            db,
            category=category,
            severity=severity,
            title=title,
            message=message,
            source_type="image_record",
            source_id=source_id,
            status=status,
        )
        db.flush()
        return getattr(row, "id", None)
    except Exception:  # noqa: BLE001
        return None


def _photo_datetime(db: Session, record: ImageRecord) -> tuple[datetime | None, str]:
    """按 F-07 取照片时间：EXIF → 文件名，都没有就 (None, "none")。"""
    from .. import config
    from .image_dates import infer_photo_datetime
    from .image_store import resolve_image_path

    if isinstance(record.captured_at, datetime):
        return record.captured_at, "captured_at"

    path = resolve_image_path(record, config.DATA_DIR)
    return infer_photo_datetime(file_path=path, file_name=record.file_name)


def find_duplicate(
    db: Session,
    photo_dt: datetime,
    amount: float,
    volume: float,
) -> list[FuelOrder]:
    """按 F-08 ⑤ 第 1 步取判重候选：**同一天 + 金额相等 + 升数差 < 0.005**。

    用「同一天」是安全的：候选集还要再过第 2 步，
    而「一天多次同金额加油」的升数必然不同，会被升数条件分开。
    """
    day_start = photo_dt.replace(hour=0, minute=0, second=0, microsecond=0)
    day_end = day_start + timedelta(days=1)

    rows = db.execute(
        select(FuelOrder).where(
            FuelOrder.fuel_date.is_not(None),
            FuelOrder.fuel_date >= day_start,
            FuelOrder.fuel_date < day_end,
        )
    ).scalars().all()

    candidates: list[FuelOrder] = []
    for row in rows:
        if row.amount is None:
            continue
        if abs(float(row.amount) - float(amount)) > 1e-6:
            continue
        if row.volume_liters is None:
            continue
        if abs(float(row.volume_liters) - float(volume)) >= SAME_DAY_AMOUNT_TOLERANCE:
            continue
        candidates.append(row)
    return candidates


def _decide_duplicate(
    db: Session, candidates: list[FuelOrder], photo_dt: datetime
) -> tuple[FuelOrder | None, bool]:
    """F-08 ⑤ 第 2 步：在候选集里判定。

    Returns:
        (命中记录, 是否需要人工)。两条都为 None/False 表示「判定为止、交人工」。
    """
    if len(candidates) == 1:
        return candidates[0], False
    # 多条候选：只在其都还没有实付时，用「库时间与照片最接近」来定；
    # 一旦已有实付金额，金额/升数也可能撞车（比如同日两次同价加油），交人工。
    if all(row.paid_amount is None for row in candidates):
        return min(
            candidates,
            key=lambda row: abs(
                (row.fuel_date or photo_dt) - photo_dt
            ),
        ), False
    return None, True


def _should_backfill_time(existing: FuelOrder, photo_dt: datetime) -> bool:
    """F-08 命中后是否要按照片时间回填 `fuel_date`。

    两种情况要回填：
      1. 库内是 `00:00:00` 占位（历史里 5 条都是这种"只有日期"的人工近似值）；
      2. 库内时间与照片时间相差超过 3 小时（实测 id=18 差 8.8 小时）。
    """
    current = existing.fuel_date
    if current is None:
        return True
    if (current.hour, current.minute, current.second) == (0, 0, 0):
        return True
    return abs(current - photo_dt) > BACKFILL_TIME_THRESHOLD


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def ingest_image(db: Session, image_id: int) -> FuelIngestResult:
    """把一张加油机照片的 OCR 结果入库为加油记录。

    流程：
        1. 幂等检查（这张图之前入过库就返回已有记录）
        2. 取 OCR 行 → 解析成四字段
        3. 闸门校验（三行齐全 / 位数 / 金额自校验）→ 不过则通知 + 拒绝
        4. 照片时间（EXIF → 文件名）→ 取不到则通知 + 拒绝
        5. 判重 → 命中则关联已有记录（必要时回填时间），不重复写入
        6. 写 fuel_orders + processing_tasks（同一事务）
    """
    record = db.get(ImageRecord, image_id)
    if record is None:
        return FuelIngestResult(status=ERROR, image_id=image_id, message="图片记录不存在")

    # 1) 幂等
    #
    # ⚠ 命中「之前已入库」也要**发一条通知**（用户 2026-11-19）：
    #   用户原话：「不能因为哈希相同就跳过 完全让用户什么都不知道」。
    #
    #   场景：他把一张已入库照片的**文件名改错**（`1IMG_...`）后重跑，
    #   系统因为"内容哈希相同"认出这张图曾入库，直接静默跳过 ——
    #   结果他在「OCR 异常管理」里什么都看不到，等于操作没有反馈。
    #
    #   现在的处理：仍然不重复写库（幂等必须保住），
    #   但写一条 `ignored` 状态的通知留痕，让他能在「全部」视图里查到
    #   "这张图为什么没进来"。
    #
    #   为什么用 `ignored` 而不是 `pending`：
    #     这**不是**需要人工处理的问题（数据已经在库里了），
    #     放在待处理列表会变成噪音，用户还得一条条点掉。
    #     但完全不留痕又违反"必须让用户知道"的要求 ——
    #     所以归档态留痕是最合适的折中。
    # 2026-11-22：幂等改用 `fuel_orders.image_hash` 判重（不再读 processing_tasks）。
    # 原来读任务表的 business_id，但 `_mark_task` 已经不写任务表了，
    # 继续读那边会让幂等整体失效 —— 同一张图会被判成"判重命中"而返回
    # `duplicate` 而不是 `already_done`（被测试抓到）。
    _record = db.get(ImageRecord, image_id)
    _done_order = None
    if _record is not None and _record.file_hash:
        _done_order = db.execute(
            select(FuelOrder)
            .where(FuelOrder.image_hash == _record.file_hash)
            .order_by(FuelOrder.id.desc())
            .limit(1)
        ).scalars().first()
    if _done_order is not None:
        order = _done_order
        nid = _notify(
            db,
            category=notify.CATEGORY_FUEL_INGEST_FAILED,
            severity="info",
            title="加油机照片未重复入库（该图此前已入过库）",
            message=(
                f"这张照片之前已入库为加油记录 #{order.id}"
                f"（{order.fuel_date:%Y-%m-%d %H:%M} · {order.amount} 元 · "
                f"{order.volume_liters} 升），本次未重复写入。\n"
                f"如果你刚修改过文件名想纠正某个字段，请注意："
                f"**改文件名不会改变已入库记录**，请直接到「加油记录」页面修改那条记录。"
            ),
            source_id=image_id,
            status=notify.STATUS_IGNORED,
        )
        db.commit()
        return FuelIngestResult(
                status=ALREADY_DONE,
                image_id=image_id,
                record_id=order.id,
                message=(
                    f"这张图之前已入库（加油记录 #{order.id}），未重复写入。"
                    f"（已在「OCR 异常管理 → 全部」留痕 #%s）" % nid
                ),
        )

    # 2) 解析
    lines = latest_ocr_lines(db, image_id)
    text = latest_ocr_text(db, image_id)
    if not lines:
        message = "没有 OCR 结果，请先执行识别。"
        nid = _notify(
        db, category=notify.CATEGORY_OCR_PARSE_FAILED, severity="error",
        title="加油机照片识别失败", message=message, source_id=image_id,
        )
        _mark_task(db, image_id, "failed", error=message)
        db.commit()
        return FuelIngestResult(
            status=REJECTED_PARSE, image_id=image_id,
            message=message, notification_id=nid,
        )

    parsed = fuel_parser.parse_fuel_photo(lines)
    parsed.raw_text = text or parsed.raw_text

    # 3) 闸门（F-08 ①②③）
    if not parsed.ready:
        reasons = list(parsed.missing)
        detail = "；".join(
            [f"未读到：{'、'.join(parsed.missing)}"] if parsed.missing else []
            + list(parsed.warnings)
        )
        message = (
            f"加油机照片未能可靠读出「金额 / 油量 / 单价」三项数字，"
            f"按规则（宁可人工核对，绝不写错）未自动入库。{detail}"
        )
        nid = _notify(
        db, category=notify.CATEGORY_FUEL_INGEST_FAILED, severity="error",
        title="加油记录入库失败", message=message, source_id=image_id,
        )
        _mark_task(
            db, image_id, "failed",
            error=f"字段不全或不一致：{'、'.join(reasons) or detail}",
        )
        db.commit()
        return FuelIngestResult(
            status=REJECTED_FIELDS, image_id=image_id,
            message=message, notification_id=nid,
            warnings=list(parsed.warnings),
            fields=parsed.as_dict(),
        )

    # 4) 照片时间（F-07）
    photo_dt, time_source = _photo_datetime(db, record)
    if photo_dt is None:
        message = (
            "这张加油机照片取不到拍摄时间（EXIF 与文件名都没有可用的日期），"
            "按规则不得用文件修改时间或当前时间代替，未入库。"
            "请在「OCR 异常管理」里手工填写加油时间后确认入库。"
        )
        nid = _notify(
        db, category=notify.CATEGORY_FUEL_TIME_MISSING, severity="warning",
        title="加油记录缺拍摄时间，未入库", message=message, source_id=image_id,
        )
        _mark_task(db, image_id, "failed", error="照片时间无法确定")
        db.commit()
        return FuelIngestResult(
            status=REJECTED_TIME, image_id=image_id,
            message=message, notification_id=nid, fields=parsed.as_dict(),
        )
    parsed.fuel_date = photo_dt

    # 5) 判重（F-08 ⑤）
    candidates = find_duplicate(db, photo_dt, parsed.amount, parsed.volume_liters)
    if candidates:
        hit, ambiguous = _decide_duplicate(db, candidates, photo_dt)
        if hit is None:
            message = (
                f"发现 {len(candidates)} 条同一天、同金额、同升数的加油记录且其中已有实付金额，"
                f"无法自动区分是否为同一次加油，未入库，请人工确认。"
            )
            nid = _notify(
            db, category=notify.CATEGORY_FUEL_DUPLICATE, severity="warning",
            title="加油记录疑似重复，未入库", message=message, source_id=image_id,
            )
            _mark_task(db, image_id, "pending_review", error="多条候选，无法区分")
            db.commit()
            return FuelIngestResult(
                status=NEEDS_REVIEW, image_id=image_id,
                message=message, notification_id=nid, fields=parsed.as_dict(),
            )

        backfilled = False
        if _should_backfill_time(hit, photo_dt):
            hit.fuel_date = photo_dt
            hit.updated_at = now_local()
            backfilled = True
        _mark_task(db, image_id, "done", business_id=hit.id, error="判重命中已有记录")
        record.status = "ingested"
        message = f"该照片对应已有的加油记录 #{hit.id}，未重复入库。"
        if backfilled:
            message += "已按照片时间校正该记录的加油时间（原为近似值）。"

        # 判重命中也要留一条通知（用户 2026-11-19）：
        #   「不能因为哈希相同就跳过 完全让用户什么都不知道」
        #
        # 这是"疑似重复"的场景之一：系统认定照片与已有记录 #N 是同一次加油，
        # 所以没有新建。但用户需要知道**它被匹配到哪一条**，
        # 尤其在他刚改名想修正时间的时候 —— 否则他会以为操作没生效。
        #
        # 状态用 `resolved`（不是 pending）：
        #   这条不需要人工处理（数据已在库里、时间可能已被校正），
        #   放待处理列表是噪音。但必须能在「全部」视图里查到。
        note_status = notify.STATUS_RESOLVED
        _notify(
            db,
            category=notify.CATEGORY_FUEL_DUPLICATE,
            severity="info",
            title="加油机照片疑似重复（已匹配到已有记录）",
            message=(
                f"这张照片与已有的加油记录 #{hit.id} 匹配"
                f"（{hit.fuel_date:%Y-%m-%d %H:%M} · {hit.amount} 元 · "
                f"{hit.volume_liters} 升），系统判定为同一次加油，未重复入库。"
                + ("已按照片时间校正该记录的加油时间。" if backfilled else "")
                + " 如果实际是另一次加油，请到「加油记录」页面手工新增。"
            ),
            source_id=image_id,
            status=note_status,
        )
        db.commit()
        if backfilled:
            audit_log.log_record_updated(
                "加油记录", hit.id, detail="识别入库时回填照片时间",
            )
        return FuelIngestResult(
            status=DUPLICATE, image_id=image_id, record_id=hit.id,
            message=message, time_backfilled=backfilled, fields=parsed.as_dict(),
        )

    # 6) 写库
    try:
        order = FuelOrder(
            fuel_date=photo_dt,
            fuel_grade=parsed.fuel_grade,
            amount=parsed.amount,
            # F-06：实付一律 NULL，等人工在后台填写（禁止由机显金额推算）
            paid_amount=None,
            volume_liters=parsed.volume_liters,
            # M-08：单价由「实付优先，否则金额」÷ 升数反算，不取机显牌价
            unit_price=derive_unit_price(None, parsed.amount, parsed.volume_liters),
            # M-01：机器不改写备注；新记录备注留空
            note=None,
            ocr_data=(parsed.raw_text or "")[:4000] or None,
            # 用户 2026-11-22：图片信息写进业务表
            image_name=(record.file_name if record else None),
            image_hash=(record.file_hash if record else None),
        )
        db.add(order)
        db.flush()

        _mark_task(db, image_id, "done", business_id=order.id)
        record.status = "ingested"
        # 自动入库也要重算月报（用户 2026-11-22）
        monthly_recalc.recalc_for_date(db, order.fuel_date, commit=False)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        return FuelIngestResult(
            status=ERROR, image_id=image_id,
            message=f"写入失败已回滚：{exc}", fields=parsed.as_dict(),
        )

    audit_log.log_record_created(
        "加油记录", order.id, source="识别入库",
        when=order.fuel_date, amount=order.amount,
    )
    return FuelIngestResult(
        status=WRITTEN,
        image_id=image_id,
        record_id=order.id,
        message=(
            f"入库成功，加油记录 #{order.id}（时间来源：{time_source}）。"
            f"实付金额留空，请在「加油数据管理」里按实际支付填写。"
        ),
        fields=parsed.as_dict(),
        warnings=list(parsed.warnings),
    )


def pending_count(db: Session) -> int:
    """统计还有多少已识别但未入库的加油图片（给状态接口用）。"""
    return db.execute(
        select(func.count(ImageRecord.id)).where(
            ImageRecord.image_type == "fuel",
            ImageRecord.status.in_(("ocr_done", "classified")),
        )
    ).scalar_one()


__all__ = [
    "WRITTEN",
    "ALREADY_DONE",
    "DUPLICATE",
    "REJECTED_PARSE",
    "REJECTED_FIELDS",
    "REJECTED_TIME",
    "NEEDS_REVIEW",
    "ERROR",
    "FuelIngestResult",
    "already_ingested",
    "find_duplicate",
    "ingest_image",
    "latest_ocr_lines",
    "latest_ocr_text",
    "pending_count",
]


logger = logging.getLogger("byd-energy-panel.fuel_ingest")

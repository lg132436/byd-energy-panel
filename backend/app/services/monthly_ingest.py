"""APP 月报入库：把 OCR 解析结果安全写入 `monthly_reports`。

依据
----
* 任务书第六章（APP 月度统计解析器）
* 任务书 6.6（月份重复检测）：同一个年月已有正式月报时，
  **不自动覆盖、不自动合并**，对比差异并通知人工处理。
* 任务书 8.1（禁止猜测）：年月识别不到就不入库，绝不按文件名/当前时间推断。
* 用户 2026-11-15：三项费用差额超 0.5 要发通知（只提示不修正）。

职责边界
--------
只做「一张已识别的月报图片 → 写库 / 拒写 + 发通知」，不做 OCR、不做分类。

**只写截图能提供的字段**

APP 截图能给出的：年月、总里程、HEV里程、驾驶时长、总耗电、总耗油、
APP总费用/电费/燃油费、最长行驶里程。

APP 截图**给不出**的（属于账本口径，由充电/加油明细汇总而来）：
avg_electric_consumption、charging_energy_kwh、sentinel_energy_kwh、
charging_amount、avg_fuel_consumption、fuel_amount、total_energy_cost。

后者一律留 NULL —— 不代替账本计算，避免擅自改变统计口径
（任务书 1.2 第 3 条 + 开发行为约束「不擅自改变统计口径」）。

幂等
----
同一 `image_id` 重复调用：已有 `processing_tasks` 记录且 business_id 指向
已存在的月报 → 直接返回，不重复插入。
"""

from __future__ import annotations

import logging

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ImageRecord, MonthlyReport
from ..services import audit_log, monthly_recalc, notify, ocr_cache
from ..services import monthly_parser
from ..services.timeutil import now_local

# ---------------------------------------------------------------------------
# 结局常量
# ---------------------------------------------------------------------------

WRITTEN = "written"                     # 已写入正式表
ALREADY_DONE = "already_done"           # 幂等：之前已入过库
REJECTED_MONTH = "rejected_month"       # 年月未识别，无法定位月份
REJECTED_EXISTS = "rejected_exists"     # 同一年月已有月报，按 6.6 不覆盖
REJECTED_PARSE = "rejected_parse"       # 无 OCR 文本
ERROR = "error"                         # 异常

#: 月报里**由截图提供**的字段（OCR 可以写）
#
# ⚠ 2026-11-27（用户）：
#   「avg_electric_consumption、avg_fuel_consumption 这两个不用覆盖，
#     因为是 OCR 来的数据，不会随明细变化。
#     ev_mileage、avg_electric_consumption 都只需要解析器算一次就够了」
#
# 所以这两个百公里指标挪到这里：它们只由截图上的数字算出来
# （行驶耗电÷EV里程、耗油÷HEV里程），和充电/加油明细无关，
# 入库时写一次即可，之后不再被 `monthly_recalc` 覆盖。
SCREENSHOT_FIELDS: tuple[str, ...] = (
    "driving_mileage",
    "hev_mileage",
    "ev_mileage",
    "driving_duration_hours",
    "driving_energy_kwh",
    "fuel_consumption_l",
    # 由截图数字算出（解析器算一次，不随明细变化）
    "avg_electric_consumption",
    "avg_fuel_consumption",
    "app_reference_cost",
    "app_electricity_fee",
    "app_fuel_fee",
    "max_trip_km",
)

#: 月报里**属于账本口径**的字段（OCR 绝不写，由明细汇总/重算负责）
#
# ⚠ 2026-11-27：`avg_electric_consumption` / `avg_fuel_consumption`
#   已移出本表（它们不是账本口径，是截图算出来的），见上方说明。
LEDGER_FIELDS: tuple[str, ...] = (
    "charging_energy_kwh",
    "sentinel_energy_kwh",
    "charging_amount",
    "fuel_amount",
    "total_energy_cost",
)


@dataclass
class MonthlyIngestResult:
    """一次月报入库尝试的完整结果。"""

    status: str
    image_id: int
    record_id: int | None = None
    year: int | None = None
    month: int | None = None
    message: str = ""
    fields: dict = field(default_factory=dict)
    fee_check: dict = field(default_factory=dict)
    notification_ids: list[int] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status in (WRITTEN, ALREADY_DONE)

    def as_dict(self) -> dict:
        return {
            "status": self.status,
            "ok": self.ok,
            "image_id": self.image_id,
            "record_id": self.record_id,
            "year": self.year,
            "month": self.month,
            "message": self.message,
            "fields": self.fields,
            "fee_check": self.fee_check,
            "notification_ids": self.notification_ids,
            "warnings": self.warnings,
        }


# ---------------------------------------------------------------------------
# 内部工具
# ---------------------------------------------------------------------------



def already_ingested(db: Session, image_id: int) -> int | None:
    """这张图已入库则返回月报 id，否则 None（目录监控判重直接用它）。

    **2026-11-22 改造**：不再依赖 `processing_tasks`，
    改查 `monthly_reports.image_hash`。
    """
    if not image_id:
        return None
    img = db.get(ImageRecord, image_id)
    if img is None or not img.file_hash:
        return None

    return db.execute(
        select(MonthlyReport.id)
        .where(MonthlyReport.image_hash == img.file_hash)
        .order_by(MonthlyReport.id.desc())
        .limit(1)
    ).scalar_one_or_none()


def _latest_ocr_text(db: Session, image_id: int) -> str | None:
    """取这张图的 OCR 全文。

    2026-11-22：改读 `ocr_text_cache`（键是文件名），不再读 `ocr_results`。
    """
    record = db.get(ImageRecord, image_id)
    if record is None:
        return None
    return ocr_cache.get_text(db, record.file_name)


def _notify(db: Session, *, category: str, severity: str, title: str,
            message: str, source_id: int | None) -> int | None:
    """写一条通知（不提交，由调用方统一 commit）。失败不影响主流程。"""
    try:
        n = notify.create(
            db,
            category=category,
            severity=severity,
            title=title,
            message=message,
            source_type="image_record",
            source_id=source_id,
        )
        db.flush()
        return getattr(n, "id", None)
    except Exception:  # noqa: BLE001
        return None


def _mark_task(db: Session, image_id: int, status: str, *,
               business_id: int | None = None, error: str | None = None) -> None:
    """记录处理状态（用户 2026-11-22：只写 image_records.status）。

    不再写 `processing_tasks`（那张表要移除）。
    `business_id` 参数保留是为了兼容调用方签名，
    实际上「入到哪条记录」现在由 `monthly_reports.image_hash` 表达。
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


def _month_label(year: int | None, month: int | None) -> str:
    if year and month:
        return f"{year}-{month:02d}"
    return "（年月未识别）"


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def ingest_monthly_image(db: Session, image_id: int) -> MonthlyIngestResult:
    """把一张已识别的月报截图入库为月综合统计。

    流程：
        1. 幂等检查
        2. 取 OCR 文本
        3. 解析
        4. 年月校验（缺失 → 通知 + 拒绝）
        5. 同月查重（已存在 → 通知 + 拒绝，不覆盖）
        6. 费用勾稽（超阈值 → 通知，但**仍然入库**）
        7. 写 monthly_reports + processing_tasks（同一事务）
    """
    record = db.get(ImageRecord, image_id)
    if record is None:
        return MonthlyIngestResult(
            status=ERROR, image_id=image_id, message="图片记录不存在"
        )

    # 1) 幂等
    #
    # 2026-11-22：改用按月报的 image_hash 判重（不再读 processing_tasks）。
    # 原来读任务表的 business_id，但 `_mark_task` 已经不写任务表了，
    # 继续读那边会让幂等整体失效 —— 同一张图会被判成"同月已存在"而拒绝，
    # 返回 `rejected_exists` 而不是 `already_done`（被测试抓到）。
    _hash = record.file_hash
    _done_report = None
    if _hash:
        _done_report = db.execute(
            select(MonthlyReport)
            .where(MonthlyReport.image_hash == _hash)
            .order_by(MonthlyReport.id.desc())
            .limit(1)
        ).scalars().first()
    if _done_report is not None:
        rep = _done_report
        return MonthlyIngestResult(
            status=ALREADY_DONE,
            image_id=image_id,
            record_id=rep.id,
            year=rep.year,
            month=rep.month,
            message=(
                f"这张图之前已入库（月报 #{rep.id}，"
                f"{_month_label(rep.year, rep.month)}），未重复写入。"
            ),
        )

    # 2) OCR 文本
    text = _latest_ocr_text(db, image_id)
    if not text or not text.strip():
        _mark_task(db, image_id, "failed", error="没有 OCR 文本")
        db.commit()
        return MonthlyIngestResult(
            status=REJECTED_PARSE, image_id=image_id,
            message="没有 OCR 文本，请先执行识别。",
        )

    # 3) 解析
    parsed = monthly_parser.parse_monthly_report(text)

    # 4) 年月校验
    if parsed.year is None or parsed.month is None:
        msg = (
            "月报截图中未识别到「年-月」，无法确定属于哪个月份，未入库。"
            "按任务书 6.4，不得用文件名或当前时间代替，请人工确认后重新识别入库。"
        )
        nid = _notify(
            db, category=notify.CATEGORY_MONTHLY_MONTH_MISSING,
            severity="warning",
            title="月报年月未识别，未入库",
            message=msg, source_id=image_id,
        )
        _mark_task(db, image_id, "failed", error="年月未识别")
        db.commit()
        return MonthlyIngestResult(
            status=REJECTED_MONTH, image_id=image_id, message=msg,
            notification_ids=[nid] if nid else [],
            warnings=parsed.warnings,
        )

    year, month = parsed.year, parsed.month
    label = _month_label(year, month)

    # 5) 同月查重（任务书 6.6：不自动覆盖。但「自动建的空行」要补齐）
    existing = db.execute(
        select(MonthlyReport).where(
            MonthlyReport.year == year, MonthlyReport.month == month
        )
    ).scalars().first()

    # ⚠⚠ 2026-12-14（用户）：「只要充电或者加油有一条明细，
    #   就自动添加一个月报表……月报表 APP 图片上传之后再补齐其他数据。」
    #
    #   这意味着：APP 图片上传时，很可能**该月已经有一条自动建的月报**（只有明细汇总、
    #   APP 字段全空）。这种情况不能当“重复月报”拒掉 —— 否则用户传了图也永远填不上里程。
    #
    #   判据：该月报的 **APP 字段全部为空** → 视为「自动建的空行」，走补齐流程；
    #   只要有任一个 APP 字段有值 → 仍按原规则拒绝（不覆盖人工或之前入库的数据）。
    #
    #   ⚠ 只看 APP 字段，不看明细汇总字段（charging_* / fuel_* / total_* / sentinel_*）——
    #     那些由 `monthly_recalc` 从明细自动算，本来就不应由截图覆盖。
    def _is_auto_created_blank(rep: MonthlyReport) -> bool:
        return all(getattr(rep, f, None) is None for f in SCREENSHOT_FIELDS)

    if existing is not None and _is_auto_created_blank(existing):
        # 补齐：把截图里的 APP 字段写入这条空行
        for f in SCREENSHOT_FIELDS:
            newv = getattr(parsed, f, None)
            if newv is not None:
                setattr(existing, f, newv)
        # ⚠ `parsed` **没有** image_name / image_hash / ocr_text（实测会 AttributeError）。
        #   原文用上游 `text`；文件名与哈希从 `ImageRecord` 取（就是传入的 image_id）。
        if text:
            existing.ocr_data = text
        _img = db.get(ImageRecord, image_id)
        if _img is not None:
            if _img.file_name:
                existing.image_name = existing.image_name or _img.file_name
            if getattr(_img, "file_hash", None):
                existing.image_hash = existing.image_hash or _img.file_hash
        existing.updated_at = now_local()
        db.flush()

        # 补齐后重算明细派生字段（哨兵耗电依赖行驶耗电，现在才有值）
        monthly_recalc.recalc_report(db, existing)
        _mark_task(db, image_id, "done", business_id=existing.id)
        db.commit()
        msg = (
            f"{label} 月报原为「自动建行」（只有明细汇总、无 APP 数据），"
            f"已补齐截图中的 APP 字段。"
        )
        return MonthlyIngestResult(
            status=WRITTEN, image_id=image_id,
            # ⚠ 必须带 record_id，否则调用方（前端 / 测试）拿不到入库的那一条
            record_id=existing.id,
            year=year, month=month,
            message=msg,
            fee_check=parsed.fee_check,
            warnings=parsed.warnings,
        )

    if existing is not None:
        diff_lines = []
        for f in SCREENSHOT_FIELDS:
            newv = getattr(parsed, f, None)
            oldv = getattr(existing, f, None)
            if newv is None:
                continue
            if oldv is None:
                diff_lines.append(f"{f}: 空 → {newv}")
            elif isinstance(newv, (int, float)) and abs(float(oldv) - float(newv)) > 0.005:
                diff_lines.append(f"{f}: {oldv} → {newv}")
        detail = "；".join(diff_lines[:6]) or "（截图上能读到的字段与原记录一致）"
        msg = (
            f"{label} 已存在月报记录（#{existing.id}），按规则**不自动覆盖**。"
            f"截图与现有值的差异：{detail}。请人工核对后决定是否修改。"
        )
        nid = _notify(
            db, category=notify.CATEGORY_MONTHLY_EXISTS,
            severity="warning",
            title=f"{label} 月报已存在，未覆盖",
            message=msg, source_id=image_id,
        )
        _mark_task(db, image_id, "pending_review",
                   business_id=existing.id, error=f"{label} 已存在")
        db.commit()
        return MonthlyIngestResult(
            status=REJECTED_EXISTS, image_id=image_id,
            year=year, month=month,
            message=msg,
            fee_check=parsed.fee_check,
            notification_ids=[nid] if nid else [],
            warnings=parsed.warnings,
        )

    # 6) 费用勾稽（超阈值只通知，不阻止入库、不改值）
    notification_ids: list[int] = []
    if parsed.needs_fee_notice:
        payload = monthly_parser.fee_mismatch_notice_payload(parsed, source_id=image_id)
        if payload:
            nid = _notify(
                db, category=payload["category"],
                severity=payload["severity"],
                title=payload["title"],
                message=payload["message"],
                source_id=image_id,
            )
            if nid:
                notification_ids.append(nid)

    # 7) 写库（只写截图能提供的字段，账本字段留 NULL）
    try:
        values: dict[str, Any] = {"year": year, "month": month}
        for f in SCREENSHOT_FIELDS:
            v = getattr(parsed, f, None)
            if v is not None:
                values[f] = v

        # 用户 2026-11-22：图片信息 + OCR 全文写进业务表
        if record is not None:
            values.setdefault("image_name", record.file_name)
            values.setdefault("image_hash", record.file_hash)

        # ⚠ 2026-11-27（用户）：**入库后要把 OCR 原文写进 `ocr_data`**。
        #
        # 用户原话：
        #   「ocr_text_cache 是 OCR 文本缓存，入库后一个写入 monthly_reports.ocr_data
        #     这里才是正式内容」
        #
        # 为什么必须落进业务表，而不是只依赖缓存：
        #   · `ocr_text_cache` 是**缓存**，它的语义是可清理、可被重扫覆盖；
        #     缓存一清，"这条月报当初是从什么文字识别出来的"就永久丢失了；
        #   · 业务记录应当自带凭证 —— 人工复核、追责、反哺 few-shot
        #     都要能在这条记录上直接读到原文，不该再去碰缓存表；
        #   · 缓存按 `file_name` 做键，同月换一张图重扫就会覆盖，
        #     而 `ocr_data` 是**这一条记录**的快照，不会被别的记录污染。
        #
        # 所以这里是「缓存 → 正式内容」的一步拷贝，两者职责不同，都要留。
        ocr_text = _latest_ocr_text(db, image_id)
        if ocr_text:
            values["ocr_data"] = ocr_text

        report = MonthlyReport(**values)
        db.add(report)
        db.flush()

        # 月报入库后立刻按当前明细补齐账本口径字段（用户 2026-11-22）
        # 截图给不出充电量/充电金额/加油金额，这些必须从明细汇总。
        monthly_recalc.recalc_report(db, report)  # 拿到 id

        _mark_task(db, image_id, "done", business_id=report.id)
        record.status = "ingested"
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        return MonthlyIngestResult(
            status=ERROR, image_id=image_id, year=year, month=month,
            message=f"写入失败已回滚：{exc}",
            warnings=parsed.warnings,
        )

    audit_log.log_record_created(
        "月报", report.id, source="识别入库",
        when=f"{report.year:04d}-{report.month:02d}",
    )
    written = {
        k: v for k, v in values.items() if k not in ("year", "month")
    }
    return MonthlyIngestResult(
        status=WRITTEN,
        image_id=image_id,
        record_id=report.id,
        year=year,
        month=month,
        message=(
            f"入库成功：{label}（月报 #{report.id}），写入 {len(written)} 个字段。"
            f"账本口径字段（充电金额/油电总费用等）未由截图写入，保持为空。"
        ),
        fields=written,
        fee_check=parsed.fee_check,
        notification_ids=notification_ids,
        warnings=parsed.warnings,
    )


__all__ = [
    "WRITTEN",
    "ALREADY_DONE",
    "REJECTED_MONTH",
    "REJECTED_EXISTS",
    "REJECTED_PARSE",
    "ERROR",
    "SCREENSHOT_FIELDS",
    "LEDGER_FIELDS",
    "MonthlyIngestResult",
    "already_ingested",
    "ingest_monthly_image",
]


logger = logging.getLogger("byd-energy-panel.monthly_ingest")

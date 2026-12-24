"""充电订单入库服务：把 OCR 解析结果安全写入 `charging_orders`。

设计依据
--------
* 任务书 9.3「入库事务」：事务、幂等、失败回滚、成功后记业务表 ID、双向追溯。
* 任务书 8.1「禁止猜测和自动修正」。
* 用户 2026-11-14：核心三字段（日期/订单总额/充电电量）必须有，缺则入库失败并通知；
  0 值算缺失；取消「入库成功但缺可选字段」的提醒。

本模块职责边界
--------------
只做「一条已解析的订单 → 写库 / 拒写 + 发通知」，**不做** OCR、不做分类。
OCR 与分类由 routers/ocr.py 的 `_recognize_and_classify` 负责。

三层防护
--------
1. **解析器选择**：按文本内容特征选 `echarge_parser` / `charging_parser`。
2. **核心字段校验**：`check_ingestable()`，不过则发 `charge_ingest_failed` 通知。
3. **业务去重**：`detect_duplicate()` 与库中已有记录比对，
   命中 confirmed/suspect 都不写正式表，转人工审核。

幂等
----
同一 `image_id` 重复调用入库：
  * 已有 `processing_tasks` 记录且 `business_id` 指向已存在的充电记录 → 直接返回该记录，不重复插入。
  * 这保证「重复点击确认入库」不会产生重复数据。
"""

from __future__ import annotations

import logging

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    ChargingOrder,
    ImageRecord,
)
from ..services import audit_log, charging_dedup, monthly_recalc, notify, ocr_cache
from ..services import charging_ingest_rules as rules
from ..services.ocr_validation import ValidationReport, validate_order
from ..services.timeutil import now_local

logger = logging.getLogger("byd-energy-panel")

# ---------------------------------------------------------------------------
# 解析器选择（2026-11-30 已随 1.0 一起移除）
# ---------------------------------------------------------------------------
#
# 这里原来有两张表：
#     PARSER_SIGNATURES = (("echarge", ("实际支付","桩编号"), parse_e_charge_order),
#                          ("shihua", ("订单总额","实付金额"), parse_charging_order))
#     RULE_PARSERS      = {"石化易电": ..., "E充电": ...}
#
# 它们是 1.0 的「内容签名 → 专用解析器」机制。
# 用户 2026-11-30：「现在把1.0相关的 界面 功能代码全部清理吧」
#
# 2.0 的解析走 `ocr_pipeline.run_pipeline()`
# （AI 优先，失败/未配置回退 `generic_charging_parser`），
# 不再需要签名匹配、也不再需要专用解析器。
#
# 专用解析器文件（charging_parser.py / echarge_parser.py / byd_parser.py）
# 暂时保留：交接文档第七章要求「先双跑观察再删代码」。
# 但它们已不在任何执行路径上 —— `test_ingest_pure_2_0.py` 守着这一点。

#: 通用解析器的名字（`parser` 字段在无后端信息时的兜底值）
GENERIC_PARSER = "generic"


def _fields_to_order(fields: dict, raw_text: str | None = None):
    """把 pipeline 的 `fields` 字典装回 `ParsedGenericOrder`。

    为什么需要这一步（2026-11-27 切换纯 2.0 流程）：
      `ocr_pipeline.run_pipeline()` 返回的是普通 dict（`result.fields`），
      但下游几百行（核心校验 / 验证 / 去重 / 写库 / 通知）全都按
      `ParsedGenericOrder` 的属性访问（`result.total_amount`）。

      `ParsedGenericOrder` 是全项目共用的返回结构（19 处引用），
      交接文档第四章明确「它不是解析规则，不能删」。

    只填 `mapped_fields()` 覆盖的 16 个字段，其余（warnings / sourced 等）
    保持默认值 —— 它们不影响入库判断。

    ⚠ 2026-12-01（用户报「今天自动入库的订单，详情里显示不出 OCR 原文」）：

        `raw_text` **必须通过这个参数传进来**。
        原来的写法是 `_build_order` 里读 `getattr(result, "raw_text", None)`，
        而 `_fields_to_order` 只填 `fields` 里有的键 —— `fields` 是业务字段字典
        （后端 `mapped_fields()` 的产物），**从来不含原文**。
        于是 `raw_text` 永远是默认空串，`ocr_data` 一律写成 NULL。

        这就是为什么**自动入库、人工审核入库都一样没有原文** ——
        不是某条记录的问题，是这条链路一直断着。

    Args:
        fields: pipeline 的 `fields`（业务字段字典）。
        raw_text: OCR 原文。入库时写入 `charging_orders.ocr_data`。
    """
    from .generic_charging_parser import ParsedGenericOrder

    out = ParsedGenericOrder()
    for name, value in (fields or {}).items():
        if hasattr(out, name):
            setattr(out, name, value)
    # 红线 M-08：paid_amount 永远不写
    out.paid_amount = None
    # OCR 原文（入库快照，详情弹窗左栏 + 「原始数据」都用它）
    out.raw_text = raw_text or ""
    return out


@dataclass
class ParseOutcome:
    """解析结果 + 用的是哪个解析器。"""

    parser: str | None
    result: Any | None
    reason: str = ""
    #: 解析器是怎么选出来的：`signature`（内容特征）/ `rule`（识别规则）/ `generic`（通用兜底）
    chosen_by: str = ""
    #: 选解析器时命中的识别规则名（仅 chosen_by="rule" 时有值）
    rule_name: str | None = None


# ---------------------------------------------------------------------------
# 入库结果
# ---------------------------------------------------------------------------

#: 入库结局
WRITTEN = "written"                 # 已写入正式表
ALREADY_DONE = "already_done"       # 幂等：之前已入过库
REJECTED_CORE = "rejected_core"     # 核心字段缺失，拒绝入库
REJECTED_DUPLICATE = "rejected_duplicate"  # 疑似重复，转人工
REJECTED_PARSE = "rejected_parse"   # 无法解析版式
#: 本地验证层未通过（2.0 新增）：疑似幻觉 / 精度违规 / 红线违反 → 转人工
REJECTED_VALIDATION = "rejected_validation"
ERROR = "error"                     # 异常


@dataclass
class IngestResult:
    """一次入库尝试的完整结果。"""

    status: str
    image_id: int
    record_id: int | None = None
    parser: str | None = None
    message: str = ""
    check: dict | None = None
    dedup: dict | None = None
    notification_id: int | None = None
    warnings: list[str] = field(default_factory=list)
    #: 解析器是怎么选出来的（signature / rule / generic）
    chosen_by: str = ""
    #: 命中的识别规则名
    rule_name: str | None = None
    #: 本地验证层的完整报告（2.0）。None 表示没跑验证或验证层异常。
    validation: dict | None = None

    @property
    def ok(self) -> bool:
        return self.status in (WRITTEN, ALREADY_DONE)

    def as_dict(self) -> dict:
        return {
            "status": self.status,
            "ok": self.ok,
            "image_id": self.image_id,
            "record_id": self.record_id,
            "parser": self.parser,
            "chosen_by": self.chosen_by,
            "rule_name": self.rule_name,
            "message": self.message,
            "check": self.check,
            "dedup": self.dedup,
            "notification_id": self.notification_id,
            "warnings": self.warnings,
            "validation": self.validation,
        }


# ---------------------------------------------------------------------------
# 幂等查询
# ---------------------------------------------------------------------------



def already_ingested(db: Session, image_id: int) -> int | None:
    """这张图已入库则返回充电记录 id，否则 None。

    公开版（不带下划线）供目录监控 / 批量接口判断「要不要再处理」。

    **2026-11-22 改造完成**：只查订单表的 `image_hash`。
    用户原话：「订单表已有哈希」——图片哈希就是天然的业务记录指针，
    比维护任务表更直接，也不会出现"任务表说入库了、订单表却没有"的不一致。

    ⚠ `processing_tasks` 已彻底移除，这里不再有旧表兜底分支。
    """
    if not image_id:
        return None
    img = db.get(ImageRecord, image_id)
    if img is None or not img.file_hash:
        return None

    return db.execute(
        select(ChargingOrder.id)
        .where(ChargingOrder.image_hash == img.file_hash)
        .order_by(ChargingOrder.id.desc())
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


def _reference_date_for(record: ImageRecord, order_no: str | None = None):
    """确定补齐年份用的参考日期。

    优先级（**用户 2026-11-17 修订**）：
        1. `image_records.captured_at`（若已由其他途径填好）
        2. **订单号解码**（用户：「年份优先看订单号有没有」）
        3. 图片 EXIF 的 DateTimeOriginal
        4. 文件名里的日期

    Args:
        record: 图片记录。
        order_no: OCR 已解析出的订单号（可为 None）。

    都没有 → (None, "none")，上层会判定「缺 charge_date」并发入库失败通知。
    **绝不用当前年份兜底**（任务书 5.4）。
    """
    from .. import config
    from .image_dates import infer_reference_date

    if record.captured_at is not None:
        return record.captured_at.date() if hasattr(record.captured_at, "date") else record.captured_at, "captured_at"

    path = None
    if record.file_path:
        candidate = config.DATA_DIR / record.file_path
        if candidate.exists():
            path = candidate

    return infer_reference_date(
        file_path=path, file_name=record.file_name, order_no=order_no
    )


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def ingest_image(
    db: Session,
    image_id: int,
    *,
    allow_duplicate: bool = False,
) -> IngestResult:
    """把一张已识别的图片入库为充电订单。

    Args:
        db: 数据库会话。
        image_id: image_records.id。
        allow_duplicate: 允许写入疑似重复记录（人工强制确认时用）。

    Returns:
        IngestResult。

    流程：
        1. 幂等检查：已入过库 → 直接返回已有记录
        2. 取 OCR 文本：没有 → 拒绝
        3. 选解析器 → 解析
        4. 业务去重 → 疑似重复则转人工（不写正式表）
           （比核心字段/验证更早，用户 2026-12-16；缺字段但与库里已有记录重复时先报重复）
        5. 核心字段校验 → 不过则写「入库失败」通知并拒绝
        5b. 本地验证 → 未通过则写「待人工修正」通知并拒绝
        6. 写 charging_orders + processing_tasks（同一事务）
    """
    record = db.get(ImageRecord, image_id)
    if record is None:
        return IngestResult(status=ERROR, image_id=image_id, message="图片记录不存在")

    # 1) 幂等
    #
    # 2026-11-22：改用订单表的 image_hash 判重（不再依赖 processing_tasks）。
    # 原来读任务表的 business_id，但那张表已移除 —— 继续读会 NameError。
    done_order_id = already_ingested(db, image_id)
    if done_order_id is not None and not allow_duplicate:
        order = db.get(ChargingOrder, done_order_id)
        if order is not None:
            return IngestResult(
                status=ALREADY_DONE,
                image_id=image_id,
                record_id=order.id,
                message=f"这张图之前已入库（充电记录 #{order.id}），未重复写入。",
            )

    # 2) OCR 文本
    text = _latest_ocr_text(db, image_id)
    if not text or not text.strip():
        _mark_task(db, image_id, "failed", error="没有 OCR 文本，请先执行识别")
        db.commit()
        return IngestResult(
            status=REJECTED_PARSE, image_id=image_id,
            message="没有 OCR 文本，请先执行识别。",
        )

    # 3) 解析 —— **2.0 流程**（2026-11-27 切换）
    #
    # 参考日期用于补齐「只有月日、没有年份」的截图（如石化易电的「11月21日」）。
    # 优先级沿用 image_dates：订单号 > EXIF > 文件名，绝不用当前年份。
    reference_date, date_source = _reference_date_for(record)

    # ⚠ 2.0 架构（交接文档第二/七章）：
    #   取消「识别规则 + 专用解析器」，改成：
    #     OCR 原文 →（有 API key 用 AI / 没有或失败用通用解析器）→ 本地验证
    #
    #   所以这里**不再调用**：
    #     · `_matched_rule_name()`  —— 不再查 ocr_layout_rules
    #     · `parse_with_rule_config()` —— 不再查 platform_parser_configs
    #     · `parse_by_content()`     —— 不再走 PARSER_SIGNATURES / RULE_PARSERS
    #
    #   这套旧机制仍留在代码里供测试与「OCR 人工测试」页对比用，
    #   但**正式入库路径不再经过它**。
    from . import ocr_pipeline

    pipeline = ocr_pipeline.run_pipeline(
        db,
        text,
        reference_date=reference_date,
        force_local=False,          # 有 API key 就走 AI
    )

    # 把 pipeline 的结论包成旧的 `ParseOutcome` 形状，
    # 让下面「核心校验 / 验证 / 去重 / 写库」那几百行一行不用改。
    parsed = ParseOutcome(
        parser=pipeline.parser_backend or GENERIC_PARSER,
        result=None,
        reason=pipeline.message if pipeline.outcome == ocr_pipeline.STATUS_FAILED else "",
        chosen_by=pipeline.parser_backend or "",
        rule_name=None,
    )
    if pipeline.outcome != ocr_pipeline.STATUS_FAILED and pipeline.fields:
        # 把字段装回 ParsedGenericOrder —— 全项目共用的返回结构，19 处引用
        #
        # ⚠ 2026-12-01：`raw_text` 必须一起传。
        #   原来只传 fields，导致 `charging_orders.ocr_data` 永远是 NULL
        #   （用户报「今天自动入库的订单详情显示不出原文」就是这个）。
        parsed.result = _fields_to_order(
            pipeline.fields, raw_text=pipeline.ocr_text
        )
        # ⚠ 2026-11-30：SOC 修正原值不在 `fields` 里（那是业务字段），
        #   要从 pipeline 单独搬过来，否则发不出「已修正」通知。
        if pipeline.soc_corrected_from is not None:
            parsed.result.soc_corrected_from = pipeline.soc_corrected_from
        # 2.0 的两段式补年份已经在 run_pipeline 内部做完，
        # 这里把它实际用到的日期来源同步过来（影响「缺日期」告警的提示文案）。
        #
        # 优先级：pipeline 说「order_no」时一定采纳 —— 那是最后一步
        # 才确定的来源（先文件名后订单号，订单号更可信）。
        if pipeline.date_source == "order_no":
            date_source = "order_no"
        elif pipeline.date_source and pipeline.date_source != "none" \
                and date_source == "none":
            date_source = pipeline.date_source
        if pipeline.fallback_reason:
            parsed.reason = f"（AI 失败已回退本地：{pipeline.fallback_reason}）"

    if parsed.result is None:
        notify_id = _notify_ingest_failed(
            db, image_id,
            missing_text="无法解析的版式",
            detail={
                "reason": pipeline.message or parsed.reason,
                "pipeline": pipeline.as_dict(),
            },
            title="充电订单入库失败",
            message=f"发现新充电订单图片，{pipeline.message or parsed.reason}入库失败。",
        )
        _mark_task(db, image_id, "failed", error=pipeline.message or parsed.reason)
        db.commit()
        return IngestResult(
            status=REJECTED_PARSE, image_id=image_id,
            message=pipeline.message or parsed.reason, notification_id=notify_id,
            validation=pipeline.validation,
        )

    result = parsed.result

    # 4) 核心字段检查所需的结论先算出来（真正拦截在去重之后，
    #    这样「字段缺失 + 与库里已有记录重复」时会优先报重复，而不是只报缺字段）。
    check = rules.check_ingestable(result)

    # 4a) 业务去重最先做（用户 2026-12-16）：
    #     OCR 异常 56/66/78/83/92 对应的订单其实库里都有，
    #     但原来先跑核心字段/验证，缺字段或验证失败时还没走到去重，
    #     于是只报了「入库失败 / 验证未通过」，没报「疑似重复」。
    #     去重只需要解析结果，先做不影响任何校验；不通过时照样转人工。
    #
    # ⚠ 两个坑（实测踩过）：
    #   a) `select(ChargingOrder).mappings()` 返回的键是实体名 `'ChargingOrder'`，
    #      不是各列名 —— 直接 dict(r) 会得到一个只有 1 个键的怪对象，
    #      去重逻辑读 order_no 全部拿到 None，永远判定「不重复」。
    #   b) 前一次 ingest 提交后 ORM 可能持有旧快照，需 expire_all 才能看到新数据。
    db.expire_all()
    existing_rows = [
        {c.key: getattr(row, c.key) for c in ChargingOrder.__table__.columns}
        for row in db.execute(select(ChargingOrder)).scalars().all()
    ]
    dedup = charging_dedup.detect_duplicate(
        result, existing_rows, id_of=lambda o: o.get("id")
    )
    if dedup.verdict in (charging_dedup.CONFIRMED, charging_dedup.SUSPECT) and not allow_duplicate:
        # 用户 2026-11-18：
        # 「异常原因 疑似重复充电订单，未入库，增加显示和哪个明细重复，
        #   支持 /admin/charging?id=* 一键跳转」
        #
        # 原来 message 只写「命中 N 条候选」，**没说是哪一条** —— 人工没法直接去核对。
        # 这里把候选的 记录 ID + 关键字段 + 命中依据写进 message（可读），
        # 同时让 OCR 异常管理的详情接口解析出 record_ids，前端做跳转链接。
        cand_desc: list[str] = []
        cand_ids: list[int] = []
        for c in dedup.candidates:
            if c.record_id is None:
                continue
            cand_ids.append(c.record_id)
            bits = [f"充电记录 #{c.record_id}"]
            right = c.right or {}
            total = right.get("total_amount")
            kwh = right.get("energy_kwh")
            day = right.get("charge_date")
            if total is not None:
                bits.append(f"{total} 元")
            if kwh is not None:
                bits.append(f"{kwh} 度")
            if day is not None:
                bits.append(str(day)[:10])
            if c.matched_fields:
                bits.append("命中：" + "、".join(c.matched_fields))
            cand_desc.append("、".join(bits[:4]) if len(bits) > 1 else bits[0])

        detail_text = (
            "；与 " + " / ".join(cand_desc) + " 重复"
            if cand_desc else ""
        )
        payload = {
            "category": "charge_duplicate",
            "severity": "warning",
            "title": "充电订单疑似重复，未入库",
            "message": (
                f"发现疑似重复记录（{dedup.verdict}），"
                f"命中 {len(dedup.candidates)} 条候选{detail_text}，"
                f"已转人工确认，未写入正式表。"
            ),
            "source_type": "image_record",
            "source_id": image_id,
            # 用户 2026-11-22：异常图把哈希/文件名/原图路径/OCR 全文一起存进通知表。
            # 这样「新图判重」可以先查通知表哈希、不用再 OCR；
            # 人工处理时也能在弹窗里直接看到原文和原图。
            **_image_snapshot(db, image_id, text),
            "detail": {**dedup.as_dict(), "candidate_record_ids": cand_ids},
        }
        notify_id = _notify_from_payload(db, payload)
        _mark_task(db, image_id, "pending_review",
                   error=f"疑似重复({dedup.verdict})")
        db.commit()
        return IngestResult(
            status=REJECTED_DUPLICATE,
            image_id=image_id,
            parser=parsed.parser,
            chosen_by=parsed.chosen_by,
            rule_name=parsed.rule_name,
            message=payload["message"],
            check=check.as_dict(),
            dedup=dedup.as_dict(),
            notification_id=notify_id,
        )

    # 4) 核心字段校验
    if not check.ready:
        payload = rules.missing_core_notice_payload(result, check, image_id=image_id, db=db)
        # 补充说明「参考日期来源」，方便人工判断该不该补年份
        detail_note = _date_source_hint(date_source)
        if detail_note and "charge_date" in check.missing_core_keys:
            payload["message"] = payload["message"].rstrip("。") + f"（{detail_note}）"
        notify_id = _notify_from_payload(db, payload)
        _mark_task(db, image_id, "failed",
                   error="缺少核心字段：" + "、".join(check.missing_core))
        db.commit()
        return IngestResult(
            status=REJECTED_CORE,
            image_id=image_id,
            parser=parsed.parser,
            chosen_by=parsed.chosen_by,
            rule_name=parsed.rule_name,
            message=payload["message"],
            check=check.as_dict(),
            notification_id=notify_id,
            warnings=_warn_list(result, date_source),
        )

    # 4b) 本地验证层（2.0 新增，交接文档 6.2）
    #
    # 职责：拦 AI / 解析器的幻觉 + 校验精度 + 业务勾稽。
    # **两条解析路径共用同一把尺子**（AI 结果和本地结果都过这一层）。
    #
    # ⚠ 红线 8.2.5：验证只**拦**不改值。
    #   勾稽不一致、站名形态这类只记 warning，不阻塞入库。
    #   只有 error 级（幻觉、精度违规、红线违反）才转人工。
    report = None
    try:
        # ⚠ 2.0：不再传 `layout_rule`（平台名）——
        #   那套「识别规则」已经不用了，验证层的第二层（平台格式）
        #   在拿不到平台名时自动跳过，只跑通用契约（第一层）。
        #   这也符合架构方向：绝不能有「必须拦住」的规则只写在第二层。
        report = validate_order(result, text)
    except Exception as exc:  # noqa: BLE001 - 验证层自身异常不该阻塞入库
        logger.warning("验证层异常，跳过验证继续入库：%s", exc)

    if report is not None and not report.passed:
        notify_id = _notify_validation_failed(db, image_id, report, result, text)
        _mark_task(db, image_id, "failed",
                   error="验证未通过：" + "、".join(sorted({i.code for i in report.errors})))
        db.commit()
        return IngestResult(
            status=REJECTED_VALIDATION,
            image_id=image_id,
            parser=parsed.parser,
            chosen_by=parsed.chosen_by,
            rule_name=parsed.rule_name,
            message=notify_validation_message(report),
            check=check.as_dict(),
            notification_id=notify_id,
            warnings=[i.message for i in report.warnings] + _warn_list(result, date_source),
            validation=report.as_dict(),
        )

    # 6) 写库（事务）
    try:
        # ⚠ 2026-12-02：`layout_rule` 字段和参数都已删除（识别规则随 1.0 清理）
        order = _build_order(result, record)
        db.add(order)
        db.flush()  # 拿到 id

        # 2026-11-22：不再写 processing_tasks（表已废弃并移除）。
        # 之前这里写一条 task 记录来标记"入库到哪条"，
        # 现在这个信息就在 order.image_hash 上，不需要第二份。
        record.status = "ingested"
        # 自动入库也要重算月报（用户 2026-11-22）
        monthly_recalc.recalc_for_date(db, order.charge_date, commit=False)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        return IngestResult(
            status=ERROR,
            image_id=image_id,
            parser=parsed.parser,
            chosen_by=parsed.chosen_by,
            rule_name=parsed.rule_name,
            message=f"写入失败已回滚：{exc}",
            check=check.as_dict(),
        )

    # 用户 2026-11-18：自动入库成功发一条「本周第 N 条 / 本月第 M 条」通知。
    #
    # ⚠ 注意与 M-26 的区别：M-26 取消的是「入库成功但缺**可选**字段」的补全提醒，
    #   那条确实不该发。这条是**入库成功本身**的流水记录，用户明确要求加。
    #
    # 先 commit 再发通知：计数要用到刚落库的 processing_tasks，
    # 且通知失败绝不能影响已经成功的入库（_notify_from_payload 内部已吞异常）。
    audit_log.log_record_created(
        "充电订单", order.id, source="识别入库",
        when=order.charge_date, amount=order.total_amount,
        energy_kwh=order.energy_kwh,
    )
    notify_id = None
    try:
        notify_id = _notify_ingest_success(db, image_id, order, result)
        if notify_id is not None:
            db.commit()
    except Exception:  # noqa: BLE001 - 通知失败不阻塞入库
        db.rollback()

    # 用户 2026-11-30：结束 SOC 被自动修正过 → 发一条留痕通知。
    #
    # 这是全项目唯一「程序主动改写识别值」的地方，必须可追溯。
    # `soc_corrected_from` 是解析器记下的原值（None = 没修正过）。
    # 通知失败不能影响已成功的入库。
    corrected_from = getattr(result, "soc_corrected_from", None)
    if corrected_from is not None:
        try:
            fix_id = _notify_soc_corrected(
                db, image_id, order, float(corrected_from)
            )
            if fix_id is not None:
                db.commit()
        except Exception:  # noqa: BLE001
            db.rollback()

    return IngestResult(
        status=WRITTEN,
        image_id=image_id,
        record_id=order.id,
        parser=parsed.parser,
        chosen_by=parsed.chosen_by,
        rule_name=parsed.rule_name,
        message=f"入库成功，充电记录 #{order.id}。",
        check=check.as_dict(),
        dedup=dedup.as_dict(),
        notification_id=notify_id,
        warnings=_warn_list(result, date_source),
        # 成功入库也带上验证报告（含 warning 级问题），
        # 便于后台一眼看出「这条通过了，但有 2 条告警」
        validation=report.as_dict() if report is not None else None,
    )


# ---------------------------------------------------------------------------
# 内部工具
# ---------------------------------------------------------------------------


# 说明（用户 2026-11-25）：这里原来有个 `_count_period_ingests()`，
# 用来算「本周第 N 条 / 本月第 M 条」写进入库成功通知的正文。
# 用户决定删掉那段流水计数（通知里更需要"哪张图入了哪条记录"），
# 函数已无调用方，一并移除，避免死代码。


def _notify_ingest_success(
    db: Session, image_id: int, order: "ChargingOrder", result: Any
) -> int | None:
    """自动入库成功通知。

    用户 2026-11-25 定稿的文案：
        * 类别（前端显示）「入库成功」（原来是「自动入库成功」）
        * 标题 `自动入库成功：<图片文件名>`
        * 正文**去掉**「检测到新订单自动入库，本周第 N 条，本月第 M 条」，
          只保留这条记录的核心数值。

    历史说明：
        2026-11-18 最初要求带「本周第 N 条 / 本月第 M 条」，
        2026-11-25 用户决定删掉那段流水计数 —— 通知里更需要的是
        "哪张图入了哪条记录"，而不是累计条数。

    ⚠ 与 M-26 的关系：M-26 取消的是「**入库成功但缺可选字段**」的补全提醒
      （`charge_field_backfill`，那个确实该取消）。本条是**入库成功本身**的
      流水记录，两者不冲突。

    严重度用 `info`（正常事件，不是异常），前台也显示。
    """
    amount = getattr(result, "total_amount", None)
    kwh = getattr(result, "energy_kwh", None)
    station = getattr(result, "station_name", None)

    bits = []
    if amount is not None:
        bits.append(f"{amount} 元")
    if kwh is not None:
        bits.append(f"{kwh} 度")
    if station:
        bits.append(station)
    detail = "，".join(bits)

    # 图片文件名（用户 2026-11-25 要求标题带文件名）
    img = db.get(ImageRecord, image_id) if image_id else None
    image_name = (img.file_name if img is not None else None) or getattr(
        order, "image_name", None
    )

    title = "自动入库成功"
    if image_name:
        title = f"自动入库成功：{image_name}"

    message = (
        f"充电记录 #{order.id}" + (f"：{detail}" if detail else "")
    )
    return _notify_from_payload(db, {
        "category": notify.CATEGORY_INGEST_SUCCESS,
        "severity": "info",
        "title": title,
        "message": message,
        "source_type": "charging_order",
        "source_id": order.id,
    })


def _notify_soc_corrected(
    db: Session, image_id: int, order: "ChargingOrder", original: float
) -> int | None:
    """结束 SOC 被自动修正时的留痕通知（用户 2026-11-30 要求）。

    用户原话：
        「再加一条如果遇到 结束充电方式 / 结束充电，SOC达到100%
          就把识别到的充电结束SOC修正为100%，同时在OCR异常管理发一条通知」

    为什么自动改值必须发通知：
      这是项目里**唯一**一处「程序主动改写识别值」的地方。
      不发通知的话，以后有人对比截图和数据库会发现「对不上」却查不到原因。

    为什么严重度用 `info` 而不是 `warning`：
      这不是异常，是**正常业务规则**——平台后台没刷新是已知现象，
      修正结果是对的。用 warning 会让「OCR 异常管理」里堆满假警报。

    类别用 `CATEGORY_SOC_CORRECTED`，列在「OCR 异常管理」下便于集中查看。
    """
    img = db.get(ImageRecord, image_id) if image_id else None
    image_name = (img.file_name if img is not None else None) or getattr(
        order, "image_name", None
    )

    title = "结束 SOC 已修正为 100%"
    if image_name:
        title = f"结束 SOC 已修正为 100%：{image_name}"

    message = (
        f"充电记录 #{order.id}：图片上的「结束充电方式」写着"
        f"「结束充电，SOC达到100%」，说明实际是充到 100% 才停；"
        f"而「充电结束SOC」显示 {original:g}%（平台后台未刷新）。"
        f"已按结束方式修正为 100%，起始 {order.start_soc:g}%。"
    )

    return _notify_from_payload(db, {
        "category": notify.CATEGORY_SOC_CORRECTED,
        "severity": "info",
        "title": title,
        "message": message,
        "source_type": "charging_order",
        "source_id": order.id,
        "image_name": image_name,
        "image_hash": getattr(order, "image_hash", None),
    })


def _date_source_hint(source: str) -> str:
    """给「缺日期」的入库失败通知补一句来源说明。"""
    return {
        "order_no": "已尝试从订单号解码年份",
        "exif": "已尝试从图片 EXIF 取年份",
        "filename": "已尝试从文件名取年份",
        "none": "订单号、图片 EXIF 与文件名中都没有日期信息，无法确定年份",
        "captured_at": "已使用图片记录的拍摄时间",
    }.get(source, "")


def _warn_list(result: Any, date_source: str) -> list[str]:
    """汇总解析告警 + 日期来源，供接口返回与排查。"""
    warnings = list(getattr(result, "warnings", []) or [])
    if date_source in ("order_no", "exif", "filename"):
        warnings.append(f"年份来源：{date_source}")
    return warnings


def _build_order(
    result: Any,
    image: ImageRecord | None = None,
) -> ChargingOrder:
    """把解析结果转换成 ORM 对象。

    Args:
        result: 解析结果对象。
        image: 关联的图片记录（可为 None）。

    ⚠ 2026-12-02：参数 `layout_rule` 已移除。
      识别规则体系随 1.0 清理后，这个值恒为 None，写进库也永远是空。
      用户要求：「识别规则（layout_rule）字段 当时清理规则功能的时候这个为什么没删？清理掉」

    ⚠ 关于 `note`（用户 2026-11-17 定稿，改动过两次）：

    * 原来把扩展字段（终端名/支付方式/车牌/辅助电源/订单状态）序列化成 JSON
      塞进 note。**已废弃** —— 用户要求「不写入，直接丢掉这些扩展字段」（方案 C）。
      理由：note 是人工备注列，混入机读 JSON 会导致界面难看、人工编辑覆盖、
      且违反「程序不得改写已有备注」的红线。
    * 现在 note **只允许**由 `charging_note` 追加两个标签：
        - `7kw`   —— 由度数+时长算出的平均功率落在 7kW 慢充窗口
        - `闪充`  —— OCR 文本里有整行「比亚迪闪充」
      且**只追加、不覆盖**，已有备注原样保留。
    """
    from . import charging_note

    note = charging_note.build_note(
        base_note=None,   # OCR 新建订单，没有历史备注
        energy_kwh=getattr(result, "energy_kwh", None),
        duration_minutes=getattr(result, "duration_minutes", None),
        raw_text=getattr(result, "raw_text", None),
    )

    return ChargingOrder(
        order_no=result.order_no,
        charge_date=result.charge_date,
        start_time=result.start_time,
        end_time=result.end_time,
        total_amount=result.total_amount,
        electricity_fee=result.electricity_fee,
        service_fee=result.service_fee,
        # ⚠ 硬性保护（用户 2026-11-14）：
        #   「paid_amount 字段不是给程序写入用的」
        # 无论解析器给出什么值，这里一律写 None，只由人工在后台编辑。
        paid_amount=None,
        energy_kwh=result.energy_kwh,
        unit_price=result.unit_price,
        duration_minutes=result.duration_minutes,
        start_soc=result.start_soc,
        end_soc=result.end_soc,
        soc_delta=result.soc_delta,
        station_name=result.station_name,
        charger_id=result.charger_id,
        note=note,
        ocr_data=(getattr(result, "raw_text", None) or "")[:4000] or None,
        # 用户 2026-11-22：图片信息写进订单表。
        # 「修正并入库」和「自动入库」走的是同一个 _build_order，
        # 所以两条路径天然一致，不用各写一份。
        image_name=(image.file_name if image is not None else None),
        image_hash=(image.file_hash if image is not None else None),
        # ⚠ 2026-12-02：不再写 `layout_rule`（字段已删除）
    )


def _image_snapshot(
    db: Session, image_id: int | None, ocr_text: str | None = None
) -> dict:
    """给异常通知准备「图片快照」字段（用户 2026-11-22）。

    用户原话：
        「给OCR 异常管理通知表加入OCR 文本 哈希 存处理状态 存文件路径 字段」
        「新图片先查订单表 解决重复入库，有异常再查通知表 解决重复通知」

    返回可直接展开进 notify.create() 的 dict；取不到图片时返回空 dict。
    """
    if not image_id:
        return {}
    img = db.get(ImageRecord, image_id)
    if img is None:
        return {}
    text = ocr_text if ocr_text is not None else _latest_ocr_text(db, image_id)
    return {
        "image_hash": img.file_hash,
        "image_name": img.file_name,
        "file_path": img.file_path,
        "ocr_text": (text or "")[:8000] or None,
    }


def _notify_from_payload(db: Session, payload: dict) -> int | None:
    """按 payload 写一条通知，返回 id。

    注意：`notifications` 表**没有 detail/message_json 列**
    （实测列：category/severity/title/message/source_type/source_id/status/created_at…），
    所以 payload 里的 `detail` 只用于日志，不写库。

    ⚠ 2026-12-02（用户报「同一张图产生了 4 条一样的通知」）：

        原来**没传 `dedupe_key`**，`notify.create()` 就不做任何去重 ——
        监控每次扫描都重复写一条。实测 Screenshot_20261202_000000
        在 21:32、21:34、21:36、21:39 各产生一条 `charge_validation_failed`。

        `notify.create()` 的幂等判据是「category + title + status=pending」，
        所以这里把 `dedupe_key` 传成「来源」即可：
            image_record:<id>
        同一张图在「未处理」期间只会有一条待办；处理掉之后才会再发。
    """
    try:
        # 幂等键：同一来源（图片/订单）只留一条未处理通知
        src_type = payload.get("source_type")
        src_id = payload.get("source_id")
        dedupe = None
        if src_type and src_id:
            dedupe = f"{src_type}:{src_id}"

        n = notify.create(
            db,
            category=payload.get("category"),
            severity=payload.get("severity", "warning"),
            title=payload.get("title", ""),
            message=payload.get("message", ""),
            source_type=src_type,
            source_id=src_id,
            # 异常图片快照（用户 2026-11-22）：由调用方塞进 payload
            image_hash=payload.get("image_hash"),
            image_name=payload.get("image_name"),
            file_path=payload.get("file_path"),
            ocr_text=payload.get("ocr_text"),
            # 防重复（2026-12-02）
            dedupe_key=dedupe,
        )
        db.flush()  # 拿到 id 而不提交（由调用方统一 commit）
        return getattr(n, "id", None)
    except Exception:  # noqa: BLE001 - 通知失败不阻塞主流程
        return None


def _notify_ingest_failed(
    db: Session,
    image_id: int,
    *,
    missing_text: str,
    detail: dict,
    title: str,
    message: str,
) -> int | None:
    return _notify_from_payload(db, {
        "category": "charge_ingest_failed",
        "severity": "error",
        "title": title,
        "message": message,
        "source_type": "image_record",
        "source_id": image_id,
        **_image_snapshot(db, image_id),
        "detail": detail,
    })


def notify_validation_message(report: ValidationReport) -> str:
    """拼一句人能看懂的验证失败说明（通知的 message 字段用）。"""
    codes = sorted({i.code for i in report.errors})
    first = report.errors[0].message if report.errors else "未知原因"
    return (
        f"发现新充电订单图片，本地验证未通过（{'、'.join(codes)}）：{first}"
        f" 已转人工修正，未写入业务表。"
    )


def _notify_validation_failed(
    db: Session,
    image_id: int,
    report: ValidationReport,
    result: Any,
    text: str,
) -> int | None:
    """验证层未通过 → 写一条「待人工修正」通知。

    通知里必须带够人工修正所需的一切（交接文档 6.4）：
      · 具体是哪条规则没过（code + message + 证据）
      · 解析出的字段值（人工改的时候要有原值可对照）
      · OCR 原文（只存值反推不出位置，必须存原文）
      · 建议值（如「丨」误读的 suspected_real），供一键采纳

    这是「人工修正反哺」的数据基础：原文 + 正确值配对才能做 few-shot。
    """
    payload = {
        # ⚠ 2026-12-02：改用常量，别再写裸字符串。
        #   原来是 `"charge_validation_failed"` 直接写死，
        #   而这个值**没有登记**在 `OCR_ISSUE_CATEGORIES` / `OCR_ONLY_CATEGORIES` 里，
        #   于是通知跑到「通知与异常」而不是「OCR 异常管理」（用户报的问题 2）。
        "category": notify.CATEGORY_CHARGE_VALIDATION_FAILED,
        "severity": "error",
        "title": "充电订单验证未通过，待人工修正",
        "message": notify_validation_message(report),
        "source_type": "image_record",
        "source_id": image_id,
        **_image_snapshot(db, image_id),
        "detail": {
            "validation": report.as_dict(),
            # 解析出的字段值（人工对照用）
            "parsed_fields": _fields_snapshot(result),
            # OCR 原文（反哺用：存「原文 + 正确值」配对才能学位置）
            "ocr_text": (text or "")[:20000],
            # 建议值，供界面一键采纳（不自动应用，红线 8.2.5）
            "suggestions": {
                i.field: i.evidence.get("suspected_real")
                for i in report.errors
                if i.evidence.get("suspected_real")
            },
        },
    }
    return _notify_from_payload(db, payload)


def _fields_snapshot(result: Any) -> dict:
    """把解析结果序列化成可存 JSON 的 dict（日期转字符串）。"""
    out: dict = {}
    for name in (
        "order_no", "charge_date", "start_time", "end_time",
        "total_amount", "electricity_fee", "service_fee",
        "energy_kwh", "unit_price", "duration_minutes",
        "start_soc", "end_soc", "soc_delta", "station_name", "charger_id",
    ):
        value = getattr(result, name, None)
        if value is None:
            continue
        if isinstance(value, (date, datetime)):
            out[name] = value.isoformat()
        else:
            out[name] = value
    return out


def _mark_task(
    db: Session,
    image_id: int,
    status: str,
    *,
    error: str | None = None,
) -> None:
    """记录处理状态。

    **2026-11-22 改造完成**：状态只写 `image_records.status`，
    不再写 `processing_tasks`（用户要求移除那张表）。

    原来这里是双写（两边都写），现在只在图片表上维护。
    完整保留了原来的状态语义：

        done            → ingested      （成功入库）
        pending_review  → pending_review（等人工处理）
        failed/skipped  → failed        （失败，可重试）

    Args:
        error: 失败原因。写进日志便于排查（图片表没有专门存错误的列，
            错误详情由 `notifications` 表承载，这是用户 2026-11-22 定的分工）。
    """
    if error:
        logger.info("图片 #%s 处理状态 %s：%s", image_id, status, error)
    _sync_image_status(db, image_id, status)


def _sync_image_status(db: Session, image_id: int | None, task_status: str) -> None:
    """把任务状态同步到 `image_records.status`（用户 2026-11-22）。

    为什么要这一步：
        计划移除 `processing_tasks`，那之后「这张图处理到哪一步」只能靠
        `image_records.status`。现在就开始双写，等移除时数据已经齐了。

    取值沿用图片表已有的语义，只补一个 `pending_review`：
        pending_ocr / ocr_done / ingested / failed / pending_review
    """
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
        # 只降级，不覆盖已入库的状态（避免重复处理时把 ingested 冲掉）
        if img.status != "ingested":
            img.status = "failed"


__all__ = [
    "WRITTEN",
    "ALREADY_DONE",
    "REJECTED_CORE",
    "REJECTED_DUPLICATE",
    "REJECTED_PARSE",
    "REJECTED_VALIDATION",
    "ERROR",
    "IngestResult",
    "ParseOutcome",
    "already_ingested",
    "ingest_image",
    "notify_validation_message",
]

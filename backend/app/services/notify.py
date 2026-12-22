"""通知服务：统一创建与查询异常通知。

业务通知与 OCR 异常通知统一调用本模块。
"""

from __future__ import annotations

import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import MonthlyReport, Notification
from .timeutil import now_local

STATUS_PENDING = "pending"
STATUS_PROCESSING = "processing"
STATUS_RESOLVED = "resolved"
STATUS_IGNORED = "ignored"

VALID_STATUSES = (STATUS_PENDING, STATUS_PROCESSING, STATUS_RESOLVED, STATUS_IGNORED)

SEVERITIES = ("info", "warning", "error")

# --------------------------------------------------------------------------
# 通知类别
# --------------------------------------------------------------------------

CATEGORY_HISTORY_MIGRATION = "history_migration"
CATEGORY_MONTH_PENDING = "month_pending"
CATEGORY_OCR = "ocr_recognition"
CATEGORY_VALIDATION = "data_validation"
CATEGORY_DUPLICATE = "duplicate"
CATEGORY_SYSTEM = "system"
#: APP 三项费用差额超阈值（用户 2026-11-15）。
#: 属于「需要人工核对原图」的数据校验类，前台也可见。
CATEGORY_MONTHLY_FEE_MISMATCH = "monthly_fee_mismatch"
#: 月报截图没识别出年月（无法定位到具体月份，不能入库）。
CATEGORY_MONTHLY_MONTH_MISSING = "monthly_month_missing"
#: 该年月已存在月报，按任务书 6.6 不自动覆盖，转人工处理。
CATEGORY_MONTHLY_EXISTS = "monthly_exists"

# ---- 数据源目录监控 ------------------------------------------------------
#
# 目录监控是「无人值守」的，出错时用户往往不在电脑前，
# 所以每一类失败都必须留下一条通知，而不是只写日志。
# 类别按「用户要做什么」来分，不按代码分支来分：
#   读不出数字 → 去核对原图手工填
#   时间取不到 → 去核对原图手工填时间
#   疑似重复   → 去看一眼到底是不是同一次加油
#   目录问题   → 去系统设置改路径（这一条只给后台看，前台不显示）

#: 加油机照片三行数字没读全 / 金额自校验不通过
CATEGORY_FUEL_INGEST_FAILED = "fuel_ingest_failed"
#: 加油机照片取不到拍摄时间（EXIF 与文件名都没有）
CATEGORY_FUEL_TIME_MISSING = "fuel_time_missing"
#: 加油机照片命中多条已有记录，无法自动区分
CATEGORY_FUEL_DUPLICATE = "fuel_duplicate"
#: 图片无法读取 / 格式不支持 / OCR 执行失败
CATEGORY_OCR_PARSE_FAILED = "ocr_parse_failed"
#: 监控目录不存在、不可读，或同一目录被配给了两个业务类型
CATEGORY_WATCH_DIR = "watch_dir_problem"
#: 结束 SOC 已按「充电结束方式」修正（用户 2026-11-30 要求）
#:
#: 案发：云快充2026 的截图同时给出两个信息——
#:     `结束充电方式` → `结束充电，SOC达到100%`
#:     `充电结束SOC`  → `99%`
#: 平台后台没刷新，数字停在前一秒的 99，但**充电实际是在 100% 停的**。
#: 用户明确：「充电结束SOC100时候就停了，充电后台系统没更新所以显示99」
#:
#: 所以遇到这种组合时，把 end_soc 修正为 100，并**必须发一条通知留痕**
#: （自动改值一定要可追溯，否则以后查数据找不到原因）。
CATEGORY_SOC_CORRECTED = "soc_corrected"

#: 监控目录依赖的 OCR 引擎未安装（用户 2026-12-01）
#:
#: 用户原话：
#:     「加油直接停用 RapidOCR（效果太差），自动入库只能 Paddle，
#:       没装 Paddle，但是目录监控到新图片就进 OCR 异常管理通知，
#:       由 review-dialog 处理界面展示图片，人工填写信息，确认修正并入库。」
#:
#: 与 `watch_dir_problem` 的区别：
#:   · 那个是「路径配错了」（管理员改配置就能解决）
#:   · 这个是「功能依赖没装」（要么去装引擎，要么人工处理照片）
#:
#: 归入后台提醒类（`ADMIN_ONLY_CATEGORIES`）：只有管理员能装引擎，
#: 前台用户看了也做不了什么。
CATEGORY_WATCH_ENGINE_MISSING = "watch_engine_missing"

#: 充电订单验证未通过（用户 2026-12-02）
#:
#: 用户原话：
#:     「就算有异常也应该在 OCR 异常管理里通过处理按钮人工修正，不该在通知与异常。」
#:
#: 这条通知**本身就是**「需要人工改数据」的异常：
#: 解析出来了但验证没过（站名截断/金额矛盾/SOC 反向…），
#: 必须在「OCR 异常管理」里看图核对、改字段、确认入库。
#: 所以它属于 `OCR_ONLY_CATEGORIES`，不该出现在「通知与异常」。
CATEGORY_CHARGE_VALIDATION_FAILED = "charge_validation_failed"

#: 只在后台提醒、前台通知中心不展示的类别。
#:
#: `month_pending`（月度待结算）属于"正常但还没完成"的状态：当月还没过完、
#: 月报还没出，本来就没有月度汇总。把它放在前台会天天亮红点，属于噪音。
#: `watch_dir_problem` 是"你配的目录不对"，只有管理员能修，前台看了也没用。
#: 前台接口固定过滤这些类别；后台的 audience=all 必须携带有效管理令牌。
ADMIN_ONLY_CATEGORIES = frozenset({
    CATEGORY_MONTH_PENDING,
    CATEGORY_WATCH_DIR,
    # 引擎没装只有管理员能解决（去系统设置装），前台看了也做不了什么
    CATEGORY_WATCH_ENGINE_MISSING,
    # 以下类别可能含站名、原图名、服务器路径或异常原文，仅后台可见。
    "ingest_success",
    "soc_corrected",
    "ocr_parse_failed",
})

#: 当前前台通知接口只允许这两类不含个人/文件系统信息的类别。
#: 用白名单而不是只维护黑名单，避免以后新增类别默认暴露给匿名访客。
FRONT_VISIBLE_CATEGORIES = frozenset({CATEGORY_HISTORY_MIGRATION, CATEGORY_SYSTEM})


#: 「OCR 异常管理」专管的类别（与 routers/ocr.py 的 OCR_ISSUE_CATEGORIES 必须一致）。
#:
#: 用户 2026-11-18 明确：
#:   这些异常**已经在 OCR 异常管理里逐条列出并可直接处理**（核对原图 → 改字段 → 入库），
#:   再在「通知与异常」重复显示一遍纯属噪音，而且两处状态不同步、容易看漏。
#:   → 「通知与异常」页**整体排除**这 9 类，两边彻底不重叠。
#:
#: 分工：
#:   OCR_ISSUE_CATEGORIES  = 需要"改数据才能解决"的异常 → OCR 异常管理
#:   其余类别              = 纯提醒（迁移遗留/系统/目录配置）→ 通知与异常
OCR_ONLY_CATEGORIES = frozenset({
    "charge_ingest_failed",     # 充电订单缺核心字段
    "charge_duplicate",         # 充电订单疑似重复
    # 2026-12-02：验证未通过也归这里（用户要求「不该在通知与异常」）
    "charge_validation_failed",
    "monthly_month_missing",    # 月报年月未识别
    "monthly_exists",           # 同月已存在，不覆盖
    "monthly_fee_mismatch",     # 月报三项费用差额超阈值
    "monthly_mismatch",         # 月报汇总与明细不一致（2026-11-30 启动自检）
    "ocr_recognition",          # 未识别版式
    "fuel_ingest_failed",       # 加油机照片数字没读全
    "fuel_time_missing",        # 加油机照片缺拍摄时间
    "fuel_duplicate",           # 加油机照片疑似重复
})

#: 自动入库成功（用户 2026-11-18 新增）
#:
#: 「检测到新订单自动入库，本周第 * 条，本月第 * 条。」
#: 注意与 `charge_ingest_failed` 区分：那个是"没入进去"，这个是"已经入进去了"。
CATEGORY_INGEST_SUCCESS = "ingest_success"


def ocr_only_filter():
    """「通知与异常」页要排除的条件：OCR 异常管理专管的类别。"""
    return Notification.category.not_in(sorted(OCR_ONLY_CATEGORIES))


def front_visible_filter():
    """前台可见通知的 SQLAlchemy 条件。

    两层过滤：
      1. 排除仅后台提醒与后台专管类别（月度待结算 / 监控目录 / OCR 异常）
      2. 排除 OCR 异常管理专管的 9 类（用户 2026-11-18）
    """
    return Notification.category.in_(sorted(FRONT_VISIBLE_CATEGORIES))


def create(
    session: Session,
    *,
    category: str,
    title: str,
    message: str | None = None,
    severity: str = "warning",
    source_type: str | None = None,
    source_id: int | None = None,
    dedupe_key: str | None = None,
    status: str | None = None,
    image_hash: str | None = None,
    image_name: str | None = None,
    file_path: str | None = None,
    ocr_text: str | None = None,
) -> Notification:
    """新增一条通知（调用方负责提交事务）。

    Args:
        dedupe_key: 幂等键。给了它就表示「同一件事重复发生时不要刷屏」——
            若已存在**同一件事且未处理**的通知，直接返回那一条，不新增。
            目录监控每 30 秒扫一次目录，目录本身不可读时
            每轮都会命中同一个错误，没有这个键通知中心会被刷爆。
        image_hash / image_name / file_path / ocr_text: 异常图片的快照
            （用户 2026-11-22）。只在**图片类**异常上传，用于：
              · 靠哈希判重，避免同一张坏图反复 OCR；
              · 人工处理时能看到原文和原图位置。
            非图片类通知（如月度待结算）留空即可。
        status: 通知的初始状态。默认 `pending`（等待人工处理）。
            传 `ignored` 表示**只留痕、不需要处理** —— 用于
            "该图此前已入库，本次跳过"这类不需要用户动手、但必须让他知道的情况
            （用户 2026-11-19：不能因为判定相同就静默跳过，让用户什么都不知道）。

    ⚠⚠ 2026-12-02 修一个严重 bug：幂等判据原来是
          「category + title + status=pending」
        完全没看 `source_type` / `source_id`，于是**不同图片的通知会互相吞**：

            图片 A 验证失败 → 建通知 #N
            图片 B 验证失败 → title 一样、category 一样
                            → 命中"已有未处理通知" → **返回 #N，B 没有任何通知**
            图片 C 验证失败 → 同上 → 还是没有

        实测：连发 image#16 / #17 / #18 三条，库里只有 1 条。

        现在把来源纳入判重：
            「同一张图 + 同一类别 + 同一标题」才算同一件事。
        没有来源的通知（如目录告警）保持原来的宽判据 —— 它们本来就是
        「全局唯一一条」，不需要按来源区分。
    """
    if dedupe_key:
        cond = [
            Notification.category == category,
            Notification.title == title,
            Notification.status == STATUS_PENDING,
        ]
        # 有来源时按来源区分：不同图片/订单的通知不能互相吞掉
        if source_type is not None:
            cond.append(Notification.source_type == source_type)
        if source_id is not None:
            cond.append(Notification.source_id == source_id)

        existing = session.execute(
            select(Notification).where(*cond)
        ).scalars().first()
        if existing is not None:
            # 已有同一件事的未处理通知：更新一下正文（例如目录仍然不可读），
            # 不重复新增
            if message and existing.message != message:
                existing.message = message
            return existing

    resolved_status = status if status in (
        STATUS_PENDING, STATUS_PROCESSING, STATUS_RESOLVED, STATUS_IGNORED
    ) else STATUS_PENDING

    notification = Notification(
        category=category,
        severity=severity if severity in SEVERITIES else "warning",
        title=title,
        message=message,
        source_type=source_type,
        source_id=source_id,
        status=resolved_status,
        # 异常图片快照（用户 2026-11-22）；非图片类通知这些参数是 None
        image_hash=image_hash,
        image_name=image_name,
        file_path=file_path,
        ocr_text=ocr_text,
        created_at=now_local(),
        resolved_at=now_local() if resolved_status in (STATUS_RESOLVED, STATUS_IGNORED) else None,
    )
    session.add(notification)
    return notification


def resolve_by_key(
    session: Session,
    *,
    category: str,
    title: str,
    note: str,
) -> int:
    """把「同一个问题」的未处理通知全部归档（问题已经解决了）。

    典型用法：目录之前不可读、现在可读了 → 把那条告警自动置为已处理，
    否则用户改好路径之后还得手工去关掉一条已经不成立的告警。

    Returns:
        被归档的条数。
    """
    rows = session.execute(
        select(Notification).where(
            Notification.category == category,
            Notification.title == title,
            Notification.status.in_((STATUS_PENDING, STATUS_PROCESSING)),
        )
    ).scalars().all()
    for row in rows:
        row.status = STATUS_RESOLVED
        row.resolved_at = now_local()
        row.resolution_note = note
    return len(rows)


def pending_count(session: Session) -> int:
    return session.execute(
        select(func.count(Notification.id)).where(Notification.status == STATUS_PENDING)
    ).scalar_one()


def mark_resolved_for_record(session: Session, source_type: str, source_id: int, note: str) -> int:
    """业务记录被删除后，把关联通知标注为已处理（通知本身不删除）。"""
    rows = session.execute(
        select(Notification).where(
            Notification.source_type == source_type,
            Notification.source_id == source_id,
            Notification.status.in_((STATUS_PENDING, STATUS_PROCESSING)),
        )
    ).scalars().all()
    for row in rows:
        row.status = STATUS_RESOLVED
        row.resolved_at = now_local()
        row.resolution_note = note
    return len(rows)


# --------------------------------------------------------------------------
# 「月度待结算」的自动归档
# --------------------------------------------------------------------------

MONTH_IN_TEXT = re.compile(r"(\d{4})-(\d{2})")

AUTO_RESOLVE_NOTE = "已补录 {month} 月度汇总，系统自动归档。"


def _month_key_of(notification: Notification) -> str | None:
    """从标题（优先）或正文里解析出 `YYYY-MM`。"""
    for text in (notification.title, notification.message):
        found = MONTH_IN_TEXT.search(text or "")
        if found:
            return f"{found.group(1)}-{found.group(2)}"
    return None


def resolve_month_pending(session: Session, year: int, month: int) -> int:
    """某个月的月度汇总补齐后，把对应的「月度待结算」提醒自动置为已处理。

    调用方负责提交事务。返回被归档的条数。
    """
    key = f"{year:04d}-{month:02d}"
    rows = session.execute(
        select(Notification).where(
            Notification.category == CATEGORY_MONTH_PENDING,
            Notification.status.in_((STATUS_PENDING, STATUS_PROCESSING)),
        )
    ).scalars().all()

    changed = 0
    for row in rows:
        if _month_key_of(row) != key:
            continue
        row.status = STATUS_RESOLVED
        row.resolved_at = now_local()
        row.resolution_note = AUTO_RESOLVE_NOTE.format(month=key)
        changed += 1
    return changed


def reconcile_month_pending(session: Session) -> int:
    """把「已经有月度汇总、但提醒还挂着」的记录一次性归档。

    幂等，启动时跑一次即可：覆盖"直接改库 / 恢复备份 / 早期版本留下的"这类情况。
    """
    covered = {
        (report.year, report.month)
        for report in session.execute(select(MonthlyReport)).scalars().all()
    }
    rows = session.execute(
        select(Notification).where(
            Notification.category == CATEGORY_MONTH_PENDING,
            Notification.status.in_((STATUS_PENDING, STATUS_PROCESSING)),
        )
    ).scalars().all()

    changed = 0
    for row in rows:
        key = _month_key_of(row)
        if not key:
            continue
        year_text, month_text = key.split("-")
        if (int(year_text), int(month_text)) not in covered:
            continue
        row.status = STATUS_RESOLVED
        row.resolved_at = now_local()
        row.resolution_note = AUTO_RESOLVE_NOTE.format(month=key)
        changed += 1
    return changed

def find_by_image_hash(
    session: Session, image_hash: str
) -> Notification | None:
    """按图片哈希找一条**曾经记录过**的异常通知（用户 2026-11-22）。

    用户原话：
        「新图片先查订单表 解决重复入库，有异常再查通知表 解决重复通知」
        「OCR异常管理通知 确认修正并入库，自然从订单表去重 不会继续扫描。
          忽略 删除 都算已经处理过。」

    ⚠ 关键口径：**不管通知是什么状态都要查**。
       `pending`   → 还在等处理，跳过
       `resolved`  → 已修正入库（订单表也有哈希，本来就该跳过）
       `ignored`   → 用户说这张图不要，跳过
       `processing`→ 正在处理，跳过

    用途：目录监控扫到一张图时，先查订单表哈希、再查这里，
    两处都没有才跑 OCR —— 避免同一张坏图被反复识别、反复建通知。
    """
    if not image_hash:
        return None
    return session.execute(
        select(Notification)
        .where(Notification.image_hash == image_hash)
        .order_by(Notification.id.desc())
        .limit(1)
    ).scalars().first()


def known_image_hash(session: Session, image_hash: str) -> bool:
    """这张图是否「处理过」（无论成功失败）。"""
    return find_by_image_hash(session, image_hash) is not None

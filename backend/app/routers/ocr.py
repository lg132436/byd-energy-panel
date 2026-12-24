"""充电订单识别特征与 OCR 异常管理接口。

用户在管理后台维护「规则名 + 特征词 + 排除词」，用来把充电截图分派到正确的解析器。
所有写操作统一使用 `require_admin`，未登录一律 401。

接口一览：
    GET    /api/ocr/rules                  规则列表（含样图）
    POST   /api/ocr/rules                  新建规则
    PATCH  /api/ocr/rules/{id}             改规则名 / 启用 / 备注
    DELETE /api/ocr/rules/{id}             删除规则（连带删除其词）
    POST   /api/ocr/rules/{id}/keywords    加特征词 / 排除词
    DELETE /api/ocr/keywords/{kid}         删词
    POST   /api/ocr/classify               用给定文本试分类（调试用）
    GET    /api/ocr/images/{id}/file       读原图（后台预览）
"""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import config
from ..deps import get_db
from ..models import (
    ChargingOrder,
    ImageRecord,
    Notification,
)
from ..services import audit_log, notify
from ..services import ocr_cache
from ..services.image_meta import image_dimensions
from ..services.timeutil import now_local as _now_local
from ..services.timeutil import now_local
from .admin import require_admin

logger = logging.getLogger("byd-energy-panel.ocr")

router = APIRouter(prefix="/api/ocr", tags=["OCR 识别"])

MAX_NAME_LEN = 40
MAX_KEYWORD_LEN = 40


# --------------------------------------------------------------------------
# 请求模型
# --------------------------------------------------------------------------


# ==========================================================================
# ⚠ 2026-11-30（用户）：**识别规则体系已整体移除**
#
#   用户原话：
#       「1.0 的流程已经全部停用了，OCR异常管理里面怎么还有这个通知？
#         现在把1.0相关的 界面 功能代码全部清理吧」
#
#   这里原来有 780 行左右的「识别规则」API：
#       GET/POST/PATCH/DELETE  /rules
#       GET/POST/PUT/DELETE    /rules/{id}/parser      （解析配置学习）
#       POST                   /rules/{id}/keywords
#       DELETE                 /keywords/{id}
#       POST                   /classify               （试分类）
#       GET/POST/DELETE        /stopwords              （自动提词黑名单）
#
#   它们服务于 1.0 的「识别特征管理」页面与专用解析器体系。
#   2.0 已改为「OCR → AI/通用解析器 → 本地验证」，
#   不再需要识别规则、特征词、解析配置学习。
#
#   保留的 OCR 接口：
#       /images/*            上传、识别、入库
#       /issues/*            OCR 异常管理（2.0 的「待人工修正」入口）
#       /engine              OCR 引擎状态
#       /test-recognize      人工测试识别
# ==========================================================================



# --------------------------------------------------------------------------
# 图片上传（新增识别规则后，需要能把图片送进来才会命中出样图）
# --------------------------------------------------------------------------

ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}
#: 允许的图片**业务类型**（对应 image_records.image_type）。
#: charge = 充电订单截图；monthly = APP 月报长截图；fuel = 加油机照片。
#: 三种类型都能走「OCR → 校验 → 入库」，目录监控按所在目录决定类型。
ALLOWED_IMAGE_TYPES_BY_BUSINESS = {"charge", "monthly", "fuel"}
MAX_UPLOAD_BYTES = 12 * 1024 * 1024   # 单张上限 12 MB
MAX_UPLOAD_PIXELS = 60_000_000        # 防超大图耗尽内存


@router.post(
    "/images/upload",
    summary="上传充电订单 / 月报 / 加油机照片（管理后台）",
    dependencies=[Depends(require_admin)],
)
async def upload_image(request: Request, db: Session = Depends(get_db)):
    """上传一张图片，登记进 image_records 并尝试归类到已有规则。

    为什么要这个接口：识别规则是「先有图片、再归纳规则」，
    若后台只能建规则却不能上传图片，新建的规则永远没有样图。

    文件按 SHA256 命名落盘（同图不会重复存），原件设为只读；
    落盘与路径解析统一走 `services.image_store`（目录监控共用同一套）。

    没有 OCR 能力时无法自动归类，此时 status='pending_ocr'，
    规则样图要等 OCR 跑过之后才会出现。
    """
    from pathlib import Path as _Path
    from urllib.parse import unquote as _unquote

    from ..services import image_store

    raw = await request.body()
    if not raw:
        raise HTTPException(status_code=400, detail="上传内容为空")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"图片超过上限 {MAX_UPLOAD_BYTES // 1024 // 1024} MB",
        )

    content_type = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    if content_type not in ALLOWED_IMAGE_TYPES:
        raise HTTPException(
            status_code=415,
            detail=f"只接受 JPEG / PNG / WebP，收到 {content_type or '未知'}",
        )

    # 用扩展名对齐 MIME，避免把 png 存成 .jpg
    ext = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}[content_type]
    file_hash = hashlib.sha256(raw).hexdigest()

    # 用户 2026-11-22：
    #   「把手动上传的也放到监控目录，方便管理，用原文件名保存。」
    # → 传入原始文件名与业务类型：save_original 会优先写进对应监控目录、
    #   用原名保存；目录不可写时自动回落到 data/ocr-images/originals/。
    _raw_fn = request.headers.get("x-file-name")
    _orig_name = _unquote(_raw_fn) if _raw_fn else None
    _itype = (request.headers.get("x-image-type") or "charge").strip().lower()
    if _itype not in ("charge", "fuel", "monthly"):
        _itype = "charge"

    # ⚠⚠ 2026-12-14（用户）：「上传后不要动图片修改时间
    #   （根本没有修改图片，只是从其他位置移动到NAS）」
    #
    #   HTTP 上传只带**字节**，不带文件时间。前端把 `File.lastModified`
    #   （毫秒时间戳）放进 `x-file-mtime`，这里转成秒交给 save_original 还原。
    #   取不到 / 非法 → None（保持写入时刻，不猜）。
    _raw_mtime = request.headers.get("x-file-mtime")
    _mtime: float | None = None
    if _raw_mtime:
        try:
            _ms = float(_raw_mtime)
            # 前端传毫秒（13 位）；也容忍直接传秒（10 位）的调用方
            _mtime = _ms / 1000.0 if _ms > 1e11 else _ms
        except (TypeError, ValueError):
            _mtime = None

    # 入库存原始名只能使用清洗后的纯文件名；真正落盘发生冲突时再以
    # saved_path 的 basename 为准（下面会重新赋值），绝不保留 ../ 或绝对路径。
    safe_original_name = image_store._safe_name(_orig_name or f"{file_hash}{ext}", ext)

    # 先做哈希重复和像素限制，通过后才写监控目录，避免重复/超限上传留下垃圾。
    existing = db.execute(
        select(ImageRecord).where(ImageRecord.file_hash == file_hash)
    ).scalar_one_or_none()
    if existing is not None:
        return {
            "image_id": existing.id,
            "duplicate": True,
            "message": "这张图片已经上传过（SHA256 相同），未重复保存",
            "sample_rules": [],
        }

    # 尺寸先校验，超限直接拒，避免存进来之后拖垮界面。
    width = height = None
    tmp_dir = config.DATA_DIR / "ocr-images" / ".incoming"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = tmp_dir / f"{file_hash}{ext}.part"
    tmp_path.write_bytes(raw)
    try:
        found = image_dimensions(tmp_path)
        if found:
            width, height = found
            if width * height > MAX_UPLOAD_PIXELS:
                raise HTTPException(
                    status_code=413,
                    detail=f"图片像素过大（{width}×{height}），超过上限",
                )
    finally:
        try:
            tmp_path.unlink()
        except OSError:
            pass

    # 监控目录是运行时配置（存在数据库），这里查出来传给 save_original。
    _watch_dir = None
    try:
        from ..services import watch_settings as _ws

        _watch_dir = _ws.get_path(db, _itype) or None
    except Exception:  # noqa: BLE001 - 取不到就走回落目录
        _watch_dir = None
    file_hash, saved_path, _ = image_store.save_original(
        raw, content_type, name=safe_original_name, image_type=_itype,
        watch_dir=_watch_dir, mtime=_mtime,
    )
    # 同名不同内容时落盘名会带 -1/-2，数据库必须与真实文件对齐。
    original_name = _Path(saved_path).name

    # 图片业务类型：默认 charge（充电订单）。
    # 月报截图必须显式传 x-image-type: monthly，加油机照片传 fuel，
    # 否则会被当成充电订单解析。
    image_type = (request.headers.get("x-image-type") or "charge").strip().lower()
    if image_type not in ALLOWED_IMAGE_TYPES_BY_BUSINESS:
        raise HTTPException(
            status_code=422,
            detail=(
                "x-image-type 只能是 "
                + " / ".join(sorted(ALLOWED_IMAGE_TYPES_BY_BUSINESS))
                + f"，收到 {image_type}"
            ),
        )

    # file_path 用 save_original 的返回值：
    #   写进监控目录时是**绝对路径**（如 /photos/charge/原名.jpg），
    #   回落旧目录时是相对路径（ocr-images/originals/<sha256>.jpg）。
    # `resolve_image_path` 两种都能解析。
    record = ImageRecord(
        file_path=saved_path,
        file_name=original_name,
        file_hash=file_hash,
        file_size=len(raw),
        image_type=image_type,
        # source_dir 标明来源目录：写进监控目录时记该目录，便于界面区分
        # ⚠ 这里必须用局部导入的 _Path（本文件顶部没有 `from pathlib import Path`，
        #   直接用 Path 会 NameError —— 实测被 2 个测试抓到）
        source_dir=(
            str(_Path(saved_path).parent) if _Path(saved_path).is_absolute()
            else "upload"
        ),
        status="pending_ocr",
        captured_at=None,
        created_at=now_local(),
    )
    db.add(record)
    db.commit()
    db.refresh(record)

    # 上传后立刻跑 OCR（只有充电订单顺带做版式归类）
    #
    # 为什么月报 / 加油机照片不归类：识别规则是给「充电订单版式」用的，
    # 它们必然命中不了任何规则，跑归类只会平白生成
    # 「未知版式」建议规则和通知，属于噪音。
    outcome = _recognize_and_classify(db, record, classify=(image_type == "charge"))

    return {
        "image_id": record.id,
        "duplicate": False,
        "width": width,
        "height": height,
        "size": len(raw),
        "file_name": original_name,
        "image_type": image_type,
        "status": outcome["status"],
        "sample_rules": outcome["matched_rules"],
        "suggested_rule": outcome["suggested_rule"],
        "ocr_available": outcome["ocr_available"],
        "message": outcome["message"],
    }


def _recognize_and_classify(
    db: Session, record: ImageRecord, *, classify: bool = True
) -> dict:
    """对一张已入库图片执行「OCR → 归类 → 未命中就建议新规则」。

    实现已抽到 `services.image_pipeline.recognize_image`：
    目录监控在后台线程里跑的是同一条流程，两处不能各写一份。

    Args:
        classify: 是否跑版式归类。充电订单 True（默认）；
            月报 / 加油机照片传 False —— 它们必然命中不了充电版式规则，
            跑归类只会平白生成「未知版式」建议规则和通知。
    """
    from ..services import image_pipeline

    return image_pipeline.recognize_image(db, record, classify=classify)


# --------------------------------------------------------------------------
# 对已入库图片重新识别 / 批量识别待处理图片
# --------------------------------------------------------------------------


@router.post(
    "/images/{image_id}/recognize",
    summary="对指定图片重新执行 OCR 与归类（管理后台）",
    dependencies=[Depends(require_admin)],
)
def recognize_image(image_id: int, db: Session = Depends(get_db)):
    record = db.get(ImageRecord, image_id)
    if record is None:
        raise HTTPException(status_code=404, detail="图片记录不存在")
    # 只有充电订单才跑版式归类；月报 / 加油机照片归类纯属噪音
    outcome = _recognize_and_classify(
        db, record, classify=(record.image_type == "charge")
    )
    return {"image_id": image_id, **outcome}


@router.post(
    "/recognize-pending",
    summary="批量识别所有待识别图片（管理后台）",
    dependencies=[Depends(require_admin)],
)
def recognize_pending(db: Session = Depends(get_db)):
    """把所有 status=pending_ocr 的图片跑一遍识别+归类+建议。

    用途：把历史囤下来的图片一次性处理掉（上传时若没 OCR 引擎，
    图片会停在 pending_ocr）。
    """
    rows = db.execute(
        select(ImageRecord).where(
            ImageRecord.image_type == "charge",
            ImageRecord.status == "pending_ocr",
        ).order_by(ImageRecord.id)
    ).scalars().all()

    results = []
    for record in rows:
        outcome = _recognize_and_classify(db, record)
        results.append({
            "image_id": record.id,
            "file_name": record.file_name,
            "status": outcome["status"],
            "matched_rules": outcome["matched_rules"],
            "suggested_rule": outcome["suggested_rule"],
        })

    return {
        "processed": len(results),
        "matched": sum(1 for r in results if r["matched_rules"]),
        "suggested": sum(1 for r in results if r["suggested_rule"]),
        "items": results,
    }


@router.get("/engine", summary="OCR 引擎状态")
def engine_status():
    from ..services import ocr_engine

    return ocr_engine.engine_info()


# --------------------------------------------------------------------------
# 充电订单入库（任务书 9.3）
# --------------------------------------------------------------------------


class IngestPayload(BaseModel):
    """入库参数。"""

    allow_duplicate: bool = Field(
        default=False,
        description="人工强制确认写入手疑似重复记录（默认 False，即疑似重复转人工审核）",
    )


@router.post(
    "/images/{image_id}/ingest",
    summary="把已识别的图片入库为充电订单（管理后台）",
    dependencies=[Depends(require_admin)],
)
def ingest_charge_image(
    image_id: int,
    payload: IngestPayload | None = None,
    db: Session = Depends(get_db),
):
    """解析 OCR 文本 → 核心字段校验 → 去重 → 写 `charging_orders`。

    规则（用户 2026-11-14）：
      * 核心三字段（日期 / 订单总额 / 充电电量）齐全才入库；
      * `total_amount` / `energy_kwh` 为 0 也算缺失；
      * 缺失则写「充电订单入库失败」通知，不写业务表；
      * 疑似重复不写业务表，转人工审核；
      * 入库成功**不再**发「字段待补全」提醒。

    幂等：同一图片重复调用不会重复插入，返回已有记录。
    """
    from ..services import charging_ingest

    allow = bool(payload.allow_duplicate) if payload else False
    result = charging_ingest.ingest_image(db, image_id, allow_duplicate=allow)
    return result.as_dict()


@router.post(
    "/ingest-pending",
    summary="批量入库所有已识别但未入库的图片（管理后台）",
    dependencies=[Depends(require_admin)],
)
def ingest_pending(db: Session = Depends(get_db)):
    """把所有 `status=ocr_done` 且未成功入库的图片依次入库。

    幂等：已入库的图片会被 `ingest_image` 跳过（返回 already_done）。
    """
    from ..services import charging_ingest

    rows = db.execute(
        select(ImageRecord)
        .where(
            ImageRecord.image_type == "charge",
            ImageRecord.status.in_(("ocr_done", "classified")),
        )
        .order_by(ImageRecord.id)
    ).scalars().all()

    results = []
    for record in rows:
        r = charging_ingest.ingest_image(db, record.id)
        results.append({
            "image_id": record.id,
            "file_name": record.file_name,
            "status": r.status,
            "record_id": r.record_id,
            "message": r.message,
        })

    from collections import Counter
    summary = Counter(x["status"] for x in results)
    return {
        "processed": len(results),
        "written": summary.get(charging_ingest.WRITTEN, 0),
        "already_done": summary.get(charging_ingest.ALREADY_DONE, 0),
        "rejected_core": summary.get(charging_ingest.REJECTED_CORE, 0),
        "rejected_duplicate": summary.get(charging_ingest.REJECTED_DUPLICATE, 0),
        "rejected_parse": summary.get(charging_ingest.REJECTED_PARSE, 0),
        "error": summary.get(charging_ingest.ERROR, 0),
        "items": results,
    }


# --------------------------------------------------------------------------
# APP 月报入库（任务书第六章）
# --------------------------------------------------------------------------


@router.post(
    "/images/{image_id}/ingest-monthly",
    summary="把已识别的月报截图入库为月综合统计（管理后台）",
    dependencies=[Depends(require_admin)],
)
def ingest_monthly_image(image_id: int, db: Session = Depends(get_db)):
    """解析月报 OCR 文本 → 年月校验 → 同月查重 → 写 `monthly_reports`。

    规则：
      * 年月识别不到 → 不入库，发通知（任务书 6.4：不得用文件名/当前时间代替）
      * 同一年月已存在 → **不自动覆盖**，发通知转人工（任务书 6.6）
      * 三项费用差额 > 0.5 → 发通知，但**仍然入库**（只提示，不改值）
      * 只写截图能提供的字段；账本口径字段（充电金额/油电总费用等）留 NULL

    幂等：同一图片重复调用返回已有记录。
    """
    from ..services import monthly_ingest

    return monthly_ingest.ingest_monthly_image(db, image_id).as_dict()


@router.post(
    "/ingest-monthly-pending",
    summary="批量入库所有已识别的月报图片（管理后台）",
    dependencies=[Depends(require_admin)],
)
def ingest_monthly_pending(db: Session = Depends(get_db)):
    """把所有 `image_type=monthly` 且已识别的图片依次入库（幂等）。"""
    from collections import Counter

    from ..services import monthly_ingest

    rows = db.execute(
        select(ImageRecord)
        .where(
            ImageRecord.image_type == "monthly",
            ImageRecord.status.in_(("ocr_done", "classified")),
        )
        .order_by(ImageRecord.id)
    ).scalars().all()

    results = []
    for record in rows:
        r = monthly_ingest.ingest_monthly_image(db, record.id)
        results.append({
            "image_id": record.id,
            "file_name": record.file_name,
            "status": r.status,
            "record_id": r.record_id,
            "year": r.year,
            "month": r.month,
            "message": r.message,
        })

    summary = Counter(x["status"] for x in results)
    return {
        "processed": len(results),
        "written": summary.get(monthly_ingest.WRITTEN, 0),
        "already_done": summary.get(monthly_ingest.ALREADY_DONE, 0),
        "rejected_month": summary.get(monthly_ingest.REJECTED_MONTH, 0),
        "rejected_exists": summary.get(monthly_ingest.REJECTED_EXISTS, 0),
        "rejected_parse": summary.get(monthly_ingest.REJECTED_PARSE, 0),
        "error": summary.get(monthly_ingest.ERROR, 0),
        "items": results,
    }


# --------------------------------------------------------------------------
# 加油机照片入库（目录监控复用同一条链路）
# --------------------------------------------------------------------------


@router.post(
    "/images/{image_id}/ingest-fuel",
    summary="把已识别的加油机照片入库为加油记录（管理后台）",
    dependencies=[Depends(require_admin)],
)
def ingest_fuel_image(image_id: int, db: Session = Depends(get_db)):
    """解析加油机 OCR 行 → 四字段闸门 → 判重 → 写 `fuel_orders`。

    规则（F-06 / F-07 / F-08，实现与完整口径见 `services/fuel_ingest.py`）：
      * 三行数字（金额 / 油量 / 单价）都要读到，`金额 ≈ 单价 × 油量`
        容差 `0.005 × 油量 + 0.02`；
      * 照片时间取 EXIF → 文件名，都取不到就不入库、发通知；
      * `paid_amount` 恒为 NULL（机显不出实付），`unit_price` 由 M-08 反算；
      * 判重必须带照片时间，不能信任库内时间。

    幂等：同一图片重复调用返回已有记录。
    """
    from ..services import fuel_ingest

    return fuel_ingest.ingest_image(db, image_id).as_dict()


@router.post(
    "/ingest-fuel-pending",
    summary="批量入库所有已识别的加油机照片（管理后台）",
    dependencies=[Depends(require_admin)],
)
def ingest_fuel_pending(db: Session = Depends(get_db)):
    """把所有 `image_type=fuel` 且已识别的图片依次入库（幂等）。"""
    from collections import Counter

    from ..services import fuel_ingest

    rows = db.execute(
        select(ImageRecord)
        .where(
            ImageRecord.image_type == "fuel",
            ImageRecord.status.in_(("ocr_done", "classified")),
        )
        .order_by(ImageRecord.id)
    ).scalars().all()

    results = []
    for record in rows:
        r = fuel_ingest.ingest_image(db, record.id)
        results.append({
            "image_id": record.id,
            "file_name": record.file_name,
            "status": r.status,
            "record_id": r.record_id,
            "message": r.message,
        })

    summary = Counter(x["status"] for x in results)
    return {
        "processed": len(results),
        "written": summary.get(fuel_ingest.WRITTEN, 0),
        "already_done": summary.get(fuel_ingest.ALREADY_DONE, 0),
        "duplicate": summary.get(fuel_ingest.DUPLICATE, 0),
        "rejected_fields": summary.get(fuel_ingest.REJECTED_FIELDS, 0),
        "rejected_time": summary.get(fuel_ingest.REJECTED_TIME, 0),
        "rejected_parse": summary.get(fuel_ingest.REJECTED_PARSE, 0),
        "needs_review": summary.get(fuel_ingest.NEEDS_REVIEW, 0),
        "error": summary.get(fuel_ingest.ERROR, 0),
        "items": results,
    }


# --------------------------------------------------------------------------
# 原图读取（后台预览用）
# --------------------------------------------------------------------------


@router.get(
    "/issues/{notification_id}/file",
    summary="读取 OCR 异常对应的原图（管理后台预览）",
    dependencies=[Depends(require_admin)],
    name="get_issue_image_file",
)
def get_issue_image_file(notification_id: int, db: Session = Depends(get_db)):
    """按通知里存的路径读原图（用户 2026-11-22）。

    为什么不走 `/images/{image_id}/file`：
        那条路由依赖 `image_records` 表，而用户已经把图片关系改成
        「业务表/通知表自带 image_name」，`image_records` 正在移除。

        通知表本来就有 `file_path`（异常图当时的位置），直接读它即可，
        不用再 JOIN 任何图片表。老数据 `file_path` 为空时，
        退回「监控目录 + image_name」拼一次。

    ⚠ 2026-12-08（用户报「OCR异常管理 ID27 点处理和原图都不能显示图片」）：

        通知 #27 的 `file_path` / `image_name` / `image_hash` **全是 None**，
        但它的 `source_type=image_record`、`source_id=21`，
        而 `image_records#21` 的文件是**存在**的（实测 614906 字节）。

        也就是说：图片没丢，是**通知没记图片快照**。
        原来只试「file_path → 监控目录+image_name」两条路，
        两条都需要 image_name，而它是 None，于是直接 404。

        （为什么这条通知没快照：`charge_ingest_failed` 是「缺核心字段」
          的分支，它建通知时没走 `_image_snapshot()` —— 那是
          `charge_validation_failed` 才有的。见 `charging_ingest.py`。）

        ✅ 修法：`file_path` / `image_name` 都拿不到时，**回退查 image_records**。
           `source_type=image_record` + `source_id` 就是图片记录的主键，
           直接读那张记录的文件路径即可。
    """
    from ..services import image_store

    n = db.get(Notification, notification_id)
    if n is None:
        raise HTTPException(status_code=404, detail="通知不存在")

    path = None
    if n.file_path:
        path = Path(n.file_path)
        if not path.is_absolute():
            path = Path(config.DATA_DIR) / path

    if (path is None or not path.is_file()) and n.image_name:
        # 老数据兜底：用监控目录 + 文件名拼。
        # 业务类型无法从通知本身推断，按「充电订单」目录试（异常图绝大多数是充电）。
        try:
            from ..services import watch_settings

            base = watch_settings.get_path(db, "charge")
        except Exception:  # noqa: BLE001
            base = None
        if base:
            cand = Path(base) / n.image_name
            if cand.is_file():
                path = cand

    # ⚠ 2026-12-08：第三条路 —— 回退查 image_records。
    #
    #   适用于「图片还在，但通知没记快照」的情况（实测 #27）。
    #   这类通知的 `source_id` 就是 image_records 的主键。
    if (path is None or not path.is_file()) and n.source_type == "image_record" and n.source_id:
        from ..models import ImageRecord

        rec = db.get(ImageRecord, n.source_id)
        if rec is not None and rec.file_path:
            cand = Path(rec.file_path)
            if not cand.is_absolute():
                cand = Path(config.DATA_DIR) / cand
            if cand.is_file():
                path = cand

    # ⚠ 第四条路：上面都不行时，用 image_records 的文件名 + 该类型监控目录拼。
    #   有些老记录的 file_path 记的是相对路径或已失效的容器路径，
    #   但文件名是可靠的，重新拼一次通常能命中。
    if (path is None or not path.is_file()) and n.source_type == "image_record" and n.source_id:
        from ..models import ImageRecord
        from ..services import watch_settings

        rec = db.get(ImageRecord, n.source_id)
        if rec is not None and rec.file_name:
            kind = {
                "charge": "charge", "fuel": "fuel", "monthly": "monthly",
            }.get(rec.image_type or "", "charge")
            try:
                base = watch_settings.get_path(db, kind)
            except Exception:  # noqa: BLE001
                base = None
            if base:
                cand = Path(base) / rec.file_name
                if cand.is_file():
                    path = cand

    if path is None or not path.is_file():
        raise HTTPException(status_code=404, detail="图片文件不存在")

    return FileResponse(
        path,
        media_type=image_store.mime_of(path),
        headers={"Cache-Control": "no-cache"},
    )


@router.get(
    "/images/{image_id}/file",
    summary="读取图片原文件（旧接口，过渡期保留）",
    dependencies=[Depends(require_admin)],
    include_in_schema=False,
)
def get_image_file(image_id: int, db: Session = Depends(get_db)):
    """读原图（旧实现，依赖 image_records）。

    2026-11-22 起前端改用 `/issues/{id}/file`（不依赖图片表）。
    这个接口**仅为过渡期兼容**保留 —— 识别特征管理的「样图」还在用它。
    等 image_records 彻底移除时一并删除。
    """
    from ..services import image_store

    record = db.get(ImageRecord, image_id)
    if record is None:
        raise HTTPException(status_code=404, detail="图片记录不存在")

    path = image_store.resolve_image_path(record, config.DATA_DIR)
    if path is None:
        raise HTTPException(status_code=404, detail="图片文件不存在")
    return FileResponse(
        path,
        media_type=image_store.mime_of(path),
        headers={"Cache-Control": "no-cache"},
    )


# --------------------------------------------------------------------------
# OCR 异常管理（用户 2026-11-15）
#
# 定位：自动监控识别后无法入库的图片，人工核对原图 → 修正字段 → 确认入库。
# 列表数据源 = 通知表里「OCR 相关类别 + 未处理」的记录，处理完即消失。
# --------------------------------------------------------------------------

#: 视为「OCR 异常」的通知类别。处理方式与普通通知不同：
#: 需要在页面里核对原图、改字段、确认入库。
OCR_ISSUE_CATEGORIES: tuple[str, ...] = (
    "charge_ingest_failed",     # 充电订单缺核心字段
    "charge_duplicate",         # 充电订单疑似重复
    # 2026-12-02（用户）：「就算有异常也应该在 OCR 异常管理里通过处理按钮
    #   人工修正，不该在通知与异常。」
    #   验证未通过 = 解析出来了但数据不对，必须人工看图改字段，
    #   和「缺核心字段」是同一类待办，归这里。
    "charge_validation_failed",
    "monthly_month_missing",    # 月报年月未识别
    "monthly_exists",           # 同月已存在，不覆盖
    "monthly_fee_mismatch",     # 月报三项费用差额超阈值
    "monthly_mismatch",         # 月报汇总与明细不一致（2026-11-30 启动自检）
    "ocr_recognition",          # 未识别版式
    # 加油机照片（目录监控自动入库失败的三类）
    "fuel_ingest_failed",       # 三行数字没读全 / 金额自校验不通过
    "fuel_time_missing",        # 取不到拍摄时间（EXIF 与文件名都没有）
    "fuel_duplicate",           # 命中多条已有记录，无法自动区分
)


class ReviewPayload(BaseModel):
    """人工审核入库的请求体。

    只接收「人工修正后的字段值」，后端不再从 OCR 文本重新解析。
    字段名与业务表列名一致，前端按 image_type 决定传哪些。
    """

    model_config = ConfigDict(extra="forbid")

    #: 人工填写的字段值（键 = 数据库列名）
    fields: dict[str, Any] = Field(default_factory=dict)
    #: 处理备注，写入通知的 resolution_note
    note: str | None = Field(default=None, max_length=500)


@router.get(
    "/issues",
    summary="OCR 异常列表（管理后台）",
    dependencies=[Depends(require_admin)],
)
def list_ocr_issues(
    category: str | None = Query(None, description="按异常类别筛选"),
    keyword: str | None = Query(None, description="按文件名 / 原因搜索"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    status: str = Query(
        "pending",
        pattern="^(pending|ignored|all)$",
        description="pending=待处理（默认）；ignored=已忽略；all=全部。"
                    "用户 2026-11-18：点了忽略后就再也找不到那条，必须能查回来",
    ),
    db: Session = Depends(get_db),
):
    """列出 OCR 异常。

    默认只返回 `status = pending`（处理完就不再占着列表，用户 2026-11-15 要求）。
    **但 `ignored` 的记录必须能查回来** —— 用户 2026-11-18 反馈
    「把 #8 点了忽略，然后再也找不到了」。忽略是误操作时要有后悔药，
    所以加了 status 筛选（pending / ignored / all）。
    """
    from sqlalchemy import func, or_

    stmt = select(Notification).where(
        Notification.category.in_(OCR_ISSUE_CATEGORIES),
    )
    if status == "pending":
        stmt = stmt.where(Notification.status == notify.STATUS_PENDING)
    elif status == "ignored":
        stmt = stmt.where(Notification.status == notify.STATUS_IGNORED)
    # status == "all" → 不加状态条件
    if category:
        stmt = stmt.where(Notification.category == category)
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(
            or_(Notification.title.like(like), Notification.message.like(like))
        )

    total = db.execute(
        select(func.count()).select_from(stmt.subquery())
    ).scalar_one()

    rows = db.execute(
        stmt.order_by(Notification.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).scalars().all()

    items = []
    for n in rows:
        # 只有 source_type=image_record 的通知才有关联图片。
        # 例如 ocr_recognition 类异常来自「识别规则建议」（source_type=ocr_layout_rule），
        # 它没有图片，处理方式是去「识别特征管理」核对规则，不是在这里补字段。
        image = None
        if n.source_type == "image_record" and n.source_id:
            image = db.get(ImageRecord, n.source_id)
        # 2026-11-22：OCR 全文优先用通知自己存的那份（ocr_text），
        # 没有再查 ocr_text_cache（键是文件名）。不再读 ocr_results。
        # 文件名取通知的 image_name，老数据没有时退回图片记录的 file_name。
        _ocr_name = n.image_name or (image.file_name if image else None)
        _ocr_text = n.ocr_text
        if not _ocr_text:
            _ocr_text = ocr_cache.get_text(db, _ocr_name)
        _ocr_conf = ocr_cache.get_confidence(db, _ocr_name)
        items.append({
            "notification_id": n.id,
            "category": n.category,
            "severity": n.severity,
            # 状态字段（用户 2026-11-18）：前端操作列要按**行状态**决定显示
            # 「处理/忽略」还是「恢复」，所以必须把 status 一起返回。
            # 之前没返回，导致「全部」视图里已忽略的行仍显示「处理」按钮。
            "status": n.status,
            "title": n.title,
            "message": n.message,
            "created_at": n.created_at.isoformat() if n.created_at else None,
            "source_type": n.source_type,
            "source_id": n.source_id,
            "image_id": image.id if image else None,
            "image_type": image.image_type if image else None,
            "file_name": image.file_name if image else None,
            "image_status": image.status if image else None,
            "ocr_text": _ocr_text,
            "ocr_confidence": _ocr_conf,
            # 没有关联图片的异常（如版式建议规则），前端只显示「去处理」不显示原图/删除
            "has_image": image is not None,
            # 疑似重复：解析出「与哪条明细重复」，供前端做 /admin/charging?id=N 跳转
            # （用户 2026-11-18）。其它类别为 []。
            "duplicate_records": _duplicate_records_of(n, db),
        })

    return {
        "items": items,
        "meta": {"total": total, "page": page, "page_size": page_size},
        "stats": _issue_stats(db),
    }


def _duplicate_records_of(n, db: Session) -> list[dict]:
    """解析「这条异常与哪条明细重复」，供前端渲染跳转链接。

    用户 2026-11-18：
        「异常原因 疑似重复充电订单，未入库，增加显示和哪个明细重复，
          支持 /admin/charging?id=* 一键跳转」

    数据从哪来：`notifications` 表**没有 detail 列**，所以候选信息只能是
      (a) `message` 里的可读描述（人看）
      (b) 重新跑一次比对（机器用）

    这里选 (b)：拿这张图的 OCR 文本重新解析 + 与库中记录比对，
    取回 `DedupCandidate.record_id`。理由：
      * 不依赖 message 的文案格式（改文案不会让跳转失效）；
      * 老通知（当时没存候选）也能算出来，不用回填历史数据；
      * 代价是每次列表请求多跑几次解析 —— 只有 charge_duplicate 类才跑，
        而且只算这一页里的行，实测可接受。

    只在 category == charge_duplicate 时返回非空；其它一律 []。
    """
    if n.category != "charge_duplicate" or not n.source_id:
        return []

    from ..services import charging_dedup
    from ..services import charging_ingest

    record = db.get(ImageRecord, n.source_id)
    if record is None:
        return []

    text = charging_ingest._latest_ocr_text(db, n.source_id)
    if not text or not text.strip():
        return []

    try:
        ref, _src = charging_ingest._reference_date_for(record)
        # ⚠ 2026-11-30：改用 2.0 的通用解析器。
        #   原来走 `_matched_rule_name()` + `parse_by_content()`，
        #   那是 1.0 的「识别规则 → 专用解析器」机制，已删除。
        #   这里只需要「把 OCR 文本解析成一条记录」以便比对重复，
        #   用通用解析器（2.0 唯一的本地路径）即可。
        from ..services.generic_charging_parser import parse_generic_order

        parsed = parse_generic_order(text, reference_date=ref)
        if parsed is None:
            return []
        existing = [
            {c.key: getattr(row, c.key) for c in ChargingOrder.__table__.columns}
            for row in db.execute(select(ChargingOrder)).scalars().all()
        ]
        dedup = charging_dedup.detect_duplicate(
            parsed, existing, id_of=lambda o: o.get("id"))
    except Exception:  # noqa: BLE001 - 不让单个异常拖垮整个列表
        # ⚠ 必须记日志：这里最初是裸 `return []`，把「ChargingOrder 没导入」
        #   这种 NameError 悄悄吞掉了，表现为"功能没生效但也没报错"，
        #   排查了半小时。以后任何吞异常的地方都要留下痕迹。
        logger.exception(
            "解析重复候选失败（notification_id=%s, image_id=%s），本条退回只显示文案",
            getattr(n, "id", None), n.source_id,
        )
        return []

    out: list[dict] = []
    for c in dedup.candidates:
        if c.record_id is None:
            continue
        right = c.right or {}
        out.append({
            "record_id": c.record_id,
            "level": c.level,
            "total_amount": right.get("total_amount"),
            "energy_kwh": right.get("energy_kwh"),
            "charge_date": str(right.get("charge_date"))[:10] if right.get("charge_date") else None,
            "matched_fields": list(c.matched_fields or []),
            # 前端直接用它拼链接，避免各处自己拼
            "url": f"/admin/charging?id={c.record_id}",
        })
    return out

def _issue_stats(db: Session) -> dict:
    """异常统计：待处理 / 疑似重复 / 本周已处理。"""
    from datetime import timedelta

    from sqlalchemy import func

    from ..services.timeutil import now_local

    pending = db.execute(
        select(func.count(Notification.id)).where(
            Notification.category.in_(OCR_ISSUE_CATEGORIES),
            Notification.status == notify.STATUS_PENDING,
        )
    ).scalar_one()

    dup = db.execute(
        select(func.count(Notification.id)).where(
            Notification.category == "charge_duplicate",
            Notification.status == notify.STATUS_PENDING,
        )
    ).scalar_one()

    week_ago = now_local() - timedelta(days=7)
    done = db.execute(
        select(func.count(Notification.id)).where(
            Notification.category.in_(OCR_ISSUE_CATEGORIES),
            Notification.status.in_((notify.STATUS_RESOLVED, notify.STATUS_IGNORED)),
            Notification.resolved_at.is_not(None),
            Notification.resolved_at >= week_ago,
        )
    ).scalar_one()

    return {"pending": pending, "duplicate": dup, "done_this_week": done}


@router.get(
    "/issues/{notification_id}",
    summary="OCR 异常详情（含 OCR 文本与可编辑字段）",
    dependencies=[Depends(require_admin)],
)
def get_ocr_issue(notification_id: int, db: Session = Depends(get_db)):
    """取一条异常的完整信息，供处理弹窗使用。

    同时返回「OCR 解析出来的初值」和「该类型允许编辑的字段定义」，
    前端据此渲染表单并把初值填进输入框。
    """
    from ..services import monthly_parser

    n = db.get(Notification, notification_id)
    if n is None:
        raise HTTPException(status_code=404, detail="通知不存在")
    if n.category not in OCR_ISSUE_CATEGORIES:
        raise HTTPException(status_code=400, detail="该通知不属于 OCR 异常")

    image = None
    ocr_text = None
    confidence = None
    if n.source_type == "image_record" and n.source_id:
        image = db.get(ImageRecord, n.source_id)
        # 2026-11-22：先看通知里存的 ocr_text（异常图一定有），
        # 没有再查 ocr_text_cache（键是文件名）。不再读 ocr_results。
        if not ocr_text:
            ocr_text = n.ocr_text
        if not ocr_text and image is not None:
            ocr_text = ocr_cache.get_text(db, image.file_name)
        if image is not None:
            confidence = ocr_cache.get_confidence(db, image.file_name)

    image_type = image.image_type if image else None
    parsed: dict[str, Any] = {}

    # 用现有解析器把 OCR 文本解析成初值，填给前端做默认值
    if ocr_text:
        try:
            if image_type == "monthly":
                m = monthly_parser.parse_monthly_report(ocr_text)
                parsed = {k: v for k, v in m.mapped_fields().items() if v is not None}
                if m.max_trip_km is not None:
                    parsed["max_trip_km"] = m.max_trip_km
            elif image_type == "fuel":
                from ..services import fuel_ingest, fuel_parser
                from ..services.image_dates import infer_photo_datetime
                from ..services.image_store import resolve_image_path

                lines = fuel_ingest.latest_ocr_lines(db, image.id)
                if lines:
                    photo_dt, _source = infer_photo_datetime(
                        file_path=resolve_image_path(image, config.DATA_DIR),
                        file_name=image.file_name,
                    )
                    f = fuel_parser.parse_fuel_photo(lines, fuel_date=photo_dt)
                    for key in ("fuel_date", "fuel_grade", "amount",
                                "volume_liters", "paid_amount"):
                        value = (
                            f.fuel_date.isoformat(sep=" ") if key == "fuel_date" and f.fuel_date
                            else getattr(f, key, None)
                        )
                        if value is not None:
                            parsed[key] = value
                    # 机显单价只是牌价，绝不作为 unit_price 初值写库（M-08）；
                    # 放进 parsed 只为让人工核对时能看到"照片上显示的那个数"。
                    if f.displayed_unit_price is not None:
                        parsed["displayed_unit_price"] = f.displayed_unit_price
            else:
                from ..services.generic_charging_parser import parse_generic_order
                from ..services.image_dates import infer_reference_date

                ref, _ = infer_reference_date(
                    file_path=(config.DATA_DIR / image.file_path) if image and image.file_path else None,
                    file_name=image.file_name if image else None,
                )
                # ⚠⚠ 2026-12-08（用户报「OCR 异常管理 ID27 点处理后任何信息都没填入，
                #    所有编辑框全空白」）：
                #
                #   这里原来调的是 `charging_ingest.choose_parser(ocr_text)` ——
                #   那是 **1.0 的「识别规则 → 专用解析器」机制**，
                #   随 1.0 清理已经删掉了。这个属性现在不存在，
                #   于是每次执行都抛 `AttributeError: ... no attribute 'choose_parser'`，
                #   被下面那个 `except Exception: parsed = {}` **静默吞掉**。
                #
                #   表现：详情接口永远返回 `parsed = {}`
                #        → 前端所有编辑框空白
                #        → 而「试跑」页面走的是 ocr_pipeline（另一条路），
                #          它能解出字段，于是出现「试跑有值、处理页全空」的怪现象。
                #
                #   ✅ 直接用 2.0 唯一的分词路径 `parse_generic_order`。
                out = parse_generic_order(ocr_text, reference_date=ref)
                for attr in (
                    "order_no", "charge_date", "start_time", "end_time",
                    "total_amount", "electricity_fee", "service_fee",
                    "energy_kwh", "unit_price", "duration_minutes",
                    "start_soc", "end_soc", "soc_delta",
                    "station_name", "charger_id",
                ):
                    v = getattr(out, attr, None)
                    if v is not None:
                        parsed[attr] = v.isoformat() if hasattr(v, "isoformat") else v
        except Exception:  # noqa: BLE001 - 解析失败就让前端从空开始填
            # ⚠ 不能静默吞掉：这个 except 曾把「调用了已删除的
            #   choose_parser」这种结构性错误掩盖了整整一个版本。
            #   至少留一条日志，下次排查不用再猜。
            import logging

            logging.getLogger(__name__).exception(
                "OCR 异常 #%s 的详情解析失败（parsed 将为空）", notification_id
            )
            parsed = {}

    # 字段定义：告诉前端渲染哪些输入框、哪些必填
    if image_type == "monthly":
        field_defs = [
            {"key": "year", "label": "年份", "required": True, "type": "int"},
            {"key": "month", "label": "月份", "required": True, "type": "int"},
            {"key": "driving_mileage", "label": "行驶里程(km)", "required": False, "type": "float"},
            {"key": "hev_mileage", "label": "HEV里程", "required": False, "type": "float"},
            {"key": "driving_duration_hours", "label": "驾驶时长(h)", "required": False, "type": "float"},
            {"key": "driving_energy_kwh", "label": "行驶耗电(度)", "required": False, "type": "float"},
            {"key": "fuel_consumption_l", "label": "行驶耗油(L)", "required": False, "type": "float"},
            {"key": "app_reference_cost", "label": "APP总费用", "required": False, "type": "float"},
            {"key": "app_electricity_fee", "label": "APP电费", "required": False, "type": "float"},
            {"key": "app_fuel_fee", "label": "APP燃油费", "required": False, "type": "float"},
            {"key": "max_trip_km", "label": "最长里程(km)", "required": False, "type": "float"},
        ]
    elif image_type == "fuel":
        # 加油机照片：只有「时间 / 金额 / 升数」是入库必需的。
        # 标号读不到可以留空（规则 F-06：不猜）；实付是人工才能填的字段，
        # 填了会由后端按 M-08 反算单价，所以这里也允许一起填。
        field_defs = [
            {"key": "fuel_date", "label": "加油时间", "required": True, "type": "datetime"},
            {"key": "amount", "label": "加油金额(元)", "required": True, "type": "float"},
            {"key": "volume_liters", "label": "加油升数(L)", "required": True, "type": "float"},
            {"key": "fuel_grade", "label": "油品标号", "required": False, "type": "text"},
            {"key": "paid_amount", "label": "实付金额(元)", "required": False, "type": "float"},
            {
                "key": "displayed_unit_price",
                "label": "机显单价(元/L，仅参考，不写库)",
                "required": False,
                "type": "readonly",
            },
        ]
    else:
        field_defs = [
            {"key": "charge_date", "label": "日期", "required": True, "type": "date"},
            {"key": "total_amount", "label": "订单总额(元)", "required": True, "type": "float"},
            {"key": "energy_kwh", "label": "充电电量(度)", "required": True, "type": "float"},
            {"key": "start_time", "label": "开始时间", "required": False, "type": "datetime"},
            {"key": "end_time", "label": "结束时间", "required": False, "type": "datetime"},
            {"key": "order_no", "label": "订单编号", "required": False, "type": "text"},
            {"key": "electricity_fee", "label": "电费(元)", "required": False, "type": "float"},
            {"key": "service_fee", "label": "服务费(元)", "required": False, "type": "float"},
            {"key": "station_name", "label": "充电站", "required": False, "type": "text"},
            {"key": "charger_id", "label": "电桩编号", "required": False, "type": "text"},
            {"key": "start_soc", "label": "开始 SOC(%)", "required": False, "type": "int"},
            {"key": "end_soc", "label": "结束 SOC(%)", "required": False, "type": "int"},
            {"key": "duration_minutes", "label": "充电时长(分钟)", "required": False, "type": "float"},
        ]

    return {
        "notification": {
            "id": n.id,
            "category": n.category,
            "severity": n.severity,
            "title": n.title,
            "message": n.message,
            "status": n.status,
            "source_type": n.source_type,
            "source_id": n.source_id,
        },
        "image": {
            "id": image.id,
            "image_type": image_type,
            "file_name": image.file_name,
            "status": image.status,
        } if image else None,
        # 没有关联图片的异常（如「未识别版式」建议规则）：
        # 处理方式是去「识别特征管理」核对规则，不是在这里补字段。
        "no_image_hint": (
            None if image is not None else
            "这条异常没有关联图片（来自识别规则建议），请到「识别特征管理」核对特征词，或直接忽略。"
        ),
        "ocr_text": ocr_text,
        "ocr_confidence": confidence,
        "parsed": parsed,
        "field_defs": field_defs if image is not None else [],
        "existing": _existing_business_record(db, image, parsed, n),
    }


def _existing_business_record(db: Session, image, parsed: dict, notification=None) -> dict | None:
    """查出这条异常可能对应的已有业务记录。

    用途（用户 2026-11-18 重新设计处理弹窗后）：
        弹窗右侧新增「充电订单 #ID」栏，**只读展示库里已存在的那条订单**，
        方便与中间的「异常订单」（可编辑）逐字段对照。
        用户原话：「右侧：原始充电订单 … 展示原来已经存在的订单数据。所有数据只读」

    查找顺序（取到即返回）：
        1. **疑似重复通知的候选记录**（最准 —— 异常本身就指向了哪条重复）
        2. 按 `order_no` 精确匹配
        3. 都没有 → 返回 None，前端右侧显示「没有可对照的已有订单」

    返回字段比之前更全：原来只给 6 个，右侧栏要展示整条订单，
    所以补到 `ChargingOrder` 的全部业务列。
    """
    from ..models import ChargingOrder

    if image is None:
        return None

    def _payload(row):
        return {
            "type": "charging_order",
            "id": row.id,
            "fields": {
                "order_no": row.order_no,
                "charge_date": row.charge_date.isoformat() if row.charge_date else None,
                "start_time": row.start_time.isoformat() if row.start_time else None,
                "end_time": row.end_time.isoformat() if row.end_time else None,
                "total_amount": row.total_amount,
                "electricity_fee": row.electricity_fee,
                "service_fee": row.service_fee,
                "paid_amount": row.paid_amount,
                "energy_kwh": row.energy_kwh,
                "unit_price": row.unit_price,
                "duration_minutes": row.duration_minutes,
                "start_soc": row.start_soc,
                "end_soc": row.end_soc,
                "soc_delta": row.soc_delta,
                "station_name": row.station_name,
                "charger_id": row.charger_id,
                "note": row.note,
            },
        }

    # 1) 疑似重复：直接用通知里算好的候选记录 ID
    if notification is not None and notification.category == "charge_duplicate":
        for cand in _duplicate_records_of(notification, db):
            row = db.get(ChargingOrder, cand["record_id"])
            if row is not None:
                return _payload(row)

    # 2) 按订单号精确匹配
    order_no = parsed.get("order_no")
    if order_no:
        row = db.execute(
            select(ChargingOrder).where(ChargingOrder.order_no == str(order_no))
        ).scalars().first()
        if row is not None:
            return _payload(row)

    return None

@router.post(
    "/test-recognize",
    summary="OCR 人工测试：上传图片看能识别到什么（不写数据库）",
    dependencies=[Depends(require_admin)],
)
async def test_recognize(
    request: Request,
    kind: str = Query("charge", description="业务类型：charge / fuel / monthly"),
    file_name: str | None = Query(
        None, description="原始文件名（用于推断年份）"
    ),
    db: Session = Depends(get_db),
):
    """临时识别一张图片，返回 OCR 文本、命中规则、解析结果，**不创建任何记录、不落盘**。

    用户 2026-11-15：
      * 「上传一张照片，看看 OCR 到底能识别到什么」
      * 「不写 image_records，识别完直接展示文字」
      * 「在 OCR 人工测试页面添加一个命中了什么规则 命中了什么词」

    用户 2026-11-17：增加 `kind` 参数，供「新增记录」弹窗按业务类型解析：
      * `charge`  → 充电订单（猜版式）
      * `fuel`    → 加油机照片
      * `monthly` → APP 月报

    与 `/images/upload` 的区别：
      * 不写 image_records / ocr_results / processing_tasks
      * 不把原图存到 originals/（只在内存/临时目录里处理，用完即删）
    """
    import time as _time
    from pathlib import Path as _Path

    from ..services import ocr_engine

    raw = await request.body()
    if not raw:
        raise HTTPException(status_code=400, detail="上传内容为空")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"图片超过上限 {MAX_UPLOAD_BYTES // 1024 // 1024} MB",
        )

    content_type = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    if content_type not in ALLOWED_IMAGE_TYPES:
        raise HTTPException(
            status_code=415,
            detail=f"只接受 JPEG / PNG / WebP，收到 {content_type or '未知'}",
        )

    info = ocr_engine.engine_info()
    if not info.get("available"):
        raise HTTPException(status_code=503, detail="当前环境没有 OCR 引擎")

    ext = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}[content_type]

    # 写进临时目录，识别完立刻删；不进 originals，不占持久空间
    tmp_dir = config.DATA_DIR / "ocr-images" / ".incoming"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp = _Path(tmp_dir) / f"test_{int(_time.time() * 1000)}{ext}"
    tmp.write_bytes(raw)
    try:
        started = _time.time()
        result = ocr_engine.recognize_path(tmp)
        elapsed_ms = int((_time.time() - started) * 1000)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass

    if result is None:
        return {
            "text": "",
            "lines": [],
            "confidence": None,
            "engine": info.get("engine"),
            "elapsed_ms": elapsed_ms,
            "message": "OCR 没有识别出任何文字",
            "classify": None,
            "parsed": None,
        }

    lines = result.get("lines") or []
    conf = (
        sum(ln["score"] for ln in lines) / len(lines) if lines else None
    )
    text = result.get("text") or ""

    # ---- 版式分类已移除（2026-11-30 用户要求清理 1.0）----
    #
    # 原来这里会跑 `layout_rules.classify_text` 告诉测试者「命中了什么规则」。
    # 2.0 没有识别规则了，这个信息没有意义。
    # 保留 `classify: None` 是为了不破坏前端既有字段（它按需渲染）。
    classify_result = None

    # ---- 顺带解析一次，让测试能直接看到字段识别效果 ----
    parsed = None
    if text.strip():
        try:
            # parser 参数：用户 2026-11-19 要求「切换其他解析器重新解析」
            # ⚠ 2026-12-11（#87 / #102）：从文件名推年份传给解析器。
            #
            #   那些截图的日期只写「03月29日」、没有年份，
            #   而文件名带 `Screenshot_20260329_000000` → 可推出 2026年。
            #   不推的话解析器会把日期留空（不猜年份是红线），
            #   于是 start/end 全为 None。
            ref_for_parse = _reference_date_from_filename(file_name)
            parsed = _test_parse_preview(
                text, kind=kind, lines=lines, reference_date=ref_for_parse
            )
        except HTTPException:
            # 指定了未知解析器 → 把 400 原样抛给前端（提示可选清单）
            raise
        except Exception:  # noqa: BLE001
            parsed = None

    return {
        "kind": kind,
        "text": text,
        "line_count": len(lines),
        "confidence": conf,
        "engine": result.get("engine"),
        "elapsed_ms": elapsed_ms,
        "message": "识别完成（未保存任何记录）",
        "classify": classify_result,
        "parsed": parsed,
    }


def _classify_detail(text: str, rules) -> list[dict]:
    """算出每个规则对这段文字的命中词、排除词与得分。

    只用于「测试」展示：让人一眼看出为什么命中／为什么没命中。

    ⚠ 注意 `RuleView` 的字段是 `include` / `exclude` 两个**字符串列表**
      （由 load_rules 从关键词表聚合出来），**没有 `keywords` 属性**。
      曾经误写 `rule.keywords`，导致明细永远是 +0 空列表。
    """
    out: list[dict] = []
    # 与 classify_text 内部保持一致的归一化：去掉所有空白，避免「中国 石化」匹配不到
    norm_text = "".join((text or "").split()).lower()

    for rule in rules:
        hits_in: list[str] = []
        hits_ex: list[str] = []
        for word in getattr(rule, "include", []) or []:
            w = "".join((word or "").split()).lower()
            if w and w in norm_text:
                hits_in.append(word)
        for word in getattr(rule, "exclude", []) or []:
            w = "".join((word or "").split()).lower()
            if w and w in norm_text:
                hits_ex.append(word)
        score = len(hits_in) - len(hits_ex)
        out.append({
            "rule_id": rule.id,
            "rule_name": rule.name,
            "score": score,
            "include_hits": hits_in,
            "exclude_hits": hits_ex,
        })
    # 按分数降序，方便前端直接渲染
    out.sort(key=lambda x: (-x["score"], x["rule_id"]))
    return out


def _reference_date_from_filename(file_name):
    """从文件名推断截图日期（给只写「月日」的截图补年份）。

    ⚠⚠ 2026-12-11（#87 / #102）：用户报「重新识别 无法读取到
        充电开始后结束时间」。

        原因：这些截图写的是 `03月29日`（**无年份**），
        解析器严守红线「不猜年份」→ 日期留空 → start/end 全 None。
        而文件名里往往带完整日期：
            Screenshot_20260329_000000_...jpg  → 2026-03-29
            AlipayGphone_20260406172228.jpg    → 2026-04-06

    ⚠ 为什么这不算“猜”：文件名是**设备自己写的**截图时间，
        是确定的事实，不是拿当前日期凑一个。

    Returns:
        date 或 None（提取不到 / 非法日期就不猜）。
    """
    if not file_name:
        return None

    import re as _re
    from datetime import date as _date

    name = str(file_name)
    patterns = (
        r"(20\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])",           # YYYYMMDD
        r"(20\d{2})[-_](0[1-9]|1[0-2])[-_](0[1-9]|[12]\d|3[01])",   # YYYY-MM-DD
    )
    for pat in patterns:
        for m in _re.finditer(pat, name):
            y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if not (2020 <= y <= 2099):
                continue
            try:
                return _date(y, mo, d)
            except ValueError:
                continue
    return None


def _test_parse_preview(
    text: str,
    kind: str = "charge",
    lines: list[dict] | None = None,
    reference_date=None,
) -> dict | None:
    """测试用：按 `kind` 选解析器解析一次，返回字段预览。不写库。

    用户 2026-11-17：新增/编辑记录弹窗要「传图 → OCR → 填表单」，
    所以这里必须能按**业务类型**分别解析，而不是只会猜充电版式。

    Args:
        text: OCR 全文
        kind: `charge` / `fuel` / `monthly`
        lines: OCR 行（加油解析器需要坐标框）

    ⚠ 2026-11-30：`parser` 参数已移除 —— 解析器切换功能随 1.0 一起删除。

    Returns:
        `{"parser": ..., "fields": {...}, "warnings": [...]}`；解析不了返回 None。
    """
    if kind == "fuel":
        return _parse_preview_fuel(text, lines or [])
    if kind == "monthly":
        return _parse_preview_monthly(text)
    return _parse_preview_charge(text, reference_date=reference_date)


def _parse_preview_charge(text: str, reference_date=None) -> dict | None:
    """充电订单：用 2.0 的通用解析器解析。

    ⚠ 2026-11-30（用户）：**解析器切换功能已移除**。

        原来是「按内容猜版式 → 选专用解析器 / 通用解析器」，
        还带一个 `parser` 参数让人工强制指定（`shihua`/`echarge`/`generic`），
        供「OCR 人工测试」页做「切换解析器重新解析」对比。

        识别规则与专用解析器随 1.0 一起清理后，只剩 `generic_charging_parser`
        一条本地路径，也就没有「切换」可言了。
        正式流程是 `ocr_pipeline`（AI 优先，失败回退通用），
        但这里做的是**离线预览**，不花 AI 的钱，所以固定用通用解析器。

    Args:
        text: OCR 全文

    Returns:
        `{"parser", "fields", "warnings", "chosen_by"}`；解析不了返回 None。
    """
    from ..services.generic_charging_parser import parse_generic_order

    try:
        # ⚠ 2026-12-11（#87 / #102）：接受参考日期。
        #   只写「03月29日」的截图靠它补年份，
        #   否则日期留空 → start/end 全 None。
        out = parse_generic_order(text, reference_date=reference_date)
    except Exception:  # noqa: BLE001
        return None

    name = "generic"
    chosen_by = "generic"

    fields = {}
    for attr in (
        "order_no", "charge_date", "start_time", "end_time",
        "total_amount", "electricity_fee", "service_fee", "energy_kwh",
        "unit_price", "duration_minutes", "start_soc", "end_soc", "soc_delta",
        "station_name", "charger_id",
    ):
        v = getattr(out, attr, None)
        if v is not None:
            fields[attr] = v.isoformat() if hasattr(v, "isoformat") else v
    warns = list(getattr(out, "warnings", []) or [])

    # ⚠⚠ 2026-12-11（用户 ID86）：「拖入图片 没有识别到 高德红包的优惠。
    #   所以没有提供 实付的下拉填入按钮」
    #
    #   页面上明明写着：
    #       应付金额 12.36 / 高德红包 -1.24 / 实付金额 11.12
    #   但 `fields` 里**没有 paid_amount** —— 那是项目红线：
    #   实付金额只能人工写，绝不能程序自动填。
    #
    #   所以另开一个 `displayed` 块，**不进 fields**：
    #     · 前端据此在「实付金额」标签旁显示「图片上识别到：11.12」
    #       + 绿色向下箭头，**用户点一下才填入**。
    #     · 自动入库路径不读这个块，所以不会违反红线。
    displayed = {}
    dp = getattr(out, "displayed_paid", None)
    if dp is not None:
        displayed["paid_amount"] = dp
    ddisc = getattr(out, "displayed_discount", None)
    if ddisc is not None:
        displayed["discount"] = ddisc

    return {
        "parser": name,
        "parser_label": "通用解析器",
        "parser_desc": "2.0 唯一的本地解析路径（AI 不可用时的兜底）",
        "parser_kind": "通用",
        "fields": fields,
        "displayed": displayed,
        "warnings": warns,
        "chosen_by": chosen_by,
        # 空清单：前端下拉框会因此不显示「切换解析器」（已无意义）
        "available_parsers": [],
    }


def _parse_preview_monthly(text: str) -> dict | None:
    """APP 月报：用 monthly_parser 解析。

    ⚠ 只回**截图能提供的字段**；`charging_energy_kwh` / `charging_amount` /
    `fuel_amount` 属于账本口径（来自明细表），截图读不到，所以不返回。
    派生字段（HEV 里程、百公里电耗/油耗、哨兵耗电、油电总费用）
    由前端按规则计算，这里也不代算。
    """
    from ..services import monthly_parser

    try:
        out = monthly_parser.parse_monthly_report(text)
    except Exception:  # noqa: BLE001
        return None

    fields = {}
    for attr in (
        "year", "month", "driving_mileage", "ev_mileage", "hev_mileage",
        "driving_duration_hours", "driving_energy_kwh", "fuel_consumption_l",
        "app_reference_cost", "app_electricity_fee", "app_fuel_fee",
        "max_trip_km",
    ):
        v = getattr(out, attr, None)
        if v is not None:
            fields[attr] = v
    warns = list(getattr(out, "warnings", []) or [])
    return {"parser": "monthly", "fields": fields, "warnings": warns}


def _parse_preview_fuel(text: str, lines: list[dict]) -> dict | None:
    """加油机照片：用 fuel_parser。

    ⚠ 加油机是七段数码管，通用引擎（RapidOCR）读不准
    （实测金额 2/7、油量 1/7）。装了 PaddleOCR 时才建议启用自动识别，
    未装时前端只做预览、提示人工填写。

    ⚠ fuel_parser 需要**扁平行**（`x0/y0/x1/y1`），而 `ocr_engine` 给的是
    `box: [[x,y],...]` 四点框。这里必须先拍平，否则 parser 内部
    取 `a["x1"]` 会 KeyError（实测过）。
    """
    from ..services import fuel_parser

    def flatten(ln: dict) -> dict:
        if "x1" in ln:
            return ln
        box = ln.get("box") or []
        xs = [float(p[0]) for p in box if len(p) >= 2] or [0.0]
        ys = [float(p[1]) for p in box if len(p) >= 2] or [0.0]
        return {
            "text": ln.get("text", ""),
            "score": ln.get("score", 1.0),
            "x0": min(xs), "y0": min(ys),
            "x1": max(xs), "y1": max(ys),
        }

    src = lines or [
        {"text": ln, "score": 1.0, "box": []}
        for ln in (text or "").splitlines() if ln.strip()
    ]
    flat = [flatten(ln) for ln in src if (ln.get("text") or "").strip()]
    if not flat:
        return None

    try:
        out = fuel_parser.parse_fuel_photo(flat)
    except Exception:  # noqa: BLE001 - 解析失败不影响 OCR 结果展示
        return None

    fields = {}
    for attr in ("amount", "volume_liters", "fuel_grade", "fuel_date"):
        v = getattr(out, attr, None)
        if v is not None:
            fields[attr] = v.isoformat() if hasattr(v, "isoformat") else v
    warns = list(getattr(out, "warnings", []) or [])
    missing = list(getattr(out, "missing", []) or [])
    return {"parser": "fuel", "fields": fields, "warnings": warns, "missing": missing}


@router.post(
    "/issues/{notification_id}/review",
    summary="人工审核后入库（管理后台）",
    dependencies=[Depends(require_admin)],
)
def review_and_ingest(
    notification_id: int,
    payload: ReviewPayload,
    db: Session = Depends(get_db),
):
    """人工填好字段后直接入库，并把这条件异常通知置为「已处理」。

    ⚠ 关键点（用户 2026-11-15 确认）：
      这里**不复用** `/ingest`，因为那个接口是从 OCR 文本重新解析，
      会丢掉人工改的值。本接口直接拿人工填的 `fields` 写业务表。

    入库走现有模型（ChargingOrder / MonthlyReport），不新增业务写入路径。

    校验：
      * 必填字段为空 → 422，不写库
      * 月报缺年月 / 超出范围 → 422
      * 同月月报已存在 → 409，提示去月报管理手工改或点「忽略」
      * 加油：时间 / 金额 / 升数 必填，升数为 0 → 422
    """
    from ..models import ChargingOrder, FuelOrder, MonthlyReport

    n = db.get(Notification, notification_id)
    if n is None:
        raise HTTPException(status_code=404, detail="通知不存在")
    if n.category not in OCR_ISSUE_CATEGORIES:
        raise HTTPException(status_code=400, detail="该通知不属于 OCR 异常")
    if n.status != notify.STATUS_PENDING:
        raise HTTPException(status_code=409, detail="该异常已被处理过")

    image = db.get(ImageRecord, n.source_id) if n.source_id else None
    image_type = image.image_type if image else "charge"

    fields = dict(payload.fields or {})

    # ---- 按类型校验必填 ----
    if image_type == "monthly":
        for key, label in (("year", "年份"), ("month", "月份")):
            if fields.get(key) in (None, ""):
                raise HTTPException(status_code=422, detail=f"{label} 为必填，无法入库")
        try:
            year, month = int(fields["year"]), int(fields["month"])
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="年份/月份必须是整数")
        if not (2000 <= year <= 2100) or not (1 <= month <= 12):
            raise HTTPException(status_code=422, detail="年份或月份超出范围")

        exists = db.execute(
            select(MonthlyReport).where(
                MonthlyReport.year == year, MonthlyReport.month == month
            )
        ).scalars().first()

        # ⚠⚠ 2026-12-14（用户）：「只要充电或加油有一条明细，就自动添加一个月报表」
        #   → 于是审核月报异常时，该月很可能**已有一条自动建的空行**（APP 字段全空）。
        #   这种情况不能当“重复月报”报 409 —— 否则审核永远填不上里程。
        #
        #   判据与 `monthly_ingest` 一致：该月报的 APP 字段全为空 → 视为空行，允许补齐；
        #   有任一 APP 字段有值 → 仍报 409（不覆盖已有数据）。
        from ..services.monthly_ingest import SCREENSHOT_FIELDS

        def _is_blank(rep) -> bool:
            return all(getattr(rep, f, None) is None for f in SCREENSHOT_FIELDS)

        if exists is not None and not _is_blank(exists):
            raise HTTPException(
                status_code=409,
                detail=(
                    f"{year}-{month:02d} 的月报已存在（#{exists.id}）。"
                    f"按规则不自动覆盖，请到「月综合统计」手工修改，或点「忽略」关掉这条异常。"
                ),
            )
    elif image_type == "fuel":
        for key, label in (
            ("fuel_date", "加油时间"),
            ("amount", "加油金额"),
            ("volume_liters", "加油升数"),
        ):
            if fields.get(key) in (None, ""):
                raise HTTPException(status_code=422, detail=f"{label} 为必填，无法入库")
        try:
            if float(fields["volume_liters"]) <= 0:
                raise HTTPException(status_code=422, detail="加油升数必须大于 0")
            if float(fields["amount"]) <= 0:
                raise HTTPException(status_code=422, detail="加油金额必须大于 0")
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="加油金额/升数必须是数字")
        if fields.get("fuel_grade") not in (None, ""):
            grade = str(fields["fuel_grade"]).strip()
            if grade not in ("92", "95", "98"):
                raise HTTPException(
                    status_code=422,
                    detail="油品标号只能是 92 / 95 / 98（读不到就留空，不要随便填）",
                )
    else:
        for key, label in (
            ("charge_date", "日期"),
            ("total_amount", "订单总额"),
            ("energy_kwh", "充电电量"),
        ):
            if fields.get(key) in (None, ""):
                raise HTTPException(status_code=422, detail=f"{label} 为必填，无法入库")
        # 与核心三字段规则一致：金额/电量为 0 也算缺失
        for key, label in (("total_amount", "订单总额"), ("energy_kwh", "充电电量")):
            try:
                if float(fields[key]) == 0:
                    raise HTTPException(status_code=422, detail=f"{label} 不能为 0")
            except (TypeError, ValueError):
                raise HTTPException(status_code=422, detail=f"{label} 必须是数字")

    # ---- 写业务表 ----
    updated_existing = False
    try:
        if image_type == "monthly":
            allowed = {
                "year", "month", "driving_mileage", "hev_mileage", "ev_mileage",
                "driving_duration_hours", "driving_energy_kwh", "fuel_consumption_l",
                "app_reference_cost", "app_electricity_fee", "app_fuel_fee",
                "max_trip_km",
            }
            clean = {k: v for k, v in fields.items() if k in allowed and v not in (None, "")}
            # 用户 2026-11-22：「修正并入库 的图片和自动入库的同样处理，图片信息写入订单表」
            # 所以人工修正入库这条路径也要把图片名/哈希写进订单表。
            if image is not None:
                clean["image_name"] = image.file_name
                clean["image_hash"] = image.file_hash
            # ⚠⚠ 2026-12-14（用户）：若该月已有一条「自动建的空行」（APP 字段全空），
            #   则**补齐这一条**，而不是插入新行 ——
            #   否则会撞 UNIQUE(year, month) 约束，审核也永远填不上里程。
            #   判据与前面的 409 检查一致（同一个 `_is_blank`）。
            if exists is not None and _is_blank(exists):
                for key, value in clean.items():
                    setattr(exists, key, value)
                from ..services.timeutil import now_local as _now

                exists.updated_at = _now()
                db.flush()
                record = exists
                updated_existing = True
            else:
                record = MonthlyReport(**clean)
            business_type = "monthly_report"
        elif image_type == "fuel":
            from datetime import datetime as _dt

            from ..services.fuel_pricing import derive_unit_price

            # 只接受业务表真实存在的列（机显单价不是列，绝不写库，见 M-08）
            allowed = {"fuel_date", "fuel_grade", "amount", "paid_amount", "volume_liters"}
            clean = {k: v for k, v in fields.items() if k in allowed and v not in (None, "")}
            if isinstance(clean.get("fuel_date"), str):
                clean["fuel_date"] = _dt.fromisoformat(clean["fuel_date"].replace(" ", "T")[:19])
            if "fuel_grade" in clean:
                clean["fuel_grade"] = str(clean["fuel_grade"]).strip() or None
            # 单价永远由后端按 M-08 反算（实付优先，否则金额），不接受前端传值
            clean["unit_price"] = derive_unit_price(
                clean.get("paid_amount"), clean.get("amount"), clean.get("volume_liters")
            )
            record = FuelOrder(**clean)
            business_type = "fuel_order"
        else:
            from datetime import datetime as _dt

            allowed = {
                "charge_date", "start_time", "end_time", "total_amount",
                "electricity_fee", "service_fee", "energy_kwh", "order_no",
                "station_name", "charger_id", "start_soc", "end_soc",
                "duration_minutes", "unit_price",
            }
            clean = {k: v for k, v in fields.items() if k in allowed and v not in (None, "")}
            if isinstance(clean.get("charge_date"), str):
                clean["charge_date"] = _dt.fromisoformat(clean["charge_date"][:19])
            for tk in ("start_time", "end_time"):
                if isinstance(clean.get(tk), str):
                    clean[tk] = _dt.fromisoformat(clean[tk][:19])
            # ⚠ 2026-12-03：人工修正入库时也要算 SOC 增量。
            #
            #   原来 `allowed` 里只有 start_soc / end_soc，**没有 soc_delta**，
            #   而 `ChargingOrder(**clean)` 会把它留成 None ——
            #   于是「OCR 异常管理里填了开始/结束 SOC 并确认入库」的记录，
            #   soc_delta 永远是空的（和编辑弹窗那个 bug 是同一类问题）。
            #
            #   口径与解析器、编辑接口一致：end_soc − start_soc，2 位小数。
            #   缺一半就是 None，不编造 0。
            _s, _e = clean.get("start_soc"), clean.get("end_soc")
            if _s is not None and _e is not None:
                try:
                    clean["soc_delta"] = round(float(_e) - float(_s), 2)
                except (TypeError, ValueError):
                    pass

            # ⚠ 2026-12-08（用户报「处理异常 #27 输入开始和结束时间之后
            #   不会自己计算充电时长」）：
            #
            #   和 soc_delta 完全同一类问题 —— `allowed` 里有 duration_minutes，
            #   但那只接受**前端传上来的值**；人工在界面上只改了起止时间时，
            #   时长字段没被填，于是 `ChargingOrder(**clean)` 把它留在 None。
            #
            #   所以这里主动按起止时间算一次。
            #   口径与解析器、编辑接口完全一致（共用 `derive_duration_minutes`）。
            #
            # ⚠ 算不出来时不动 `clean`：
            #   `duration_minutes` 是 NOT NULL 列，塞 None 会 IntegrityError。
            #   若前端也没传，下面还有一道兜底（补 0 之外的合理值）——
            #   见 `_ensure_duration_not_null()`。
            _st, _et = clean.get("start_time"), clean.get("end_time")
            if _st is not None and _et is not None:
                from .charging import derive_duration_minutes

                derived = derive_duration_minutes(_st, _et)
                if derived is not None:
                    clean["duration_minutes"] = derived

            record = ChargingOrder(**clean)
            business_type = "charge_order"

        # 用户 2026-11-22：
        #   「修正并入库 的图片和自动入库的同样处理，图片信息写入订单表」
        # 这里必须在 db.add 之前把图片信息补进字段，否则人工入库的记录没有
        # image_hash —— 订单编辑页会看不到原图，哈希判重也找不到它。
        if image is not None:
            record.image_name = image.file_name
            record.image_hash = image.file_hash

        # ⚠ 2026-12-01（用户报「今天自动入库的订单，详情里显示不出 OCR 原文」）：
        #   人工审核入库这条路径也必须写 `ocr_data`，否则「修正并入库」出来的
        #   订单和自动入库的行为不一致（一个有一原文、一个没有）。
        #
        #   原文来源优先级：
        #     ① 通知里带的 `ocr_text`（这张图入库失败/需修正时的识别结果）
        #     ② `ocr_text_cache` 里这张图的缓存原文（兜底）
        #   都没有就留空 —— 不编造。
        if not getattr(record, "ocr_data", None):
            raw = (n.ocr_text or "").strip()
            if not raw and image is not None and image.file_name:
                from ..services import ocr_cache

                raw = (ocr_cache.get_text(db, image.file_name) or "").strip()
            if raw:
                record.ocr_data = raw[:4000]

        db.add(record)
        db.flush()

        n.status = notify.STATUS_RESOLVED
        n.resolved_at = _now_local()
        n.resolution_note = payload.note or "人工核对后入库"

        # 2026-11-22：不再写 processing_tasks（表已废弃并移除）。
        # 图片状态在下面统一维护；「入到哪条业务记录」由 record.image_hash 表达。
        if image is not None:
            image.status = "ingested"
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        raise HTTPException(status_code=500, detail=f"入库失败已回滚：{exc}")

    if business_type == "monthly_report":
        kind = "月报"
        when = f"{record.year:04d}-{record.month:02d}"
        amount = None
        energy_kwh = None
    elif business_type == "fuel_order":
        kind = "加油记录"
        when = record.fuel_date
        amount = record.amount
        energy_kwh = None
    else:
        kind = "充电订单"
        when = record.charge_date
        amount = record.total_amount
        energy_kwh = record.energy_kwh
    if updated_existing:
        audit_log.log_record_updated(
            kind, record.id,
            detail=(
                f"人工审核补齐 · "
                f"{audit_log.record_brief(when=when, amount=amount, energy_kwh=energy_kwh)}"
            ),
        )
    else:
        audit_log.log_record_created(
            kind, record.id, source="人工审核入库",
            when=when, amount=amount, energy_kwh=energy_kwh,
        )

    return {
        "ok": True,
        "record_id": record.id,
        "business_type": business_type,
        "notification_id": n.id,
        "message": "已入库，异常已标记为已处理",
    }


@router.post(
    "/issues/{notification_id}/ignore",
    summary="忽略一条 OCR 异常（管理后台）",
    dependencies=[Depends(require_admin)],
)
def ignore_issue(
    notification_id: int,
    payload: ReviewPayload | None = None,
    db: Session = Depends(get_db),
):
    """忽略这条异常。

    用户 2026-11-15 确认方案 B：忽略时通知一起置为已忽略，通知中心不再堆积。
    """
    n = db.get(Notification, notification_id)
    if n is None:
        raise HTTPException(status_code=404, detail="通知不存在")
    if n.category not in OCR_ISSUE_CATEGORIES:
        raise HTTPException(status_code=400, detail="该通知不属于 OCR 异常")

    n.status = notify.STATUS_IGNORED
    n.resolved_at = _now_local()
    n.resolution_note = (payload.note if payload and payload.note else None) or "人工决定忽略"
    db.commit()
    return {"ok": True, "notification_id": n.id, "status": n.status}


@router.post(
    "/issues/{notification_id}/restore",
    summary="把已忽略的 OCR 异常恢复为待处理（管理后台）",
    dependencies=[Depends(require_admin)],
)
def restore_issue(
    notification_id: int,
    db: Session = Depends(get_db),
):
    """撤销「忽略」，让这条异常重新回到待处理列表。

    用户 2026-11-18：「把 OCR 异常管理通知 ID8 点了忽略，然后再也找不到了。」

    原因：列表原来把 `status == pending` 写死，忽略后这条记录在**任何界面**
    都不再出现（数据还在库里，但看不到也点不了）。误点一次就没救 —— 这是缺陷。

    现在提供两条后悔路：
      1. 列表加 `status=ignored` 筛选，能查回已忽略的记录（只读查看）
      2. 本接口把它**恢复成 pending**，重新走正常处理流程

    只重置状态相关字段，不动任何业务数据（charging_orders / monthly_reports 等）。
    """
    n = db.get(Notification, notification_id)
    if n is None:
        raise HTTPException(status_code=404, detail="通知不存在")
    if n.category not in OCR_ISSUE_CATEGORIES:
        raise HTTPException(status_code=400, detail="该通知不属于 OCR 异常")
    if n.status != notify.STATUS_IGNORED:
        raise HTTPException(
            status_code=409,
            detail=f"只有「已忽略」的异常可以恢复，当前状态是 {n.status}",
        )

    n.status = notify.STATUS_PENDING
    n.resolved_at = None
    n.resolution_note = None
    db.commit()
    return {"ok": True, "notification_id": n.id, "status": n.status}


def _has_business_record(db: Session, image: ImageRecord) -> int | None:
    """这张图是否已经入库成某条业务记录？返回该记录 id，没有则 None。

    用途（用户 2026-11-22）：
        删除 OCR 异常时可以连图片一起删 —— 因为这些图本来就是坏图。
        但如果它其实**已经成功入库**（订单表/加油表/月报表有对应记录），
        删掉原图会让那条业务记录失去凭证，所以这种情况只删异常、保留图片。
    """
    if image is None:
        return None
    from ..services import image_link

    hits = image_link.records_referencing(db, image.file_name, image.file_hash)
    return hits[0][1] if hits else None


@router.delete(
    "/issues/{notification_id}",
    summary="删除一条 OCR 异常（合并版：删通知 + 可选删图片）",
    dependencies=[Depends(require_admin)],
)
def delete_issue(
    notification_id: int,
    db: Session = Depends(get_db),
    drop_image: bool = Query(
        False,
        description="是否同时删除关联图片记录（默认只删通知）",
    ),
    drop_file: bool = Query(
        False,
        description="配合 drop_image：是否连 NAS 上的原图文件一起删。"
                    "目录监控来的图默认不删文件，避免动用户照片",
    ),
):
    """删除一条 OCR 异常。**一个按钮管两件事**（用户 2026-11-22）。

    用户原话：
        「我发现现在有 删除和删除通知2种，合并成一个，加入删除图片的复选框。」

    历史背景（为什么之前是两个）：
        2026-11-19 用户点「删除」后反馈「实际没删除」。当时只有删图片的接口，
        删完图片通知还在，列表把 `has_image` 置 false、前端又把按钮绑在
        `has_image` 上，于是那条通知变成删不掉也看不到原图的死循环。
        修法是加了个"没图就删通知"的分支 —— 但界面文案在
        「删除」和「删除通知」之间跳来跳去，用户觉得混乱。

    现在合并：**永远删这条通知**，图片是否一起删由 `drop_image` 决定。

    Args:
        drop_image: true = 同时删 image_records 记录（以及 ocr_results、
            processing_tasks 里的引用）。
        drop_file: 仅当图片是**我们存的**（originals/ 或监控目录里由后台上传的）
            才真的删文件；用户自己放进监控目录的原图默认不动。
    """
    n = db.get(Notification, notification_id)
    if n is None:
        raise HTTPException(status_code=404, detail="通知不存在")
    if n.category not in OCR_ISSUE_CATEGORIES:
        raise HTTPException(status_code=400, detail="该通知不属于 OCR 异常，不能在此删除")

    result: dict = {
        "ok": True,
        "notification_id": n.id,
        "category": n.category,
        "image_deleted": None,
        "file_deleted": None,
    }

    # ① 先处理图片（顺序很重要：图片记录删了，通知里的 source_id 就找不到对象了）
    if drop_image and n.source_type == "image_record" and n.source_id:
        from ..services import image_store

        img = db.get(ImageRecord, n.source_id)
        if img is not None:
            from ..services import image_store as _store

            managed = not _store.is_monitored_path(img, config.DATA_DIR)
            path = None
            try:
                path = _store.resolve_image_path(img, config.DATA_DIR)
            except Exception:  # noqa: BLE001
                path = None

            # 删文件的口径（用户 2026-11-22 明确）：
            #   「OCR异常管理里的图片都是异常或者重复的，删除时候如果勾选
            #     删除图片就连通知带图片一起删；如果确认修正并入库了，
            #     就关联订单了，订单表已有哈希，也不用删。」
            #
            # 所以这里**不再区分**「系统存的」还是「监控目录的」——
            # 能出现在 OCR 异常管理里的图，本身就是判重复/缺字段的坏图，
            # 用户勾了「同时删除这张图片」就是要清掉它，包括文件。
            #
            # ⚠ 但仍有一道保护：这张图**已经入库为业务记录**时不允许删文件。
            #    那种情况异常早该 resolved、不该还挂在待处理列表里；
            #    万一还挂着，删了会让订单失去原图。这种条目只删通知、不动文件。
            already_ingested = _has_business_record(db, img)
            if already_ingested:
                result["file_skipped"] = (
                    f"这张图已关联业务记录 #{already_ingested}，"
                    "为避免订单丢失原图，只删除异常记录、保留图片。"
                )
            elif path and path.is_file() and drop_file:
                try:
                    path.unlink()
                    result["file_deleted"] = str(path)
                except OSError as exc:
                    result["file_error"] = f"删文件失败：{exc}"

            # 连带清理引用
            # （processing_tasks / ocr_results 都已在 2026-11-22 移除）
            ocr_cache.delete(db, img.file_name)
            db.delete(img)
            result["image_deleted"] = n.source_id

    # ② 再删通知本身
    db.delete(n)
    db.commit()

    msg = "异常已删除"
    if result["image_deleted"]:
        msg += "（含图片记录）"
    if result["file_deleted"]:
        msg += "，原图文件已删除"
    result["message"] = msg
    return result


@router.delete(
    "/issues/{notification_id}/notification-only",
    summary="只删通知、保留图片（兼容旧行为）",
    dependencies=[Depends(require_admin)],
    include_in_schema=False,
)
def delete_issue_only(notification_id: int, db: Session = Depends(get_db)):
    """兼容入口：等价于 `?drop_image=false`。"""
    return delete_issue(notification_id, db=db, drop_image=False, drop_file=False)


@router.delete(
    "/issues/{notification_id}/legacy-remove",
    summary="（旧）删除一条 OCR 异常通知（管理后台）",
    dependencies=[Depends(require_admin)],
    include_in_schema=False,
)
def delete_issue(notification_id: int, db: Session = Depends(get_db)):
    """删除一条 OCR 异常通知本身（不动图片、不动业务数据）。

    为什么需要这个接口（用户 2026-11-19）：
        用户点「删除」后反馈「实际没删除」。根因是当时**只有删图片的接口**
        （`DELETE /ocr/images/{id}`），删完图片后通知还留在库里，
        而列表接口因为拿不到图片把 `has_image` 置成 false，
        前端又把「删除」按钮绑在 `has_image` 上 ——
        于是那条通知既删不掉（没按钮了）也看不到原图，成了死循环。

    与 `DELETE /ocr/images/{id}` 的分工：
        * 有图    → 用那个（连图片记录、识别结果、任务一起删）
        * 没图/只想清掉这条提示 → 用这个

    只允许删 OCR 异常类通知，避免误删业务通知（如入库成功提示）。
    """
    n = db.get(Notification, notification_id)
    if n is None:
        raise HTTPException(status_code=404, detail="通知不存在")
    if n.category not in OCR_ISSUE_CATEGORIES:
        raise HTTPException(status_code=400, detail="该通知不属于 OCR 异常，不能在此删除")

    info = {
        "id": n.id,
        "category": n.category,
        "title": n.title,
        "source_id": n.source_id,
    }
    db.delete(n)
    db.commit()
    return {"ok": True, "deleted": info, "message": "通知已删除"}


@router.delete(
    "/images/{image_id}",
    summary="删除图片记录（管理后台）",
    dependencies=[Depends(require_admin)],
)
def delete_image(image_id: int, db: Session = Depends(get_db), drop_file: bool = False):
    """删除一张图片：数据库记录 +（可选）物理文件。

    用户 2026-11-15 要求：「必须要有删除照片功能，避免 NAS 残留垃圾图片」。

    两种来源的处理不同（必须区分，否则会删掉用户的原始照片）：
      * 手工上传的图（文件在系统自己的 `originals/` 里）→ 连文件一起删；
      * 目录监控的图（文件是用户目录里的原图）→ 默认只删除图片台账记录、保留磁盘文件；
        显式传 `drop_file=true` 才同时删除文件。订单编辑页的「删除图片」走独立的 purge 接口。
    """
    from ..services import image_store

    record = db.get(ImageRecord, image_id)
    if record is None:
        raise HTTPException(status_code=404, detail="图片记录不存在")

    managed = not image_store.is_monitored_path(record, config.DATA_DIR)
    removed_files: list[str] = []
    if managed or drop_file:
        target = image_store.resolve_image_path(record, config.DATA_DIR)
        if target is not None:
            try:
                target.chmod(0o644)  # 上传的原件是只读的，先解除
            except OSError:
                pass
            try:
                target.unlink()
                removed_files.append(str(target))
            except OSError:
                pass

    info = {
        "id": record.id,
        "file_name": record.file_name,
        "image_type": record.image_type,
        "kept_source_file": (not managed and not drop_file),
    }

    # 2026-11-22：清掉 OCR 缓存（键是文件名）
    ocr_cache.delete(db, record.file_name)
    # ocr_results 已于 2026-11-22 移除（文本已迁到 ocr_text_cache）
    # processing_tasks 已于 2026-11-22 移除，这里不需要再清理它的引用。

    # 关联的 OCR 异常通知必须一起删（用户 2026-11-19）
    #
    # 用户反馈：「通知ID15点了删除，实际没删除，然后 ID11 12 14 15 的操作列
    #            变成只有 处理 忽略」。
    #
    # 根因：删除只删了 image_records，通知和它的 source_id 留在库里。
    # 于是列表接口拿不到图片（image=None）→ has_image=False →
    # 前端按 has_image 决定按钮，就变成了"只有处理/忽略"，
    # 而"删除"按钮本身也是 has_image 控制的 —— 用户再也没法点删除了
    # （成了死循环：越删越没有删除按钮）。
    #
    # 只删 OCR 异常类通知，不动别的业务通知（例如 ingest_success）。
    for row in db.execute(
        select(Notification).where(
            Notification.source_type == "image_record",
            Notification.source_id == image_id,
            Notification.category.in_(OCR_ISSUE_CATEGORIES),
        )
    ).scalars().all():
        db.delete(row)

    # 必须先 flush 子表删除，否则删除父记录时外键校验会失败
    # （SQLAlchemy 默认按 mapper 顺序发语句，这里显式 flush 保证顺序）
    db.flush()
    db.delete(record)
    db.commit()

    message = "图片及其识别记录已删除，业务数据未受影响"
    if info["kept_source_file"]:
        message += "（用户目录里的原始照片未删除）"
    return {
        "ok": True,
        "deleted": info,
        "removed_files": removed_files,
        "message": message,
    }

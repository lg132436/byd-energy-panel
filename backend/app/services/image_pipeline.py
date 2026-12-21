"""图片识别管线：OCR → 按类型入库。

⚠ 2026-11-30（用户）：**版式归类已移除**。

    用户原话：
        「1.0 的流程已经全部停用了，OCR异常管理里面怎么还有这个通知？
          现在把1.0相关的 界面 功能代码全部清理吧」

    这条流程原来是「OCR → 版式归类 → 按类型入库」，
    其中「版式归类」属于 1.0（查 `ocr_layout_rules` 识别规则，
    没命中就发「请手动新建识别规则」的通知）。
    2.0 的解析在 `ocr_pipeline`（AI / 通用解析器 + 本地验证），
    不需要也不该再跑归类。

    现在这里只剩「OCR + 按图片类型调对应入库函数」。

为什么单独抽一个模块
-------------------
原来这段逻辑（`_recognize_and_classify`）写在 `routers/ocr.py` 里，
只有「后台手工上传」一条路径用。目录监控要在**后台线程**里跑同一条流程，
如果在 watcher 里另写一份，就会出现「手工上传」和「自动监控」两套行为。

所以：OCR、按类型入库都只在这里实现一次，
路由与目录监控都调用它。
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import config
from ..models import ImageRecord
from . import (
    charging_ingest,
    fuel_ingest,
    monthly_ingest,
    ocr_cache,
    ocr_engine,
    paddle_engine,
)
from .image_store import resolve_image_path
from .timeutil import now_local

#: 每个业务类型的入库函数
INGESTORS: dict[str, Any] = {
    "charge": charging_ingest.ingest_image,
    "monthly": monthly_ingest.ingest_monthly_image,
    "fuel": fuel_ingest.ingest_image,
}


def choose_engine(image_type: str | None) -> tuple[str, object]:
    """按图片业务类型选 OCR 引擎。

    为什么加油机照片要用不同的引擎
    ------------------------------
    加油机是七段数码管，通用引擎读不准（RapidOCR 实测金额 2/7、油量 1/7）；
    PaddleOCR 在同一批样本上是 20/21。

    **但 PaddleOCR 是可选功能**（用户 2026-11-15 要求）：默认不装依赖、
    不启用；在后台「数据源目录监控 → 加油机照片」里下载启用后才生效。
    没装时这里自动退回 RapidOCR —— 识别结果会很差，
    但加油机解析器有闸门，会老老实实转人工，不会写脏数据。

    Returns:
        (引擎名, 引擎模块)。模块都提供 `recognize_path` / `engine_info`。
    """
    if image_type == "fuel" and paddle_engine.available(config.DATA_DIR):
        return paddle_engine.ENGINE_NAME, paddle_engine
    return ocr_engine.ENGINE_NAME, ocr_engine


def recognize_image(db: Session, record: ImageRecord, *, classify: bool = True) -> dict:
    """对一张已登记图片执行「OCR → 归类 → 未命中就建议新规则」。

    Args:
        classify: 是否跑版式归类。充电订单 True；
            月报 / 加油机照片传 False —— 它们必然命中不了充电版式规则，
            跑归类只会平白生成「未知版式」建议规则和通知，属于噪音。

    Returns:
        {status, matched_rules, suggested_rule, ocr_available, message, engine}
    """
    engine_name, engine = choose_engine(record.image_type)
    info = engine.engine_info(config.DATA_DIR)
    if not info["available"]:
        return {
            "status": record.status or "pending_ocr",
            "matched_rules": [],
            "suggested_rule": None,
            "ocr_available": False,
            "engine": engine_name,
            "message": "图片已入库，但当前环境没有 OCR 引擎，未做识别。",
        }

    path = resolve_image_path(record, config.DATA_DIR)
    if path is None:
        record.status = "ocr_failed"
        db.commit()
        return {
            "status": record.status,
            "matched_rules": [],
            "suggested_rule": None,
            "ocr_available": True,
            "engine": engine_name,
            "message": "图片文件不存在或不可读，未做识别。",
        }

    # 两个引擎的 `recognize_path(path, data_dir=None)` 签名一致：
    # 增强引擎要知道依赖/模型装在哪，通用引擎忽略这个参数。
    result = engine.recognize_path(path, config.DATA_DIR)
    if result is None or not result["text"].strip():
        record.status = "ocr_failed"
        db.commit()
        return {
            "status": record.status,
            "matched_rules": [],
            "suggested_rule": None,
            "ocr_available": True,
            "engine": engine_name,
            "message": "OCR 执行了但没识别出文字，请检查图片是否清晰。",
        }

    store_ocr_result(db, record, result)
    record.status = "ocr_done"
    db.commit()

    # ⚠ 2026-11-30（用户）：这里原来还在跑 1.0 的「版式归类」——
    #
    #     rules = layout_rules.load_rules(...)        ← 查 ocr_layout_rules
    #     verdict = layout_rules.classify_text(...)
    #     if not matched_rules:
    #         layout_suggest.suggest_rule_for_image() ← 发「未识别版式」通知
    #
    #   用户看到通知里写着「发现未识别版式，请手动新建识别规则」，
    #   问「1.0 的流程已经全部停用了，OCR 异常管理里面怎么还有这个通知？」
    #
    #   原因就是这个：监控扫描走 `run_pipeline` → `recognize_image`，
    #   2.0 的解析在 `ocr_pipeline`（AI/通用解析器），
    #   但这里还留着 1.0 的归类逻辑，没命中就发通知。
    #
    #   现已整段移除。2.0 的「未识别」只由 `ocr_pipeline` 的验证层决定
    #   （验证不通过 → 通知「待人工修正」，带原文和字段，可反哺）。
    #
    # `classify` 参数保留只为**向后兼容签名**（routers/ocr.py 还在传），
    # 内部已不再使用 —— 版式归类随识别规则体系一起废弃。
    _ = classify
    return {
        "status": record.status,
        # 保留这两个键是因为 routers/ocr.py 的响应结构里还在读，
        # 但值恒为空 —— 2.0 不再有「规则」概念。
        "matched_rules": [],
        "suggested_rule": None,
        "ocr_available": True,
        "engine": engine_name,
        "message": f"识别完成（{engine_name}）。",
    }


def store_ocr_result(db: Session, record: ImageRecord, result: dict) -> None:
    """写入 OCR 原文与逐行坐标（同一张图重复识别时覆盖旧结果）。

    **2026-11-22 改造**：不再写 `ocr_results`（那张表用 image_id 关联，
    而 image_id / image_records 正在移除）。改为写 `ocr_text_cache`，
    键是**文件名**，跟业务表 / 通知表的 image_name 同口径。

    为什么要覆盖：重复识别时若追加，文本会叠加，
    导致「特征词命中数」虚高、金额重复计数（这坑踩过）。
    """
    ocr_cache.save(
        db,
        record.file_name or "",
        engine=result.get("engine"),
        text=result.get("text") or "",
        # 逐行保留坐标：加油机照片解析要按「标签锚点 + 位置」定位数字行
        lines=result.get("lines") or [],
    )


def ingest_by_type(db: Session, record: ImageRecord) -> dict:
    """按图片业务类型调用对应的入库函数。

    图片类型由**所在目录**决定（《总开发流程》7.2），这里不做内容判断。
    未知类型直接返回 skipped，不猜测。
    """
    fn = INGESTORS.get(record.image_type or "")
    if fn is None:
        return {
            "status": "skipped",
            "message": f"图片类型 {record.image_type!r} 没有对应的入库流程",
        }
    return fn(db, record.id).as_dict()


def run_pipeline(db: Session, record: ImageRecord, *, do_ingest: bool = True) -> dict:
    """完整流程：OCR（必要时归类）→ 入库。目录监控与批量接口共用。"""
    classify = (record.image_type or "") == "charge"
    outcome = recognize_image(db, record, classify=classify)
    if not outcome.get("ocr_available"):
        return {"recognized": outcome, "ingest": None}

    recognized_ok = outcome.get("status") in ("ocr_done", "classified")
    ingest = None
    if do_ingest and recognized_ok:
        db.refresh(record)
        ingest = ingest_by_type(db, record)
    return {"recognized": outcome, "ingest": ingest}


__all__ = [
    "INGESTORS",
    "ingest_by_type",
    "recognize_image",
    "run_pipeline",
    "store_ocr_result",
]

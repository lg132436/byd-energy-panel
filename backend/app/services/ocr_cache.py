"""OCR 文本缓存的读写（用户 2026-11-22）。

为什么有这个模块
----------------
用户决定移除 `ocr_results`（它用 `image_id` 关联 `image_records`），
但 OCR 跑完到「判定入库 / 判定异常」之间有一个**中间态**：
这时候还没有业务记录、也还没有异常通知，OCR 文本得有地方放。

所以新建 `ocr_text_cache`，键从 `image_id` 改成 **`file_name`**，
跟业务表 / 通知表的 `image_name` 完全同口径。

语义
----
* **只保留每张图最新一次的结果**（重跑覆盖，不累积）。
  累积会让特征词命中数虚高、金额被重复计数（这坑 `ocr_results` 时代踩过）。
* 可以随时清空 —— 清掉只会让下次重试重跑一次 OCR，不丢业务数据。

谁在用
------
* `image_pipeline.store_ocr_result`  → 写入
* `charging_ingest._latest_ocr_text` / `latest_ocr_lines` → 读
* `fuel_ingest.latest_ocr_*` / `monthly_ingest.latest_ocr_*` → 读
* `layout_rules`（识别特征管理里看样图原文） → 读
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import OcrTextCache
from .timeutil import now_local


def save(
    db: Session,
    file_name: str,
    *,
    engine: str | None,
    text: str,
    lines: list[dict] | None = None,
) -> OcrTextCache:
    """写入（或覆盖）某张图的 OCR 结果。

    Args:
        file_name: 图片文件名（含扩展名），空则拒绝写。
        engine: OCR 引擎名。
        text: 识别出的完整文本。
        lines: 逐行结果（含 box / score）。加油机解析要按位置找数字行。

    Returns:
        写入后的缓存行。
    """
    if not file_name:
        raise ValueError("file_name 不能为空（它是这张表的唯一键）")

    row = db.execute(
        select(OcrTextCache).where(OcrTextCache.file_name == file_name)
    ).scalars().first()

    payload = json.dumps(
        {
            "engine": engine,
            "line_count": len(lines or []),
            "lines": lines or [],
        },
        ensure_ascii=False,
    )
    avg_conf = None
    if lines:
        scores = [ln.get("score") for ln in lines if ln.get("score") is not None]
        if scores:
            avg_conf = sum(scores) / len(scores)

    if row is None:
        row = OcrTextCache(
            file_name=file_name,
            engine=engine,
            raw_text=text,
            parsed_json=payload,
            confidence=avg_conf,
            created_at=now_local(),
            updated_at=now_local(),
        )
        db.add(row)
    else:
        # 重跑覆盖：绝不追加，否则文本会叠加、命中数虚高
        row.engine = engine
        row.raw_text = text
        row.parsed_json = payload
        row.confidence = avg_conf
        row.updated_at = now_local()
    db.flush()
    return row


def get_text(db: Session, file_name: str | None) -> str | None:
    """取某张图的 OCR 全文。没有缓存返回 None。"""
    if not file_name:
        return None
    return db.execute(
        select(OcrTextCache.raw_text).where(OcrTextCache.file_name == file_name)
    ).scalar_one_or_none()


def get_lines(db: Session, file_name: str | None) -> list[dict]:
    """取某张图的逐行结果（含坐标）。

    解析器要按 `[{text, box, score}, ...]` 的形式用。
    缓存缺失或 JSON 损坏时返回空列表（调用方自行处理"没有文本"的情况）。
    """
    if not file_name:
        return []
    raw = db.execute(
        select(OcrTextCache.parsed_json).where(OcrTextCache.file_name == file_name)
    ).scalar_one_or_none()
    if not raw:
        return []
    try:
        data: Any = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return []
    if isinstance(data, dict):
        lines = data.get("lines")
        return lines if isinstance(lines, list) else []
    return []


def get_engine(db: Session, file_name: str | None) -> str | None:
    """取记录这次识别用的引擎名。"""
    if not file_name:
        return None
    return db.execute(
        select(OcrTextCache.engine).where(OcrTextCache.file_name == file_name)
    ).scalar_one_or_none()


def get_confidence(db: Session, file_name: str | None) -> float | None:
    """取这次识别的平均置信度。"""
    if not file_name:
        return None
    return db.execute(
        select(OcrTextCache.confidence).where(OcrTextCache.file_name == file_name)
    ).scalar_one_or_none()


def delete(db: Session, file_name: str | None) -> int:
    """删掉某张图的缓存（例如图片被删时）。返回删除条数。"""
    if not file_name:
        return 0
    row = db.execute(
        select(OcrTextCache).where(OcrTextCache.file_name == file_name)
    ).scalars().first()
    if row is None:
        return 0
    db.delete(row)
    return 1


__all__ = [
    "delete",
    "get_confidence",
    "get_engine",
    "get_lines",
    "get_text",
    "save",
]

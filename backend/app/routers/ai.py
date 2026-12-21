"""AI 解析相关接口：配置管理 + 流水线预览 + 连通性测试。

设计原则
========

1. **API key 只写不读**：返回给前端时永远是掩码，避免在浏览器里泄漏。
2. **预览不写库**：`/preview` 只跑「解析 + 验证」并返回报告，
   让用户在不影响业务数据的前提下试效果（对应交接文档第 3 步「先只跑解析」）。
3. **测试连接要有明确结论**：成功返回模型回复摘要，失败返回可操作的原因
   （401 = key 错、429 = 限流、超时 = 网络）。
4. **所有写操作需管理员令牌**，与其它 admin 接口一致。
"""

from __future__ import annotations

import logging
import time
from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ..deps import get_db
from ..services import ai_parser, ocr_pipeline
# `require_admin` 定义在 admin 路由里（全项目只此一份），直接复用
from .admin import require_admin

logger = logging.getLogger("byd-energy-panel")

router = APIRouter(prefix="/api/ai", tags=["AI 解析"])


# ---------------------------------------------------------------------------
# 请求模型
# ---------------------------------------------------------------------------


class AiConfigPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    #: ⚠ None = 不改；"" = 清空；其它 = 设置为该值
    api_key: str | None = Field(default=None, max_length=400)
    base_url: str | None = Field(default=None, max_length=400)
    model: str | None = Field(default=None, max_length=120)


class PreviewPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ocr_text: str = Field(default="", max_length=60000)
    reference_date: date | None = None
    platform: str | None = Field(default=None, max_length=80)
    #: 强制走本地解析器（不花 API 费用），用于对比两条路径
    force_local: bool = False
    #: 原始文件名（可选）。补年份的最后来源之一：
    #: 截图里只有「11月08日」且没有订单号时，文件名 `Screenshot_20261108_...`
    #: 是唯一能提供年份的信息。给了就用，不给就如实报缺失（绝不猜当前年份）。
    file_name: str | None = Field(default=None, max_length=300)


class PreviewImagePayload(BaseModel):
    """图片试跑请求。图片用 base64 传，避免引入 python-multipart 依赖。"""

    model_config = ConfigDict(extra="forbid")

    #: 图片的 base64（可带 dataURL 前缀，服务端会剥掉）
    image_base64: str = Field(min_length=8)
    #: 原始文件名。**补年份的重要来源**（Screenshot_20261108_...）。
    file_name: str | None = Field(default=None, max_length=300)
    reference_date: date | None = None
    platform: str | None = Field(default=None, max_length=80)
    force_local: bool = False


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------

@router.get("/config", summary="读取 AI 解析配置（key 掩码）")
def read_config(db: Session = Depends(get_db),
                _: None = Depends(require_admin)) -> dict:
    cfg = ai_parser.read_config(db)
    # 额外给出成本参考，界面上直接展示
    cfg["cost_hint"] = (
        "约 0.00245 元/张（125 原文 token + 400 提示词 + 480 输出）。"
        "按每月 22 张算，年成本约 0.65 元。"
    )
    cfg["thinking_note"] = (
        "已强制关闭思考模式（thinking=disabled），否则输出 token 涨 3 倍。"
    )
    return cfg


@router.put("/config", summary="保存 AI 解析配置", dependencies=[Depends(require_admin)])
def update_config(payload: AiConfigPayload, db: Session = Depends(get_db)) -> dict:
    try:
        cfg = ai_parser.save_config(
            db,
            enabled=payload.enabled,
            api_key=payload.api_key,
            base_url=payload.base_url,
            model=payload.model,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"保存失败：{exc}") from exc
    db.commit()
    return cfg


@router.post("/test", summary="测试 API 连通性", dependencies=[Depends(require_admin)])
def test_connection(db: Session = Depends(get_db)) -> dict:
    """真发一次最小请求，验证 key / 地址 / 模型是否可用。

    不落库、不解析业务数据，只确认「能不能通」。
    """
    cfg = ai_parser.read_config(db)
    if not cfg["has_key"]:
        raise HTTPException(status_code=400, detail="还没有配置 API key")

    probe_text = "订单编号\n2602178105692592\n订单总额\n19.15元"
    try:
        data, usage, tin, tout = ai_parser.call_api(db, probe_text)
    except Exception as exc:  # noqa: BLE001
        # 把原因翻译成可操作的建议
        msg = str(exc)
        hint = ""
        if "401" in msg:
            hint = "请检查 API key 是否正确、是否已过期"
        elif "429" in msg:
            hint = "触发限流，稍后再试或降低调用频率"
        elif "timeout" in msg.lower() or "timed out" in msg.lower():
            hint = "网络超时，检查 NAS 是否能访问外网"
        elif "HTTP 4" in msg:
            hint = "检查 base_url 与模型名是否正确"
        return {
            "ok": False,
            "error": msg[:300],
            "hint": hint,
        }

    return {
        "ok": True,
        "model": cfg["model"],
        "returned_fields": sorted(data.keys())[:12],
        "tokens_in": tin,
        "tokens_out": tout,
        "message": f"连接正常，返回 {len(data)} 个字段，消耗 {tin + tout} token",
    }


# ---------------------------------------------------------------------------
# 流水线预览
# ---------------------------------------------------------------------------


@router.post("/preview", summary="现场 OCR + 解析 + 验证（不写库）",
             dependencies=[Depends(require_admin)])
def preview(payload: PreviewPayload, db: Session = Depends(get_db)) -> dict:
    """跑完整流水线并把每一步的结论返回，**不写任何业务表**。

    对应交接文档第 3 步：
        「先只跑『解析』不写库，打印结果对比」

    ⚠ 2026-11-27 设计修正（用户指出）：
      原实现只接受「贴 OCR 原文」，等于**跳过了流程第一步**，且文本天然
      丢掉文件名——而文件名是补年份的最后来源。

      现在主路径是**上传图片现场 OCR**（`/preview-image`），
      与真实监控流程完全一致：图片 → OCR → 解析 → 验证。
      贴文本只保留为调试入口（此时必须自己给文件名或参考日期）。
    """
    if not (payload.ocr_text or "").strip():
        raise HTTPException(
            status_code=400,
            detail="没有 OCR 原文。请改用「上传图片试跑」，或贴文本时同时提供参考日期",
        )

    result = ocr_pipeline.run_pipeline(
        db,
        payload.ocr_text,
        reference_date=payload.reference_date,
        platform=payload.platform,
        force_local=payload.force_local,
    )
    return result.as_dict()


@router.post("/preview-image", summary="上传图片 → 现场 OCR → 解析 → 验证（不写库）",
             dependencies=[Depends(require_admin)])
def preview_image(payload: PreviewImagePayload,
                  db: Session = Depends(get_db)) -> dict:
    """真实流程的试跑：**图片进，结论出**，全流程与监控目录一致。

    为什么必须有这个接口（用户 2026-11-27 指出设计问题）：
      · 真实流程第一步就是 OCR。只贴文本的试跑无法验证 OCR 质量，
        而 OCR 恰恰是数字保真（288/288）的关键环节。
      · 文本会丢掉文件名，而文件名是「截图只有月日」时补年份的最后来源。
      · 试跑的价值就在于「和正式入库走同一条路」，否则测了也不算数。

    ⚠ 传输方式：JSON + base64，**不引入 python-multipart**。
      与 `routers/ocr.py` 的样图上传、`backup_service` 的恢复接口保持一致
      （项目里已有惯例：能不引新依赖就不引，少一个依赖少一类部署事故）。

    安全性：
      · 图片只在内存里过一遍，**不落盘、不建 image_records 记录**。
      · 解析结果不写业务表。整个接口是只读的（除了读配置）。
    """
    import base64
    import binascii

    from ..services import ocr_engine

    if not ocr_engine.available():
        raise HTTPException(
            status_code=503,
            detail="OCR 引擎不可用（RapidOCR 未安装或模型加载失败）",
        )

    raw = (payload.image_base64 or "").strip()
    if raw.startswith("data:"):                      # 兼容 dataURL 前缀
        raw = raw.split(",", 1)[-1]
    if not raw:
        raise HTTPException(status_code=400, detail="没有收到图片内容")

    max_b64 = 28 * 1024 * 1024                       # ≈ 20MB 原图
    if len(raw) > max_b64:
        raise HTTPException(status_code=413, detail="图片过大（上限 20MB）")

    try:
        data = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=400, detail="图片内容不是合法的 base64") from None
    if not data:
        raise HTTPException(status_code=400, detail="图片内容为空")

    suffix = payload.file_name or "upload.jpg"
    suffix = "." + suffix.rsplit(".", 1)[-1].lower() if "." in suffix else ".jpg"

    t0 = time.perf_counter()
    ocr = ocr_engine.recognize_bytes(data, suffix=suffix)
    ocr_ms = int((time.perf_counter() - t0) * 1000)

    if ocr is None or not (ocr.get("text") or "").strip():
        raise HTTPException(status_code=422, detail="OCR 未识别出任何文字，请检查图片")

    result = ocr_pipeline.run_pipeline(
        db,
        ocr["text"],
        reference_date=payload.reference_date,
        platform=payload.platform,
        force_local=payload.force_local,
        file_name=payload.file_name,
        # 把已完成的 OCR 传进去，这样 trace 里如实显示耗时与行数，
        # 而不是误报成「跳过 OCR」
        precomputed_ocr={**ocr, "elapsed_ms": ocr_ms},
    )

    out = result.as_dict()
    out["ocr"] = {
        "text": ocr["text"],
        "line_count": len(ocr.get("lines") or []),
        "elapsed_ms": ocr_ms,
        "engine": ocr.get("engine") or "RapidOCR",
        "file_name": payload.file_name,
        "file_bytes": len(data),
    }
    return out


@router.get("/pipeline", summary="流水线架构说明（给界面画流程图用）")
def pipeline_doc() -> dict:
    """返回流水线各阶段的结构化描述，前端据此渲染流程示意图。

    放在后端而不是前端写死，是为了「流程改了界面自动跟着变」。
    """
    return {
        "stages": [
            {
                "key": "ocr",
                "title": "本地 OCR",
                "engine": "RapidOCR",
                "cost": "0 元",
                "detail": "1.4 秒/张，数字保真 288/288；离线运行，不依赖外网",
            },
            {
                "key": "parse",
                "title": "解析",
                "engine": "AI 解析（可关）/ 通用解析器兜底",
                "cost": "AI 约 0.00245 元/张；本地 0 元",
                "detail": (
                    "有 API key 时把 OCR 原文交给大模型；"
                    "没配 key 或 API 失败 → 自动回退通用解析器，功能不降级"
                ),
            },
            {
                "key": "validate",
                "title": "本地验证",
                "engine": "ocr_validation",
                "cost": "0 元",
                "detail": (
                    "拦幻觉 + 校验精度 + 业务勾稽。"
                    "error 级转人工，warning 级只记录、不阻塞入库"
                ),
            },
            {
                "key": "ingest",
                "title": "入库 / 待修正",
                "engine": "charging_ingest",
                "cost": "—",
                "detail": "通过 → 写业务表；不通过 → 通知中心「待人工修正」并留存原文供反哺",
            },
        ],
        "switch_note": "AI 只是开关；关掉或失败都不影响整条流水线跑通。",
    }


__all__ = ["router"]

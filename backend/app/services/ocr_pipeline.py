"""2.0 流水线编排：OCR → 解析（AI/本地）→ 验证 → 入库 / 待人工修正。

这是把各环节**串起来**的那一层，本身不含算法。

    监控目录里的图片
       ↓  ① OCR        ocr_engine.recognize（本地 RapidOCR，免费）
       ↓  ② 解析        ai_parser.parse_with_ai（有 key 走 AI，否则/失败走通用解析器）
       ↓  ③ 验证        ocr_validation.validate_order（拦幻觉 + 精度 + 勾稽）
       ↓  ④ 入库 / 通知  通过 → charging_ingest；不通过 → 通知中心待人工修正

设计约束
========

1. **两条解析路径产出一致**（交接文档 6.1）
   AI 和本地解析器都包装成 `ParsedGenericOrder`，后续验证与入库不区分来源。
   否则同一个库里会出现两套口径。

2. **验证不通过绝不写业务表**（交接文档 6.2）
   进「待人工修正」通知，带上具体是哪条规则没过、建议值是什么。

3. **验证只拦 error，warning 放行**（红线 8.2.5）
   勾稽差异、站名形态这类只告警，不阻塞入库。

4. **入库前绝不修改字段值**
   验证层给的是「建议」，不是「修正」。自动改值会掩盖解析问题。

5. **全流程可观测**
   每一步都记录状态、耗时、用了哪条路径、验证结果，供界面展示。
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from . import ai_parser, ocr_validation
from . import generic_charging_parser as gcp

logger = logging.getLogger("byd-energy-panel")


# ---------------------------------------------------------------------------
# 阶段状态
# ---------------------------------------------------------------------------

#: 各阶段的状态值（给前端做进度展示）
STAGE_OCR = "ocr"
STAGE_PARSE = "parse"
STAGE_VALIDATE = "validate"
STAGE_INGEST = "ingest"

STATUS_OK = "ok"
STATUS_SKIPPED = "skipped"
STATUS_FAILED = "failed"
STATUS_REVIEW = "review"        # 需要人工修正


@dataclass
class StageTrace:
    """单个阶段的执行记录。"""

    stage: str
    status: str = STATUS_OK
    detail: str = ""
    elapsed_ms: int = 0

    def as_dict(self) -> dict:
        return {
            "stage": self.stage,
            "status": self.status,
            "detail": self.detail,
            "elapsed_ms": self.elapsed_ms,
        }


@dataclass
class PipelineResult:
    """一次完整流水线的结果。"""

    #: 总体结论：ingested / review / failed / skipped
    outcome: str = STATUS_FAILED
    #: 各阶段轨迹
    traces: list[StageTrace] = field(default_factory=list)

    #: OCR 原文
    ocr_text: str = ""

    #: 解析后端：ai / local（None 表示还没走到解析）
    parser_backend: str | None = None
    #: AI 回退原因（有值说明本想用 AI 但失败了）
    fallback_reason: str = ""
    #: 解析出的字段
    fields: dict = field(default_factory=dict)
    #: AI 给的审计信息（行号 / 置信度）
    evidence: dict = field(default_factory=dict)

    #: 验证报告（as_dict 形态，便于直接 JSON 返回）
    validation: dict | None = None
    #: 写入的记录 ID（入库成功时）
    record_id: int | None = None
    #: 给用户看的一句话结论
    message: str = ""
    #: 参考日期的来源：order_no / filename / none
    #: （用于入库时给「缺 charge_date」的告警补一句「年份本该从哪来」）
    date_source: str = "none"
    #: 结束 SOC 被「充电结束方式」修正时的原值（None = 未修正）
    #:
    #: 用户 2026-11-30：平台写着「结束充电，SOC达到100%」时，
    #: 把 `充电结束SOC` 显示的 99 修正成 100，并**发通知留痕**。
    #: 这个字段就是给服务层发通知用的 —— 它不在 `fields` 里
    #: （`fields` 只装业务字段，会直接写进数据库）。
    soc_corrected_from: float | None = None

    @property
    def needs_review(self) -> bool:
        return self.outcome == STATUS_REVIEW

    def add(self, stage: str, status: str, detail: str = "", elapsed_ms: int = 0) -> None:
        self.traces.append(StageTrace(stage, status, detail, elapsed_ms))

    def as_dict(self) -> dict:
        return {
            "outcome": self.outcome,
            "parser_backend": self.parser_backend,
            "fallback_reason": self.fallback_reason,
            "fields": self.fields,
            "evidence": self.evidence,
            "validation": self.validation,
            "record_id": self.record_id,
            "message": self.message,
            "traces": [t.as_dict() for t in self.traces],
            "needs_review": self.needs_review,
        }


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def _date_from_order_no_field(order_no: Any) -> date | None:
    """从订单号里解出日期（解不出返回 None）。

    薄封装，只为在 `run_pipeline` 里少写一层 import + try。
    真正的解码在 `image_dates.date_from_order_no`（支持 YYMMDD 与 YYYYMMDD 两种形态）。
    """
    if not order_no:
        return None
    try:
        from .image_dates import date_from_order_no

        return date_from_order_no(str(order_no))
    except Exception:  # noqa: BLE001 - 解码失败不该影响主流程
        return None


def _screenshot_has_full_date(
    session, ocr_text: str, platform: str | None, force_local: bool
) -> bool:
    """截图里是否自带**完整日期**（含年份），而不是只有「月日」。

    为什么要单独判断（用户 2026-11-28 追问「优先级是不是搞错了」）：
      两件事必须分清 ——
        · 图里写「2026年07月07日」：参考日期根本没被用到 → 来源是 ocr_text
        · 图里只写「07月07日」    ：年份必须靠参考日期补 → 来源是 filename/order_no

    判断方式：**不带参考日期再解析一次**，看能不能得到 charge_date。
      实测（generic_charging_parser）：
        parse_generic_order("11月21日...")                    → charge_date = None
        parse_generic_order("11月21日...", reference_date=...) → 2025-11-21
      所以「不带参考日期也有日期」== 图里自带年份。

    为什么不用正则匹配四位年份：
      日期可能藏在订单号里（261108…）、也可能由 EXIF 行提供，
      字符串形态太多，直接问解析器最可靠。而且解析器本来就在内存里，
      多跑一次的成本可以忽略（纯本地、无网络）。
    """
    try:
        probe = ai_parser.parse_with_ai(
            session, ocr_text,
            reference_date=None,       # 关键：不给参考日期
            platform=platform,
            force_local=True,          # 强制本地，别花 AI 的钱
        )
        return probe.fields.get("charge_date") is not None
    except Exception:  # noqa: BLE001 - 探测失败不该影响主流程
        # 探测不出来就按「图里有日期」处理（乐观）：
        # 宁可少报一次「取自文件名」，也不要谎报
        return True


def _carry_soc_correction(parsed, result: "PipelineResult") -> None:
    """把解析器记下的「SOC 修正原值」搬到 pipeline 结果上。

    为什么需要单独搬运（2026-11-30 实测踩到）：
      `parsed.fields` 来自 `ParsedGenericOrder.mapped_fields()`，
      那只包含**会写进数据库的业务字段**（order_no / total_amount / …）。
      `soc_corrected_from` 是元信息（"这个值被改过，原来是 99"），
      不属于业务数据，所以不在里面。

      不搬的话，`charging_ingest` 读不到它，
      `_notify_soc_corrected` 就永远不会被调用 —— 通知发不出来。

    两个来源都要看：
      · `AiParseResult` 没有这个属性（AI 路径不修正 SOC），用 getattr 兜底
      · `ParsedGenericOrder`（本地路径）才有
    """
    value = getattr(parsed, "soc_corrected_from", None)
    if value is None:
        # AI 路径：修正发生在本地解析器里，AI 结果不会有这个字段
        return
    try:
        result.soc_corrected_from = float(value)
    except (TypeError, ValueError):
        pass


def _build_local_evidence(
    result: "PipelineResult", ocr_lines: list[dict]
) -> dict:
    """给**本地解析路径**生成「字段 → 依据行号/置信度」。

    用户 2026-11-30：「依据行号 / 置信度 全是 —」

    为什么本地路径没有 evidence：
      AI 路径由模型主动报「我根据第几行得出这个值」；
      本地解析器是按「标签 + 就近取值」抽的，没有行索引概念，
      所以 `parsed.evidence` 恒为空。

    做法：解析完之后反查 ——
      把字段值转成几种可能写法（见 `_needles_of`），
      在 OCR 行里找包含它的那一行，取行号 + 该行 OCR 置信度。

    ⚠ 反查是**推断**，不是解析器自己报的。
      所以字段名仍叫 `evidence`（与 AI 路径同构），
      但置信度用的是 **OCR 对该行的识别分数**，不是「字段正确率」。
    """
    if not ocr_lines or not result.fields:
        return {}

    from .generic_charging_parser import ParsedGenericOrder, build_evidence

    holder = ParsedGenericOrder()
    for name, value in (result.fields or {}).items():
        if hasattr(holder, name):
            setattr(holder, name, value)
    return build_evidence(holder, ocr_lines)


def run_pipeline(
    session,
    ocr_text: str,
    *,
    reference_date: date | None = None,
    platform: str | None = None,
    force_local: bool = False,
    do_ocr: bool = False,
    image_path=None,
    file_name: str | None = None,
    precomputed_ocr: dict | None = None,
) -> PipelineResult:
    """跑完整流水线（解析 → 验证）。

    ⚠ **本函数不写库**。它只负责产出结论，入库由 `ingest_after_validation()`
      或调用方决定。这样设计是为了：
        · 让「预览」和「真入库」用同一套逻辑
        · 避免测试踩到真实库

    Args:
        session: 数据库会话（读 AI 配置）；None 则强制本地解析
        ocr_text: OCR 原文（do_ocr=True 或给了 precomputed_ocr 时可留空）
        reference_date: 补年份用（EXIF/文件名，绝不用当前年份）
        platform: 平台名（可选，透传）
        force_local: 强制本地解析（测试 / 对比用）
        do_ocr: True 表示从 image_path 现做 OCR
        image_path: 图片路径（do_ocr=True 时必传）
        file_name: 原始文件名。补年份的重要来源（`Screenshot_20261108_...`），
            截图里只有「11月08日」且没有订单号时，它是唯一的年份信息。
        precomputed_ocr: 调用方**已经做完**的 OCR 结果
            （`{text, lines, engine}` + 可选 `elapsed_ms`）。
            用于「上传图片试跑」：HTTP 层先 OCR，把结果传进来，
            这样 trace 里能如实显示 OCR 已执行及其耗时，
            而不是误显示成「跳过」。

    Returns:
        PipelineResult
    """
    result = PipelineResult()

    #: OCR 的逐行结果（含坐标与置信度）。
    #: 解析完之后要用它反查「每个字段来自第几行」，所以提前存下来。
    ocr_lines: list[dict] = []

    # ---- ① OCR ----
    if precomputed_ocr:
        text = precomputed_ocr.get("text") or ""
        ocr_ms = int(precomputed_ocr.get("elapsed_ms") or 0)
        ocr_text = text
        ocr_lines = list(precomputed_ocr.get("lines") or [])
        line_count = len(ocr_lines)
        if not text.strip():
            result.add(STAGE_OCR, STATUS_FAILED, "OCR 未识别出任何文字", ocr_ms)
            result.outcome = STATUS_FAILED
            result.message = "OCR 未识别出文字"
            return result
        result.add(STAGE_OCR, STATUS_OK,
                   f"{precomputed_ocr.get('engine') or 'OCR'} 识别 {line_count} 行 / "
                   f"{len(text)} 字", ocr_ms)
    else:
        t0 = time.perf_counter()
        if do_ocr:
            try:
                from . import ocr_engine

                recognized = ocr_engine.recognize_path(image_path)
                text = (recognized or {}).get("text") or ""
                ocr_lines = list((recognized or {}).get("lines") or [])
                elapsed = int((time.perf_counter() - t0) * 1000)
                if not (text or "").strip():
                    result.add(STAGE_OCR, STATUS_FAILED, "OCR 未识别出任何文字", elapsed)
                    result.outcome = STATUS_FAILED
                    result.message = "OCR 未识别出文字"
                    return result
                ocr_text = text
                result.add(STAGE_OCR, STATUS_OK, f"识别 {len(text)} 字", elapsed)
            except Exception as exc:  # noqa: BLE001
                elapsed = int((time.perf_counter() - t0) * 1000)
                result.add(STAGE_OCR, STATUS_FAILED, str(exc)[:200], elapsed)
                result.outcome = STATUS_FAILED
                result.message = f"OCR 失败：{exc}"
                return result
        else:
            result.add(STAGE_OCR, STATUS_SKIPPED, "使用已有 OCR 原文", 0)

    result.ocr_text = ocr_text or ""
    if not result.ocr_text.strip():
        result.outcome = STATUS_FAILED
        result.message = "OCR 原文为空，无法解析"
        return result

    # ---- ①b 备好「参考日期」的候选，但**先不决定用哪个** ----
    #
    # ⚠ 2026-11-28 修正（用户追问「优先级是不是搞错了」）：
    #     「本地 OCR 参考日期取自文件名：2026-07-07。
    #       OCR 里面订单号有日期，为什么从文件名取？优先级是不是搞错了」
    #
    #   用户说得对。原来这里一拿到文件名就 `reference_date = from_name` 直接用了，
    #   于是文件名**抢在订单号前面**生效 —— 而声明的优先级是
    #   「订单号 > EXIF > 文件名」。
    #
    #   实测反例（本函数自己的测试抓到的）：
    #     文件名 `Screenshot_20200101_...`  + 订单号 `26070712563854131`
    #     旧逻辑 → 2020-07-07（错，用的是文件名）
    #     正确   → 2026-07-07（订单号解的）
    #
    #   现在改成两阶段：
    #     ① 这里只把文件名/EXIF 存成「候选」
    #     ② 先不带参考日期解析一遍（拿到 order_no）
    #     ③ 有订单号解得出 → 优先用订单号；否则才退回候选
    _fallback_date = None
    _fallback_source = None
    #: 调用方显式传进来的参考日期（来自 EXIF），优先级介于订单号与文件名之间
    _explicit_date = reference_date if reference_date is not None else None
    if _explicit_date is not None:
        _fallback_source = "exif"

    if reference_date is None and file_name:
        from .image_dates import date_from_filename

        from_name = date_from_filename(file_name)
        if from_name is not None:
            _fallback_date = from_name
            _fallback_source = "filename"
            # ⚠ 注意：**不在这里**赋值给 reference_date，
            #   先留给订单号一次机会（见 ①c）

    # ---- ② 第一遍解析（用候选值，目的是拿到 order_no）----
    #
    # 为什么第一遍要先给个参考日期：截图常常只有「07月07日」，
    # 不给参考日期就连 charge_date 都解不出来，更别说继续判来源。
    # 拿到 order_no 之后，②c 会按优先级重新决定用哪个参考日期。
    _first_pass_ref = _explicit_date if _explicit_date is not None else _fallback_date
    t0 = time.perf_counter()
    try:
        parsed = ai_parser.parse_with_ai(
            session, result.ocr_text,
            reference_date=_first_pass_ref,
            platform=platform,
            force_local=force_local,
        )
    except Exception as exc:  # noqa: BLE001 - 解析层不该让整条流水线崩
        elapsed = int((time.perf_counter() - t0) * 1000)
        result.add(STAGE_PARSE, STATUS_FAILED, str(exc)[:200], elapsed)
        result.outcome = STATUS_FAILED
        result.message = f"解析失败：{exc}"
        return result

    # ---- ②c 按优先级确定最终参考日期：订单号 > EXIF > 文件名 ----
    #
    # ⚠ 2026-11-28 修正（用户追问「优先级是不是搞错了」）：
    #   原来文件名在 ①b 就直接生效了，订单号根本没机会 —— 优先级实现反了。
    #
    # 实测反例（被本函数自己的测试抓到）：
    #   文件名 `Screenshot_20200101_...` + 订单号 `26070712563854131`
    #   旧逻辑 → 2020-07-07（用了文件名，错）
    #   正确   → 2026-07-07（订单号解的）
    #
    # 判定：
    #   · 图里自带完整年份       → 不需要参考日期，标记 ocr_text
    #   · 图里只有月日（无年份） → 订单号能解出就用订单号，否则用 EXIF/文件名
    reference_date = _first_pass_ref
    order_no_used = False
    _final_source = "ocr_text"

    if not _screenshot_has_full_date(
            session, result.ocr_text, platform, force_local):
        # 图里没有年份 → 必须靠外部信息
        order_date = _date_from_order_no_field(parsed.fields.get("order_no"))
        if order_date is not None:
            # 订单号优先
            if order_date != _first_pass_ref:
                retry = ai_parser.parse_with_ai(
                    session, result.ocr_text,
                    reference_date=order_date,
                    platform=platform,
                    force_local=force_local,
                )
                if retry.fields.get("charge_date") is not None:
                    parsed = retry
            reference_date = order_date
            order_no_used = True
            _final_source = "order_no"
        elif _explicit_date is not None:
            reference_date = _explicit_date
            _final_source = "exif"
        elif _fallback_date is not None:
            reference_date = _fallback_date
            _final_source = "filename"
        else:
            _final_source = "none"
    else:
        # 图里有完整年份 —— 参考日期没被用到
        _final_source = "ocr_text"

    # ---- ②d 记录来源与说明 ----
    result.date_source = _final_source
    if _final_source == "order_no":
        result.add(
            STAGE_OCR, STATUS_OK,
            f"截图无年份，参考日期取自订单号："
            f"{reference_date.isoformat() if reference_date else '—'}",
            0,
        )
    elif _final_source in ("filename", "exif"):
        label = "文件名" if _final_source == "filename" else "EXIF"
        result.add(
            STAGE_OCR, STATUS_OK,
            f"截图无年份，参考日期取自{label}："
            f"{reference_date.isoformat() if reference_date else '—'}",
            0,
        )
    elif _final_source == "none":
        # 完全没日期信息（会走 core_missing 转人工）
        result.add(STAGE_OCR, STATUS_REVIEW,
                   "截图、文件名、订单号都没有日期信息", 0)

    elapsed = int((time.perf_counter() - t0) * 1000)
    result.parser_backend = parsed.backend
    result.fallback_reason = parsed.fallback_reason
    result.fields = parsed.fields

    # ⚠ 2026-11-30（用户）：「依据行号 / 置信度 全是 —」
    #
    # AI 路径会自己产出 `evidence`（模型报出依据行）；
    # **本地解析器不报** —— 它是按「标签 + 就近取值」抽的，没有行索引概念。
    # 所以这里给本地路径补一次反查：拿字段值去 OCR 行里找，定位行号 + 置信度。
    result.evidence = parsed.evidence or _build_local_evidence(result, ocr_lines)

    # ⚠ 2026-11-30：`soc_corrected_from` 是**元信息**，不在 mapped_fields() 里，
    #   所以要单独从解析结果里捞出来 —— 否则服务层拿不到，
    #   「结束 SOC 已修正」的通知就永远发不出去（实测踩过）。
    _carry_soc_correction(parsed, result)

    if parsed.backend == "ai":
        result.add(STAGE_PARSE, STATUS_OK,
                   f"AI 解析（{parsed.tokens_in}+{parsed.tokens_out} token，"
                   f"约 {parsed.estimated_cost:.5f} 元）", elapsed)
    else:
        detail = "本地通用解析器"
        if parsed.fallback_reason:
            detail += f"（AI 回退：{parsed.fallback_reason[:80]}）"
        result.add(STAGE_PARSE, STATUS_OK, detail, elapsed)

    # 用户 2026-11-30：trace 要体现「终止 SOC 自动修正为 100%」。
    #
    # 原来只在解析器的 warnings 里写一句，界面上看不到 ——
    # 用户看到 SOC=100 却不知道这是改过的，会以为是 OCR 读出来的。
    # 这里补一条独立 trace（**放在解析器说明之后**，读起来是
    # 「本地通用解析器 → 终止 SOC 自动修正为 100%」的自然顺序）。
    # ⚠⚠ 2026-12-13（用户 #2：订单号末尾多一个 1）：
    #
    #   解析器现在会**在提取阶段就自动修正**「丨被读成 1」的订单号
    #   （见 `generic_charging_parser._clean_copy_mark`）。
    #
    #   好处：不再需要事后再改一遍，下游拿到的就是对的。
    #   但副作用：验证层的 auto-fix trace（「已自动修正」）不再出现，
    #   以后查数据时看不出「这个号被程序改过」。
    #
    #   所以把解析器自己写的修正说明也带进 trace。
    for _note in (getattr(parsed, "parser_warnings", None) or []):
        if "已自动修正" in str(_note):
            result.add(STAGE_PARSE, STATUS_OK, str(_note), 0)

    if result.soc_corrected_from is not None:
        fixed_to = result.fields.get("end_soc")
        result.add(
            STAGE_PARSE, STATUS_OK,
            f"通过，终止 SOC 自动修正为 {fixed_to:g}%"
            f"（原识别 {result.soc_corrected_from:g}%，"
            f"因「结束充电方式」写着 SOC 达到 100%）",
            0,
        )

    if not result.fields:
        result.add(STAGE_VALIDATE, STATUS_FAILED, "所有字段均为空", 0)
        result.outcome = STATUS_FAILED
        result.message = "一个字段都没解析出来"
        return result

    # ---- ③ 验证 ----
    t0 = time.perf_counter()
    order = ai_parser.to_parsed_order(parsed, reference_date)
    report = ocr_validation.validate_order(
        order, result.ocr_text, layout_rule=platform
    )
    elapsed = int((time.perf_counter() - t0) * 1000)

    # ---- ③b 自动修正可确定的机械错误（用户 2026-11-28 要求）----
    #
    # 「丨」被读成 1 这类问题，原文里有直接证据、正确解唯一，
    # 属于机械去噪，不该让人工一条条点。
    # 修正后要**重新验证** —— 以修正后的字段为准，否则改完还是原报告。
    if any(i.code in AUTO_FIX_CODES for i in report.errors):
        fixed_fields = maybe_auto_fix(result.fields, report, result)
        if fixed_fields != result.fields:
            result.fields = fixed_fields
            # 用修正后的字段重建对象，再验一遍
            order = ai_parser.to_parsed_order_from_fields(
                fixed_fields, reference_date
            )
            report = ocr_validation.validate_order(
                order, result.ocr_text, layout_rule=platform
            )

    result.validation = report.as_dict()

    if not report.passed:
        result.add(STAGE_VALIDATE, STATUS_FAILED,
                   f"未通过：{report.summary()}", elapsed)
        result.outcome = STATUS_REVIEW
        error_codes = "、".join(sorted({i.code for i in report.errors}))
        result.message = f"验证未通过（{error_codes}），已转人工修正"
        return result

    warn = f"（{report.summary()}，不阻塞）" if report.warnings else ""
    result.add(STAGE_VALIDATE, STATUS_OK, f"通过{warn}", elapsed)

    # ---- ④ 结论：可以入库 ----
    result.outcome = STATUS_OK
    result.message = (
        f"可入库（{result.parser_backend} 解析，{len(result.fields)} 个字段）"
    )
    return result


def apply_suggestion(fields: dict, report: ocr_validation.ValidationReport) -> dict:
    """把验证层给出的「建议值」应用到字段上，返回**新字典**。

    目前支持的建议：
      · `order_no_pipe_misread` → 去掉被误读的分隔符

    ⚠ 有两种使用场景，别混：

      **A. 自动修正（`AUTO_FIX_CODES` 里的规则）**
         `run_pipeline` 在验证后会自动调用本函数。
         这类问题的共同点：**原文里有直接证据、正确解唯一**，
         属于「机械去噪」而不是「猜」。
         例：`26070712563854131复制` → `2607071256385413`
             （末位 1 是「丨」被误读，原文行尾带「复制」就是证据）

      **B. 人工确认后修正（其它规则）**
         由人点了「采纳建议」才调用。
         例：勾稽不一致 —— 多解，无法反推是哪个数错了。

    这条界限来自用户 2026-11-28 的追问：
        「自然能自动处理。为什么还验证未通过，已转人工修正？」
    Returns:
        新字典，原字典不变。
    """
    out = dict(fields or {})
    for issue in report.errors:
        if issue.code == "order_no_pipe_misread":
            suggested = issue.evidence.get("suspected_real")
            if suggested:
                out["order_no"] = suggested
    return out


#: 可以**自动修**的验证规则（有直接证据、正确解唯一）。
#:
#: 用户 2026-11-28 明确：「自然能自动处理。为什么还验证未通过，已转人工修正？」
#:
#: 原设计「验证只拦不改」（红线 8.2.5）本意是防止程序擅自改值，
#: 但把这类**机械去噪**也划进去是过度保守 —— 每一条都要人工点一下，
#: 而人看到的结果永远是「对，就是去掉那个 1」，等于白点。
#:
#: 划线标准（只有两条都满足才进这里）：
#:   ① 原文里有直接证据（如行尾的「复制」）
#:   ② 正确解唯一，不存在第二种可能
#:
#: ⚠ 绝对不能收进来的：勾稽不一致（多解）、站名截断（要人看原图判断）、
#:   字符串不在原文（可能是幻觉，也可能是 OCR 噪声，需要人判断）。
AUTO_FIX_CODES = frozenset({"order_no_pipe_misread"})


def maybe_auto_fix(
    fields: dict,
    report: ocr_validation.ValidationReport,
    result: "PipelineResult",
) -> dict:
    """对 `AUTO_FIX_CODES` 里的问题自动修正字段，并记录一条 trace。

    为什么单开一个函数而不是在 `run_pipeline` 里写 if：
      需要有明确的日志痕迹 —— 自动改值必须可追溯，
      否则以后查数据「这个订单号怎么和截图不一样」会找不到原因。

    Returns:
        修正后的字段字典（没有可自动修的问题时原样返回）。
    """
    fixable = [i for i in report.errors if i.code in AUTO_FIX_CODES]
    if not fixable:
        return fields

    fixed = apply_suggestion(fields, report)
    changed = [
        f"{k}: {fields.get(k)!r} → {fixed.get(k)!r}"
        for k in fixed if fixed.get(k) != fields.get(k)
    ]
    if changed:
        codes = "、".join(sorted({i.code for i in fixable}))
        result.add(
            STAGE_VALIDATE,
            STATUS_OK,
            f"已自动修正（{codes}）：" + "；".join(changed),
            0,
        )
    return fixed


__all__ = [
    "STAGE_OCR", "STAGE_PARSE", "STAGE_VALIDATE", "STAGE_INGEST",
    "STATUS_OK", "STATUS_SKIPPED", "STATUS_FAILED", "STATUS_REVIEW",
    "StageTrace", "PipelineResult",
    "run_pipeline", "apply_suggestion",
]

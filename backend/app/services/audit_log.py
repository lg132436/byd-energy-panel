"""后台操作审计日志（2026-12-18 用户要求）。

用户原文：「我刚才改了后台目录监控时间 从1分钟改成5分钟。但是日志没反应出来这个操作。
顺便检查其他操作还也没有漏日志的。」

设计：
* 一个独立子 logger ``byd-energy-panel.audit``（写入同一个 byd-energy-panel.log，日志页可见）。
* HTTP 中间件对**成功的写请求**（POST/PUT/PATCH/DELETE）自动记录：
  ``后台操作：<路由摘要>（方法 路径 → 200）``；
  只读的检查/预览类 POST 在 main._SKIP_AUDIT_PATHS 中排除，避免刷屏。
* 关键设置（目录监控）在路由里额外记录 old→new 的具体参数变化，
  这样能看出「轮询间隔 1→5 分钟」而不是只有一句「保存设置」。
* 绝不记录请求体、密码、令牌等敏感内容。

Returns:
    无返回值；日志写失败在调用方（middleware）兜底，不影响请求。
"""

from __future__ import annotations

import logging
from datetime import date, datetime

logger = logging.getLogger("byd-energy-panel.audit")


def log_operation(summary: str, method: str, path: str, status: int | None = None) -> None:
    """记录一条后台写操作。"""
    suffix = f" → {status}" if status is not None else ""
    logger.info("后台操作：%s（%s %s%s）", summary, method, path, suffix)


def log_change(message: str, *args) -> None:
    """记录设置等参数变化详情（走同一 audit logger）。"""
    logger.log(logging.INFO, message, *args)


def _day_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, (date, datetime)):
        return value.strftime("%Y-%m-%d")
    return str(value)


def _kwh_text(value: object) -> str:
    if value is None:
        return ""
    try:
        rounded = round(float(value), 2)
    except (TypeError, ValueError):
        return ""
    return f"{rounded:.2f}".rstrip("0").rstrip(".")


def record_brief(
    *, when: object = None, amount: float | None = None, energy_kwh: object = None,
) -> str:
    """记录摘要：只带日期、金额和充电度数，不带订单号/站点等敏感原文。"""
    parts: list[str] = []
    day = _day_text(when)
    if day:
        parts.append(day)
    if amount is not None:
        parts.append(f"¥{float(amount):.2f}")
    kwh = _kwh_text(energy_kwh)
    if kwh:
        parts.append(f"{kwh}度")
    return " · ".join(parts)


def log_record_created(
    kind: str,
    record_id: int,
    *,
    source: str = "",
    when: object = None,
    amount: float | None = None,
    energy_kwh: object = None,
) -> None:
    """记录一条业务入库（手动新增、识别入库、人工审核入库共用）。"""
    parts = [
        p for p in (
            source,
            record_brief(when=when, amount=amount, energy_kwh=energy_kwh),
        ) if p
    ]
    suffix = f"（{' · '.join(parts)}）" if parts else ""
    logger.info("数据入库：%s #%s%s", kind, record_id, suffix)


def log_record_updated(
    kind: str,
    record_id: int,
    *,
    fields: object = None,
    detail: str = "",
) -> None:
    """记录业务修改；fields 传字段名集合，detail 可写补充原因。"""
    parts: list[str] = []
    if fields is not None:
        names = "、".join(str(name) for name in sorted(fields))
        parts.append(f"字段：{names}" if names else "无字段变化")
    if detail:
        parts.append(detail)
    suffix = f"（{' · '.join(parts)}）" if parts else ""
    logger.info("数据修改：%s #%s%s", kind, record_id, suffix)


def log_record_deleted(
    kind: str,
    record_id: int,
    *,
    when: object = None,
    amount: float | None = None,
    energy_kwh: object = None,
) -> None:
    """记录一条业务删除。"""
    brief = record_brief(when=when, amount=amount, energy_kwh=energy_kwh)
    suffix = f"（{brief}）" if brief else ""
    logger.info("数据删除：%s #%s%s", kind, record_id, suffix)

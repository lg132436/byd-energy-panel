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

logger = logging.getLogger("byd-energy-panel.audit")


def log_operation(summary: str, method: str, path: str, status: int | None = None) -> None:
    """记录一条后台写操作。"""
    suffix = f" → {status}" if status is not None else ""
    logger.info("后台操作：%s（%s %s%s）", summary, method, path, suffix)


def log_change(message: str, *args) -> None:
    """记录设置等参数变化详情（走同一 audit logger）。"""
    logger.log(logging.INFO, message, *args)

"""应用运行日志文件（2026-12-18 用户要求「后台 side-nav 加一个日志页面」）。

之前 ``logging.basicConfig`` 只写 stderr（Docker json-file 轮转），
容器里的 ``/data/logs`` 是空的，后台只能看到文件列表、看不到任何内容。
现在：

* ``setup_file_logging()`` 给 ``byd-energy-panel`` logger 挂一个
  ``RotatingFileHandler`` → ``data/logs/byd-energy-panel.log``（2MB × 5 份，UTF-8）。
  日志目录挂载到宿主 ``./data``，容器重启/重建不丢。
* ``list_log_files()`` / ``read_log_tail()`` 给后台日志页使用。
* 读取接口只允许读 ``config.LOG_DIR`` 下的普通文件（防路径穿越）。
"""

from __future__ import annotations

import logging
import os
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .. import config
from .timeutil import now_local

LOGGER_NAME = "byd-energy-panel"
LOG_FILE_NAME = "byd-energy-panel.log"
#: 兼容原项目名/原文件名；首次启动时迁移并同步替换日志里的名字
LEGACY_LOGGER_NAME = "byd_energy"
LEGACY_LOG_FILE_NAME = "byd-energy.log"
MAX_BYTES = 2 * 1024 * 1024  # 单个日志文件 2MB
BACKUP_COUNT = 5              # 最多保留 5 个轮转历史（byd-energy-panel.log.1 … .5）
MAX_READ_BYTES = 512 * 1024   # 单次接口最多读取文件末尾 512KB
MAX_TAIL_LINES = 2000
DEFAULT_TAIL_LINES = 500

_LOG_FORMAT = "%(asctime)s %(levelname)s [%(name)s] %(message)s"
_formatter = logging.Formatter(_LOG_FORMAT)

#: 当前挂载的文件 handler（只应有一个；测试里每个 app 生命周期会换目录）
_file_handler: RotatingFileHandler | None = None


class LogFileError(RuntimeError):
    """日志文件不合法 / 不存在。"""


def _migrate_legacy_log_files() -> None:
    """旧 ``byd-energy.log`` / ``.log.N`` → 新 ``byd-energy-panel.log``，顺手把文字里的
    旧 logger 名也替换成新名（历史日志显示一致）。目标已存在则跳过，不覆盖。
    """
    config.ensure_dirs()
    old_name = LEGACY_LOG_FILE_NAME
    for old in sorted(config.LOG_DIR.iterdir(), key=lambda p: p.name):
        if not old.is_file():
            continue
        if old.name != old_name and not old.name.startswith(old_name + "."):
            continue
        new = config.LOG_DIR / (LOG_FILE_NAME + old.name[len(old_name):])
        if new.exists():
            continue
        try:
            stat = old.stat()
            text = old.read_text(encoding="utf-8", errors="replace")
            new.write_text(text.replace(LEGACY_LOGGER_NAME, LOGGER_NAME), encoding="utf-8")
            os.utime(new, (stat.st_atime, stat.st_mtime))
            old.unlink()
        except OSError:
            logging.getLogger(LOGGER_NAME).warning("迁移旧日志文件失败：%s", old.name, exc_info=True)


def setup_file_logging() -> Path | None:
    """把应用 logger 同时写进滚动文件日志；失败不影响主服务。"""
    global _file_handler
    try:
        config.ensure_dirs()
        # 同一进程重新进入 lifespan（测试会多次）时，先摘掉旧 handler
        shutdown_file_logging()
        _migrate_legacy_log_files()
        path = config.LOG_DIR / LOG_FILE_NAME
        handler = RotatingFileHandler(
            path, maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT, encoding="utf-8"
        )
        handler.setFormatter(_formatter)
        logger = logging.getLogger(LOGGER_NAME)
        logger.addHandler(handler)
        logging.getLogger(LOGGER_NAME).setLevel(logging.INFO)
        _file_handler = handler
        return path
    except Exception:  # noqa: BLE001 - 日志写不了不应该阻断服务启动
        _file_handler = None
        logging.getLogger(LOGGER_NAME).warning("运行日志文件不可用（仅输出到容器日志）", exc_info=True)
        return None


def shutdown_file_logging() -> None:
    """关闭并摘掉文件 handler（lifespan 结束 / 重新 setup 时调用）。"""
    global _file_handler
    handler = _file_handler
    _file_handler = None
    if handler is None:
        return
    try:
        logging.getLogger(LOGGER_NAME).removeHandler(handler)
        handler.close()
    except Exception:  # noqa: BLE001
        pass


def _modified_iso(path: Path) -> str:
    stat = path.stat()
    return datetime.fromtimestamp(stat.st_mtime, tz=now_local().tzinfo).isoformat()


def list_log_files() -> list[dict]:
    """列出日志目录下的文件（新→旧），给日志页下拉框。"""
    config.ensure_dirs()
    items: list[dict] = []
    for path in sorted(config.LOG_DIR.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if not path.is_file():
            continue
        stat = path.stat()
        items.append(
            {
                "name": path.name,
                "size": stat.st_size,
                "modified_at": _modified_iso(path),
            }
        )
    return items


def resolve_log_file(name: str) -> Path:
    """把名字解析为日志目录内的文件，拒绝路径穿越。"""
    if not name or "/" in name or "\\" in name or name.startswith("."):
        raise LogFileError("非法的日志文件名")
    base = config.LOG_DIR.resolve()
    try:
        path = (base / name).resolve()
    except OSError as exc:  # noqa: BLE001
        raise LogFileError("日志文件名无效") from exc
    if base not in path.parents and path != base:
        raise LogFileError("非法的日志路径")
    if not path.is_file():
        raise LogFileError("日志文件不存在")
    return path


def read_log_tail(name: str, max_lines: int = DEFAULT_TAIL_LINES) -> dict:
    """读取日志文件末尾（默认最后 500 行，最多 2000 行）。"""
    path = resolve_log_file(name)
    max_lines = max(1, min(MAX_TAIL_LINES, int(max_lines or DEFAULT_TAIL_LINES)))
    size = path.stat().st_size
    with path.open("rb") as fh:
        start = max(0, size - MAX_READ_BYTES)
        fh.seek(start)
        data = fh.read()
    file_truncated = start > 0
    if file_truncated:
        # 丢弃从中间截断的第一行（否则会出现半截日志）
        nl = data.find(b"\n")
        if nl != -1:
            data = data[nl + 1:]
    text = data.decode("utf-8", errors="replace")
    all_lines = text.splitlines()
    window_truncated = len(all_lines) > max_lines
    lines = all_lines[-max_lines:] if window_truncated else all_lines
    return {
        "name": path.name,
        "size": size,
        "modified_at": _modified_iso(path),
        "lines": lines,
        "line_count": len(lines),
        "window_line_count": len(all_lines),
        "truncated": file_truncated or window_truncated,
        "max_lines": max_lines,
        "max_read_bytes": MAX_READ_BYTES,
    }

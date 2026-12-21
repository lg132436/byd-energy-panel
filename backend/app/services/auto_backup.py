"""数据库自动备份（2026-12-18 用户要求）。

用户原文：「给后台 数据管理 数据库备份与恢复 添加自动备份功能。」

设计
----
* 设置存在 ``app_settings``（和监控设置同款）：开关 / 间隔小时 / 保留份数。
  不写环境变量 —— 改完立即生效，并跟着数据库一起被备份/恢复。
* 后台守护线程每隔 ``POLL_SECONDS`` 秒检查一次是否到期；到期调用
  ``backup_service.create_backup(prefix="auto-backup")``。
* 只清理自己的 ``byd-energy-panel-auto-*.db``，超过保留份数的旧文件；
  手动备份、上传恢复前的 ``pre-restore-*.db`` 等一律不碰。
* 上次执行时间 / 结果 / 文件名 / 错误写回 ``app_settings``，重启后仍可看到。
* 首次开启（还没有 last_run_at）视为立即到期 —— 开启后马上执行第一次。
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy.orm import Session

from .. import config, database
from . import backup_service, settings_store
from .timeutil import now_local

logger = logging.getLogger("byd-energy-panel")

#: 自动备份文件名前缀（保留份数清理只认这个前缀）
#: 2026-12-18 用户要求统一项目名 → byd-energy-panel-auto-*.db
AUTO_PREFIX = backup_service.AUTO_BACKUP_PREFIX

KEY_ENABLED = "backup.auto.enabled"
KEY_INTERVAL_HOURS = "backup.auto.interval_hours"
KEY_KEEP = "backup.auto.keep"
KEY_LAST_RUN_AT = "backup.auto.last_run_at"
KEY_LAST_RESULT = "backup.auto.last_result"
KEY_LAST_NAME = "backup.auto.last_name"
KEY_LAST_ERROR = "backup.auto.last_error"

DEFAULT_ENABLED = False
DEFAULT_INTERVAL_HOURS = 24
MIN_INTERVAL_HOURS = 1
MAX_INTERVAL_HOURS = 720
DEFAULT_KEEP = 7
MIN_KEEP = 1
MAX_KEEP = 50

#: 调度线程检查是否到期的轮询间隔（秒）；用 Event.wait，可被 stop 立即唤醒
POLL_SECONDS = 20.0


def _truthy(raw: str | None) -> bool:
    return str(raw or "").strip().lower() in {"1", "true", "yes", "on"}


def _int_in_range(session: Session, key: str, default: int, lo: int, hi: int) -> int:
    raw = settings_store.get(session, key)
    try:
        value = int(raw) if raw is not None else default
    except (TypeError, ValueError):
        value = default
    return max(lo, min(hi, value))


def get_enabled(session: Session) -> bool:
    raw = settings_store.get(session, KEY_ENABLED)
    if raw is None:
        return DEFAULT_ENABLED
    return _truthy(raw)


def get_interval_hours(session: Session) -> int:
    return _int_in_range(session, KEY_INTERVAL_HOURS, DEFAULT_INTERVAL_HOURS, MIN_INTERVAL_HOURS, MAX_INTERVAL_HOURS)


def get_keep(session: Session) -> int:
    return _int_in_range(session, KEY_KEEP, DEFAULT_KEEP, MIN_KEEP, MAX_KEEP)


def _parse_dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        value = datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return None
    # 兼容早期没有时区后缀的写法（按业务时区理解）
    if value.tzinfo is None:
        return value.replace(tzinfo=now_local().tzinfo)
    return value


def get_settings(session: Session) -> dict:
    return {
        "enabled": get_enabled(session),
        "interval_hours": get_interval_hours(session),
        "keep": get_keep(session),
    }


def save_settings(
    session: Session, *, enabled: bool, interval_hours: int, keep: int
) -> dict:
    """保存自动备份设置（调用方负责 commit）。"""
    settings_store.set(session, KEY_ENABLED, "1" if enabled else "0")
    settings_store.set(
        session, KEY_INTERVAL_HOURS, str(max(MIN_INTERVAL_HOURS, min(MAX_INTERVAL_HOURS, int(interval_hours))))
    )
    settings_store.set(session, KEY_KEEP, str(max(MIN_KEEP, min(MAX_KEEP, int(keep)))))
    return get_settings(session)


def _list_auto_backups() -> list[Path]:
    config.ensure_dirs()
    files = [p for p in config.BACKUP_DIR.glob(f"{AUTO_PREFIX}-*.db") if p.is_file()]
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)


def prune_auto_backups(keep: int | None = None) -> list[str]:
    """只保留最近 ``keep`` 个自动备份，返回被删除文件名列表。

    ⚠ 只匹配 ``byd-energy-panel-auto-*.db``：手动备份（byd-energy-panel-*.db）、上传文件、
      ``pre-restore-*.db`` 等都不是自动备份，绝不能被自动清理。
    """
    files = _list_auto_backups()
    if keep is None:
        with database.session_scope() as session:
            keep = get_keep(session)
    removed: list[str] = []
    for path in files[max(0, int(keep)):]:
        try:
            path.unlink()
            removed.append(path.name)
        except OSError as exc:  # noqa: BLE001 - 删除旧备份失败不影响本次备份
            logger.warning("自动备份：删除旧文件失败 %s：%s", path.name, exc)
    return removed


def _record_result(ok: bool, name: str = "", error: str = "") -> None:
    """把上次自动备份的结果写回 app_settings（失败也记，便于页面显示）。"""
    try:
        with database.session_scope() as session:
            settings_store.set(session, KEY_LAST_RUN_AT, now_local().isoformat())
            settings_store.set(session, KEY_LAST_RESULT, "ok" if ok else "error")
            settings_store.set(session, KEY_LAST_NAME, name or "")
            settings_store.set(session, KEY_LAST_ERROR, error or "")
    except Exception:  # noqa: BLE001 - 记录失败不能覆盖原异常
        logger.exception("自动备份：写入运行状态失败")


class AutoBackupService:
    """进程内可停止的自动备份调度线程（同一进程只应有一个实例）。"""

    def __init__(self) -> None:
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        #: run_once 互斥：调度线程与「立即执行一次」接口不能同时跑
        self._run_lock = threading.Lock()
        self.rounds = 0

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def busy(self) -> bool:
        return self._run_lock.locked()

    def start(self) -> bool:
        """启动调度线程（已在跑返回 False）。"""
        with self._lock:
            if self.running:
                return False
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="byd-auto-backup", daemon=True)
            self._thread.start()
            return True

    def stop(self, timeout: float = 5.0) -> bool:
        """请求停止并等待退出（正在备份时最多等 timeout 秒）。"""
        with self._lock:
            thread = self._thread
            if thread is None:
                return False
            self._stop.set()
        thread.join(timeout=timeout)
        with self._lock:
            if self._thread is thread and not thread.is_alive():
                self._thread = None
        return True

    def start_if_enabled(self) -> bool:
        """按数据库设置决定是否启动；返回当前是否在运行。"""
        with database.session_scope() as session:
            if not get_enabled(session):
                self.stop()
                return False
        self.start()
        return self.running

    def restart(self) -> bool:
        """配置变化后按新开关重启线程（和 watch_service.restart 同款）。"""
        self.stop()
        return self.start_if_enabled()

    def is_due(self, now: datetime | None = None) -> bool:
        """当前是否到了下一次自动备份的时间。"""
        with database.session_scope() as session:
            if not get_enabled(session):
                return False
            last_run = _parse_dt(settings_store.get(session, KEY_LAST_RUN_AT))
            interval_hours = get_interval_hours(session)
        if last_run is None:
            # 首次启用：立即执行一次
            return True
        return (now or now_local()) >= last_run + timedelta(hours=interval_hours)

    def run_once(self, reason: str = "scheduled") -> dict:
        """同步执行一次自动备份（成功失败都返回字典，不抛业务异常）。"""
        if not self._run_lock.acquire(blocking=False):
            return {"ok": False, "busy": True, "error": "上一次自动备份还没有结束，请稍后再试"}
        try:
            started = time.time()
            keep = get_keep_from_db()
            try:
                result = backup_service.create_backup(
                    prefix=AUTO_PREFIX, note=f"自动备份（{reason}）"
                )
            except Exception as exc:  # noqa: BLE001 - 失败要记状态并让线程继续活着
                message = f"{type(exc).__name__}: {exc}"
                _record_result(False, error=message)
                logger.exception("自动备份失败")
                return {"ok": False, "error": message}
            try:
                removed = prune_auto_backups(keep)
            except Exception:  # noqa: BLE001 - 清理失败不该抹掉「本次备份成功」
                logger.exception("自动备份：清理旧自动备份失败（本次备份已成功）")
                removed = []
            _record_result(True, name=result["name"])
            logger.info(
                "自动备份完成：%s（%s 字节，用时 %.1fs）；清理旧自动备份 %s 份",
                result["name"], result.get("size", 0), time.time() - started, len(removed),
            )
            return {
                "ok": True,
                "name": result["name"],
                "size": result.get("size", 0),
                "created_at": result.get("created_at"),
                "removed": removed,
                "removed_count": len(removed),
                "kept": len(_list_auto_backups()),
            }
        finally:
            self._run_lock.release()
            self.rounds += 1

    def _due(self) -> bool:
        try:
            return self.is_due()
        except Exception:  # noqa: BLE001
            logger.exception("自动备份：检查到期时间失败")
            return False

    def _loop(self) -> None:
        logger.info("自动备份调度线程已启动（每 %s 秒检查一次）", POLL_SECONDS)
        while not self._stop.is_set():
            try:
                if self._due():
                    self.run_once("scheduled")
            except Exception:  # noqa: BLE001 - 守护线程不能因单次异常退出
                logger.exception("自动备份调度循环异常")
            if self._stop.wait(POLL_SECONDS):
                break
        logger.info("自动备份调度线程已停止")

    def status(self, session: Session) -> dict:
        enabled = get_enabled(session)
        interval_hours = get_interval_hours(session)
        keep = get_keep(session)
        last_run = _parse_dt(settings_store.get(session, KEY_LAST_RUN_AT))
        next_run_at = None
        if enabled:
            next_run = (last_run + timedelta(hours=interval_hours)) if last_run else now_local()
            next_run_at = next_run.isoformat()
        last_result = settings_store.get(session, KEY_LAST_RESULT) or None
        return {
            "enabled": enabled,
            "running": self.running,
            "busy": self.busy,
            "interval_hours": interval_hours,
            "keep": keep,
            "interval_range": {"min": MIN_INTERVAL_HOURS, "max": MAX_INTERVAL_HOURS, "unit": "hour"},
            "keep_range": {"min": MIN_KEEP, "max": MAX_KEEP},
            "last_run_at": last_run.isoformat() if last_run else None,
            "last_result": last_result,
            "last_name": settings_store.get(session, KEY_LAST_NAME) or None,
            "last_error": settings_store.get(session, KEY_LAST_ERROR) or None,
            "next_run_at": next_run_at,
            "prefix": AUTO_PREFIX,
        }


def get_keep_from_db() -> int:
    with database.session_scope() as session:
        return get_keep(session)


#: 进程内单例（和 watch_service.get_service 同款）
_service = AutoBackupService()


def get_service() -> AutoBackupService:
    return _service


def get_status(session: Session) -> dict:
    return get_service().status(session)

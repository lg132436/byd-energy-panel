"""数据库备份与恢复。

恢复时会先把当前库备份成 `byd-energy-panel-pre-restore-*.db`，再校验上传文件是否为可打开的
SQLite 数据库、是否具备三张业务表，最后原子替换。任一步失败都保留原库。
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

from .. import config
from ..services.timeutil import now_local

logger = logging.getLogger("byd-energy-panel")

#: 同进程内串行化备份创建和恢复，防止自动备份/并发恢复在写入中途读到半个库。
_db_lock = threading.RLock()

REQUIRED_TABLES = {"charging_orders", "fuel_orders", "monthly_reports"}
MAX_UPLOAD_BYTES = 512 * 1024 * 1024  # 512MB

#: 最新项目名（用户 2026-12-18：「统一为最新的项目名称 byd-energy-panel」）。
PROJECT_NAME = "byd-energy-panel"
#: 手动备份前缀（原先是旧的 byd-energy）
MANUAL_BACKUP_PREFIX = PROJECT_NAME
#: 自动备份前缀（原先是 auto-backup）
AUTO_BACKUP_PREFIX = f"{PROJECT_NAME}-auto"
#: 恢复前自动备份前缀（原先是 pre-restore）
PRE_RESTORE_PREFIX = f"{PROJECT_NAME}-pre-restore"
#: 上传恢复源文件前缀（原先是 upload）
UPLOAD_PREFIX = f"{PROJECT_NAME}-upload"


def classify_backup(name: str) -> dict:
    """按文件名识别备份来源，供后台备份列表「说明」列显示。

    同时识别旧命名（byd-energy-* / auto-backup-* / pre-restore-* / upload-*），
    这样历史快照即使还没重命名也能给出正确说明。
    """
    stem = name[:-3] if name.lower().endswith(".db") else name
    if stem.startswith(f"{AUTO_BACKUP_PREFIX}-") or stem.startswith("auto-backup-"):
        return {"source": "auto", "source_label": "自动备份"}
    if stem.startswith(f"{PRE_RESTORE_PREFIX}-") or stem.startswith("pre-restore-"):
        return {"source": "pre_restore", "source_label": "恢复前自动备份"}
    if stem.startswith(f"{UPLOAD_PREFIX}-") or stem.startswith("upload-"):
        return {"source": "upload", "source_label": "上传恢复"}

    for prefix in (f"{PROJECT_NAME}-pre-", "byd-energy-pre-"):
        if stem.startswith(prefix):
            rest = stem[len(prefix):]
            detail = {
                "monthly-suffix": "清理月报后缀副本",
                "fuel-suffix": "清理加油后缀副本",
                "suffix-cleanup": "清理充电后缀副本",
                "reorder": "订单 ID 重排",
            }
            for token, label in detail.items():
                if token in rest:
                    return {"source": "pre_operation", "source_label": f"操作前备份 · {label}"}
            return {"source": "pre_operation", "source_label": "操作前备份"}

    if stem.startswith(f"{MANUAL_BACKUP_PREFIX}-") or stem.startswith("byd-energy-"):
        return {"source": "manual", "source_label": "手动备份"}
    return {"source": "other", "source_label": "其他备份"}


def _renamed_backup_name(name: str) -> str | None:
    """旧前缀 → 新项目名前缀；已统一或无匹配返回 None。"""
    if name.startswith(f"{PROJECT_NAME}-"):
        return None
    rules = (
        ("byd-energy-", f"{PROJECT_NAME}-"),
        ("auto-backup-", f"{AUTO_BACKUP_PREFIX}-"),
        ("pre-restore-", f"{PRE_RESTORE_PREFIX}-"),
        ("upload-", f"{UPLOAD_PREFIX}-"),
    )
    for old, new in rules:
        if name.startswith(old):
            return new + name[len(old):]
    return None


def migrate_legacy_backup_names() -> list[dict]:
    """把历史备份文件（含 -wal/-shm 伴生文件）统一成 byd-energy-panel 前缀。

    2026-12-18 用户要求名称统一。只改文件名，保留原 mtime 和内容；目标已存在则跳过。
    """
    config.ensure_dirs()
    moved: list[dict] = []
    for path in sorted(config.BACKUP_DIR.iterdir(), key=lambda p: p.name):
        if not path.is_file():
            continue
        new_name = _renamed_backup_name(path.name)
        if not new_name:
            continue
        target = config.BACKUP_DIR / new_name
        if target.exists():
            continue
        try:
            path.rename(target)
            moved.append({"from": path.name, "to": new_name})
        except OSError as exc:  # noqa: BLE001 - 改名失败保持旧名，不影响启动
            logger.warning("备份文件改名失败：%s → %s：%s", path.name, new_name, exc)
    if moved:
        logger.info("已统一历史备份文件名：%d 个文件", len(moved))
        # 自动备份的「上次成功文件」状态也同步成新名字，否则页面还会显示旧名
        mapping = {item["from"]: item["to"] for item in moved}
        try:
            from .. import database
            from . import settings_store

            with database.session_scope() as session:
                last_name = settings_store.get(session, "backup.auto.last_name")
                if last_name in mapping:
                    settings_store.set(session, "backup.auto.last_name", mapping[last_name])
        except Exception:  # noqa: BLE001 - 状态名同步失败不影响文件改名
            logger.warning("备份改名后同步自动备份状态名失败", exc_info=True)
    return moved


class BackupError(RuntimeError):
    """备份 / 恢复过程中的可预期错误。"""


def _timestamp() -> str:
    return now_local().strftime("%Y%m%d-%H%M%S")


def _create_backup_locked(prefix: str = MANUAL_BACKUP_PREFIX, note: str | None = None) -> dict:
    """把当前数据库复制一份到备份目录（使用 SQLite 在线备份 API，保证一致性）。"""
    config.ensure_dirs()
    source = config.DB_PATH
    if not source.exists():
        raise BackupError("数据库文件不存在，无法备份")

    name = f"{prefix}-{_timestamp()}.db"
    target = config.BACKUP_DIR / name
    if target.exists():
        target = config.BACKUP_DIR / f"{prefix}-{_timestamp()}-{len(list(config.BACKUP_DIR.iterdir()))}.db"

    with contextlib.closing(sqlite3.connect(source)) as src, contextlib.closing(sqlite3.connect(target)) as dst:
        src.backup(dst)
    try:
        target.chmod(0o600)
    except OSError:
        pass

    return {
        "name": target.name,
        "path": str(target),
        "size": target.stat().st_size,
        "created_at": now_local().isoformat(),
        "note": note,
    }


def create_backup(prefix: str = MANUAL_BACKUP_PREFIX, note: str | None = None) -> dict:
    with _db_lock:
        return _create_backup_locked(prefix, note)


def list_backups() -> list[dict]:
    config.ensure_dirs()
    items: list[dict] = []
    for path in sorted(config.BACKUP_DIR.glob("*.db"), key=lambda p: p.stat().st_mtime, reverse=True):
        stat = path.stat()
        items.append(
            {
                "name": path.name,
                "size": stat.st_size,
                "created_at": datetime.fromtimestamp(stat.st_mtime, tz=now_local().tzinfo).isoformat(),
                **classify_backup(path.name),
            }
        )
    return items


def resolve_backup(name: str) -> Path:
    """把备份文件名解析成路径，拒绝路径穿越。"""
    if not name or "/" in name or "\\" in name or name.startswith("."):
        raise BackupError("非法的备份文件名")
    path = (config.BACKUP_DIR / name).resolve()
    if config.BACKUP_DIR.resolve() not in path.parents:
        raise BackupError("非法的备份路径")
    if not path.exists():
        raise BackupError("备份文件不存在")
    return path


def delete_backup(name: str) -> dict:
    """删除一份备份文件。

    安全约束：
      * 只允许 `.db`，且必须落在备份目录内（复用 resolve_backup 的路径校验）；
      * 绝不允许删到当前正在使用的数据库（备份目录可配置，理论上可能重叠）；
      * 顺手清掉同名的 -wal / -shm 伴生文件，避免留下孤立文件。
    """
    if not name.lower().endswith(".db"):
        raise BackupError("只能删除备份文件（.db）")

    path = resolve_backup(name)
    if path == config.DB_PATH.resolve():
        raise BackupError("不能删除正在使用的数据库")
    if not path.is_file():
        raise BackupError("这不是一个备份文件")

    size = path.stat().st_size
    try:
        path.unlink()
    except OSError as exc:
        raise BackupError(f"删除失败：{exc}") from exc
    for suffix in ("-wal", "-shm"):
        Path(str(path) + suffix).unlink(missing_ok=True)

    logger.info("已删除备份文件：%s（%d 字节）", path.name, size)
    remaining = len(list_backups())
    return {
        "deleted": path.name,
        "freed_bytes": size,
        "remaining": remaining,
        "last_backup": remaining == 0,
    }


def inspect_database(path: Path) -> dict:
    """检查一个文件是不是可用的本系统数据库。"""
    if not path.exists():
        raise BackupError("文件不存在")
    if path.stat().st_size == 0:
        raise BackupError("文件为空")
    try:
        # 必须显式 close：sqlite3 的上下文管理器只管事务，不关闭连接，
        # 留着连接会让 -wal 一直被占用，后续替换文件会失败。
        with contextlib.closing(sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)) as conn:
            check = conn.execute("PRAGMA integrity_check").fetchone()
            if not check or check[0] != "ok":
                raise BackupError(f"数据库完整性检查失败：{check[0] if check else '未知'}")
            tables = {
                row[0]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
            }
            missing = REQUIRED_TABLES - tables
            if missing:
                raise BackupError(f"备份缺少必要的数据表：{', '.join(sorted(missing))}")
            counts = {}
            for table in sorted(REQUIRED_TABLES):
                counts[table] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    except sqlite3.DatabaseError as exc:
        raise BackupError(f"不是有效的 SQLite 数据库：{exc}") from exc
    return {"integrity": "ok", "tables": sorted(REQUIRED_TABLES), "counts": counts}


def _restore_into_existing(source: Path) -> None:
    """用 SQLite 反向 backup API 把备份内容写回当前库文件。

    相比"替换文件"，这种方式不要求独占文件句柄，因此服务运行中也能恢复；
    在 Windows 上尤其重要（Windows 不允许替换被打开的文件）。
    """
    config.ensure_dirs()
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)

    with (
        contextlib.closing(sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True)) as src,
        contextlib.closing(sqlite3.connect(str(config.DB_PATH))) as dst,
    ):
        src.backup(dst)


def _snapshot_admin_credential() -> str | None:
    """恢复前记录当前管理员口令哈希状态（None 表示当前走 env 种子/未配置）。"""
    from .. import database
    from . import admin_auth

    with database.session_scope() as session:
        return admin_auth.stored_hash(session)


def _preserve_admin_credential(previous_hash: str | None) -> None:
    """恢复业务数据后保留当前管理员凭据，不能让旧备份中的口令哈希接管账号。"""
    from .. import database
    from . import admin_auth, settings_store

    with database.session_scope() as session:
        if previous_hash:
            settings_store.set(session, admin_auth.PASSWORD_HASH_KEY, previous_hash)
        else:
            # 当前没有库内哈希：恢复库中可能带来旧哈希，必须删除，继续以当前 env 种子或“未启用”为准。
            settings_store.delete(session, admin_auth.PASSWORD_HASH_KEY)
    admin_auth.revoke_all_sessions()


def _restore_backup_locked(name: str) -> dict:
    """用备份恢复当前数据库。恢复前自动备份当前库，恢复后做完整性检查。"""
    source = resolve_backup(name)
    inspect_database(source)  # 先确认备份本身可用

    pre_restore = None
    if config.DB_PATH.exists():
        pre_restore = create_backup(prefix=PRE_RESTORE_PREFIX, note=f"恢复 {name} 前的自动备份")

    from .. import database

    previous_admin_hash = _snapshot_admin_credential()
    try:
        _restore_into_existing(source)
    except (sqlite3.DatabaseError, OSError) as exc:
        # 恢复失败：原库保持不变，重新连接继续服务
        database.reset_global_engine()
        database.init_db()
        raise BackupError(f"恢复失败，原数据库未受影响：{exc}") from exc

    # 断开旧连接，让后续请求读取恢复后的数据
    database.reset_global_engine()
    database.init_db()
    _preserve_admin_credential(previous_admin_hash)

    return {
        "restored": name,
        "pre_restore_backup": pre_restore,
        "verified": inspect_database(config.DB_PATH),
    }


def restore_backup(name: str) -> dict:
    with _db_lock:
        return _restore_backup_locked(name)


def _restore_from_bytes_locked(data: bytes, filename: str | None = None) -> dict:
    """从上传的字节恢复。请求体为原始二进制，避免引入 multipart 依赖。

    上传内容先落到备份目录做校验（校验通过后它本身就是一份可用备份），
    因此不会像早期实现那样在 data/ 里留下无人管理的临时文件。
    """
    if not data:
        raise BackupError("上传内容为空")
    if len(data) > MAX_UPLOAD_BYTES:
        raise BackupError("上传文件过大（上限 512MB）")

    config.ensure_dirs()
    incoming = config.BACKUP_DIR / f"{UPLOAD_PREFIX}-{_timestamp()}.db"
    incoming.write_bytes(data)
    try:
        incoming.chmod(0o600)
    except OSError:
        pass
    try:
        inspect_database(incoming)
    except BackupError:
        incoming.unlink(missing_ok=True)
        raise
    result = restore_backup(incoming.name)
    result["uploaded_name"] = filename
    return result


def restore_from_bytes(data: bytes, filename: str | None = None) -> dict:
    with _db_lock:
        return _restore_from_bytes_locked(data, filename)


def cleanup_orphan_temp_files() -> list[str]:
    """清理历史遗留的临时文件（早期版本在 data/ 下留过 restore-*.db）。"""
    removed: list[str] = []
    for pattern in ("restore-*.db", "restore-*.db-wal", "restore-*.db-shm"):
        for path in config.DATA_DIR.glob(pattern):
            try:
                path.unlink()
                removed.append(path.name)
            except OSError:
                pass
    return removed


def database_overview() -> dict:
    """数据管理页的概览数据。

    2026-11-26 追加图片统计（用户要求）：
        · charge_images / fuel_images / monthly_images —— 各业务表**已关联图片**的记录数
        · orphan_images —— 孤儿图片数（在 image_records 里但没有任何业务记录引用）
    """
    from sqlalchemy import func, select

    from .. import database
    from ..models import ChargingOrder, FuelOrder, ImageRecord, MonthlyReport, Notification
    from . import image_ownership

    with database.session_scope() as session:
        charging = session.execute(select(func.count(ChargingOrder.id))).scalar_one()
        fuel = session.execute(select(func.count(FuelOrder.id))).scalar_one()
        monthly = session.execute(select(func.count(MonthlyReport.id))).scalar_one()
        pending = session.execute(
            select(func.count(Notification.id)).where(Notification.status == "pending")
        ).scalar_one()
        total_notifications = session.execute(select(func.count(Notification.id))).scalar_one()

        # 各业务表里「已关联图片」的条数（image_name 非空即算有图）
        charge_images = session.execute(
            select(func.count(ChargingOrder.id)).where(ChargingOrder.image_name.is_not(None))
        ).scalar_one()
        fuel_images = session.execute(
            select(func.count(FuelOrder.id)).where(FuelOrder.image_name.is_not(None))
        ).scalar_one()
        monthly_images = session.execute(
            select(func.count(MonthlyReport.id)).where(MonthlyReport.image_name.is_not(None))
        ).scalar_one()

        # 孤儿图：image_records 里的图，**名字和哈希都没被任何业务表引用**
        #
        # ⚠⚠ 2026-12-14（用户）：「把孤立图片检测逻辑同步为 判重逻辑一样」
        #   原来只按 hash 判断，与目录监控判重（3 层，第 1 层看文件名）不一致。
        #   修 EXIF 时间导致 hash 全变时，这里会把 266 张有效图全报成孤儿。
        #   现在统一走 image_ownership，名字命中即算有人用。
        owned = image_ownership.compute_owned(session)
        all_images = session.execute(
            select(ImageRecord.file_name, ImageRecord.file_hash)
        ).all()
        orphan_images = sum(
            1 for name, digest in all_images if not owned.owns(name, digest)
        )

        latest_update = None
        for column in (
            select(func.max(ChargingOrder.updated_at)).scalar_subquery(),
            select(func.max(FuelOrder.updated_at)).scalar_subquery(),
            select(func.max(MonthlyReport.updated_at)).scalar_subquery(),
        ):
            value = session.execute(select(column)).scalar_one_or_none()
            if value is not None and (latest_update is None or value > latest_update):
                latest_update = value

    size = config.DB_PATH.stat().st_size if config.DB_PATH.exists() else 0
    return {
        "charging_orders": charging,
        "fuel_orders": fuel,
        "monthly_reports": monthly,
        "total_records": charging + fuel + monthly,
        "all_transactions": charging + fuel,
        "pending_notifications": pending,
        "total_notifications": total_notifications,
        # 图片统计（用户 2026-11-26）
        "charge_images": charge_images,
        "fuel_images": fuel_images,
        "monthly_images": monthly_images,
        "orphan_images": orphan_images,
        "latest_update": latest_update.isoformat() if latest_update else None,
        "database_path": str(config.DB_PATH),
        "database_size": size,
        "backup_count": len(list_backups()),
    }


def list_orphan_images() -> list[dict]:
    """孤儿图片列表（用户 2026-11-26）。

    孤儿 = 在 `image_records` 里，但 hash **没有被任何业务记录引用**。
    典型来源：同一订单先后上传了两张不同的图，订单只认最后一张，
    前一张就变成孤儿；以及上传后取消编辑留下的图。

    ⚠ 2026-12-03 补充：**必须区分「文件还在」和「文件已丢失」**
    ==========================================================
    用户报：
        「孤儿图片 ID7 点原图 显示占位符加载失败。
          说明实际已没这个图片了，但是提醒还在。」

    原来的实现只看「hash 有没有被引用」，**完全没检查文件是否存在**，
    于是把「记录还在但文件已删」的僵尸记录也列进去 ——
    用户点「原图」直接 404，看到一个打不开的破图。

    典型案发现场：`verify_no_legacy.jpg`（2026-11-27 验证 1.0 清理时
    造的测试图，文件早删了，记录还在）。

    现在每条多返两个字段：
        file_exists        文件当前是否还在磁盘上
        file_path          记录指向的路径（文件丢了方便人工核对）

    前端据此区分展示：
        · 文件在 → 正常缩略图，可「打开原图」
        · 文件没了 → 明确提示「文件已丢失」，只提供「删除记录」

    Returns:
        [{id, file_name, file_size, status, image_type, created_at,
          url, file_exists, file_path}, ...]
        按上传时间倒序（新的先看到，方便清理刚产生的残留）。
    """
    from pathlib import Path as _Path

    from sqlalchemy import select

    from .. import database
    from ..models import ImageRecord
    from . import image_ownership

    with database.session_scope() as session:
        # ⚠⚠ 2026-12-14（用户）：「把孤立图片检测逻辑同步为 判重逻辑一样」
        #
        #   原来这里只收集业务表的 image_hash：
        #       used_hashes.update(...)
        #   于是「文件名已被引用、但 hash 因某种原因变了」的图会被误判成孤儿。
        #
        #   实测事故：修 EXIF 时间后 266/274 张的 hash 全变，
        #   本函数把 266 张有效图全报成孤儿 —— 用户若点「清理」会整批误删。
        #
        #   现在改用与目录监控**同一套判据**（image_ownership）：
        #       OwnedSet.owns(name, hash) → 名字命中也算已归属
        owned = image_ownership.compute_owned(session)

        images = session.execute(
            select(ImageRecord).order_by(ImageRecord.created_at.desc(), ImageRecord.id.desc())
        ).scalars().all()

        out = []
        for img in images:
            # ⚠ 名字 **或** 哈希任一命中 → 有人用，不是孤儿。
            #   与 watch_service 的第 1/2 层判重完全一致。
            if owned.owns(img.file_name, img.file_hash):
                continue
            # ⚠ 文件可能存在也可能已被删（用户 2026-12-03）：
            #   不能假设都在，否则前端「打开原图」会 404。
            path = img.file_path or ""
            exists = bool(path) and _Path(path).is_file()
            out.append({
                "id": img.id,
                "file_name": img.file_name,
                "file_hash": img.file_hash,
                "file_size": img.file_size,
                "status": img.status,
                "image_type": img.image_type,
                "created_at": img.created_at.isoformat() if img.created_at else None,
                # 前端直接用这个 URL 打开原图（带令牌，走 image_records 那条路）
                "url": f"/api/ocr/images/{img.id}/file",
                # 文件是否真实存在 —— 前端据此决定显示缩略图还是「文件已丢失」
                "file_exists": exists,
                "file_path": path or None,
                # ⚠ 2026-12-14：告诉用户「靠哪个判据认定它没被引用」，
                #   便于排查（例如 hash 变了但名字对不上的情况）。
                "owned_by_name": owned.owns_name(img.file_name),
                "owned_by_hash": owned.owns_hash(img.file_hash),
            })
        # 文件已丢失的排前面：它们最该被清理（用户点开就能顺手处理掉）
        out.sort(key=lambda x: (x["file_exists"], x["created_at"] or ""), reverse=False)
        return out


def purge_missing_image_records() -> dict:
    """删除「文件已不存在」的 image_records（用户 2026-12-03）。

    用户报：
        「孤儿图片 ID7 点原图 显示占位符加载失败。
          说明实际已没这个图片了，但是提醒还在。」

    这类记录没有任何价值：文件没了，原图打不开，也无法重新识别。
    留着只会让「孤儿图片」列表里永远挂着一个打不开的破图。

    ⚠ 安全边界（绝不误删）：
      · 只删**文件确实不存在**的
      · 只删**没有被任何业务记录引用**的 —— 判据与目录监控判重完全一致
        （文件名 **或** 哈希任一命中就算被引用，见 image_ownership）
      · 有业务记录引用的，即使文件丢了也**不删** ——
        那是数据完整性问题，该报警让人去恢复图片，不是静默删记录

    Returns:
        {"removed": N, "details": [{id, file_name, image_type}, ...]}
    """
    from pathlib import Path as _Path

    from sqlalchemy import select

    from .. import database
    from ..models import ImageRecord
    from . import image_ownership

    removed: list[dict] = []
    with database.session_scope() as session:
        # ⚠⚠ 2026-12-14（用户）：「把孤立图片检测逻辑同步为 判重逻辑一样」
        #   与 list_orphan_images 共用同一判据，否则列表说"是孤儿"、
        #   这里说"有人用"，用户点清理却删不掉（或反过来误删）。
        owned = image_ownership.compute_owned(session)

        for img in session.execute(select(ImageRecord)).scalars().all():
            # 有业务记录引用（名字或哈希任一命中）→ 跳过
            if owned.owns(img.file_name, img.file_hash):
                continue
            path = img.file_path or ""
            if path and _Path(path).is_file():
                continue        # 文件还在 → 是真孤儿，留给用户人工决定
            removed.append({
                "id": img.id,
                "file_name": img.file_name,
                "image_type": img.image_type,
            })
            session.delete(img)

    return {"removed": len(removed), "details": removed}

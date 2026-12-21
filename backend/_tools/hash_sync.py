"""图片字节变化后，把新的 SHA256 同步回引用它的数据库行。

背景（2026-12-14 事故）：
    修 EXIF 时间时只改文件、没改数据库 → 文件 SHA256 全变（266/274 张），
    库里的 image_hash / file_hash 全部过期，孤立图片检测把有效图当成孤儿。

约定：
    * 只更新按文件名匹配到的那几行（业务表 image_name、image_records file_name、
      通知 image_name / file_path）。
    * 不新增、不删除任何行；更新前不一致才写，行数返回给调用方记录。
    * 连接由调用方持有/提交，本模块不 commit，便于和文件写入失败一起回滚。
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
from pathlib import Path

#: 业务类型 → 引用图片哈希的业务表
KIND_TABLE: dict[str, str] = {
    "charge": "charging_orders",
    "monthly": "monthly_reports",
    "fuel": "fuel_orders",
}


def sha256_file(path: str | os.PathLike[str]) -> str:
    """分块计算文件的 SHA256（与入库时的口径一致）。"""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def resolve_db_path() -> str:
    """容器内数据库路径：优先环境变量，其次新/旧 NAS 的两个约定名。"""
    candidates: list[str] = []
    env_path = os.environ.get("BYD_DB_PATH")
    if env_path:
        candidates.append(env_path)
    candidates += ["/data/byd-energy-panel.db", "/data/byd_energy-panel.db", "/data/byd_energy.db"]
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return candidate
    raise FileNotFoundError(
        "找不到数据库文件（BYD_DB_PATH=%r，尝试了 %s）"
        % (env_path, ", ".join(candidates))
    )


def sync_db_hashes(
    conn: sqlite3.Connection,
    kind: str,
    file_name: str,
    new_hash: str,
    *,
    file_path: str | None = None,
    new_size: int | None = None,
) -> dict[str, int]:
    """把 ``new_hash`` 写回引用 ``file_name`` 的业务表 / 台账 / 通知。

    Args:
        conn: 已打开的 SQLite 连接（调用方负责 commit/rollback）。
        kind: charge / monthly / fuel。
        file_name: 图片文件名（与各表 image_name / file_name 同口径）。
        new_hash: 文件当前字节的 SHA256。
        file_path: 当前绝对路径，用于同时匹配通知里的 file_path。
        new_size: 文件当前字节数（同步更新 image_records.file_size）。

    Returns:
        ``{表名: 更新行数}``，只包含实际执行过 UPDATE 的表。
    """
    if not new_hash:
        raise ValueError("new_hash 不能为空")
    table = KIND_TABLE.get(kind)
    if table is None:
        raise ValueError(f"未知图片类型：{kind!r}")
    if not file_name:
        raise ValueError("file_name 不能为空")

    cur = conn.cursor()
    updated: dict[str, int] = {}

    # 1) 业务表：image_name → image_hash（没有文件大小列）
    cur.execute(
        f"UPDATE {table} SET image_hash=? "
        "WHERE image_name=? AND (image_hash IS NULL OR image_hash != ?)",
        (new_hash, file_name, new_hash),
    )
    updated[table] = cur.rowcount

    # 2) 图片台账：file_name → file_hash / file_size
    if new_size is not None:
        cur.execute(
            "UPDATE image_records SET file_hash=?, file_size=? "
            "WHERE file_name=? AND image_type=? AND ("
            "  file_hash IS NULL OR file_hash != ? OR "
            "  file_size IS NULL OR file_size != ?)",
            (new_hash, int(new_size), file_name, kind, new_hash, int(new_size)),
        )
    else:
        cur.execute(
            "UPDATE image_records SET file_hash=? "
            "WHERE file_name=? AND image_type=? "
            "AND (file_hash IS NULL OR file_hash != ?)",
            (new_hash, file_name, kind, new_hash),
        )
    updated["image_records"] = cur.rowcount

    # 3) 通知：image_name 或 file_path 任一命中，都指向同一张图
    if file_path:
        cur.execute(
            "UPDATE notifications SET image_hash=? "
            "WHERE (image_name=? OR file_path=?) "
            "AND (image_hash IS NULL OR image_hash != ?)",
            (new_hash, file_name, file_path, new_hash),
        )
    else:
        cur.execute(
            "UPDATE notifications SET image_hash=? "
            "WHERE image_name=? AND (image_hash IS NULL OR image_hash != ?)",
            (new_hash, file_name, new_hash),
        )
    updated["notifications"] = cur.rowcount

    return updated


__all__ = ["KIND_TABLE", "resolve_db_path", "sha256_file", "sync_db_hashes"]

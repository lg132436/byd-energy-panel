"""图片哈希同步模块单元测试（2026-12-16）。

背景：改 EXIF 时间会让文件字节变化、SHA256 全变，数据库若不一起更新，
孤立检测就会把有效图当孤儿、监控会再次入库。这里验证：
  · 业务表 / 台账 / 通知三处都按文件名同步到新哈希；
  · 其他类型的同名记录不受影响；
  · 重复调用是幂等的（一致时不写）。
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from _tools.hash_sync import sha256_file, sync_db_hashes  # noqa: E402

DB_DDL = """
CREATE TABLE charging_orders (
    id INTEGER PRIMARY KEY, image_name TEXT, image_hash TEXT
);
CREATE TABLE fuel_orders (
    id INTEGER PRIMARY KEY, image_name TEXT, image_hash TEXT
);
CREATE TABLE image_records (
    id INTEGER PRIMARY KEY, file_name TEXT, file_hash TEXT,
    file_size INTEGER, image_type TEXT
);
CREATE TABLE notifications (
    id INTEGER PRIMARY KEY, image_name TEXT, image_hash TEXT, file_path TEXT
);
"""

NAME = "IMG_20251125_112421.jpg"
OTHER_NAME = "IMG_20261209_000000.jpg"
NEW_HASH = "b" * 64
OLD_HASH = "a" * 64


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.executescript(DB_DDL)
    conn.execute(
        "INSERT INTO charging_orders (id, image_name, image_hash) VALUES (1, ?, ?)",
        (NAME, OLD_HASH),
    )
    conn.execute(
        "INSERT INTO charging_orders (id, image_name, image_hash) VALUES (2, ?, ?)",
        (OTHER_NAME, OLD_HASH),
    )
    conn.execute(
        "INSERT INTO fuel_orders (id, image_name, image_hash) VALUES (1, ?, ?)",
        (NAME, OLD_HASH),
    )
    conn.execute(
        "INSERT INTO image_records (id, file_name, file_hash, file_size, image_type)"
        " VALUES (1, ?, ?, 10, 'charge')",
        (NAME, OLD_HASH),
    )
    conn.execute(
        "INSERT INTO image_records (id, file_name, file_hash, file_size, image_type)"
        " VALUES (2, ?, ?, 10, 'fuel')",
        (NAME, OLD_HASH),
    )
    conn.execute(
        "INSERT INTO notifications (id, image_name, image_hash, file_path)"
        " VALUES (1, ?, ?, '/photos/charge/" + NAME + "')",
        (NAME, OLD_HASH),
    )
    conn.commit()  # 让后续 rollback 只回滚被测函数的写入
    return conn


def test_sha256_file_reads_bytes(tmp_path):
    p = tmp_path / "img.jpg"
    p.write_bytes(b"hello")
    assert sha256_file(p) == "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"


def test_sync_updates_only_matching_kind_and_name():
    conn = _conn()
    updated = sync_db_hashes(
        conn, "charge", NAME, NEW_HASH,
        file_path="/photos/charge/" + NAME, new_size=99,
    )
    conn.commit()
    assert updated["charging_orders"] == 1
    assert updated["image_records"] == 1
    assert updated["notifications"] == 1

    charge = conn.execute(
        "SELECT image_hash FROM charging_orders WHERE id=1"
    ).fetchone()[0]
    other = conn.execute(
        "SELECT image_hash FROM charging_orders WHERE id=2"
    ).fetchone()[0]
    fuel_order = conn.execute(
        "SELECT image_hash FROM fuel_orders WHERE id=1"
    ).fetchone()[0]
    fuel_rec = conn.execute(
        "SELECT file_hash FROM image_records WHERE id=2"
    ).fetchone()[0]
    rec_size = conn.execute(
        "SELECT file_size FROM image_records WHERE id=1"
    ).fetchone()[0]
    notif = conn.execute(
        "SELECT image_hash FROM notifications WHERE id=1"
    ).fetchone()[0]

    assert charge == NEW_HASH
    assert other == OLD_HASH          # 同名不同图不受影响
    assert fuel_order == OLD_HASH     # 类型不同不受影响
    assert fuel_rec == OLD_HASH       # 类型不同不受影响
    assert rec_size == 99
    assert notif == NEW_HASH


def test_sync_is_idempotent_when_hash_already_matches():
    conn = _conn()
    sync_db_hashes(
        conn, "charge", NAME, NEW_HASH,
        file_path="/photos/charge/" + NAME, new_size=99,
    )
    conn.commit()
    updated = sync_db_hashes(
        conn, "charge", NAME, NEW_HASH,
        file_path="/photos/charge/" + NAME, new_size=99,
    )
    assert updated == {
        "charging_orders": 0, "image_records": 0, "notifications": 0,
    }


def test_sync_unknown_kind_raises():
    conn = _conn()
    try:
        sync_db_hashes(conn, "unknown", NAME, NEW_HASH)
    except ValueError as exc:
        assert "unknown" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("未知类型应当抛 ValueError")


def test_sync_does_not_commit():
    """函数自己不能提交：文件写入失败时要能一起回滚。"""
    conn = _conn()
    sync_db_hashes(conn, "charge", NAME, NEW_HASH)
    conn.rollback()
    cur = conn.execute("SELECT image_hash FROM charging_orders WHERE id=1")
    assert cur.fetchone()[0] == OLD_HASH

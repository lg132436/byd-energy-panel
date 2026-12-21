"""备份来源「说明」列与项目名统一（2026-12-18 用户要求）。

用户原文：
  1.「数据库备份与恢复 下面的表格 在 文件名 列 后面增加一个 说明 列，说明文件来源。」
  4.「日志和数据库备份怎么还是byd_energy？…名称早就改了 byd-energy-panel 了…统一为最新的项目名称」
"""

from __future__ import annotations

from app import config
from app.services import backup_service


def test_classify_backup_current_names():
    cases = {
        "byd-energy-panel-20261218-183000.db": ("manual", "手动备份"),
        "byd-energy-panel-auto-20261218-183000.db": ("auto", "自动备份"),
        "byd-energy-panel-pre-restore-20261218-183000.db": ("pre_restore", "恢复前自动备份"),
        "byd-energy-panel-upload-20261218-183000.db": ("upload", "上传恢复"),
        "byd-energy-panel-pre-suffix-cleanup-20261216-231623.db": ("pre_operation", "操作前备份 · 清理充电后缀副本"),
        "byd-energy-panel-pre-fuel-suffix-20261217-002632.db": ("pre_operation", "操作前备份 · 清理加油后缀副本"),
        "byd-energy-panel-pre-monthly-suffix-20261217-002833.db": ("pre_operation", "操作前备份 · 清理月报后缀副本"),
        "byd-energy-panel-pre-reorder-20261217-001351.db": ("pre_operation", "操作前备份 · 订单 ID 重排"),
        "whatever.db": ("other", "其他备份"),
    }
    for name, expected in cases.items():
        got = backup_service.classify_backup(name)
        assert (got["source"], got["source_label"]) == expected, name


def test_classify_backup_legacy_names_are_recognised():
    """改名迁移之前（或迁移失败）也不能把来源标错。"""
    assert backup_service.classify_backup("byd-energy-20261216-210002.db")["source"] == "manual"
    assert backup_service.classify_backup("byd-energy-pre-suffix-cleanup-20261216-231623.db")["source_label"].endswith("清理充电后缀副本")
    assert backup_service.classify_backup("auto-backup-20261218-180329.db")["source_label"] == "自动备份"
    assert backup_service.classify_backup("pre-restore-20261216-192631.db")["source_label"] == "恢复前自动备份"
    assert backup_service.classify_backup("upload-20261216-192631.db")["source_label"] == "上传恢复"


def test_migrate_legacy_backup_names_renames_db_and_sidecars(migrated_env):
    config.ensure_dirs()
    old = [
        "byd-energy-20261216-210002.db",
        "byd-energy-20261216-210002.db-wal",
        "byd-energy-pre-reorder-20261217-001351.db",
        "auto-backup-20261218-180329.db",
        "pre-restore-20261216-192631.db",
        "upload-20261216-192631.db",
    ]
    for name in old:
        (config.BACKUP_DIR / name).write_bytes(b"x")
    # 已是新名字的文件不应被动
    keep = config.BACKUP_DIR / "byd-energy-panel-20261218-190000.db"
    keep.write_bytes(b"y")

    moved = backup_service.migrate_legacy_backup_names()
    assert len(moved) == len(old)
    names = {p.name for p in config.BACKUP_DIR.iterdir()}
    assert "byd-energy-panel-20261216-210002.db" in names
    assert "byd-energy-panel-20261216-210002.db-wal" in names
    assert "byd-energy-panel-pre-reorder-20261217-001351.db" in names
    assert "byd-energy-panel-auto-20261218-180329.db" in names
    assert "byd-energy-panel-pre-restore-20261216-192631.db" in names
    assert "byd-energy-panel-upload-20261216-192631.db" in names
    assert keep.exists()
    leftover = [
        n for n in names
        if (n.startswith("byd-energy-") and not n.startswith("byd-energy-panel-"))
        or n.startswith(("auto-backup-", "pre-restore-", "upload-"))
    ]
    assert not leftover, leftover
    # 幂等：第二次没东西可改
    assert backup_service.migrate_legacy_backup_names() == []


def test_list_backups_includes_source_label(admin_client):
    created = admin_client.post("/api/data/backup").json()
    items = admin_client.get("/api/data/backups").json()["items"]
    row = next(item for item in items if item["name"] == created["name"])
    assert row["source_label"] == "手动备份"
    assert row["source"] == "manual"
    # 新手动备份文件使用最新项目名前缀
    assert created["name"].startswith("byd-energy-panel-")

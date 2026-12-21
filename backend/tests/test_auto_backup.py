"""自动备份功能（2026-12-18 用户要求）回归测试。

用户原文：「给后台 数据管理 数据库备份与恢复 添加自动备份功能。」

覆盖：
  * 默认关闭，GET/PUT 需要管理员；
  * 参数校验范围（间隔 1–720 小时、保留 1–50 份）；
  * 「立即执行一次」会生成 byd-energy-panel-auto-*.db，并按保留份数只清理自动备份，
    手动备份 / pre-restore 等不动；
  * 启用后调度线程运行并自动完成首次备份，关闭后停止。
"""

from __future__ import annotations

import time

import pytest

from app import config


def _auto_files():
    return sorted(config.BACKUP_DIR.glob("byd-energy-panel-auto-*.db"))


def _wait_until(predicate, seconds=5.0):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


def test_auto_backup_defaults_and_requires_admin(client, admin_client):
    assert client.get("/api/data/auto-backup").status_code == 401
    assert client.post("/api/data/auto-backup/run").status_code == 401
    assert client.put(
        "/api/data/auto-backup",
        json={"enabled": False, "interval_hours": 24, "keep": 7},
    ).status_code == 401

    body = admin_client.get("/api/data/auto-backup").json()
    assert body["enabled"] is False
    assert body["interval_hours"] == 24
    assert body["keep"] == 7
    assert body["running"] is False
    assert body["last_run_at"] is None
    assert body["next_run_at"] is None


@pytest.mark.parametrize(
    "payload",
    [
        {"enabled": True, "interval_hours": 0, "keep": 7},
        {"enabled": True, "interval_hours": 721, "keep": 7},
        {"enabled": True, "interval_hours": 24, "keep": 0},
        {"enabled": True, "interval_hours": 24, "keep": 51},
        {"enabled": True, "interval_hours": 24},
    ],
)
def test_auto_backup_settings_validation(admin_client, payload):
    assert admin_client.put("/api/data/auto-backup", json=payload).status_code == 422


def test_auto_backup_run_creates_backup_and_prunes_only_auto(admin_client):
    # 先手动备份一份，后面验证自动清理不会动它
    manual = admin_client.post("/api/data/backup")
    assert manual.status_code == 200, manual.text
    manual_name = manual.json()["name"]
    assert manual_name.startswith("byd-energy-panel-")

    saved = admin_client.put(
        "/api/data/auto-backup",
        json={"enabled": False, "interval_hours": 24, "keep": 2},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["enabled"] is False

    for _ in range(3):
        response = admin_client.post("/api/data/auto-backup/run")
        assert response.status_code == 200, response.text
        assert response.json()["ok"] is True

    autos = _auto_files()
    assert len(autos) == 2, "保留最近 2 份自动备份"
    assert all(p.name.startswith("byd-energy-panel-auto-") for p in autos)
    assert (config.BACKUP_DIR / manual_name).exists(), "自动清理不能删除手动备份"

    status = admin_client.get("/api/data/auto-backup").json()
    assert status["last_result"] == "ok"
    assert status["last_name"] in {p.name for p in autos}
    assert status["last_run_at"]
    assert status["last_error"] is None


def test_enable_starts_scheduler_and_disabling_stops_it(admin_client):
    try:
        saved = admin_client.put(
            "/api/data/auto-backup",
            json={"enabled": True, "interval_hours": 24, "keep": 3},
        )
        assert saved.status_code == 200, saved.text
        body = saved.json()
        assert body["enabled"] is True
        assert body["running"] is True, "启用后自动备份调度线程应在运行"

        # 首次启用（没有 last_run_at）视为到期 → 线程会立即执行第一份
        assert _wait_until(lambda: len(_auto_files()) >= 1), "启用后没有自动生成备份文件"
        assert _wait_until(
            lambda: admin_client.get("/api/data/auto-backup").json()["last_result"] == "ok"
        ), "自动备份完成后没有写回 last_result"
        status = admin_client.get("/api/data/auto-backup").json()
        assert status["last_result"] == "ok"
        assert status["last_name"]
        assert status["next_run_at"], "启用后应给出下次执行时间"
    finally:
        saved = admin_client.put(
            "/api/data/auto-backup",
            json={"enabled": False, "interval_hours": 24, "keep": 3},
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["running"] is False, "关闭后调度线程应停止"

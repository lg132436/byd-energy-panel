"""运行日志页面（2026-12-18 用户要求）后端回归测试。

覆盖：日志写入滚动文件、列表接口、读取末尾行数、管理员鉴权、路径穿越拒绝。
"""

from __future__ import annotations

import logging
from pathlib import Path

from app import config
from app.services import runtime_logs

FE = Path(__file__).resolve().parents[2] / "frontend" / "src"


def test_log_file_is_written_listed_and_readable(admin_client):
    logger = logging.getLogger("byd-energy-panel")
    marker = "TEST-RUNTIME-LOG-MARKER-20261218"
    logger.info(marker)

    listing = admin_client.get("/api/data/logs")
    assert listing.status_code == 200, listing.text
    body = listing.json()
    names = [item["name"] for item in body["items"]]
    assert runtime_logs.LOG_FILE_NAME in names
    entry = next(item for item in body["items"] if item["name"] == runtime_logs.LOG_FILE_NAME)
    assert entry["size"] > 0
    assert entry["modified_at"]

    content = admin_client.get(
        "/api/data/logs/content",
        params={"name": runtime_logs.LOG_FILE_NAME, "lines": 100},
    )
    assert content.status_code == 200, content.text
    payload = content.json()
    assert marker in "\n".join(payload["lines"])
    assert payload["name"] == runtime_logs.LOG_FILE_NAME
    assert payload["line_count"] == len(payload["lines"])


def test_log_content_respects_tail_line_limit_and_validates(admin_client):
    logger = logging.getLogger("byd-energy-panel")
    for i in range(30):
        logger.info("TEST-TAIL-LINE-%02d", i)

    small = admin_client.get(
        "/api/data/logs/content", params={"name": runtime_logs.LOG_FILE_NAME, "lines": 5}
    )
    assert small.status_code == 200
    payload = small.json()
    assert len(payload["lines"]) == 5
    assert payload["truncated"] is True
    assert payload["lines"][-1].endswith("TEST-TAIL-LINE-29")

    assert admin_client.get(
        "/api/data/logs/content", params={"name": runtime_logs.LOG_FILE_NAME, "lines": 0}
    ).status_code == 422
    assert admin_client.get(
        "/api/data/logs/content", params={"name": runtime_logs.LOG_FILE_NAME, "lines": 99999}
    ).status_code == 422


def test_logs_are_admin_only_and_reject_traversal(client, admin_client):
    assert client.get("/api/data/logs").status_code == 401
    assert client.get("/api/data/logs/content", params={"name": runtime_logs.LOG_FILE_NAME}).status_code == 401

    for bad in ("../byd_energy.db", "../../etc/passwd", ".env", "nope.log"):
        response = admin_client.get("/api/data/logs/content", params={"name": bad})
        assert response.status_code in (400, 404), (bad, response.status_code)


def test_admin_logs_page_and_nav_are_wired_up():
    """后台 side-nav 的「日志」页：路由、菜单、组件都要到位。"""
    main_js = (FE / "admin" / "main.js").read_text(encoding="utf-8")
    assert 'path: "/logs"' in main_js
    assert 'import("./views/AdminLogs.vue")' in main_js

    app = (FE / "admin" / "AdminApp.vue").read_text(encoding="utf-8")
    assert '{ path: "/logs", label: "日志"' in app

    page = (FE / "admin" / "views" / "AdminLogs.vue").read_text(encoding="utf-8")
    assert "dataApi.logContent" in page
    assert "dataApi.logs()" in page


def test_admin_data_page_has_auto_backup_controls():
    src = (FE / "admin" / "views" / "AdminData.vue").read_text(encoding="utf-8")
    assert "dataApi.autoBackupStatus()" in src
    assert "dataApi.saveAutoBackup(" in src
    assert "dataApi.runAutoBackup()" in src
    assert "自动备份" in src
    # 文件名后新增「说明」列（用户 2026-12-18）
    assert 'prop="source_label"' in src
    assert 'label="说明"' in src


def test_admin_logs_page_shows_newest_first():
    """用户 2026-12-18：后台日志显示顺序改成最新在最上面。"""
    src = (FE / "admin" / "views" / "AdminLogs.vue").read_text(encoding="utf-8")
    assert "lines.value = [...(data.lines || [])].reverse()" in src
    assert "scrollToTop" in src
    assert "最新在最上面" in src


def test_legacy_log_file_is_migrated_to_new_project_name(migrated_env):
    """旧的 byd-energy.log 首次启动时改名 byd-energy-panel.log，文字里的旧 logger 名一起更新。"""
    config.ensure_dirs()
    old = config.LOG_DIR / "byd-energy.log"
    old.write_text(
        "2026-12-18 18:03:11,000 INFO [byd_energy] old logger name\n",
        encoding="utf-8",
    )
    try:
        runtime_logs.setup_file_logging()
        new = config.LOG_DIR / "byd-energy-panel.log"
        assert new.is_file()
        assert not old.exists()
        text = new.read_text(encoding="utf-8")
        assert "[byd-energy-panel]" in text
        assert "byd_energy" not in text
    finally:
        runtime_logs.shutdown_file_logging()

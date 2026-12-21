"""后台操作审计日志（2026-12-18 用户要求）。

用户原文：「我刚才改了后台目录监控时间 从1分钟改成5分钟。但是日志没反应出来这个操作。
顺便检查其他操作还也没有漏日志的。」
"""

from __future__ import annotations


def _log_text(admin_client) -> str:
    res = admin_client.get(
        "/api/data/logs/content", params={"name": "byd-energy-panel.log", "lines": 500}
    )
    assert res.status_code == 200, res.text
    return "\n".join(res.json()["lines"])


def test_watch_interval_change_is_logged_with_old_and_new(admin_client):
    # 先把间隔设成 1（这一步本身也会有日志），再改到 5 模拟用户的操作
    one = admin_client.put("/api/watch/settings", json={"interval_minutes": 1})
    assert one.status_code == 200, one.text
    five = admin_client.put("/api/watch/settings", json={"interval_minutes": 5})
    assert five.status_code == 200, five.text

    text = _log_text(admin_client)
    assert "目录监控设置已修改" in text
    assert "轮询间隔 1 → 5 分钟" in text
    # 同时要有统一的「后台操作」审计行（路由摘要 + 方法/路径）
    assert "后台操作：" in text
    assert "/api/watch/settings" in text


def test_other_admin_write_operation_is_auto_audited(admin_client):
    """改通知状态这种日常写操作也要自动留痕（原来只有少量 logger 调用）。"""
    items = admin_client.get(
        "/api/notifications", params={"audience": "all", "include_ocr": True, "page_size": 5}
    ).json()["items"]
    assert items
    nid = items[0]["id"]
    response = admin_client.patch(
        f"/api/notifications/{nid}",
        json={"status": "ignored", "resolution_note": "audit-log-test"},
    )
    assert response.status_code == 200, response.text
    text = _log_text(admin_client)
    assert "后台操作：" in text
    assert f"/api/notifications/{nid}" in text
    assert "处理通知" in text


def test_readonly_post_preview_is_not_audited(admin_client):
    """只读的检查/预览类 POST 不能刷审计日志。"""
    response = admin_client.post("/api/watch/check")
    assert response.status_code == 200, response.text
    text = _log_text(admin_client)
    assert "/api/watch/check" not in text
    assert "重新检查当前三个监控目录" not in text

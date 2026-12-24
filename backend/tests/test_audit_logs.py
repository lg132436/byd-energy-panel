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


def test_manual_charging_crud_is_logged(admin_client):
    created = admin_client.post(
        "/api/charging",
        json={
            "start_time": "2026-11-11T08:00:00",
            "end_time": "2026-11-11T09:00:00",
            "total_amount": 66.6,
            "energy_kwh": 55.5,
            "duration_minutes": 60.0,
        },
    )
    assert created.status_code == 200, created.text
    oid = created.json()["id"]
    updated = admin_client.patch(f"/api/charging/{oid}", json={"note": "日志测试"})
    assert updated.status_code == 200, updated.text
    deleted = admin_client.delete(f"/api/charging/{oid}")
    assert deleted.status_code == 200, deleted.text

    text = _log_text(admin_client)
    assert f"数据入库：充电订单 #{oid}（手动新增 · 2026-11-11 · ¥66.60 · 55.5度）" in text
    assert f"数据修改：充电订单 #{oid}（字段：note）" in text
    assert f"数据删除：充电订单 #{oid}（2026-11-11 · ¥66.60 · 55.5度）" in text


def test_manual_fuel_crud_is_logged(admin_client):
    created = admin_client.post(
        "/api/fuel",
        json={
            "fuel_date": "2026-11-10T18:30:00",
            "fuel_grade": "95",
            "amount": 300.0,
            "volume_liters": 40.0,
        },
    )
    assert created.status_code == 200, created.text
    fid = created.json()["id"]
    assert admin_client.patch(f"/api/fuel/{fid}", json={"note": "日志测试"}).status_code == 200
    assert admin_client.delete(f"/api/fuel/{fid}").status_code == 200

    text = _log_text(admin_client)
    assert f"数据入库：加油记录 #{fid}（手动新增 · 2026-11-10 · ¥300.00）" in text
    assert f"数据修改：加油记录 #{fid}（字段：note）" in text
    assert f"数据删除：加油记录 #{fid}（2026-11-10 · ¥300.00）" in text


def test_manual_monthly_crud_is_logged(admin_client):
    created = admin_client.post(
        "/api/monthly", json={"year": 2027, "month": 1, "driving_mileage": 100.0},
    )
    assert created.status_code == 200, created.text
    rid = created.json()["id"]
    assert admin_client.patch(f"/api/monthly/{rid}", json={"driving_mileage": 123.0}).status_code == 200
    assert admin_client.delete(f"/api/monthly/{rid}").status_code == 200

    text = _log_text(admin_client)
    assert f"数据入库：月报 #{rid}（手动新增 · 2027-01）" in text
    assert f"数据修改：月报 #{rid}（字段：driving_mileage）" in text
    assert f"数据删除：月报 #{rid}（2027-01）" in text


def test_recognized_charge_ingest_is_logged(session, caplog):
    """自动识别入库不经过 HTTP，也必须写一条“数据入库”。"""
    import logging

    from app.models import ImageRecord
    from app.services import charging_ingest, ocr_cache

    caplog.set_level(logging.INFO, logger="byd-energy-panel.audit")
    text = """订单已完成
订单编号
42407212167670349226
2026年08月24日
00:21:11起
01:06:16止
充电时长
45分钟5秒
充电电量
28.606度
订单总额
18.85元
"""
    img = ImageRecord(
        file_path="originals/audit-auto.jpg",
        file_name="audit-auto.jpg",
        file_hash="hash-audit-auto",
        file_size=1234,
        image_type="charge",
        source_dir="test",
        status="ocr_done",
    )
    session.add(img)
    session.flush()
    ocr_cache.save(
        session, img.file_name, engine="test", text=text,
        lines=[{"text": "x", "box": [], "score": 0.9}],
    )
    session.flush()

    result = charging_ingest.ingest_image(session, img.id)
    assert result.status == charging_ingest.WRITTEN, result.message
    messages = [
        record.getMessage()
        for record in caplog.records
        if record.name == "byd-energy-panel.audit"
    ]
    assert (
        f"数据入库：充电订单 #{result.record_id}（识别入库 · 2026-08-24 · ¥18.85 · 28.61度）"
        in messages
    )


def test_record_brief_formats_charging_kwh_compactly():
    from datetime import date

    from app.services.audit_log import record_brief

    assert record_brief(when=date(2026, 8, 24), amount=99.0, energy_kwh=99.0) == (
        "2026-08-24 · ¥99.00 · 99度"
    )
    assert record_brief(when=date(2026, 8, 24), amount=18.85, energy_kwh=28.606) == (
        "2026-08-24 · ¥18.85 · 28.61度"
    )

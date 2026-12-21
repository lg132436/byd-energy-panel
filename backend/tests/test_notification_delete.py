"""删除通知接口测试（用户 2026-11-15 要求）。

重点验证：
  * 删除只影响 notifications 表，不动任何业务数据
  * 需要管理员鉴权
  * 404 / 幂等 / 返回值
"""

from app.models import ChargingOrder, FuelOrder, MonthlyReport, Notification


def _new_notification(session, **kw):
    base = dict(
        category="data_validation",
        severity="warning",
        title="待删除的测试通知",
        message="测试用途",
        source_type="charging_order",
        source_id=1,
        status="pending",
    )
    base.update(kw)
    n = Notification(**base)
    session.add(n)
    session.flush()
    return n


def test_delete_notification(admin_client, session):
    """删除一条通知，返回被删记录的信息。"""
    n = _new_notification(session, title="删除测试-A")
    session.commit()
    nid = n.id

    r = admin_client.delete(f"/api/notifications/{nid}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["deleted"] is True
    assert body["notification"]["id"] == nid
    assert body["notification"]["title"] == "删除测试-A"

    # 列表里不再有它
    ids = [
        i["id"] for i in
        admin_client.get("/api/notifications", params={"audience": "all"}).json()["items"]
    ]
    assert nid not in ids


def test_delete_notification_does_not_touch_business_data(admin_client, session):
    """⚠ 关键：删通知绝不能删业务记录（source_type/source_id 只是弱关联）。"""
    n = _new_notification(session, source_type="charging_order", source_id=1)
    session.commit()
    nid = n.id

    before = {
        "charging": session.execute(
            __import__("sqlalchemy").select(__import__("sqlalchemy").func.count(ChargingOrder.id))
        ).scalar_one(),
        "fuel": session.execute(
            __import__("sqlalchemy").select(__import__("sqlalchemy").func.count(FuelOrder.id))
        ).scalar_one(),
        "monthly": session.execute(
            __import__("sqlalchemy").select(__import__("sqlalchemy").func.count(MonthlyReport.id))
        ).scalar_one(),
    }

    assert admin_client.delete(f"/api/notifications/{nid}").status_code == 200

    after = {
        "charging": session.execute(
            __import__("sqlalchemy").select(__import__("sqlalchemy").func.count(ChargingOrder.id))
        ).scalar_one(),
        "fuel": session.execute(
            __import__("sqlalchemy").select(__import__("sqlalchemy").func.count(FuelOrder.id))
        ).scalar_one(),
        "monthly": session.execute(
            __import__("sqlalchemy").select(__import__("sqlalchemy").func.count(MonthlyReport.id))
        ).scalar_one(),
    }
    assert before == after
    # id=1 的充电记录仍然存在
    assert session.get(ChargingOrder, 1) is not None


def test_delete_notification_not_found(admin_client):
    """不存在的通知 → 404。"""
    assert admin_client.delete("/api/notifications/999999").status_code == 404


def test_delete_notification_requires_admin(no_admin_client):
    """未登录不能删。"""
    assert no_admin_client.delete("/api/notifications/1").status_code in (401, 403)


def test_delete_notification_updates_summary(admin_client, session):
    """删除后统计数量同步减少。"""
    n = _new_notification(session, title="删除测试-B", status="pending")
    session.commit()
    nid = n.id

    before = admin_client.get(
        "/api/notifications/summary", params={"audience": "all"}
    ).json()["total"]

    assert admin_client.delete(f"/api/notifications/{nid}").status_code == 200

    after = admin_client.get(
        "/api/notifications/summary", params={"audience": "all"}
    ).json()["total"]
    assert after == before - 1

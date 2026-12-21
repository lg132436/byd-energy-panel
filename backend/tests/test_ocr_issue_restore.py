"""OCR 异常「忽略 → 找回 → 恢复」闭环测试。

用户 2026-11-18 报的缺陷：
    「把 OCR 异常管理 通知ID8 点了忽略 然后再也找不到了。」

根因：`GET /api/ocr/issues` 的 SQL 把 `status == pending` 写死，
忽略后这条记录在**任何界面**都不再出现 —— 数据还在库里，但看不到也点不了，
误点一次就再也处理不了。

修复：
  1. 列表加 `status` 参数（pending / ignored / all）
  2. 新增 `POST /api/ocr/issues/{id}/restore` 把已忽略的恢复为待处理

这些测试守住这三件事，避免以后又退化成"忽略即消失"。
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models import ChargingOrder, Notification
from app.services import notify


def _make_issue(session, *, category="monthly_exists",
                title="2026-01 月报已存在，未覆盖",
                status=notify.STATUS_PENDING):
    """造一条 OCR 异常通知。"""
    n = notify.create(
        session, category=category, severity="warning",
        title=title, message="测试用异常原因",
    )
    n.status = status
    session.flush()
    return n


def _issue_ids(client, **params):
    r = client.get("/api/ocr/issues", params={"page_size": 100, **params},
                   headers=client.headers)
    assert r.status_code == 200, r.text
    return [i["notification_id"] for i in r.json()["items"]]


# ---------------------------------------------------------------------------
# 列表筛选：pending / ignored / all
# ---------------------------------------------------------------------------


def test_list_default_is_pending_only(admin_client, session):
    """默认（不传 status）只返回待处理。"""
    p = _make_issue(session, title="待处理的")
    i = _make_issue(session, title="已忽略的", status=notify.STATUS_IGNORED)
    session.commit()

    ids = _issue_ids(admin_client)
    assert p.id in ids
    assert i.id not in ids, "默认列表不应含已忽略的记录"


def test_list_status_ignored_is_queryable(admin_client, session):
    """★ 修复点：status=ignored 必须能查到已忽略的记录。

    这是用户"再也找不到了"的直接解决办法 —— 至少能看见它。
    """
    i = _make_issue(session, title="已忽略的", status=notify.STATUS_IGNORED)
    session.commit()

    ids = _issue_ids(admin_client, status="ignored")
    assert i.id in ids, "已忽略的记录必须能在 ignored 视图里查到"


def test_list_status_all_includes_both(admin_client, session):
    """status=all 同时含待处理与已忽略。"""
    p = _make_issue(session, title="待处理的")
    i = _make_issue(session, title="已忽略的", status=notify.STATUS_IGNORED)
    session.commit()

    ids = _issue_ids(admin_client, status="all")
    assert p.id in ids
    assert i.id in ids


def test_list_status_invalid_rejected(admin_client):
    """非法 status 值 → 422（pattern 校验）。"""
    r = admin_client.get("/api/ocr/issues", params={"status": "done"}, headers=admin_client.headers)
    assert r.status_code == 422


# ---------------------------------------------------------------------------
# 忽略 → 恢复
# ---------------------------------------------------------------------------


def test_ignore_then_restore_cycle(admin_client, session):
    """完整闭环：pending → ignore → 从待处理消失 → 恢复 → 回到待处理。"""
    n = _make_issue(session, title="2026-06 月报已存在，未覆盖")
    session.commit()
    nid = n.id

    # 初始在待处理里
    assert nid in _issue_ids(admin_client)

    # 忽略
    r = admin_client.post(f"/api/ocr/issues/{nid}/ignore",
                          json={"note": "误点"}, headers=admin_client.headers)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ignored"

    # 从待处理消失 —— 这就是用户遇到的现象
    assert nid not in _issue_ids(admin_client)
    # 但能在已忽略里查到 —— 修复点
    assert nid in _issue_ids(admin_client, status="ignored")

    # 恢复
    r = admin_client.post(f"/api/ocr/issues/{nid}/restore", headers=admin_client.headers)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "pending"

    # 回到待处理
    assert nid in _issue_ids(admin_client)

    # 数据库里状态与清理后的字段都对
    session.expire_all()
    row = session.get(Notification, nid)
    assert row.status == "pending"
    assert row.resolved_at is None
    assert row.resolution_note is None


def test_restore_rejects_non_ignored(admin_client, session):
    """只有 ignored 的才能恢复；对 pending 恢复 → 409。"""
    n = _make_issue(session)
    session.commit()

    r = admin_client.post(f"/api/ocr/issues/{n.id}/restore", headers=admin_client.headers)
    assert r.status_code == 409


def test_restore_missing_notification(admin_client):
    r = admin_client.post("/api/ocr/issues/999999/restore", headers=admin_client.headers)
    assert r.status_code == 404


def test_restore_rejects_non_ocr_category(admin_client, session):
    """非 OCR 异常类别不能被当作异常恢复（400）。"""
    n = notify.create(session, category="system", severity="error",
                      title="系统异常", message="x")
    session.commit()

    r = admin_client.post(f"/api/ocr/issues/{n.id}/restore", headers=admin_client.headers)
    assert r.status_code == 400


def test_restore_requires_admin(client, session):
    """未登录不能恢复。"""
    n = _make_issue(session, status=notify.STATUS_IGNORED)
    session.commit()
    r = client.post(f"/api/ocr/issues/{n.id}/restore")
    assert r.status_code in (401, 403)


def test_restore_does_not_touch_business_data(admin_client, session):
    """★ 恢复只改通知状态，绝不碰业务表。"""
    before = len(session.execute(select(ChargingOrder)).scalars().all())

    n = _make_issue(session, status=notify.STATUS_IGNORED)
    session.commit()
    admin_client.post(f"/api/ocr/issues/{n.id}/restore", headers=admin_client.headers)

    session.expire_all()
    after = len(session.execute(select(ChargingOrder)).scalars().all())
    assert after == before, "恢复异常不得增删任何充电记录"


def test_list_returns_status_field(admin_client, session):
    """★ 列表必须返回 status 字段。

    前端操作列要按**行状态**决定显示「处理/忽略」还是「恢复」。
    之前接口没返回 status，导致「全部」视图里已忽略的行仍显示「处理」按钮
    （2026-11-18 用户看截图发现）。这条测试守住该字段。
    """
    p = _make_issue(session, title="待处理的")
    i = _make_issue(session, title="已忽略的", status=notify.STATUS_IGNORED)
    session.commit()

    r = admin_client.get("/api/ocr/issues",
                         params={"status": "all", "page_size": 100},
                         headers=admin_client.headers)
    assert r.status_code == 200
    by_id = {x["notification_id"]: x for x in r.json()["items"]}

    assert by_id[p.id]["status"] == "pending"
    assert by_id[i.id]["status"] == "ignored"


# ---------------------------------------------------------------------------
# 与「通知与异常」的分工不变
# ---------------------------------------------------------------------------


def test_notifications_page_still_excludes_ocr_categories(admin_client, session):
    """通知与异常页仍排除 OCR 专管的 9 类（2026-11-18 的分工不变）。"""
    for cat in ("monthly_exists", "charge_duplicate", "ocr_recognition"):
        notify.create(session, category=cat, severity="warning",
                      title=f"{cat} 标题", message="x")
    notify.create(session, category="system", severity="error",
                  title="系统异常", message="x")
    session.commit()

    r = admin_client.get("/api/notifications",
                         params={"audience": "all", "page_size": 100},
                         headers=admin_client.headers)
    cats = {i["category"] for i in r.json()["items"]}
    assert "monthly_exists" not in cats
    assert "charge_duplicate" not in cats
    assert "ocr_recognition" not in cats
    assert "system" in cats

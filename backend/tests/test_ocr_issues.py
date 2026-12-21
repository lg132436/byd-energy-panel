"""OCR 异常管理接口测试（用户 2026-11-15）。

覆盖：
  * 异常列表只返回「未处理」
  * 详情返回 OCR 文字、解析初值、字段定义
  * 人工审核入库（充电订单 / 月报）
  * 必填校验、0 值校验、同月冲突
  * 忽略时同步处理通知
  * 删除图片（含物理文件、级联清理、不动业务表）
"""

from datetime import datetime

import pytest
from sqlalchemy import select

from app.models import (
    ChargingOrder, ImageRecord, MonthlyReport, Notification, )

OCR_ISSUE_CATEGORIES = (
    "charge_ingest_failed", "charge_duplicate", "monthly_month_missing",
    "monthly_exists", "monthly_fee_mismatch", "ocr_recognition",
)


def _make_issue(session, *, category="charge_ingest_failed", image_type="charge",
                ocr_text="订单总额 13.91元 电费 9.13元 服务费 4.78元\n"
                         "充电信息 02月13日 05:28起 45分钟 06:13止\n"
                         "合计充电电量 18.3960 度\n"
                         "充电场站 甲辛子巳子巳丙丑申亥停车场充电站\n"
                         "电桩编号 4601343478587871",
                status="pending", file_name="test_issue.jpg", with_file=True):
    """建一条 OCR 异常（图片 + OCR 文本 + 通知）。"""
    from app import config
    from pathlib import Path

    img = ImageRecord(
        file_path=f"ocr-images/originals/{file_name}",
        file_name=file_name,
        file_hash=f"h-{file_name}",
        file_size=1000,
        image_type=image_type,
        source_dir="upload",
        status="ocr_done",
    )
    session.add(img)
    session.flush()

    if with_file:
        originals = config.DATA_DIR / "ocr-images" / "originals"
        originals.mkdir(parents=True, exist_ok=True)
        f = originals / file_name
        f.write_bytes(b"fake-image-bytes")
        try:
            f.chmod(0o444)
        except OSError:
            pass

    # 2026-11-22：代码改读 ocr_text_cache（键是文件名）。
    # 测试两个都写，保证新代码能读到、老路径也不炸。
    from app.services import ocr_cache as _cache
    session.flush()
    # 传一行带 score 的 lines，让缓存算出 confidence（断言期望 0.94）
    _cache.save(
        session, img.file_name, engine="test", text=ocr_text,
        lines=[{"text": "x", "box": [], "score": 0.94}],
    )
    # 2026-11-22：代码改读 ocr_text_cache（键是文件名），测试同步写一份
    from app.services import ocr_cache as _oc
    _rec = session.get(ImageRecord, img.id)
    if _rec is not None:
        _oc.save(session, _rec.file_name, engine="test",
                  text=ocr_text, lines=[{"text": "x", "box": [], "score": 0.94}])

    n = Notification(
        category=category,
        severity="warning",
        title="充电订单入库失败",
        message="因缺少 charge_date（日期）字段入库失败。",
        source_type="image_record",
        source_id=img.id,
        status=status,
    )
    session.add(n)
    session.flush()
    return n, img


# ---------------------------------------------------------------------------
# 列表
# ---------------------------------------------------------------------------

def test_issues_list_only_pending(admin_client, session):
    """只返回未处理的；已处理/已忽略的不出现。"""
    n1, _ = _make_issue(session, file_name="a.jpg")
    n2, _ = _make_issue(session, file_name="b.jpg", status="resolved")
    n3, _ = _make_issue(session, file_name="c.jpg", status="ignored")
    session.commit()

    r = admin_client.get("/api/ocr/issues")
    assert r.status_code == 200, r.text
    ids = [x["notification_id"] for x in r.json()["items"]]
    assert n1.id in ids
    assert n2.id not in ids
    assert n3.id not in ids


def test_issues_list_excludes_non_ocr_categories(admin_client, session):
    """历史迁移这类通知不属于 OCR 异常，不该出现。"""
    n1, _ = _make_issue(session, file_name="d.jpg")
    other = Notification(
        category="history_migration", severity="warning", title="历史迁移",
        message="x", status="pending",
    )
    session.add(other)
    session.commit()

    ids = [x["notification_id"] for x in admin_client.get("/api/ocr/issues").json()["items"]]
    assert n1.id in ids
    assert other.id not in ids


def test_issues_list_has_ocr_text_and_file(admin_client, session):
    n, img = _make_issue(session, file_name="e.jpg")
    session.commit()

    item = next(
        x for x in admin_client.get("/api/ocr/issues").json()["items"]
        if x["notification_id"] == n.id
    )
    assert item["image_id"] == img.id
    assert item["file_name"] == "e.jpg"
    assert "13.91" in item["ocr_text"]
    assert item["ocr_confidence"] == pytest.approx(0.94)


def test_issues_stats(admin_client, session):
    _make_issue(session, file_name="s1.jpg")
    _make_issue(session, file_name="s2.jpg", category="charge_duplicate")
    session.commit()

    st = admin_client.get("/api/ocr/issues").json()["stats"]
    assert st["pending"] >= 2
    assert st["duplicate"] >= 1
    assert "done_this_week" in st


def test_issues_requires_admin(client):
    assert client.get("/api/ocr/issues").status_code in (401, 403)


# ---------------------------------------------------------------------------
# 详情
# ---------------------------------------------------------------------------

def test_issue_detail_shape(admin_client, session):
    n, img = _make_issue(session, file_name="det.jpg")
    session.commit()

    r = admin_client.get(f"/api/ocr/issues/{n.id}")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["notification"]["id"] == n.id
    assert d["image"]["image_type"] == "charge"
    assert "13.91" in d["ocr_text"]
    # 字段定义：核心三字段必填
    req = {f["key"] for f in d["field_defs"] if f["required"]}
    assert req == {"charge_date", "total_amount", "energy_kwh"}


def test_issue_detail_monthly_fields(admin_client, session):
    n, _ = _make_issue(
        session, category="monthly_month_missing", image_type="monthly",
        ocr_text="总里程697.0kmHEV里程228.0km\n总耗电100.4kW·h总耗油19.4L\n"
                 "总费用231.52元\n电费76.17元/燃油费155.20元\n39.5h",
        file_name="m.jpg",
    )
    session.commit()

    d = admin_client.get(f"/api/ocr/issues/{n.id}").json()
    req = {f["key"] for f in d["field_defs"] if f["required"]}
    assert req == {"year", "month"}   # 月报只有年月必填
    assert d["image"]["image_type"] == "monthly"


def test_issue_detail_rejects_non_ocr(admin_client, session):
    other = Notification(category="system", severity="info", title="x",
                         message="y", status="pending")
    session.add(other)
    session.commit()
    assert admin_client.get(f"/api/ocr/issues/{other.id}").status_code == 400


def test_issue_detail_not_found(admin_client):
    assert admin_client.get("/api/ocr/issues/999999").status_code == 404


# ---------------------------------------------------------------------------
# 人工审核入库
# ---------------------------------------------------------------------------

def test_review_creates_charging_order(admin_client, session):
    n, img = _make_issue(session, file_name="rv1.jpg")
    session.commit()

    r = admin_client.post(
        f"/api/ocr/issues/{n.id}/review",
        json={"fields": {
            "charge_date": "2026-07-06",
            "total_amount": 2.06,
            "energy_kwh": 2.6869,
            # 用户 2026-11-17：充电时长已升级为核心字段
            "duration_minutes": 30.0,
            "station_name": "辛申亥午丑戌癸寅充电站",
        }, "note": "人工补了日期"},
    )
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["ok"] is True
    assert d["record_id"]

    order = session.get(ChargingOrder, d["record_id"])
    assert order.total_amount == pytest.approx(2.06)
    assert order.energy_kwh == pytest.approx(2.6869)
    assert order.charge_date.date() == datetime(2026, 7, 6).date()

    # 通知已处理
    session.refresh(n)
    assert n.status == "resolved"
    assert n.resolution_note == "人工补了日期"

    # 追溯（2026-11-22）：processing_tasks 已移除，
    # 「入到哪条」改由订单表的 image_hash 表达，图片状态标为 ingested。
    session.refresh(img)
    assert img.status == "ingested"
    assert order.image_hash == img.file_hash


def test_review_creates_monthly_report(admin_client, session):
    n, _ = _make_issue(
        session, category="monthly_month_missing", image_type="monthly",
        ocr_text="总里程697.0km", file_name="rv2.jpg",
    )
    session.commit()

    r = admin_client.post(
        f"/api/ocr/issues/{n.id}/review",
        json={"fields": {
            "year": 2026, "month": 11,
            "driving_mileage": 697.0,
            "app_reference_cost": 231.52,
        }},
    )
    assert r.status_code == 200, r.text
    rep = session.get(MonthlyReport, r.json()["record_id"])
    assert rep.year == 2026 and rep.month == 11
    assert rep.driving_mileage == pytest.approx(697.0)


def test_review_requires_core_fields(admin_client, session):
    n, _ = _make_issue(session, file_name="rv3.jpg")
    session.commit()

    # 缺 total_amount
    r = admin_client.post(
        f"/api/ocr/issues/{n.id}/review",
        json={"fields": {"charge_date": "2026-07-06", "energy_kwh": 2.0}},
    )
    assert r.status_code == 422
    assert "订单总额" in r.text


def test_review_rejects_zero_amount(admin_client, session):
    """0 值算缺失，与核心三字段规则一致。"""
    n, _ = _make_issue(session, file_name="rv4.jpg")
    session.commit()

    r = admin_client.post(
        f"/api/ocr/issues/{n.id}/review",
        json={"fields": {
            "charge_date": "2026-07-06", "total_amount": 0, "energy_kwh": 2.0,
        }},
    )
    assert r.status_code == 422
    assert "不能为 0" in r.text


def test_review_monthly_existing_month_conflict(admin_client, session):
    """同月已存在且**已有数据** → 409，不覆盖。

    ⚠⚠ 2026-12-14（用户）：自动建行后，2026-11 可能**已有一条空月报**
      （该月有明细）。直接 `session.add()` 会撞 UNIQUE 约束。
      所以先查：已存在就把它填上数据（模拟“已有内容的月报”），
      不存在才新建。这样测试意图（不覆盖已有数据）不变。
    """
    existing = session.execute(
        select(MonthlyReport).where(
            MonthlyReport.year == 2026, MonthlyReport.month == 11
        )
    ).scalars().first()
    if existing is None:
        session.add(MonthlyReport(year=2026, month=11, driving_mileage=1.0))
    else:
        existing.driving_mileage = 1.0
    session.flush()
    n, _ = _make_issue(
        session, category="monthly_exists", image_type="monthly",
        ocr_text="总里程697.0km", file_name="rv5.jpg",
    )
    session.commit()

    r = admin_client.post(
        f"/api/ocr/issues/{n.id}/review",
        json={"fields": {"year": 2026, "month": 11}},
    )
    assert r.status_code == 409
    assert "已存在" in r.text


def test_review_twice_rejected(admin_client, session):
    """已处理过的异常不能再次入库。"""
    n, _ = _make_issue(session, file_name="rv6.jpg")
    session.commit()

    body = {"fields": {
        "charge_date": "2026-07-06", "total_amount": 2.06, "energy_kwh": 2.6869,
        "duration_minutes": 30.0,
    }}
    assert admin_client.post(f"/api/ocr/issues/{n.id}/review", json=body).status_code == 200
    assert admin_client.post(f"/api/ocr/issues/{n.id}/review", json=body).status_code == 409


def test_review_requires_admin(client, session):
    assert client.post("/api/ocr/issues/1/review", json={"fields": {}}).status_code in (401, 403)


# ---------------------------------------------------------------------------
# 忽略
# ---------------------------------------------------------------------------

def test_ignore_marks_notification_ignored(admin_client, session):
    """方案 B：忽略时通知一起置为已忽略。"""
    n, _ = _make_issue(session, file_name="ig1.jpg")
    session.commit()

    r = admin_client.post(f"/api/ocr/issues/{n.id}/ignore", json={"note": "重复截图"})
    assert r.status_code == 200, r.text
    session.refresh(n)
    assert n.status == "ignored"
    assert n.resolution_note == "重复截图"
    assert n.resolved_at is not None


def test_ignore_removes_from_list(admin_client, session):
    n, _ = _make_issue(session, file_name="ig2.jpg")
    session.commit()
    assert n.id in [x["notification_id"] for x in admin_client.get("/api/ocr/issues").json()["items"]]

    admin_client.post(f"/api/ocr/issues/{n.id}/ignore", json={})
    assert n.id not in [x["notification_id"] for x in admin_client.get("/api/ocr/issues").json()["items"]]


# ---------------------------------------------------------------------------
# 删除图片
# ---------------------------------------------------------------------------

def test_delete_image_removes_file_and_records(admin_client, session):
    from app import config

    n, img = _make_issue(session, file_name="del1.jpg")
    session.commit()

    f = config.DATA_DIR / "ocr-images" / "originals" / "del1.jpg"
    assert f.is_file()

    r = admin_client.delete(f"/api/ocr/images/{img.id}")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["ok"] is True
    assert d["deleted"]["file_name"] == "del1.jpg"

    # 物理文件没了
    assert not f.exists()

    # 记录没了：用独立 session 查，避开原 session 里那个已被删除的对象
    from app.database import get_session_factory
    from sqlalchemy import text

    fresh = get_session_factory()()
    try:
        assert fresh.execute(
            text("SELECT COUNT(*) FROM image_records WHERE id = :i"), {"i": img.id}
        ).scalar_one() == 0
        # ocr_results / processing_tasks 均已于 2026-11-22 移除
        # OCR 文本改存 ocr_text_cache（键是文件名）
        assert fresh.execute(
            text("SELECT COUNT(*) FROM ocr_text_cache WHERE file_name = :f"),
            {"f": img.file_name},
        ).scalar_one() == 0
    finally:
        fresh.close()


def test_delete_image_also_deletes_its_notifications(admin_client, session):
    """删除图片时必须连关联的 OCR 异常通知一起删（用户 2026-11-19）。

    用户反馈：
        「通知ID15点了删除，实际没删除，然后 ID11 12 14 15 的操作列
          变成只有 处理 忽略」。

    根因：删除只删了 `image_records`，通知还留在库里、`source_id` 指向已删的图。
    于是列表接口拿不到图片 → `has_image=False` →
    前端按 has_image 决定按钮，就只剩「处理 / 忽略」；
    而「删除」按钮本身也受 has_image 控制 —— **用户再也没法删除它了**。
    """
    from sqlalchemy import text

    from app.database import get_session_factory

    n, img = _make_issue(session, file_name="del3.jpg")
    session.commit()
    notification_id = n.id
    image_id = img.id

    r = admin_client.delete(f"/api/ocr/images/{image_id}")
    assert r.status_code == 200, r.text

    fresh = get_session_factory()()
    try:
        still = fresh.execute(
            text("SELECT COUNT(*) FROM notifications WHERE id = :i"),
            {"i": notification_id},
        ).scalar_one()
        assert still == 0, (
            "通知没被删掉，会变成 has_image=False 的僵尸行 —— "
            "用户既看不到原图也点不了删除"
        )
    finally:
        fresh.close()


def test_delete_image_keeps_unrelated_notifications(admin_client, session):
    """只删 OCR 异常类通知，不能误删「入库成功」这类业务通知。"""
    from sqlalchemy import text

    from app.database import get_session_factory
    from app.models import Notification

    n, img = _make_issue(session, file_name="del4.jpg")
    ok_notice = Notification(
        category="ingest_success", severity="info",
        title="充电订单已入库", message="x",
        source_type="image_record", source_id=img.id, status="resolved",
    )
    session.add(ok_notice)
    session.commit()
    ok_id = ok_notice.id

    assert admin_client.delete(f"/api/ocr/images/{img.id}").status_code == 200

    fresh = get_session_factory()()
    try:
        still = fresh.execute(
            text("SELECT COUNT(*) FROM notifications WHERE id = :i"), {"i": ok_id}
        ).scalar_one()
        assert still == 1, "不该误删业务通知"
    finally:
        fresh.close()


def test_delete_issue_deletes_only_the_notification(admin_client, session):
    """没有图片的异常通知要能单独删掉（用户 2026-11-19）。

    用户点「删除」后反馈「实际没删除」。当时只有 `DELETE /ocr/images/{id}`，
    没有删通知的接口 —— 图片记录删掉后通知还在，
    而列表因为拿不到图片把 has_image 置 false，
    前端又把「删除」按钮绑在 has_image 上，于是这条通知永远删不掉。
    """
    from sqlalchemy import text

    from app.database import get_session_factory

    n, img = _make_issue(session, file_name="del5.jpg")
    session.commit()
    notification_id = n.id
    image_id = img.id

    r = admin_client.delete(f"/api/ocr/issues/{notification_id}")
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True

    fresh = get_session_factory()()
    try:
        assert fresh.execute(
            text("SELECT COUNT(*) FROM notifications WHERE id = :i"),
            {"i": notification_id},
        ).scalar_one() == 0
        # 图片记录必须还在（这个接口只删通知）
        assert fresh.execute(
            text("SELECT COUNT(*) FROM image_records WHERE id = :i"), {"i": image_id}
        ).scalar_one() == 1
    finally:
        fresh.close()


def test_delete_issue_rejects_business_notifications(admin_client, session):
    """不能通过这个接口删掉业务通知（如入库成功提示）。"""
    from app.models import Notification

    n = Notification(
        category="ingest_success", severity="info",
        title="已入库", message="x", status="resolved",
    )
    session.add(n)
    session.commit()

    r = admin_client.delete(f"/api/ocr/issues/{n.id}")
    assert r.status_code == 400


def test_delete_issue_not_found(admin_client):
    assert admin_client.delete("/api/ocr/issues/999999").status_code == 404


def test_delete_issue_requires_admin(client):
    assert client.delete("/api/ocr/issues/1").status_code in (401, 403)


def test_delete_image_keeps_business_data(admin_client, session):
    """⚠ 删图不能动业务表。"""
    order = ChargingOrder(
        charge_date=datetime(2026, 7, 6), total_amount=2.06, energy_kwh=2.6869,
        duration_minutes=30.0,
    )
    session.add(order)
    session.flush()
    order_id = order.id

    n, img = _make_issue(session, file_name="del2.jpg")
    session.commit()

    assert admin_client.delete(f"/api/ocr/images/{img.id}").status_code == 200
    assert session.get(ChargingOrder, order_id) is not None


def test_delete_image_not_found(admin_client):
    assert admin_client.delete("/api/ocr/images/999999").status_code == 404


def test_delete_image_requires_admin(client):
    assert client.delete("/api/ocr/images/1").status_code in (401, 403)

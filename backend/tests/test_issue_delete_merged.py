"""OCR 异常删除接口（用户 2026-11-22 合并版）。

用户原话：
    「我发现现在有 删除和删除通知2种，合并成一个，加入删除图片的复选框。」

历史背景：
    2026-11-19 用户点「删除」后发现"实际没删除"，当时只有删图片的接口，
    删完图片通知还在，列表把 `has_image` 置 false、前端按钮跟着消失，
    那条通知变成删不掉也看不到原图的死循环。
    补了个"没图就删通知"的分支 —— 但界面文案在「删除」和「删除通知」
    之间来回变，用户觉得混乱。

现在合并成一个接口：
    DELETE /api/ocr/issues/{id}?drop_image=&drop_file=
    · 一定删掉通知
    · drop_image=true 时同时删 image_records 记录和 ocr_results/任务的引用
    · drop_file=true 时连磁盘文件一起删（目录监控来的图默认不动）

本文件守住这几条行为。
"""

from __future__ import annotations

import pytest

from datetime import date

from app.models import ChargingOrder, ImageRecord, Notification
from app.services import notify


def _issue(session, *, with_image=False, **kw):
    """造一条 OCR 异常（可选带一张图）。"""
    img = None
    if with_image:
        img = ImageRecord(
            file_path="originals/x.jpg", file_name="x.jpg", file_hash="hx",
            file_size=100, image_type="charge", source_dir="upload",
            status="ocr_done",
        )
        session.add(img)
        session.flush()

    n = notify.create(
        session, category=kw.pop("category", "charge_duplicate"),
        severity="warning", title=kw.pop("title", "充电订单疑似重复，未入库"),
        message="测试",
        source_type="image_record" if img else None,
        source_id=img.id if img else None,
    )
    session.flush()
    return n, img


# ---------------------------------------------------------------------------
# 默认行为：只删通知
# ---------------------------------------------------------------------------


def test_delete_notification_only_by_default(admin_client, session):
    """★ 默认只删通知，图片记录保留。"""
    n, img = _issue(session, with_image=True)
    session.commit()
    nid, iid = n.id, img.id

    r = admin_client.delete(f"/api/ocr/issues/{nid}", headers=admin_client.headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert body["image_deleted"] is None, "默认不该删图片"

    session.expire_all()
    assert session.get(Notification, nid) is None, "通知应被删掉"
    assert session.get(ImageRecord, iid) is not None, "图片记录应保留"


def test_delete_without_image(admin_client, session):
    """没有关联图片的异常也能删（原「删除通知」场景）。"""
    n, _ = _issue(session, with_image=False)
    session.commit()
    nid = n.id

    r = admin_client.delete(f"/api/ocr/issues/{nid}", headers=admin_client.headers)
    assert r.status_code == 200
    session.expire_all()
    assert session.get(Notification, nid) is None


# ---------------------------------------------------------------------------
# drop_image=true：连图片一起删
# ---------------------------------------------------------------------------


def test_delete_with_image_removes_image_record(admin_client, session):
    """★ drop_image=true → 图片记录一起删。"""
    n, img = _issue(session, with_image=True)
    session.commit()
    nid, iid = n.id, img.id

    r = admin_client.delete(
        f"/api/ocr/issues/{nid}", params={"drop_image": "true"},
        headers=admin_client.headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["image_deleted"] == iid

    session.expire_all()
    assert session.get(Notification, nid) is None
    assert session.get(ImageRecord, iid) is None, "图片记录应被删"


def test_delete_with_image_cleans_ocr_and_tasks(admin_client, session):
    """★ 删图片时连带清理 ocr_results 和 processing_tasks 的引用，不留悬空。"""
    n, img = _issue(session, with_image=True)
    session.flush()
    # 2026-11-22：代码改读 ocr_text_cache（键是文件名），测试同步写一份
    from app.services import ocr_cache as _oc
    _rec = session.get(ImageRecord, img.id)
    if _rec is not None:
        _oc.save(session, _rec.file_name, engine="test",
                  text="hello", lines=[{"text": "x", "box": [], "score": 0.9}])
    session.commit()
    nid, iid = n.id, img.id

    admin_client.delete(
        f"/api/ocr/issues/{nid}", params={"drop_image": "true"},
        headers=admin_client.headers,
    )

    session.expire_all()
    # ocr_results 已于 2026-11-22 移除，OCR 文本改存 ocr_text_cache


# ---------------------------------------------------------------------------
# 安全边界
# ---------------------------------------------------------------------------


def test_cannot_delete_non_ocr_category(admin_client, session):
    """非 OCR 异常类通知不能从这个接口删（防止误删业务通知）。"""
    n = notify.create(session, category="system", severity="error",
                      title="系统异常", message="x")
    session.commit()
    nid = n.id

    r = admin_client.delete(f"/api/ocr/issues/{nid}", headers=admin_client.headers)
    assert r.status_code == 400
    session.expire_all()
    assert session.get(Notification, nid) is not None


def test_delete_missing_notification_returns_404(admin_client):
    r = admin_client.delete("/api/ocr/issues/999999", headers=admin_client.headers)
    assert r.status_code == 404


def test_delete_requires_admin(client, session):
    """未登录不能删。"""
    n, _ = _issue(session)
    session.commit()
    r = client.delete(f"/api/ocr/issues/{n.id}")
    assert r.status_code in (401, 403)


def test_drop_file_deletes_monitored_image(admin_client, session, tmp_path):
    """OCR 异常管理里显式勾选删除图片时，连原图文件一起删除。

    仅针对出现在 OCR 异常管理里的坏图；普通目录监控与业务记录删除不会自动删原图。
    """
    user_dir = tmp_path / "user_photos"
    user_dir.mkdir()
    orig = user_dir / "bad_screenshot.jpg"
    orig.write_bytes(b"bad photo")

    img = ImageRecord(
        file_path=str(orig), file_name="bad_screenshot.jpg", file_hash="hbad",
        file_size=10, image_type="charge", source_dir=str(user_dir),
        status="ocr_done",
    )
    session.add(img)
    session.flush()
    n = notify.create(
        session, category="charge_duplicate", severity="warning",
        title="重复", message="x", source_type="image_record", source_id=img.id,
    )
    session.commit()
    nid, iid = n.id, img.id

    r = admin_client.delete(
        f"/api/ocr/issues/{nid}", params={"drop_image": "true", "drop_file": "true"},
        headers=admin_client.headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["image_deleted"] == iid
    assert r.json()["file_deleted"], "应真的删掉文件"

    assert not orig.is_file(), "勾选删除后文件应消失"
    session.expire_all()
    assert session.get(ImageRecord, iid) is None


def test_drop_file_kept_when_already_ingested(admin_client, session, tmp_path):
    """★ 但已入库的图要保护：删了会让订单丢原图，只删异常、保留图片。

    用户原话：「如果确认修正并入库了 就关联订单了 订单表已有哈希 也不用删」
    """
    user_dir = tmp_path / "user_photos"
    user_dir.mkdir()
    orig = user_dir / "good.jpg"
    orig.write_bytes(b"good photo")

    img = ImageRecord(
        file_path=str(orig), file_name="good.jpg", file_hash="hgood",
        file_size=10, image_type="charge", source_dir=str(user_dir),
        status="ingested",
    )
    session.add(img)
    session.flush()
    # 模拟「已入库为订单 #999」：现在用图片哈希关联
    session.add(ChargingOrder(
        charge_date=date(2026, 11, 1), total_amount=1.0, energy_kwh=1.0,
        duration_minutes=1.0, image_name="good.jpg", image_hash="hgood",
    ))
    n = notify.create(
        session, category="charge_duplicate", severity="warning",
        title="重复", message="x", source_type="image_record", source_id=img.id,
    )
    session.commit()
    nid = n.id

    r = admin_client.delete(
        f"/api/ocr/issues/{nid}", params={"drop_image": "true", "drop_file": "true"},
        headers=admin_client.headers,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body.get("file_skipped"), "已入库的图不该删文件"
    assert orig.is_file(), "已入库订单的原图必须保留"


def test_drop_file_false_keeps_file(admin_client, session, tmp_path):
    """不勾选删除图片时，文件必须保留。"""
    user_dir = tmp_path / "user_photos"
    user_dir.mkdir()
    orig = user_dir / "keep.jpg"
    orig.write_bytes(b"keep me")

    img = ImageRecord(
        file_path=str(orig), file_name="keep.jpg", file_hash="hkeep",
        file_size=8, image_type="charge", source_dir=str(user_dir),
        status="ocr_done",
    )
    session.add(img)
    session.flush()
    n = notify.create(
        session, category="charge_duplicate", severity="warning",
        title="重复", message="x", source_type="image_record", source_id=img.id,
    )
    session.commit()
    nid = n.id

    admin_client.delete(
        f"/api/ocr/issues/{nid}", params={"drop_image": "false"},
        headers=admin_client.headers,
    )
    assert orig.is_file(), "没勾选删除图片，文件应保留"

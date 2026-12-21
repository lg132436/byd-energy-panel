"""OCR 异常原图接口（用户 2026-11-22）。

用户原话：
    「它现在的唯一实际作用是给「OCR 异常管理」的预览取图。
      异常表里也有文件名，一样可以拼接出路径啊」

所以新增 `GET /api/ocr/issues/{notification_id}/file`：
直接读 `notifications.file_path`，**不 JOIN `image_records`**。
这样 `image_records` / `image_id` 移除后，异常预览仍然可用。

⚠ 这个文件专门守这条路由 —— 之前漏测导致生产 500（`Path` 未导入）。
"""

from __future__ import annotations

import pytest

from app.models import ImageRecord, Notification
from app.services import notify


def _issue_with_file(session, tmp_path, *, with_file=True, with_image_record=False):
    """造一条带原图路径的异常通知。"""
    photo = tmp_path / "shot.jpg"
    if with_file:
        photo.write_bytes(b"\xff\xd8\xff\xe0fake-jpeg")

    img = None
    if with_image_record:
        img = ImageRecord(
            file_path=str(photo), file_name="shot.jpg", file_hash="h-shot",
            file_size=100, image_type="charge", source_dir=str(tmp_path),
            status="ocr_done",
        )
        session.add(img)
        session.flush()

    n = notify.create(
        session, category="charge_duplicate", severity="warning",
        title="充电订单疑似重复，未入库", message="x",
        source_type="image_record", source_id=img.id if img else None,
        image_hash="h-shot", image_name="shot.jpg",
        file_path=str(photo), ocr_text="订单总额\n9.59元",
    )
    session.commit()
    return n, photo


def test_issue_file_endpoint_returns_bytes(admin_client, session, tmp_path):
    """★ 按通知 id 能取到原图字节（不依赖 image_records）。"""
    n, photo = _issue_with_file(session, tmp_path, with_image_record=False)

    r = admin_client.get(
        f"/api/ocr/issues/{n.id}/file", headers=admin_client.headers
    )
    assert r.status_code == 200, r.text
    assert r.content == b"\xff\xd8\xff\xe0fake-jpeg"


def test_issue_file_works_even_without_image_record(admin_client, session, tmp_path):
    """★ 关键：image_records 里没有这张图，也能取图。

    这正是用户要的效果 —— 异常表自带 file_path，不依赖图片表。
    """
    n, _ = _issue_with_file(session, tmp_path, with_image_record=False)
    assert session.query(ImageRecord).count() == 0

    r = admin_client.get(
        f"/api/ocr/issues/{n.id}/file", headers=admin_client.headers
    )
    assert r.status_code == 200


def test_issue_file_missing_file_returns_404(admin_client, session, tmp_path):
    """文件不存在 → 404，不是 500。"""
    n, photo = _issue_with_file(session, tmp_path, with_file=False)

    r = admin_client.get(
        f"/api/ocr/issues/{n.id}/file", headers=admin_client.headers
    )
    assert r.status_code == 404


def test_issue_file_missing_notification_returns_404(admin_client):
    r = admin_client.get(
        "/api/ocr/issues/999999/file", headers=admin_client.headers
    )
    assert r.status_code == 404


def test_issue_file_requires_admin(client, session, tmp_path):
    """未登录不能取原图。"""
    n, _ = _issue_with_file(session, tmp_path)
    r = client.get(f"/api/ocr/issues/{n.id}/file")
    assert r.status_code in (401, 403)


def test_issue_file_falls_back_to_image_name(admin_client, session, tmp_path):
    """file_path 为空时退回「监控目录 + image_name」拼路径。

    老数据可能只有 image_name 没有 file_path。
    """
    from app.services import watch_settings

    photo = tmp_path / "fallback.jpg"
    photo.write_bytes(b"\xff\xd8\xff\xe0fallback")
    watch_settings.set_kind(session, "charge", path=str(tmp_path), enabled=True)
    session.commit()

    n = notify.create(
        session, category="charge_duplicate", severity="warning",
        title="重复", message="x", image_name="fallback.jpg",
        # 故意不给 file_path
    )
    session.commit()

    r = admin_client.get(
        f"/api/ocr/issues/{n.id}/file", headers=admin_client.headers
    )
    assert r.status_code == 200, r.text

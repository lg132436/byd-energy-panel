"""孤儿图片：文件已丢失的记录要识别出来并能清理（2026-12-03 用户报）。

用户原话：
    「孤儿图片 ID7 点原图 显示占位符加载失败。
      说明实际已没这个图片了，但是提醒还在。」

问题
====
`list_orphan_images()` 只判断「hash 没被任何业务记录引用」，
**完全没检查文件是否存在于磁盘**。于是：

    image_records#7  verify_no_legacy.jpg
      · 文件 2026-11-27 就删了（那是验证 1.0 清理时造的测试图）
      · 记录还在，hash 也没被引用 → 被当成「孤儿图片」
      · 用户点「原图」→ 后端 404 → 看到破图占位符

修复
====
1. 列表每条多返 `file_exists` / `file_path`
2. 新增 `purge_missing_image_records()`：只删「文件确实不存在
   且 hash 未被引用」的记录
3. 前端：文件丢失标红 + 原图按钮禁用 + 一键清理

安全边界（绝不能误删）
======================
· 有业务记录引用的，即使文件丢了也**不删** ——
  那是数据完整性问题，该报警让人去恢复图片，不是静默删记录
· 文件还在的真孤儿**不删** —— 留给用户人工决定（可能想重新绑到订单）
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime
from pathlib import Path

import pytest

from app.models import ChargingOrder, ImageRecord
from app.services import backup_service


def _mk_image(session, tmp_path, *, name: str, create_file: bool = True,
              content: bytes = b"JPEGDATA") -> ImageRecord:
    """建一条 image_record；可选真的写文件。"""
    p = tmp_path / name
    if create_file:
        p.write_bytes(content)
    rec = ImageRecord(
        file_path=str(p),
        file_name=name,
        file_hash=hashlib.sha256(content).hexdigest(),
        file_size=len(content),
        image_type="charge",
        status="failed",
        created_at=datetime(2026, 12, 1, 10, 0),
    )
    session.add(rec)
    session.flush()
    return rec


# ---------------------------------------------------------------------------
# 1. 列表要正确标注 file_exists
# ---------------------------------------------------------------------------


def test_list_marks_missing_file(session, tmp_path, monkeypatch):
    """★ 文件不存在的记录 → `file_exists=False`。

    这就是用户报的 ID7 的情况。
    """
    # 建记录时不写文件（模拟「文件已删」）
    rec = _mk_image(session, tmp_path, name="verify_no_legacy.jpg",
                    create_file=False)
    session.commit()

    items = backup_service.list_orphan_images()
    hit = [x for x in items if x["id"] == rec.id]
    assert hit, "这条应该出现在孤儿列表里"
    assert hit[0]["file_exists"] is False, (
        f"文件不存在时应标 False，实际 {hit[0]['file_exists']}"
    )
    assert hit[0]["file_path"], "要带上路径方便人工核对"


def test_list_marks_existing_file(session, tmp_path):
    """文件还在 → `file_exists=True`。"""
    rec = _mk_image(session, tmp_path, name="real.jpg", create_file=True)
    session.commit()

    items = backup_service.list_orphan_images()
    hit = [x for x in items if x["id"] == rec.id]
    assert hit and hit[0]["file_exists"] is True


def test_list_sorts_missing_first(session, tmp_path):
    """★ 文件丢失的排前面 —— 它们最该被清理。"""
    ok = _mk_image(session, tmp_path, name="ok.jpg", create_file=True,
                   content=b"AAA")
    bad = _mk_image(session, tmp_path, name="gone.jpg", create_file=False,
                    content=b"BBB")
    session.commit()

    items = backup_service.list_orphan_images()
    ids = [x["id"] for x in items if x["id"] in (ok.id, bad.id)]
    assert ids[0] == bad.id, f"丢失的应排第一，实际顺序 {ids}"


def test_list_has_empty_path_handled(session):
    """`file_path` 为空时不该崩，按「不存在」处理。"""
    rec = ImageRecord(
        file_path=None, file_name="no_path.jpg",
        file_hash="deadbeef", file_size=1, image_type="charge",
        status="failed", created_at=datetime(2026, 12, 1),
    )
    session.add(rec)
    session.flush()
    session.commit()

    items = backup_service.list_orphan_images()
    hit = [x for x in items if x["id"] == rec.id]
    assert hit and hit[0]["file_exists"] is False


# ---------------------------------------------------------------------------
# 2. 清理只删该删的
# ---------------------------------------------------------------------------


def test_purge_removes_missing_orphan(session, tmp_path):
    """★ 文件丢失 + 没被引用 → 删除。"""
    rec = _mk_image(session, tmp_path, name="gone.jpg", create_file=False)
    session.commit()
    rid = rec.id

    res = backup_service.purge_missing_image_records()
    assert res["removed"] == 1
    assert res["details"][0]["id"] == rid

    # ⚠ 必须 expire_all：purge 用的是自己的 session_scope，
    #   测试的 session 还缓存着删除前的对象，直接 get 会返回旧对象。
    session.expire_all()
    assert session.get(ImageRecord, rid) is None


def test_purge_keeps_existing_file(session, tmp_path):
    """★ 文件还在的真孤儿**不删** —— 留给用户人工决定。"""
    rec = _mk_image(session, tmp_path, name="still_here.jpg", create_file=True)
    session.commit()
    rid = rec.id

    res = backup_service.purge_missing_image_records()
    assert res["removed"] == 0
    session.expire_all()
    assert session.get(ImageRecord, rid) is not None


def test_purge_keeps_referenced_even_if_missing(session, tmp_path):
    """★★ 有业务记录引用的，即使文件丢了也**不删**。

    这是最重要的安全边界：删了会让订单的 image_name 变成悬空引用，
    数据完整性问题被掩盖。这种情况该报警让人恢复图片。
    """
    rec = _mk_image(session, tmp_path, name="referenced.jpg",
                    create_file=False, content=b"REF")
    order = ChargingOrder(
        charge_date=date(2026, 12, 1), total_amount=10.0,
        energy_kwh=5.0, duration_minutes=10.0,
        image_name=rec.file_name, image_hash=rec.file_hash,
    )
    session.add(order)
    session.commit()
    rid = rec.id

    res = backup_service.purge_missing_image_records()
    assert res["removed"] == 0, "被引用的记录绝不能删"
    assert session.get(ImageRecord, rid) is not None, "记录必须还在"


def test_purge_only_touches_missing(session, tmp_path):
    """混合场景：只删丢失的，保留在的和被引用的。"""
    missing = _mk_image(session, tmp_path, name="m.jpg", create_file=False,
                        content=b"M")
    exists = _mk_image(session, tmp_path, name="e.jpg", create_file=True,
                       content=b"E")
    refd = _mk_image(session, tmp_path, name="r.jpg", create_file=False,
                     content=b"R")
    session.add(ChargingOrder(
        charge_date=date(2026, 12, 1), total_amount=1.0, energy_kwh=1.0,
        duration_minutes=1.0, image_name=refd.file_name,
        image_hash=refd.file_hash,
    ))
    session.commit()

    # ⚠ 先存 id：expire_all 之后访问已删对象的属性会抛 ObjectDeletedError
    missing_id, exists_id, refd_id = missing.id, exists.id, refd.id

    res = backup_service.purge_missing_image_records()
    assert res["removed"] == 1
    session.expire_all()
    assert session.get(ImageRecord, missing_id) is None
    assert session.get(ImageRecord, exists_id) is not None
    assert session.get(ImageRecord, refd_id) is not None


def test_purge_idempotent(session, tmp_path):
    """连跑两次：第二次删 0 条，不报错。"""
    _mk_image(session, tmp_path, name="once.jpg", create_file=False)
    session.commit()

    first = backup_service.purge_missing_image_records()
    second = backup_service.purge_missing_image_records()
    assert first["removed"] == 1
    assert second["removed"] == 0


def test_purge_empty_case(session):
    """没有可删的 → 返回 0，不报错。"""
    res = backup_service.purge_missing_image_records()
    assert res["removed"] == 0
    assert res["details"] == []


# ---------------------------------------------------------------------------
# 3. 接口层
# ---------------------------------------------------------------------------


def test_api_orphan_list_has_file_exists(admin_client, migrated_env):
    """接口返回里要有 `file_exists`（前端靠它区分展示）。"""
    body = admin_client.get("/api/data/orphan-images").json()
    for item in body["items"]:
        assert "file_exists" in item, f"缺少 file_exists：{item}"
        assert isinstance(item["file_exists"], bool)


def test_api_purge_missing_requires_admin(client, migrated_env):
    """清理是破坏性操作，必须管理员。"""
    r = client.delete("/api/data/orphan-images/missing")
    assert r.status_code in (401, 403), (
        f"未登录调清理接口应被拒，实际 {r.status_code}"
    )


def test_api_purge_missing_works(admin_client, migrated_env):
    """管理员能调用，返结构正确。"""
    r = admin_client.delete("/api/data/orphan-images/missing")
    assert r.status_code == 200
    body = r.json()
    assert "removed" in body
    assert "details" in body
    assert isinstance(body["removed"], int)

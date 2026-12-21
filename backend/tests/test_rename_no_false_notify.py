"""改名后不该误发「需人工填写后入库」通知（2026-12-02 用户报）。

用户原话：
    「我把加油ID16 图片 mmexport1777623279720.jpg 改名
      20260501mmexport1777623279720.jpg。
      过一会 查看订单 能自动同步到新的图片，但是 OCR 异常管理新出了一个通知ID9。
      ...
      2、这么通知不对，不应该有这个新订单入口的通知，
         应该是自动同步到新的图片后给一个通知。」

根因
====
`_notify_engine_missing()`（引擎未装时的「登记进 OCR 异常管理」分支）原来
只按**文件名**判断「是否已入库」：

    done_names = _ingested_filenames(db, kind)     # 文件名集合
    if path_obj.name in done_names: continue

改名后必然误判：

    旧名 mmexport...jpg          → 在 done_names 里   → 跳过 ✅
    新名 20260501mmexport...jpg  → 不在里面           → 当成新图 → 登记+发通知 ❌

但两个名字指向**同一张图**（同 sha256）。`_migrate_renamed_record()` 已经把
业务表的 `image_name` 同步成新名，记录早就入库了 —— 这时再发一条
「需人工填写后入库」是**重复待办**，点进去只会让人困惑。

修法：同时按 **image_hash** 判断（内容级判重）。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from app.models import FuelOrder, ImageRecord, Notification
from app.services import watch_service, watch_settings

#: 最小 JPEG（头 + 填充），够 register_file 算 hash
JPEG_A = b"\xff\xd8\xff\xe0" + b"x" * 200
JPEG_B = b"\xff\xd8\xff\xe0" + b"y" * 200


@pytest.fixture()
def fuel_dir(session, tmp_path):
    d = tmp_path / "watch_fuel"
    d.mkdir()
    watch_settings.set_kind(session, "fuel", path=str(d), enabled=True)
    session.commit()
    return d


def _ingest_one(session, path: Path, *, amount: float = 100.0) -> FuelOrder:
    """登记一张图并造一条已入库的加油记录。"""
    rec, _ = watch_service.register_file(session, "fuel", path)
    rec.status = "ingested"
    session.flush()
    order = FuelOrder(
        fuel_date=datetime(2026, 5, 1, 10, 0),
        amount=amount,
        volume_liters=13.5,
        image_name=rec.file_name,
        image_hash=rec.file_hash,
    )
    session.add(order)
    session.flush()
    return order


def _fuel_notifs(session) -> list[Notification]:
    return session.query(Notification).filter(
        Notification.category == "fuel_ingest_failed"
    ).all()


# ---------------------------------------------------------------------------
# 核心：改名不该产生新通知
# ---------------------------------------------------------------------------


def test_rename_does_not_create_new_notification(session, fuel_dir):
    """★ 改名后跑「引擎未装」分支 → 不该冒出新的待办通知。"""
    old = fuel_dir / "mmexport1777623279720.jpg"
    old.write_bytes(JPEG_A)
    order = _ingest_one(session, old)
    session.commit()

    # 改名（同内容）
    new = fuel_dir / "20260501mmexport1777623279720.jpg"
    old.rename(new)

    before = len(_fuel_notifs(session))
    watch_service._notify_engine_missing(session, "fuel")
    session.commit()
    after = len(_fuel_notifs(session))

    assert after == before, (
        f"改名不该产生新通知；原来 {before} 条，现在 {after} 条"
    )


def test_rename_does_not_register_duplicate_image_record(session, fuel_dir):
    """★ 改名后不该多出一条 `pending_review` 的 image_record。"""
    old = fuel_dir / "img_old.jpg"
    old.write_bytes(JPEG_A)
    _ingest_one(session, old)
    session.commit()

    new = fuel_dir / "img_new.jpg"
    old.rename(new)

    before = session.query(ImageRecord).count()
    watch_service._notify_engine_missing(session, "fuel")
    session.commit()
    after = session.query(ImageRecord).count()

    assert after == before, (
        f"改名后 image_records 从 {before} 变成 {after} —— 多出了一条"
    )


def test_rename_syncs_order_image_name(session, fuel_dir):
    """改名后业务表的 image_name 要同步（2026-12-02 已修的上一处）。"""
    old = fuel_dir / "sync_old.jpg"
    old.write_bytes(JPEG_A)
    order = _ingest_one(session, old)
    session.commit()

    new = fuel_dir / "sync_new.jpg"
    old.rename(new)
    watch_service._notify_engine_missing(session, "fuel")
    session.commit()

    session.refresh(order)
    assert order.image_name == "sync_new.jpg"


# ---------------------------------------------------------------------------
# 不能过度收紧：真正的新图仍要登记
# ---------------------------------------------------------------------------


def test_genuinely_new_image_still_notified(session, fuel_dir):
    """★ 内容不同的新图仍然要登记 + 发通知（别把功能修没了）。"""
    first = fuel_dir / "first.jpg"
    first.write_bytes(JPEG_A)
    _ingest_one(session, first)
    session.commit()

    # 另一张内容不同的图（新照片）
    second = fuel_dir / "second.jpg"
    second.write_bytes(JPEG_B)

    watch_service._notify_engine_missing(session, "fuel")
    session.commit()

    notifs = _fuel_notifs(session)
    assert len(notifs) == 1, f"新图应该发 1 条通知，实际 {len(notifs)} 条"
    assert "second.jpg" in notifs[0].title

    # 那张图也要登记成待处理
    rec = session.query(ImageRecord).filter(
        ImageRecord.file_name == "second.jpg").first()
    assert rec is not None
    assert rec.status == "pending_review"


def test_multiple_new_images_each_notified(session, fuel_dir):
    """多张新图各发一条（不是合并成一条）。"""
    a = fuel_dir / "new_a.jpg"
    a.write_bytes(JPEG_A)
    b = fuel_dir / "new_b.jpg"
    b.write_bytes(JPEG_B)

    watch_service._notify_engine_missing(session, "fuel")
    session.commit()

    assert len(_fuel_notifs(session)) == 2


def test_idempotent_on_repeated_scan(session, fuel_dir):
    """反复扫描不该重复发通知（同一张新图只发一次）。"""
    a = fuel_dir / "repeat.jpg"
    a.write_bytes(JPEG_A)

    for _ in range(3):
        watch_service._notify_engine_missing(session, "fuel")
        session.commit()

    assert len(_fuel_notifs(session)) == 1, (
        f"扫 3 次应该只有 1 条通知，实际 {len(_fuel_notifs(session))} 条"
    )


# ---------------------------------------------------------------------------
# _ingested_hashes 本身
# ---------------------------------------------------------------------------


def test_ingested_hashes_returns_content_set(session, fuel_dir):
    """辅助函数返回业务表里非空 hash 的集合。"""
    a = fuel_dir / "h1.jpg"
    a.write_bytes(JPEG_A)
    order = _ingest_one(session, a)
    session.commit()

    hashes = watch_service._ingested_hashes(session, "fuel")
    assert order.image_hash in hashes


def test_ingested_hashes_ignores_null(session):
    """没有 hash 的旧记录不该让集合里出现 None。"""
    session.add(FuelOrder(
        fuel_date=datetime(2026, 1, 1), amount=1.0,
        volume_liters=1.0, image_name="x.jpg", image_hash=None,
    ))
    session.flush()
    assert None not in watch_service._ingested_hashes(session, "fuel")

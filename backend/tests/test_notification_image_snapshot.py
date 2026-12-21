"""异常通知的图片快照 + 按哈希两段判重（用户 2026-11-22）。

用户原话：
    「给OCR 异常管理通知表加入OCR 文本 哈希 存处理状态 存文件路径 字段」
    「新图片先查订单表 解决重复入库，有异常再查通知表 解决重复通知」
    「忽略 删除 都算已经处理过」

核心口径：
    · 通知表存图片快照（哈希/文件名/路径/OCR 全文），
      因为异常图没进订单表，没别的地方存；
    · 判重顺序 = **先查业务表哈希，再查通知表哈希**；
    · 查通知表时**不看状态** —— pending / resolved / ignored 都算处理过，
      否则用户删掉异常后，下一轮扫描又会把它当新图重跑一遍。
"""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select

from app.models import ChargingOrder, ImageRecord, Notification
from app.services import notify


def _img(session, hash_="hh", name="s.jpg"):
    img = ImageRecord(
        file_path=f"/photos/charge/{name}", file_name=name, file_hash=hash_,
        file_size=100, image_type="charge", source_dir="/photos/charge",
        status="ocr_done",
    )
    session.add(img)
    session.flush()
    return img


# ---------------------------------------------------------------------------
# 通知表能存图片快照
# ---------------------------------------------------------------------------


def test_notify_create_stores_image_snapshot(session):
    """★ notify.create 支持 image_hash / image_name / file_path / ocr_text。"""
    n = notify.create(
        session, category="charge_duplicate", severity="warning",
        title="重复", message="x",
        source_type="image_record", source_id=1,
        image_hash="abc123", image_name="shot.jpg",
        file_path="/photos/charge/shot.jpg",
        ocr_text="订单总额\n9.59元",
    )
    session.commit()

    session.expire_all()
    got = session.get(Notification, n.id)
    assert got.image_hash == "abc123"
    assert got.image_name == "shot.jpg"
    assert got.file_path == "/photos/charge/shot.jpg"
    assert "订单总额" in got.ocr_text


def test_notify_without_snapshot_stays_null(session):
    """非图片类通知不传这些参数 → 保持 NULL，不编造。"""
    n = notify.create(session, category="month_pending", severity="info",
                      title="月度待结算", message="x")
    session.commit()
    session.expire_all()
    got = session.get(Notification, n.id)
    assert got.image_hash is None
    assert got.ocr_text is None


def test_duplicate_notification_carries_snapshot(session):
    """充电重复异常自动带上图片快照（走 _image_snapshot）。"""
    from app.services import charging_ingest
    img = _img(session, hash_="dup-hash", name="dup.jpg")
    # 2026-11-22：代码改读 ocr_text_cache（键是文件名），测试同步写一份
    from app.services import ocr_cache as _oc
    _rec = session.get(ImageRecord, img.id)
    if _rec is not None:
        _oc.save(session, _rec.file_name, engine="test",
                  text="订单总额\n9.59元", lines=[{"text": "x", "box": [], "score": 0.9}])
    session.commit()

    snap = charging_ingest._image_snapshot(session, img.id)
    assert snap["image_hash"] == "dup-hash"
    assert snap["image_name"] == "dup.jpg"
    assert snap["file_path"].endswith("dup.jpg")
    assert "9.59" in snap["ocr_text"]


def test_image_snapshot_missing_image_returns_empty(session):
    """图片不存在 → 返回空 dict，不炸。"""
    from app.services import charging_ingest

    assert charging_ingest._image_snapshot(session, 999999) == {}
    assert charging_ingest._image_snapshot(session, None) == {}


# ---------------------------------------------------------------------------
# 按哈希查通知
# ---------------------------------------------------------------------------


def test_find_by_image_hash(session):
    """能按哈希找回曾经记录过的异常。"""
    n = notify.create(session, category="charge_duplicate", severity="warning",
                      title="重复", message="x", image_hash="find-me")
    session.commit()

    got = notify.find_by_image_hash(session, "find-me")
    assert got is not None and got.id == n.id
    assert notify.known_image_hash(session, "find-me") is True
    assert notify.known_image_hash(session, "nope") is False


@pytest.mark.parametrize("status", ["pending", "resolved", "ignored", "processing"])
def test_known_hash_ignores_status(session, status):
    """★ 不管通知什么状态，都算「处理过」。

    用户原话：「忽略 删除 都算已经处理过」。
    如果只查 pending，用户忽略/删掉异常后，下一轮扫描又会重跑一遍。
    """
    notify.create(
        session, category="charge_duplicate", severity="warning",
        title="重复", message="x", image_hash="any-status", status=status,
    )
    session.commit()

    assert notify.known_image_hash(session, "any-status") is True


def test_empty_hash_returns_none(session):
    """空哈希不匹配任何东西（防止误判）。"""
    assert notify.find_by_image_hash(session, "") is None
    assert notify.known_image_hash(session, "") is False


# ---------------------------------------------------------------------------
# 两段判重：先业务表、再通知表
# ---------------------------------------------------------------------------


def test_business_table_hash_short_circuits(session):
    """★ 订单表已有该哈希 → 直接判为已入库，不再 OCR。"""
    from app.services import watch_service

    order = ChargingOrder(
        charge_date=date(2026, 11, 1), total_amount=10.0,
        energy_kwh=5.0, duration_minutes=30.0,
        image_name="x.jpg", image_hash="in-order-table",
    )
    session.add(order)
    session.flush()
    img = _img(session, hash_="in-order-table", name="x.jpg")
    session.commit()

    hit = watch_service._hash_already_handled(session, "charge", img)
    assert hit is not None
    assert hit["status"] == "already_ingested"
    assert str(order.id) in hit["message"]


def test_notification_hash_short_circuits(session):
    """★ 订单表没有、但通知表有 → 判为已处理过，不重复识别。"""
    from app.services import watch_service

    img = _img(session, hash_="only-in-notify", name="y.jpg")
    notify.create(session, category="charge_duplicate", severity="warning",
                  title="重复", message="x", image_hash="only-in-notify")
    session.commit()

    hit = watch_service._hash_already_handled(session, "charge", img)
    assert hit is not None
    assert hit["status"] == "already_handled"


def test_both_tables_miss_returns_none(session):
    """两处都没有 → 返回 None，正常走 OCR。"""
    from app.services import watch_service

    img = _img(session, hash_="brand-new", name="z.jpg")
    session.commit()

    assert watch_service._hash_already_handled(session, "charge", img) is None


def test_business_table_checked_before_notification(session):
    """两处都有同哈希时，优先报「已入库」（业务表优先）。"""
    from app.services import watch_service

    order = ChargingOrder(
        charge_date=date(2026, 11, 2), total_amount=1.0,
        energy_kwh=1.0, duration_minutes=1.0,
        image_name="both.jpg", image_hash="both-hash",
    )
    session.add(order)
    session.flush()
    img = _img(session, hash_="both-hash", name="both.jpg")
    notify.create(session, category="charge_duplicate", severity="warning",
                  title="重复", message="x", image_hash="both-hash")
    session.commit()

    hit = watch_service._hash_already_handled(session, "charge", img)
    assert hit["status"] == "already_ingested", "业务表判重优先"


def test_no_hash_on_image_returns_none(session):
    """图片没有哈希（异常数据）→ 不拦，交给后续流程。"""
    from app.services import watch_service

    img = ImageRecord(
        file_path="/photos/charge/nohash.jpg", file_name="nohash.jpg",
        file_hash=None, file_size=1, image_type="charge",
        source_dir="/photos/charge", status="pending_ocr",
    )
    session.add(img)
    session.commit()

    assert watch_service._hash_already_handled(session, "charge", img) is None

"""编辑页「解绑 + 删除 NAS 原图」（用户 2026-11-26）。

用户原话：
    「垃圾桶（清除图片）修改为 解绑+删除NAS图片」

旧行为：垃圾桶只清前端预览，不发请求、不改数据库，刷新图片又回来。

新行为：`DELETE {apiBase}/{id}/image/purge`
    ① 先解绑（清业务表 image_name / image_hash）
    ② 查该 hash 还有没有**别的**记录引用
       · 有 → 只解绑，不删文件（保护其它记录的凭证）
       · 没有 → 删 NAS 文件 + 删 image_records + 清 OCR 缓存

本文件守住三件事：
    · 顺序必须是「先解绑再查引用」，否则查到的是自己
    · 有其它引用时绝不能删文件
    · 没有其它引用时确实删掉文件
"""
from __future__ import annotations

from datetime import date
from uuid import uuid4
from pathlib import Path

import pytest
from sqlalchemy import select

from app.models import ChargingOrder, FuelOrder, ImageRecord
from app.services import image_link


def _img(session, *, name="x.jpg", hash_="h1", path="/tmp/x.jpg", size=100):
    img = ImageRecord(
        file_path=str(path), file_name=name, file_hash=hash_,
        file_size=size, image_type="charge", source_dir="/tmp",
        status="ingested",
    )
    session.add(img)
    session.flush()
    return img


def _order(session, *, name="rec.jpg", hash_=None):
    """造一条充电订单。

    ⚠ `name` 不能默认 None（2026-11-26 踩过）：
      真实数据里 image_name 与 image_hash 一定是成对的；
      如果只给 hash 不给 name，`unbind_image` 会因
      `not row.image_name` 直接 return 0，测试就永远失败。
    """
    o = ChargingOrder(
        charge_date=date(2026, 6, 1), total_amount=1.0,
        energy_kwh=1.0, duration_minutes=1.0,
        image_name=name, image_hash=hash_,
    )
    session.add(o)
    session.flush()
    return o


# ---------------------------------------------------------------------------
# hash_used_by：判断「这张图还有没有别人在用」
# ---------------------------------------------------------------------------


def test_hash_used_by_returns_none_when_unreferenced(session):
    """★ 没有任何记录引用 → 空列表（调用方可以安全删文件）。"""
    assert image_link.hash_used_by(session, "nobody-uses-this") == []


def test_hash_used_by_finds_charging_order(session):
    o = _order(session, hash_="used-1")
    hits = image_link.hash_used_by(session, "used-1")
    assert ("充电记录", o.id) in hits


def test_hash_used_by_finds_fuel_order(session):
    f = FuelOrder(fuel_date=None, amount=1.0, volume_liters=1.0, image_hash="fuel-h")
    session.add(f)
    session.flush()
    hits = image_link.hash_used_by(session, "fuel-h")
    assert ("加油记录", f.id) in hits


def test_hash_used_by_empty_hash(session):
    """空 hash → 空列表，不炸。"""
    assert image_link.hash_used_by(session, None) == []
    assert image_link.hash_used_by(session, "") == []


# ---------------------------------------------------------------------------
# 解绑后的引用判定（核心安全逻辑）
# ---------------------------------------------------------------------------


def test_after_unbind_no_other_reference(session):
    """★ 只有自己用这张图 → 解绑后就没人引用了（可以删文件）。

    ⚠ 这个测试必须用**独立的 hash**：session fixture 是模块级共享库，
    前一个用例的数据还在，用相同的 "solo" 会让断言互相干扰（实测踩过）。
    """
    tag = f"solo-{uuid4().hex}"
    _img(session, hash_=tag)
    o = _order(session, hash_=tag)

    before = image_link.hash_used_by(session, tag)
    assert ("充电记录", o.id) in before

    image_link.unbind_image(session, "charge_order", o.id)
    session.flush()

    after = image_link.hash_used_by(session, tag)
    assert ("充电记录", o.id) not in after, "自己必须被排除"


def test_after_unbind_other_record_still_uses_it(session):
    """★★ 关键安全用例：同一张图被两条记录共用。

    解绑其中一条后，另一条仍然引用 → 绝不能删文件。
    """
    tag = f"shared-{uuid4().hex}"
    _img(session, hash_=tag)
    a = _order(session, hash_=tag)
    b = _order(session, hash_=tag)

    assert len(image_link.hash_used_by(session, tag)) == 2

    image_link.unbind_image(session, "charge_order", a.id)
    session.flush()

    hits = image_link.hash_used_by(session, tag)
    ids = [rid for _lbl, rid in hits]
    assert b.id in ids, f"另一条记录还在用，必须挡住删文件；实际 {hits}"
    assert a.id not in ids, f"已解绑的那条不该再被算作引用；实际 {hits}"

    # 本测试的 hash 单独校验：解绑前 2 条、解绑后 1 条
    # （session fixture 的临时库在同模块内复用，不能对全局数量做断言）


def test_unbind_only_clears_two_columns(session):
    """解绑只清 image_name / image_hash，业务数据不受影响。"""
    _img(session, hash_="keep-data")
    o = _order(session, hash_="keep-data", name="keep.jpg")

    image_link.unbind_image(session, "charge_order", o.id)
    session.flush()

    assert o.image_name is None
    assert o.image_hash is None
    # 业务字段必须原样保留
    assert o.total_amount == 1.0
    assert o.energy_kwh == 1.0
    assert o.duration_minutes == 1.0


def test_unbind_missing_record_returns_zero(session):
    assert image_link.unbind_image(session, "charge_order", 999999) == 0


def test_unbind_unknown_biz_raises(session):
    with pytest.raises(ValueError):
        image_link.unbind_image(session, "not_a_biz", 1)


# ---------------------------------------------------------------------------
# 路由级测试（用户 2026-11-26）
#
# ⚠ 为什么必须有这一层：上一版只测了 service，路由里漏 import `select`
#   导致线上 500 —— service 测试全绿也没用。
# ---------------------------------------------------------------------------


def _make_order_with_image(session, tmp_path, *, name="shot.jpg", data=b"IMGDATA"):
    """造一条「有图」的充电订单，并把文件真的写到磁盘。"""
    from app.models import ChargingOrder, ImageRecord

    f = tmp_path / name
    f.write_bytes(data)
    img = ImageRecord(
        file_path=str(f), file_name=name, file_hash=__import__("hashlib")
        .sha256(data).hexdigest(),
        file_size=len(data), image_type="charge", source_dir=str(tmp_path),
        status="ingested",
    )
    session.add(img)
    session.flush()

    o = ChargingOrder(
        charge_date=date(2026, 6, 1), total_amount=1.0,
        energy_kwh=1.0, duration_minutes=1.0,
        image_name=name, image_hash=img.file_hash,
    )
    session.add(o)
    session.flush()
    return o, img, f


def test_purge_route_deletes_file(admin_client, session, tmp_path):
    """★ 调真实路由：解绑 + 删 NAS 文件 + 删 image_records。"""
    from app.models import ImageRecord

    o, img, path = _make_order_with_image(session, tmp_path)
    session.commit()

    assert path.is_file(), "前置条件：文件应当存在"

    o_id, img_id = o.id, img.id
    res = admin_client.delete(f"/api/charging/{o_id}/image/purge")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["file_deleted"] is True, body
    assert not path.is_file(), "文件应当被删掉"

    # ⚠ 用**全新的会话**确认：`session` fixture 与 `admin_client` 是两条独立
    #    数据库会话，测试会话有旧快照，直接查会读到解绑前的值（实测踩过）。
    from sqlalchemy import select as _select

    from app.database import get_session_factory

    fresh = get_session_factory()()
    try:
        row = fresh.execute(
            _select(ChargingOrder).where(ChargingOrder.id == o_id)
        ).scalars().first()
        assert row is not None, "订单本身不该被删除"
        assert row.image_name is None, f"图片关联应已清空，实际 {row.image_name!r}"
        gone = fresh.execute(
            _select(ImageRecord).where(ImageRecord.id == img_id)
        ).scalars().first()
        assert gone is None, "image_records 记录应被删除"
    finally:
        fresh.close()


def test_purge_route_keeps_file_when_shared(admin_client, session, tmp_path):
    """★★ 关键安全：图被两条记录共用 → 只解绑，不删文件。"""
    from app.models import ChargingOrder

    o, img, path = _make_order_with_image(session, tmp_path)
    # 再造一条共用同一张图的记录
    other = ChargingOrder(
        charge_date=date(2026, 6, 2), total_amount=2.0,
        energy_kwh=2.0, duration_minutes=2.0,
        image_name=img.file_name, image_hash=img.file_hash,
    )
    session.add(other)
    session.commit()

    res = admin_client.delete(f"/api/charging/{o.id}/image/purge")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["file_deleted"] is False, f"共用时不该删文件：{body}"
    assert "其它记录" in body["reason"] or "引用" in body["reason"], body
    assert path.is_file(), "文件必须保留"


def test_purge_route_400_when_no_image(admin_client, session):
    from app.models import ChargingOrder

    o = ChargingOrder(
        charge_date=date(2026, 6, 3), total_amount=3.0,
        energy_kwh=3.0, duration_minutes=3.0,
    )
    session.add(o)
    session.commit()

    res = admin_client.delete(f"/api/charging/{o.id}/image/purge")
    assert res.status_code == 400

"""业务记录 ↔ 图片 关联（用户 2026-11-22）。

用户需求：
    「给 充电数据管理 加油数据管理 月综合统计 每条记录增加图片关联功能，
      就放在编辑页面 el-dialog is-align-center edit-record-dialog，
      打开编辑页面的时候自动显示图片，需要有更换图片功能。」

另外要求给「月综合统计」补上编辑能力（原来只有新增/删除）。

本文件守住：
  1. 挂图 / 查图 / 换图 / 解绑 的完整闭环；
  2. 「一条记录最多一张图」——业务表只有一组图片列，换图即覆盖；
  3. 解绑**不删图片文件**，只把业务表两列置空；
  4. 月综合统计 PATCH 编辑可用。

**2026-11-22 改造**：图片信息只用业务表的 image_name / image_hash，
路径靠「监控目录 + 文件名」现场拼，不再查 image_records。
所以 `linked_image()` 返回的是临时对象（image_id 恒为 None），
断言要看 file_name / file_hash，不能看 id。
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from datetime import date, datetime

from app.models import (
    ChargingOrder,
    FuelOrder,
    ImageRecord,
    MonthlyReport,
    )
from app.services import image_link


def _img(session, name="t.jpg", type_="charge"):
    img = ImageRecord(
        file_path=f"originals/{name}", file_name=name, file_hash=f"h-{name}",
        file_size=1000, image_type=type_, source_dir="test", status="ocr_done",
    )
    session.add(img)
    session.flush()
    return img


def _order(session, **kw):
    base = dict(
        charge_date=date(2026, 11, 1), total_amount=10.0,
        energy_kwh=5.0, duration_minutes=30.0,
        station_name="测试站",
    )
    base.update(kw)
    row = ChargingOrder(**base)
    session.add(row)
    session.flush()
    return row


# ---------------------------------------------------------------------------
# 基础闭环
# ---------------------------------------------------------------------------


def test_bind_and_read(session):
    """挂图后能查回来。"""
    o = _order(session)
    img = _img(session)
    session.commit()

    image_link.bind_image(session, "charge_order", o.id, img.id)
    session.commit()

    got = image_link.linked_image(session, "charge_order", o.id)
    assert got is not None
    # 2026-11-22：返回的是拼出来的临时对象，没有数据库 id
    assert got.file_name == img.file_name
    assert got.file_hash == img.file_hash


def test_no_image_returns_none(session):
    """没挂图时返回 None。"""
    o = _order(session)
    session.commit()
    assert image_link.linked_image(session, "charge_order", o.id) is None


def test_rebind_replaces_old(session):
    """★ 换图：新图生效，旧关联被解除（一条记录最多一张图）。"""
    o = _order(session)
    a = _img(session, "a.jpg")
    b = _img(session, "b.jpg")
    session.commit()

    image_link.bind_image(session, "charge_order", o.id, a.id)
    session.commit()
    image_link.bind_image(session, "charge_order", o.id, b.id)
    session.commit()

    got = image_link.linked_image(session, "charge_order", o.id)
    assert got.file_hash == b.file_hash

    # 2026-11-22：关联只存业务表的一对列，换图后旧图自然不再被引用
    session.refresh(o)
    assert o.image_hash == b.file_hash
    assert o.image_hash != a.file_hash, "旧图关联应被替换"


def test_unbind_keeps_image_record(session):
    """★ 解绑只解除关联，**不删图片**（图片仍在 image_records）。"""
    o = _order(session)
    img = _img(session, "keep.jpg")
    session.commit()

    image_link.bind_image(session, "charge_order", o.id, img.id)
    session.commit()
    n = image_link.unbind_image(session, "charge_order", o.id)
    session.commit()

    assert n == 1
    assert image_link.linked_image(session, "charge_order", o.id) is None
    # 图片记录本身还在
    assert session.get(ImageRecord, img.id) is not None


def test_bind_unknown_image_raises(session):
    """挂不存在的图片 → ValueError（API 层转 400）。"""
    o = _order(session)
    session.commit()
    with pytest.raises(ValueError):
        image_link.bind_image(session, "charge_order", o.id, 999999)


def test_bind_unknown_biz_raises(session):
    """未知业务类型 → ValueError。"""
    img = _img(session)
    session.commit()
    with pytest.raises(ValueError):
        image_link.bind_image(session, "unknown_type", 1, img.id)


# ---------------------------------------------------------------------------
# 三种业务都支持
# ---------------------------------------------------------------------------


def test_works_for_fuel(session):
    f = FuelOrder(fuel_date=datetime(2026, 11, 1, 10, 0), amount=200.0, volume_liters=30.0)
    session.add(f)
    session.flush()
    img = _img(session, "f.jpg", "fuel")
    session.commit()

    image_link.bind_image(session, "fuel_order", f.id, img.id)
    session.commit()
    assert image_link.linked_image(session, "fuel_order", f.id).file_hash == img.file_hash


def test_works_for_monthly(session):
    m = MonthlyReport(year=2099, month=11, driving_mileage=1000.0)
    session.add(m)
    session.flush()
    img = _img(session, "m.jpg", "monthly")
    session.commit()

    image_link.bind_image(session, "monthly_report", m.id, img.id)
    session.commit()
    assert image_link.linked_image(session, "monthly_report", m.id).file_hash == img.file_hash


def test_biz_types_are_isolated(session):
    """同 id 的不同业务类型互不干扰。"""
    o = _order(session)
    f = FuelOrder(fuel_date=datetime(2026, 11, 2, 10, 0), amount=1.0, volume_liters=1.0)
    session.add(f)
    session.flush()
    a = _img(session, "a2.jpg")
    b = _img(session, "b2.jpg")
    session.commit()

    image_link.bind_image(session, "charge_order", o.id, a.id)
    image_link.bind_image(session, "fuel_order", f.id, b.id)
    session.commit()

    assert image_link.linked_image(session, "charge_order", o.id).file_hash == a.file_hash
    assert image_link.linked_image(session, "fuel_order", f.id).file_hash == b.file_hash


# ---------------------------------------------------------------------------
# payload
# ---------------------------------------------------------------------------


def test_image_payload_shape(session):
    """返回给前端的字段不含服务器路径（避免泄露 NAS 结构）。"""
    img = _img(session, "shape.jpg")
    session.commit()
    payload = image_link.image_payload(img)
    # 2026-11-22：image_records 不再参与关联，image_id 恒为 None
    assert payload["image_id"] is None
    assert payload["file_name"] == "shape.jpg"
    assert payload["file_hash"] == img.file_hash
    assert "file_path" not in payload
    assert image_link.image_payload(None) is None


# ---------------------------------------------------------------------------
# 月综合统计编辑（用户 2026-11-22 新增的能力）
# ---------------------------------------------------------------------------


def test_monthly_update_endpoint(admin_client, session):
    """月综合统计 PATCH 能改字段（原来前端不提供编辑）。"""
    m = MonthlyReport(year=2099, month=9, driving_mileage=1000.0)
    session.add(m)
    session.commit()
    mid = m.id

    r = admin_client.patch(
        f"/api/monthly/{mid}", json={"driving_mileage": 1234.5},
        headers=admin_client.headers,
    )
    assert r.status_code == 200, r.text
    assert abs(float(r.json()["driving_mileage"]) - 1234.5) < 1e-6

    session.expire_all()
    assert abs(float(session.get(MonthlyReport, mid).driving_mileage) - 1234.5) < 1e-6

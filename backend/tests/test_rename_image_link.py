"""图片改名后，业务表的 `image_name` 必须同步（2026-12-02 用户问出来的）。

用户原问题：
    「如果你把一张已入库的加油图复制成另一个名字放进目录，
      系统会认为你「改了名」，不会当成新照片。这是既有设计
      订单关联的图会不会自动更新？」

答案（修复前）：**不会**。这是个真 bug
========================================
`_migrate_renamed_record()` 原来只改 `image_records` 的三列：

    record.file_path = str(path)
    record.file_name = path.name
    record.file_size = new_size

**完全没碰业务表**。而业务表的 `image_name` 才是「图片关联的唯一依据」
（用户 2026-11-22：「订单表有 image_name 了 不需要 image_path」）。

后果链条：

    改名后：fuel_orders.image_name = old.jpg（没变）
              ↓
    image_link.resolve_path() 拼出「监控目录/old.jpg」
              ↓
    文件不存在 → 详情弹窗「查看原图」404、编辑页图片框空白

已修：`_rename_in_business_tables()` 把三张表里指向旧名的 `image_name`
全部改成新名；通知表的 `image_name` 也一起改（否则列表显示已不存在的旧名）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.models import ChargingOrder, FuelOrder, ImageRecord, MonthlyReport
from app.services import image_link, watch_service, watch_settings

#: 最小的「JPEG 头 + 填充」，够 register_file 算哈希
FAKE_JPEG = b"\xff\xd8\xff\xe0" + b"x" * 200


@pytest.fixture()
def watch_dir(session, tmp_path):
    """建一个临时监控目录并配好。"""
    d = tmp_path / "watch_fuel"
    d.mkdir()
    watch_settings.set_kind(session, "fuel", path=str(d), enabled=True)
    session.commit()
    return d


def _make_order(session, image_name: str, image_hash: str | None = None) -> FuelOrder:
    from datetime import datetime

    o = FuelOrder(
        fuel_date=datetime(2026, 12, 1, 10, 0),
        amount=100.0,
        volume_liters=13.5,
        image_name=image_name,
        image_hash=image_hash,
    )
    session.add(o)
    session.flush()
    return o


# ---------------------------------------------------------------------------
# 核心：改名后业务表要跟着改
# ---------------------------------------------------------------------------


def test_rename_updates_business_table(session, watch_dir):
    """★ 加油记录改名 → `fuel_orders.image_name` 必须变成新名。"""
    old = watch_dir / "old_name.jpg"
    old.write_bytes(FAKE_JPEG)

    rec, _ = watch_service.register_file(session, "fuel", old)
    rec.status = "ingested"
    session.flush()

    order = _make_order(session, "old_name.jpg", rec.file_hash)
    session.commit()

    # 改名（删旧建新，内容完全相同 → 同 sha256）
    new = watch_dir / "new_name.jpg"
    old.rename(new)

    rec2, _ = watch_service.register_file(session, "fuel", new)
    session.commit()

    session.refresh(order)
    assert order.image_name == "new_name.jpg", (
        f"改名后订单表应跟着变，实际还是 {order.image_name!r} "
        f"→ 图片会打不开"
    )


def test_rename_keeps_image_accessible(session, watch_dir):
    """★ 改名后 `resolve_path()` 拼出的路径必须真的存在。

    这是用户能感知的最终结果：详情弹窗「查看原图」能不能打开。
    """
    old = watch_dir / "a.jpg"
    old.write_bytes(FAKE_JPEG)

    rec, _ = watch_service.register_file(session, "fuel", old)
    rec.status = "ingested"
    session.flush()
    order = _make_order(session, "a.jpg", rec.file_hash)
    session.commit()

    new = watch_dir / "b.jpg"
    old.rename(new)
    watch_service.register_file(session, "fuel", new)
    session.commit()

    session.refresh(order)
    p = image_link.resolve_path(session, "fuel_order", order.image_name)
    assert p is not None
    assert p.is_file(), (
        f"改名后拼出的路径 {p} 不存在 → 「查看原图」会 404"
    )


def test_rename_updates_all_three_tables(session, watch_dir):
    """★ 三张表都要同步：同一张图可能先后被不同业务引用。"""
    from datetime import date, datetime

    old = watch_dir / "shared.jpg"
    old.write_bytes(FAKE_JPEG)

    rec, _ = watch_service.register_file(session, "fuel", old)
    rec.status = "ingested"
    session.flush()

    f = _make_order(session, "shared.jpg", rec.file_hash)
    c = ChargingOrder(
        charge_date=date(2026, 12, 1), total_amount=10.0,
        energy_kwh=5.0, duration_minutes=10.0, image_name="shared.jpg",
    )
    m = MonthlyReport(year=2026, month=12, image_name="shared.jpg")
    session.add_all([c, m])
    session.commit()

    new = watch_dir / "renamed.jpg"
    old.rename(new)
    watch_service.register_file(session, "fuel", new)
    session.commit()

    session.refresh(f)
    session.refresh(c)
    session.refresh(m)
    assert f.image_name == "renamed.jpg"
    assert c.image_name == "renamed.jpg"
    assert m.image_name == "renamed.jpg"


# ---------------------------------------------------------------------------
# 通知里的图片名也要跟着改
# ---------------------------------------------------------------------------


def test_rename_updates_notification_image_name(session, watch_dir):
    """通知表记的 `image_name` 要同步，否则列表显示已不存在的旧名。"""
    from app.services import notify

    old = watch_dir / "n_old.jpg"
    old.write_bytes(FAKE_JPEG)

    rec, _ = watch_service.register_file(session, "fuel", old)
    session.flush()

    n = notify.create(
        session,
        category=notify.CATEGORY_FUEL_INGEST_FAILED,
        title="测试通知",
        message="x",
        source_type="image_record",
        source_id=rec.id,
        image_name="n_old.jpg",
    )
    session.flush()
    nid = n.id
    session.commit()

    new = watch_dir / "n_new.jpg"
    old.rename(new)
    watch_service.register_file(session, "fuel", new)
    session.commit()

    from app.models import Notification

    row = session.get(Notification, nid)
    assert row.image_name == "n_new.jpg", (
        f"通知里的图片名应同步，实际 {row.image_name!r}"
    )


def test_rename_archives_pending_notifications(session, watch_dir):
    """改名前挂着 pending 的通知要被归档（附改名说明）。"""
    from app.models import Notification
    from app.services import notify

    old = watch_dir / "p_old.jpg"
    old.write_bytes(FAKE_JPEG)

    rec, _ = watch_service.register_file(session, "fuel", old)
    session.flush()

    n = notify.create(
        session,
        category=notify.CATEGORY_FUEL_INGEST_FAILED,
        title="待处理",
        message="x",
        source_type="image_record",
        source_id=rec.id,
        image_name="p_old.jpg",
        status=notify.STATUS_PENDING,
    )
    session.flush()
    nid = n.id
    session.commit()

    new = watch_dir / "p_new.jpg"
    old.rename(new)
    watch_service.register_file(session, "fuel", new)
    session.commit()

    row = session.get(Notification, nid)
    assert row.status == notify.STATUS_RESOLVED
    assert "改名" in (row.resolution_note or "")


# ---------------------------------------------------------------------------
# 不误伤：改名不该动无关记录
# ---------------------------------------------------------------------------


def test_rename_does_not_touch_other_images(session, watch_dir):
    """别的图的记录不能被牵连。"""
    a = watch_dir / "keep_a.jpg"
    a.write_bytes(FAKE_JPEG + b"A")
    b = watch_dir / "keep_b.jpg"
    b.write_bytes(FAKE_JPEG + b"B")

    rec_a, _ = watch_service.register_file(session, "fuel", a)
    rec_b, _ = watch_service.register_file(session, "fuel", b)
    rec_a.status = rec_b.status = "ingested"
    session.flush()

    order_a = _make_order(session, "keep_a.jpg", rec_a.file_hash)
    order_b = _make_order(session, "keep_b.jpg", rec_b.file_hash)
    session.commit()

    # 只改 a 的名字
    a_new = watch_dir / "renamed_a.jpg"
    a.rename(a_new)
    watch_service.register_file(session, "fuel", a_new)
    session.commit()

    session.refresh(order_a)
    session.refresh(order_b)
    assert order_a.image_name == "renamed_a.jpg"
    assert order_b.image_name == "keep_b.jpg", "b 不该被改"


def test_rename_helper_returns_affected_count(session, watch_dir):
    """辅助函数要如实返回更新行数（日志用它）。"""
    a = watch_dir / "cnt.jpg"
    a.write_bytes(FAKE_JPEG)
    rec, _ = watch_service.register_file(session, "fuel", a)
    session.flush()
    _make_order(session, "cnt.jpg", rec.file_hash)
    session.commit()

    n = watch_service._rename_in_business_tables(session, "cnt.jpg", "cnt2.jpg")
    session.commit()
    assert n == 1


def test_rename_helper_no_match_returns_zero(session):
    """没有匹配的记录 → 返回 0，不报错。"""
    n = watch_service._rename_in_business_tables(
        session, "no_such_file.jpg", "whatever.jpg"
    )
    session.commit()
    assert n == 0

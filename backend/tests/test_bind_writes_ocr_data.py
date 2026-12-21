"""编辑页拖入图片 → 保存 → OCR 原文必须落进 `ocr_data`（2026-12-10 用户报）。

用户原话：
    「编辑充电记录 添加图片后不会自动记录 OCR 原文进 ocr_data？
      我添加了图片 保存 后再次点开订单详情或者编辑，显示没有 OCR 原文」

用户补充（关键，纠正了我的第一次误判）：
    「我是编辑充电订单 拖入图片 保存编辑。这种操作是会自动OCR的。
      但是没把原文保存在 ocr_data」

完整链路（实测确认）
==================
    ① 拖入图片
         → POST /api/ocr/test-recognize
         → OCR 跑一遍，结果**只返回前端**用于回填表单
         ⚠ 这个接口明确「不写数据库、不落盘、用完即删」

    ② 点保存
         → POST /api/ocr/images/upload
         → 存文件 + 建 image_records
         → **这里会再跑一次 OCR**（`_recognize_and_classify`），
           原文写进 `ocr_text_cache`

    ③ 绑定图片
         → POST /api/charging/{id}/image
         → `image_link.bind_image()` 只写 image_name / image_hash
         → ❌ **不碰 `ocr_data`** ← 问题就在这

于是：原文在缓存里有 922 字，但订单表的 `ocr_data` 是 NULL。
详情/编辑页的「OCR 原文」区块读 `ocr_data`，所以显示空白
（按 2026-11-27 定的口径，不回退读缓存）。

实测订单 #259：
    ocr_data        = 0 字
    ocr_text_cache  = 922 字   ← 原文其实一直在

修复
====
`bind_image()` 绑定时把缓存里的原文快照进 `ocr_data`（截断 4000 字，
与自动入库口径一致）。

⚠ 只补空、不覆盖：用户可能已手工核对过 `ocr_data`，换图不该冲掉它。
"""

from __future__ import annotations

import pytest

from app.models import ChargingOrder, FuelOrder, ImageRecord, MonthlyReport
from app.services import image_link, ocr_cache


def _mk_image(session, name: str = "shot.jpg") -> ImageRecord:
    rec = ImageRecord(
        file_path=f"/photos/charge/{name}",
        file_name=name,
        file_hash=f"hash-{name}",
        file_size=100,
        image_type="charge",
        status="pending_ocr",
    )
    session.add(rec)
    session.flush()
    return rec


def _mk_order(session, *, ocr_data=None) -> ChargingOrder:
    from datetime import date

    o = ChargingOrder(
        charge_date=date(2026, 12, 10),
        total_amount=17.58,
        energy_kwh=16.739,
        duration_minutes=24.6,
        image_name=None,
        image_hash=None,
        ocr_data=ocr_data,
    )
    session.add(o)
    session.flush()
    return o


# ---------------------------------------------------------------------------
# 1. 核心：绑定时补 ocr_data
# ---------------------------------------------------------------------------


def test_bind_fills_ocr_data_from_cache(session):
    """★ 绑定图片时，把 OCR 缓存里的原文写进 `ocr_data`。

    这是用户报的核心问题：原文一直在缓存里，但订单表是空的。
    """
    img = _mk_image(session)
    order = _mk_order(session)
    ocr_cache.save(session, img.file_name, engine="RapidOCR",
                   text="订单详情\n订单总额\n17.580元\n充入电量：16.739度")
    session.flush()

    assert order.ocr_data is None, "初始应为空（复现用户场景）"

    image_link.bind_image(session, "charge_order", order.id, img.id)
    session.flush()
    session.refresh(order)

    assert order.ocr_data, f"绑定后 ocr_data 不该为空，实际 {order.ocr_data!r}"
    assert "17.580元" in order.ocr_data


def test_bind_keeps_existing_ocr_data(session):
    """★ 已有原文时不覆盖（用户可能已手工核对过）。"""
    img = _mk_image(session, "another.jpg")
    order = _mk_order(session, ocr_data="我手工核对过的原文")
    ocr_cache.save(session, img.file_name, engine="RapidOCR",
                   text="这是新图片识别出来的内容")
    session.flush()

    image_link.bind_image(session, "charge_order", order.id, img.id)
    session.flush()
    session.refresh(order)

    assert order.ocr_data == "我手工核对过的原文", (
        f"已有原文不该被覆盖，实际 {order.ocr_data!r}"
    )


def test_bind_without_cache_leaves_none(session):
    """★ 缓存里没有原文时保持 None —— 不编造、不写空串。"""
    img = _mk_image(session, "no_cache.jpg")
    order = _mk_order(session)
    session.flush()

    image_link.bind_image(session, "charge_order", order.id, img.id)
    session.flush()
    session.refresh(order)

    assert order.ocr_data is None, "没有缓存就该保持 None，不能写空串或占位"


def test_bind_ignores_blank_cache(session):
    """缓存里只有空白字符 → 也不写（避免写入一堆空格）。"""
    img = _mk_image(session, "blank.jpg")
    order = _mk_order(session)
    ocr_cache.save(session, img.file_name, engine="RapidOCR", text="   \n\n  ")
    session.flush()

    image_link.bind_image(session, "charge_order", order.id, img.id)
    session.flush()
    session.refresh(order)

    assert not (order.ocr_data or "").strip()


def test_bind_truncates_to_4000(session):
    """★ 截断到 4000 字（与自动入库一致）。"""
    img = _mk_image(session, "long.jpg")
    order = _mk_order(session)
    long_text = "A" * 9000
    ocr_cache.save(session, img.file_name, engine="RapidOCR", text=long_text)
    session.flush()

    image_link.bind_image(session, "charge_order", order.id, img.id)
    session.flush()
    session.refresh(order)

    assert len(order.ocr_data) == 4000


# ---------------------------------------------------------------------------
# 2. 三张业务表都适用
# ---------------------------------------------------------------------------


def test_bind_fills_ocr_data_for_fuel(session):
    """加油记录也有 ocr_data，同样要补。"""
    from datetime import datetime

    img = ImageRecord(
        file_path="/photos/fuel/f.jpg", file_name="f.jpg",
        file_hash="hash-f", file_size=100, image_type="fuel", status="pending_ocr",
    )
    session.add(img)
    session.flush()
    order = FuelOrder(
        fuel_date=datetime(2026, 12, 10, 10, 0), amount=200.0,
        volume_liters=21.6, image_name=None, image_hash=None, ocr_data=None,
    )
    session.add(order)
    session.flush()
    ocr_cache.save(session, img.file_name, engine="RapidOCR", text="95号汽油\n200.00元")
    session.flush()

    image_link.bind_image(session, "fuel_order", order.id, img.id)
    session.flush()
    session.refresh(order)

    assert order.ocr_data and "200.00" in order.ocr_data


def test_bind_fills_ocr_data_for_monthly(session):
    """月报同样。"""
    img = ImageRecord(
        file_path="/photos/monthly/m.jpg", file_name="m.jpg",
        file_hash="hash-m", file_size=100, image_type="monthly", status="pending_ocr",
    )
    session.add(img)
    session.flush()
    report = MonthlyReport(year=2026, month=10, image_name=None,
                           image_hash=None, ocr_data=None)
    session.add(report)
    session.flush()
    ocr_cache.save(session, img.file_name, engine="RapidOCR", text="行驶里程 1493.5 km")
    session.flush()

    image_link.bind_image(session, "monthly_report", report.id, img.id)
    session.flush()
    session.refresh(report)

    assert report.ocr_data and "1493.5" in report.ocr_data


# ---------------------------------------------------------------------------
# 3. 字段名必须是 ocr_data（不是 raw_data）
# ---------------------------------------------------------------------------


def test_models_have_ocr_data_not_raw_data():
    """★ 三张业务表的列名是 `ocr_data`（2026-12-10 由 raw_data 改名）。"""
    for model in (ChargingOrder, FuelOrder, MonthlyReport):
        cols = {c.name for c in model.__table__.columns}
        assert "ocr_data" in cols, f"{model.__tablename__} 缺 ocr_data 列"
        assert "raw_data" not in cols, (
            f"{model.__tablename__} 仍暴露 raw_data 列名 —— 改名没做全"
        )


def test_bind_image_source_uses_ocr_data():
    """★ `bind_image()` 的源码里不许再写 `row.raw_data`。"""
    import inspect

    src = inspect.getsource(image_link.bind_image)
    assert "row.ocr_data" in src, "bind_image 应写 row.ocr_data"
    assert "row.raw_data" not in src, "bind_image 仍写 row.raw_data（旧字段名）"

"""三个编辑弹窗的改造（2026-12-01 用户要求）。

用户原话：
    1.「现在只有充电有 关联图片（image_name）
       查询 统计 加油 数据库有没有这个字段，有的话给后台的月统计 加油
       订单详情弹窗 el-dialog is-align-center 添加一个显示关联的图片文件名功能。」
    2.「充电订单详情 弹窗 原始数据（ocr_data） 显示空白。」
    3.「改造充电 加油 月报 弹窗 参照 充电订单解析 · 试跑，
       左边显示原文，右边显示字段，注意要保留关联图片（image_name） 显示名（字段名）」
    「直接做3的同时把1 2修了」

排查结果
========
**第 1 点**：三张表**都有** `image_name`，字段本身没问题。
  问题在弹窗只对某些业务显示 → 现在三种业务统一显示。

**第 2 点**：两个根因
  ① 后端只有 `/api/monthly/{id}/ocr-text`，充电 / 加油**没有接口**
  ② 前端 `showOcrText` 写死 `kind === "monthly"`，充电永远不渲染
  ③ 附带发现：月报页面**从来没传 `raw-data` prop**，月报弹窗的原文也是空的

**第 3 点**：改成「左栏 OCR 原文（带行号）+ 右栏字段表单」，
  图片收成缩略条（点开可看大图），字段名（label）保持原样。
"""

from __future__ import annotations

import pytest

from app.models import ChargingOrder, FuelOrder, MonthlyReport


# ---------------------------------------------------------------------------
# 1. 三张表都有 image_name / ocr_data 字段
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("model,name", [
    (ChargingOrder, "ChargingOrder"),
    (FuelOrder, "FuelOrder"),
    (MonthlyReport, "MonthlyReport"),
])
def test_model_has_image_and_raw_fields(model, name):
    """★ 用户第 1 点问「加油数据库有没有这个字段」—— 有。

    三张表结构一致，都带 image_name / image_hash / ocr_data。
    """
    cols = {c.name for c in model.__table__.columns}
    assert "image_name" in cols, f"{name} 缺 image_name"
    assert "image_hash" in cols, f"{name} 缺 image_hash"
    assert "ocr_data" in cols, f"{name} 缺 ocr_data"


# ---------------------------------------------------------------------------
# 2. 三个业务都有 ocr-text 接口
# ---------------------------------------------------------------------------


def test_charging_ocr_text_endpoint(admin_client, migrated_env):
    """★ 充电订单必须有 ocr-text 接口（原来没有，导致弹窗原文空白）。"""
    from app.database import session_scope
    from datetime import date

    with session_scope() as s:
        order = ChargingOrder(
            charge_date=date(2026, 4, 1),
            total_amount=10.0,
            energy_kwh=20.0,
            duration_minutes=30.0,
            ocr_data="充电订单\n订单总额\n10.00元",
            image_name="test_charge.jpg",
        )
        s.add(order)
        s.flush()
        oid = order.id
        s.commit()

    resp = admin_client.get(f"/api/charging/{oid}/ocr-text")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ocr_text"].startswith("充电订单")
    assert body["image_name"] == "test_charge.jpg"
    assert body["has_image"] is True
    assert body["record_id"] == oid


def test_fuel_ocr_text_endpoint(admin_client, migrated_env):
    """★ 加油记录必须有 ocr-text 接口。"""
    from app.database import session_scope
    from datetime import date

    with session_scope() as s:
        order = FuelOrder(
            fuel_date=date(2026, 4, 2),
            fuel_grade="92#",
            amount=200.0,
            volume_liters=26.0,
            ocr_data="92号汽油\n200.00元\n26.00升",
            image_name="test_fuel.jpg",
        )
        s.add(order)
        s.flush()
        fid = order.id
        s.commit()

    resp = admin_client.get(f"/api/fuel/{fid}/ocr-text")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "92号汽油" in body["ocr_text"]
    assert body["image_name"] == "test_fuel.jpg"
    assert body["record_id"] == fid


def test_monthly_ocr_text_endpoint_keeps_report_id(admin_client, migrated_env):
    """★ 月报接口的 `report_id` 字段必须保留（既有契约，删了会破坏调用方）。"""
    resp = admin_client.get("/api/monthly/1/ocr-text")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # 兼容字段：两个 id 都要在，语义相同
    assert "report_id" in body, "月报接口原有的 report_id 字段不能删"
    assert "record_id" in body, "新增的通用字段"
    assert body["report_id"] == body["record_id"] == 1


def test_ocr_text_404_for_missing(admin_client, migrated_env):
    """三条接口的记录不存在时都要 404。"""
    assert admin_client.get("/api/charging/999999/ocr-text").status_code == 404
    assert admin_client.get("/api/fuel/999999/ocr-text").status_code == 404
    assert admin_client.get("/api/monthly/999999/ocr-text").status_code == 404


# ---------------------------------------------------------------------------
# 3. 没有原文时给出可理解的说明（不是静默空白）
# ---------------------------------------------------------------------------


def test_no_ocr_data_gives_note(admin_client, migrated_env):
    """没原文时要说明原因，不能只回空串让人一脸问号。"""
    from app.database import session_scope
    from datetime import date

    with session_scope() as s:
        # 有图但没原文
        a = ChargingOrder(
            charge_date=date(2026, 4, 3), total_amount=10.0,
            energy_kwh=20.0, duration_minutes=30.0,
            ocr_data=None, image_name="has_image.jpg",
        )
        # 无图也无原文（手工录入）
        b = ChargingOrder(
            charge_date=date(2026, 4, 4), total_amount=11.0,
            energy_kwh=21.0, duration_minutes=31.0,
            ocr_data=None, image_name=None,
        )
        s.add_all([a, b])
        s.flush()
        aid, bid = a.id, b.id
        s.commit()

    r1 = admin_client.get(f"/api/charging/{aid}/ocr-text").json()
    assert r1["ocr_text"] == ""
    assert "没有写下 OCR 原文" in r1["note"]
    assert "has_image.jpg" in r1["note"]

    r2 = admin_client.get(f"/api/charging/{bid}/ocr-text").json()
    assert r2["ocr_text"] == ""
    assert "手工新增" in r2["note"]


# ---------------------------------------------------------------------------
# 4. 原文来源唯一：只读业务表 ocr_data，不回退缓存
# ---------------------------------------------------------------------------


def test_ocr_text_reads_ocr_data_not_cache(admin_client, migrated_env):
    """★ 原文只来自业务表 `ocr_data`，不读 ocr_text_cache。

    缓存是可清理、可被重扫覆盖的中间产物，当数据源会导致
    「同一张图今天读到 A、明天读到 B」。
    """
    from app.database import session_scope
    from app.services import ocr_cache
    from datetime import date

    with session_scope() as s:
        order = ChargingOrder(
            charge_date=date(2026, 4, 5), total_amount=12.0,
            energy_kwh=22.0, duration_minutes=32.0,
            ocr_data="业务表里的原文",       # ← 应该返回这个
            image_name="cache_test.jpg",
        )
        s.add(order)
        s.flush()
        oid = order.id
        # 故意写一条不同的缓存内容
        ocr_cache.save(s, "cache_test.jpg", engine="test",
                       text="缓存里的原文（不该被用到）", lines=[])
        s.commit()

    body = admin_client.get(f"/api/charging/{oid}/ocr-text").json()
    assert body["ocr_text"] == "业务表里的原文"
    assert "缓存" not in body["ocr_text"]


# ---------------------------------------------------------------------------
# 5. ocr_text_payload 服务层
# ---------------------------------------------------------------------------


def test_ocr_text_payload_helper(session):
    """服务层辅助函数：三种业务都能取，未知业务报错。"""
    from app.services.ocr_text import ocr_text_payload
    from datetime import date

    order = ChargingOrder(
        charge_date=date(2026, 5, 1), total_amount=1.0,
        energy_kwh=1.0, duration_minutes=1.0, ocr_data="abc",
    )
    session.add(order)
    session.flush()

    payload = ocr_text_payload(session, "charge_order", order.id)
    assert payload["ocr_text"] == "abc"

    # 记录不存在 → None（调用方转 404）
    assert ocr_text_payload(session, "charge_order", 999999) is None

    # 未知业务 → ValueError
    with pytest.raises(ValueError):
        ocr_text_payload(session, "unknown_biz", 1)

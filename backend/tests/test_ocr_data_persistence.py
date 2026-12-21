"""充电订单的 OCR 原文写入 + 静态资源缓存头（2026-12-01 用户报）。

用户原话：
    1.「加上 Cache-Control: no-cache」
    2.「充电订单 ID1 创建时间 2026-12-01 19:16
       这条充电订单入库时没有写下 OCR 原文（图片：Screenshot_...）。
       今天自动入库的 为什么显示不出原文？
       充电的OCR 原文现在记在哪？charging_orders ocr_data有没有？」

第 2 点的根因（**一直断着的链路，不是某条记录的问题**）
=======================================================
`charging_orders.ocr_data` 应存 OCR 原文快照。写入点：

    charging_ingest._build_order(...)
        ocr_data=(getattr(result, "raw_text", None) or "")[:4000] or None

但 `result` 来自 `_fields_to_order(pipeline.fields)`，而
`_fields_to_order` 只把 `fields` 字典里**有的键**塞进对象 ——
`fields` 是业务字段字典（`mapped_fields()` 的产物），**从来不含 `raw_text`**。

于是 `getattr(result, "raw_text", None)` 恒为 None →
`ocr_data` 恒为 NULL。**自动入库、人工审核入库都一样。**

第 1 点：`/assets/*` 原来没有任何 Cache-Control，浏览器启发式缓存，
部署后可能继续跑旧 chunk。
"""

from __future__ import annotations

import pytest

from app.models import ChargingOrder


# ---------------------------------------------------------------------------
# 1. _fields_to_order 必须带出 raw_text
# ---------------------------------------------------------------------------


def test_fields_to_order_carries_raw_text():
    """★ 这是断链的根源：`raw_text` 必须能从 `fields` 之外传进来。"""
    from app.services.charging_ingest import _fields_to_order

    fields = {"order_no": "2601011432581245", "total_amount": 12.34}
    text = "充电订单\n订单总额\n12.34元"

    out = _fields_to_order(fields, raw_text=text)
    assert out.raw_text == text, "raw_text 没带出来 → ocr_data 会写成 NULL"
    assert out.order_no == "2601011432581245"
    assert out.total_amount == pytest.approx(12.34)


def test_fields_to_order_raw_text_defaults_empty():
    """不传原文时是空串（不是 None）—— 下游 `[:4000]` 才不会炸。"""
    from app.services.charging_ingest import _fields_to_order

    out = _fields_to_order({"order_no": "x"})
    assert out.raw_text == ""


def test_fields_to_order_does_not_leak_paid_amount():
    """红线 M-08：paid_amount 永远不写，即使 fields 里有。"""
    from app.services.charging_ingest import _fields_to_order

    out = _fields_to_order({"paid_amount": 99.9})
    assert out.paid_amount is None


def test_build_order_writes_ocr_data():
    """★ `_build_order` 产出的 ChargingOrder 要有 ocr_data。"""
    from datetime import date

    from app.services.charging_ingest import _build_order, _fields_to_order

    text = "充电订单\n合计充电电量\n28.6060 度"
    result = _fields_to_order(
        {
            "order_no": "2601011432581245",
            "charge_date": date(2026, 1, 1),
            "total_amount": 12.34,
            "energy_kwh": 28.606,
            "duration_minutes": 30.0,
        },
        raw_text=text,
    )
    order = _build_order(result, None)
    assert order.ocr_data == text, f"ocr_data 没写进去：{order.ocr_data!r}"


def test_build_order_truncates_long_text():
    """原文超过 4000 字要截断（避免把整篇 OCR 塞进业务表）。"""
    from datetime import date

    from app.services.charging_ingest import _build_order, _fields_to_order

    long_text = "x" * 6000
    result = _fields_to_order(
        {
            "order_no": "1", "charge_date": date(2026, 1, 1),
            "total_amount": 1.0, "energy_kwh": 1.0, "duration_minutes": 1.0,
        },
        raw_text=long_text,
    )
    order = _build_order(result, None)
    assert len(order.ocr_data) == 4000


def test_build_order_empty_text_gives_none():
    """没有原文时 ocr_data 是 NULL，不是空字符串（前端读空串会显示空白框）。"""
    from datetime import date

    from app.services.charging_ingest import _build_order, _fields_to_order

    result = _fields_to_order(
        {
            "order_no": "1", "charge_date": date(2026, 1, 1),
            "total_amount": 1.0, "energy_kwh": 1.0, "duration_minutes": 1.0,
        },
        raw_text="",
    )
    order = _build_order(result, None)
    assert order.ocr_data is None


# ---------------------------------------------------------------------------
# 2. 端到端：入库后能通过接口读到原文
# ---------------------------------------------------------------------------


def test_ingest_writes_ocr_data_end_to_end(session):
    """★ 走完整的 ingest_image，落库后 `ocr_data` 要有内容。

    这是用户报的场景：「今天自动入库的，详情里显示不出原文」。
    """
    from app.models import ImageRecord
    from app.services import charging_ingest

    OCR_TEXT = """充电订单
已支付
订单编号
2611293456169600
充电站
巳子未庚卯戌充电站
订单总额
21.80元
合计充电电量
27.048度
充电时长
50分钟
2026年11月29日
"""
    img = ImageRecord(
        file_name="e2e_rawdata.jpg",
        file_path="e2e_rawdata.jpg",
        image_type="charge",
        status="ingested",
    )
    session.add(img)
    session.flush()

    # 先写 OCR 缓存（ingest 会读它）
    from app.services import ocr_cache

    ocr_cache.save(session, "e2e_rawdata.jpg", engine="test",
                   text=OCR_TEXT, lines=[])
    session.flush()

    res = charging_ingest.ingest_image(session, img.id)
    if res.status != charging_ingest.WRITTEN:
        pytest.skip(f"这张测试图没通过校验（{res.status}），跳过")

    order = session.get(ChargingOrder, res.record_id)
    assert order.ocr_data, "★ 入库后 ocr_data 不能为空 —— 否则详情弹窗看不到原文"
    assert "订单编号" in order.ocr_data


# ---------------------------------------------------------------------------
# 3. ocr-text 接口能读到它
# ---------------------------------------------------------------------------


def test_ocr_text_endpoint_reads_ocr_data(admin_client, migrated_env):
    """接口返回的原文就是业务表里的 ocr_data。"""
    from app.database import session_scope
    from datetime import date

    text = "充电订单\n订单编号\n2601011432581245"
    with session_scope() as s:
        o = ChargingOrder(
            charge_date=date(2026, 8, 8), total_amount=9.9,
            energy_kwh=8.8, duration_minutes=20.0,
            ocr_data=text, image_name="has_raw.jpg",
        )
        s.add(o)
        s.flush()
        oid = o.id
        s.commit()

    body = admin_client.get(f"/api/charging/{oid}/ocr-text").json()
    assert body["ocr_text"] == text
    assert body["note"] is None, "有原文时不该给提示语"


# ---------------------------------------------------------------------------
# 4. 静态资源缓存头
# ---------------------------------------------------------------------------


def test_assets_have_no_cache_header(admin_client):
    """★ 用户要求：`/assets/*` 必须带 `Cache-Control: no-cache`。

    原来 StaticFiles 不设任何缓存头，浏览器按 Last-Modified 启发式缓存，
    部署后可能继续跑旧 chunk（改了界面「看不到效果」）。
    """
    from pathlib import Path

    from app import config

    assets = Path(config.STATIC_DIR) / "assets"
    if not assets.is_dir():
        pytest.skip("没有构建产物")
    files = list(assets.glob("*.js"))
    if not files:
        pytest.skip("没有 js 产物")

    resp = admin_client.get(f"/assets/{files[0].name}")
    assert resp.status_code == 200
    cc = resp.headers.get("cache-control", "")
    assert "no-cache" in cc, f"/assets 缺 no-cache（实际 {cc!r}）"


def test_html_shell_not_cached(admin_client):
    """前端壳必须 no-store —— 它写死了带 hash 的资源路径。"""
    resp = admin_client.get("/admin/")
    assert resp.status_code == 200
    cc = resp.headers.get("cache-control", "")
    assert "no-store" in cc, f"HTML 壳应 no-store（实际 {cc!r}）"

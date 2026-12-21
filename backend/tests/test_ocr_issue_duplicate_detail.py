"""OCR 异常管理「疑似重复」要显示与哪条明细重复（用户 2026-11-18）。

需求原文：
    「异常原因 疑似重复充电订单，未入库，增加显示和哪个明细重复，
      支持 /admin/charging?id=* 一键跳转」

实现要点：
  * `notifications` 表**没有 detail 列**，所以候选信息靠
    `_duplicate_records_of()` 拿这张图的 OCR 重跑一次比对算出来；
  * 返回结构里带 `url`，前端直接渲染成 `/admin/charging?id=N` 链接。

本文件守住三件事：
  1. 接口真的返回 `duplicate_records`（而不是永远空数组）；
  2. 里面的 `record_id` 指向**真实存在**的充电记录，`url` 格式正确；
  3. 非疑似重复类别一律返回 []（不误伤其它异常）。

> 背景：第一版实现里 `ChargingOrder` 忘记 import，导致 helper 里抛
> `NameError` 被裸 `except` 吞掉，接口永远返回空数组 —— 表现为
> "功能没生效但也不报错"。测试要能抓出这种情况。
"""

from __future__ import annotations

from datetime import date, datetime

import pytest

from app.models import ChargingOrder, ImageRecord, Notification
from app.services import charging_ingest, notify


#: 石化易电格式的充电截图文本（含年份，不依赖参考日期）
SHIHUA_TEXT = """订单编号
2611082907094553丨复制
15.54元
已支付
正常结算
费用信息
个人账户
订单总额
15.54元
电费
10.26元
服务费
5.28元
实付金额
15.54元
支付方式
支付宝小程序
充电信息
11月08日
11月08日
01:53起
44分钟
02:37 止
SOC 30%
充电车辆
测AD00000
合计充电电量
24.0490 度 kWh
终端信息
辅助电源
12/24V
充电场站
巳子未庚卯戌充电站
终端名称
东升充电站-直流-3号桩-B
电桩编号
46017858529672921复制
"""


def _image_with_text(session, text, *, name="dup.jpg", hash_="h-dup"):
    img = ImageRecord(
        file_path=f"originals/{name}", file_name=name, file_hash=hash_,
        file_size=100, image_type="charge", source_dir="test",
        status="ocr_done",
    )
    session.add(img)
    session.flush()
    # 2026-11-22：代码改读 ocr_text_cache（键是文件名），测试同步写一份
    from app.services import ocr_cache as _oc
    _rec = session.get(ImageRecord, img.id)
    if _rec is not None:
        _oc.save(session, _rec.file_name, engine="test",
                  text=text, lines=[{"text": "x", "box": [], "score": 0.9}])
    session.flush()
    return img


def _existing_order(session, **kw):
    """造一条已入库的充电记录（与 SHIHUA_TEXT 内容一致，用于触发重复）。"""
    base = dict(
        charge_date=datetime(2026, 11, 8),
        total_amount=15.54,
        energy_kwh=24.049,
        duration_minutes=44.0,
        order_no="2611082907094553",
        start_time=datetime(2026, 11, 8, 1, 53),
        station_name="巳子未庚卯戌充电站",
        charger_id="4601785852967292",
    )
    base.update(kw)
    order = ChargingOrder(**base)
    session.add(order)
    session.flush()
    return order


# ---------------------------------------------------------------------------
# 正常路径：真的能算出候选
# ---------------------------------------------------------------------------


def test_duplicate_ingest_produces_candidate_ids(admin_client, session):
    """入库一张重复图 → 通知 → 接口返回 duplicate_records（含 record_id）。"""
    order = _existing_order(session)
    img = _image_with_text(session, SHIHUA_TEXT)
    session.commit()

    res = charging_ingest.ingest_image(session, img.id)
    assert res.status == charging_ingest.REJECTED_DUPLICATE, res.message
    nid = res.notification_id
    assert nid

    # message 里要写明「与 充电记录 #N 重复」
    session.expire_all()
    n = session.get(Notification, nid)
    assert f"#{order.id}" in n.message, f"message 未指出重复对象: {n.message}"
    assert "重复" in n.message

    # 接口要返回结构化候选
    r = admin_client.get("/api/ocr/issues",
                         params={"status": "all", "page_size": 100},
                         headers=admin_client.headers)
    assert r.status_code == 200
    row = next(x for x in r.json()["items"] if x["notification_id"] == nid)

    dups = row["duplicate_records"]
    assert dups, "★ duplicate_records 不能为空（否则前端没链接可点）"
    ids = [d["record_id"] for d in dups]
    assert order.id in ids

    d = next(d for d in dups if d["record_id"] == order.id)
    assert d["url"] == f"/admin/charging?id={order.id}"
    assert d["total_amount"] == pytest.approx(15.54)
    assert d["energy_kwh"] == pytest.approx(24.049)
    assert d["matched_fields"], "应带上命中字段，供人工判断"


def test_duplicate_records_point_to_real_rows(admin_client, session):
    """返回的 record_id 必须真能查到记录（跳转不能 404）。"""
    order = _existing_order(session)
    img = _image_with_text(session, SHIHUA_TEXT)
    session.commit()
    res = charging_ingest.ingest_image(session, img.id)
    assert res.status == charging_ingest.REJECTED_DUPLICATE

    r = admin_client.get("/api/ocr/issues",
                         params={"status": "all", "page_size": 100},
                         headers=admin_client.headers)
    row = next(x for x in r.json()["items"]
               if x["notification_id"] == res.notification_id)

    for d in row["duplicate_records"]:
        assert session.get(ChargingOrder, d["record_id"]) is not None


# ---------------------------------------------------------------------------
# 不误伤：其它类别不该有候选
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("category", [
    "monthly_exists",
    "monthly_month_missing",
    "fuel_ingest_failed",
    "ocr_recognition",
])
def test_non_duplicate_categories_have_empty_list(admin_client, session, category):
    """非 charge_duplicate 类别 → duplicate_records 恒为 []。"""
    n = notify.create(session, category=category, severity="warning",
                      title=f"{category} 标题", message="x")
    session.commit()

    r = admin_client.get("/api/ocr/issues",
                         params={"status": "all", "page_size": 100},
                         headers=admin_client.headers)
    row = next(x for x in r.json()["items"] if x["notification_id"] == n.id)
    assert row["duplicate_records"] == []


def test_duplicate_without_image_returns_empty(admin_client, session):
    """source_id 指向不存在的图片 → 返回 [] 而不是 500。"""
    n = notify.create(session, category="charge_duplicate", severity="warning",
                      title="充电订单疑似重复，未入库", message="x")
    n.source_type = "image_record"
    n.source_id = 999999
    session.commit()

    r = admin_client.get("/api/ocr/issues",
                         params={"status": "all", "page_size": 100},
                         headers=admin_client.headers)
    assert r.status_code == 200, "单条异常解析失败不得拖垮整个列表"
    row = next(x for x in r.json()["items"] if x["notification_id"] == n.id)
    assert row["duplicate_records"] == []

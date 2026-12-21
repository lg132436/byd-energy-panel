"""手机端融合新增接口字段的测试（2026-12-15）。

覆盖：
  · `/api/charging` / `/api/fuel` 顶层 `summary`（当前筛选结果的金额 / 数量合计），
    且 **meta 字段集合不变**（PC 端精确断言依赖它）。
  · 加油金额口径：有实付用实付，没有才回落到金额（与月报 / 总览一致）。
  · 无匹配行时 summary 为 None，不是 0（NULL 空值红线）。
  · `/api/transactions` 列表补齐 start_time / end_time / start_soc / end_soc / soc_delta
    （手机端「全部明细」充电卡的时间轴与 SOC 条要用），加油行这些字段为 None。
"""

from __future__ import annotations

import pytest

METAS = {"total", "grand_total", "page", "page_size", "pages"}


def _sum(items, key):
    return sum((item[key] or 0) for item in items)


# --------------------------------------------------------------------------
# 充电列表 summary
# --------------------------------------------------------------------------


def test_charging_list_has_summary_and_keeps_meta_shape(client):
    body = client.get("/api/charging", params={"page_size": 10}).json()
    assert set(body["meta"].keys()) == METAS
    assert set(body["summary"].keys()) == {"total_amount", "energy_kwh"}

    all_rows = client.get("/api/charging", params={"page_size": 500}).json()["items"]
    assert client.get("/api/charging", params={"page_size": 500}).json()["meta"]["total"] == len(all_rows)
    assert body["summary"]["total_amount"] == pytest.approx(_sum(all_rows, "total_amount"))
    assert body["summary"]["energy_kwh"] == pytest.approx(_sum(all_rows, "energy_kwh"))


def test_charging_summary_respects_filters(client):
    filtered = client.get(
        "/api/charging", params={"page_size": 500, "amount_min": 30}
    ).json()
    assert filtered["items"], "测试数据应存在金额 >= 30 的充电记录"
    assert filtered["summary"]["total_amount"] == pytest.approx(
        _sum(filtered["items"], "total_amount")
    )
    assert filtered["summary"]["energy_kwh"] == pytest.approx(
        _sum(filtered["items"], "energy_kwh")
    )
    # 筛选后摘要与全量不同（证明摘要跟随筛选，而不是永远返回全表）
    full = client.get("/api/charging", params={"page_size": 10}).json()["summary"]
    assert filtered["summary"]["total_amount"] != pytest.approx(full["total_amount"])


def test_charging_summary_is_null_when_no_rows(client):
    body = client.get("/api/charging", params={"keyword": "definitely-no-such-keyword-xyz"}).json()
    assert body["meta"]["total"] == 0
    assert body["summary"] == {"total_amount": None, "energy_kwh": None}


# --------------------------------------------------------------------------
# 加油列表 summary
# --------------------------------------------------------------------------


def test_fuel_summary_amount_uses_paid_fallback(client):
    body = client.get("/api/fuel", params={"page_size": 100}).json()
    assert set(body["meta"].keys()) == METAS
    assert set(body["summary"].keys()) == {"total_amount", "volume_liters"}
    items = body["items"]
    expected_amount = sum(
        (item["paid_amount"] if item["paid_amount"] is not None else item["amount"])
        for item in items
    )
    assert body["summary"]["total_amount"] == pytest.approx(expected_amount)
    assert body["summary"]["volume_liters"] == pytest.approx(_sum(items, "volume_liters"))


def test_fuel_summary_respects_grade_filter(client):
    body = client.get("/api/fuel", params={"grade": "95", "page_size": 100}).json()
    assert body["items"]
    items = body["items"]
    expected = sum(
        (item["paid_amount"] if item["paid_amount"] is not None else item["amount"])
        for item in items
    )
    assert body["summary"]["total_amount"] == pytest.approx(expected)


def test_fuel_summary_is_null_when_no_rows(client):
    body = client.get("/api/fuel", params={"keyword": "definitely-no-such-keyword-xyz"}).json()
    assert body["meta"]["total"] == 0
    assert body["summary"] == {"total_amount": None, "volume_liters": None}


# --------------------------------------------------------------------------
# 统一明细公开字段
# --------------------------------------------------------------------------


def test_transactions_public_items_include_time_and_soc_fields(client):
    body = client.get("/api/transactions", params={"record_type": "charge", "page_size": 5}).json()
    assert body["items"]
    item = body["items"][0]
    for key in ("start_time", "end_time", "start_soc", "end_soc", "soc_delta"):
        assert key in item, f"全部明细公开字段缺少 {key}（手机端时间轴 / SOC 需要）"
    assert item["start_time"], "充电记录应有开始时间（种子数据里 start_time 全非空）"

    # 隐私字段仍不在公开响应里
    for key in ("note", "ocr_data", "station_name", "order_no", "charger_id", "image_name"):
        assert key not in item


def test_transactions_public_fuel_rows_have_null_time_and_soc(client):
    body = client.get("/api/transactions", params={"record_type": "fuel", "page_size": 5}).json()
    assert body["items"]
    item = body["items"][0]
    assert item["start_time"] is None
    assert item["end_time"] is None
    assert item["start_soc"] is None
    assert item["end_soc"] is None
    assert item["soc_delta"] is None
    assert item["description"]  # 加油行保留油品标号
    assert item["quantity_unit"] == "L"


def test_transactions_list_keeps_meta_and_count_shapes(client):
    body = client.get("/api/transactions", params={"page_size": 5}).json()
    assert set(body["meta"].keys()) == METAS
    assert set(body["type_counts"].keys()) == {"charge", "fuel", "total"}
    assert set(body["grand_type_counts"].keys()) == {"charge", "fuel", "total"}

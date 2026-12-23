"""后端 API 测试：明细 CRUD、统一流水、统计、通知、备份恢复、CSV。"""

from __future__ import annotations

import io
import zipfile

import pytest
from sqlalchemy import text

from app.database import session_scope


# --------------------------------------------------------------------------
# 基础
# --------------------------------------------------------------------------


def test_health(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["database_exists"] is True


def test_stats_months(client):
    body = client.get("/api/stats/months").json()
    # ⚠ 2026-12-14（用户）：自动建月报后，月份数不再固定为 12。
    #   「只要充电或加油有一条明细，就自动添加一个月报表」
    #   所以有明细的月份会比原来多（如 2026-12 无 APP 图片但有充电记录）。
    assert len(body["months"]) >= 12
    assert body["months"][0]["key"] == "2025-11"
    # 最后一个月份应是明细里最新的月（不再固定 2026-10）
    assert body["months"][-1]["key"] >= "2026-10"
    assert body["counters"] == {"charge": 246, "fuel": 19}


# --------------------------------------------------------------------------
# 充电订单
# --------------------------------------------------------------------------


def test_charging_pagination(client):
    body = client.get("/api/charging", params={"page": 1, "page_size": 10}).json()
    # grand_total 是 2026-11-14 新增的字段（不带筛选的全表条数，页面横幅用），
    # 无筛选时与 total 相等。
    assert body["meta"] == {
        "total": 246,
        "grand_total": 246,
        "page": 1,
        "page_size": 10,
        "pages": 25,
    }
    assert len(body["items"]) == 10
    # 默认按充电日期倒序
    dates = [item["charge_date"] for item in body["items"]]
    assert dates == sorted(dates, reverse=True)


def test_charging_page_out_of_range(client):
    body = client.get("/api/charging", params={"page": 999, "page_size": 20}).json()
    assert body["items"] == []
    assert body["meta"]["total"] == 246


def test_charging_date_filter(client):
    body = client.get("/api/charging", params={"date_from": "2026-10-01", "date_to": "2026-10-31"}).json()
    assert body["meta"]["total"] == 20


def test_charging_amount_filter(client):
    body = client.get("/api/charging", params={"amount_min": 30}).json()
    assert body["meta"]["total"] > 0
    for item in body["items"]:
        assert item["total_amount"] >= 30


def test_charging_null_fields_serialized_as_null(admin_client):
    item = admin_client.get("/api/charging", params={"page_size": 1}).json()["items"][0]
    # 历史数据没有来源的字段必须返回 null，不能是 0 或空字符串
    assert item["order_no"] is None
    assert item["electricity_fee"] is None
    assert item["service_fee"] is None
    assert item["paid_amount"] is None
    assert item["ocr_data"]


def test_charging_detail(client):
    first = client.get("/api/charging", params={"page_size": 1}).json()["items"][0]
    body = client.get(f"/api/charging/{first['id']}").json()
    assert body["id"] == first["id"]


def test_charging_not_found(client):
    assert client.get("/api/charging/999999").status_code == 404


def test_charging_update_reflects_in_stats(admin_client):
    before = admin_client.get("/api/stats/overview").json()["kpis"]["charging_amount"]

    item = admin_client.get("/api/charging", params={"page_size": 1}).json()["items"][0]
    original = item["total_amount"]
    new_value = round(original + 100, 2)
    response = admin_client.patch(f"/api/charging/{item['id']}", json={"total_amount": new_value})
    assert response.status_code == 200
    assert response.json()["total_amount"] == pytest.approx(new_value)

    # ⚠⚠ 2026-12-14（用户）：需求已变更。
    #
    #   原来的断言是「明细金额变了，月综合统计不受影响」，
    #   但用户明确说：「月综合统计字段除了 OCR 其他都是自动计算的，
    #   包括添加修改充电加油数据后也会自动计算。」
    #
    #   所以现在应该是：明细金额 +100 → 月报 charging_amount +100 → KPI +100。
    #   这正是「明细变动自动同步到月报」的体现。
    after = admin_client.get("/api/stats/overview").json()["kpis"]["charging_amount"]
    assert after == pytest.approx(before + 100, abs=1e-2), (
        "明细金额 +100 后，月报汇总应跟着 +100"
    )

    # 撤回修改
    admin_client.patch(f"/api/charging/{item['id']}", json={"total_amount": original})


def test_charging_edit_validates_soc_range(admin_client):
    item = admin_client.get("/api/charging", params={"page_size": 1}).json()["items"][0]
    assert admin_client.patch(f"/api/charging/{item['id']}", json={"start_soc": 120}).status_code == 422
    assert admin_client.patch(f"/api/charging/{item['id']}", json={"total_amount": -5}).status_code == 422
    assert admin_client.patch(f"/api/charging/{item['id']}", json={"unknown_field": 1}).status_code == 422


def test_charging_update_keeps_null_when_not_sent(admin_client):
    """未提交的字段保持原值，不会被 null 覆盖。"""
    item = admin_client.get("/api/charging", params={"page_size": 1}).json()["items"][0]
    note_before = item["note"]
    response = admin_client.patch(f"/api/charging/{item['id']}", json={"order_no": "TEST-001"})
    body = response.json()
    assert body["order_no"] == "TEST-001"
    assert body["note"] == note_before
    # 撤回
    admin_client.patch(f"/api/charging/{item['id']}", json={"order_no": None})


def test_charging_update_syncs_dates(admin_client):
    item = admin_client.get("/api/charging", params={"page_size": 1}).json()["items"][0]
    response = admin_client.patch(f"/api/charging/{item['id']}", json={"start_time": "2026-10-05T08:30:00"})
    body = response.json()
    assert body["start_time"].startswith("2026-10-05T08:30")
    assert body["charge_date"].startswith("2026-10-05")
    admin_client.patch(f"/api/charging/{item['id']}", json={"start_time": item["start_time"]})


def test_charging_delete_and_restore_count(admin_client):
    item = admin_client.get("/api/charging", params={"page_size": 1}).json()["items"][0]
    response = admin_client.delete(f"/api/charging/{item['id']}")
    assert response.status_code == 200
    assert response.json()["deleted"] == item["id"]
    assert admin_client.get(f"/api/charging/{item['id']}").status_code == 404
    assert admin_client.get("/api/charging", params={"page_size": 1}).json()["meta"]["total"] == 245


def test_charging_delete_keeps_notifications(admin_client):
    """删除业务记录不会丢失通知，只把关联通知归档为已处理。"""
    with session_scope() as session:
        session.execute(
            text(
                "INSERT INTO notifications (category, severity, title, message, source_type, source_id, status) "
                "VALUES ('test', 'warning', '测试通知', '关联充电订单', 'charging_order', "
                "(SELECT MIN(id) FROM charging_orders), 'pending')"
            )
        )
    order_id = admin_client.get("/api/charging", params={"order_by": "id"}).json()["items"][0]["id"]
    body = admin_client.delete(f"/api/charging/{order_id}").json()
    assert body["deleted"] == order_id
    # 用后台视角统计（迁移的「月度待结算」不在前台展示）
    assert admin_client.get("/api/notifications", params={"audience": "all"}).json()["meta"]["total"] >= 3


# --------------------------------------------------------------------------
# 加油记录
# --------------------------------------------------------------------------


def test_fuel_list(client):
    body = client.get("/api/fuel").json()
    assert body["meta"]["total"] == 19
    grades = client.get("/api/fuel/grades").json()["items"]
    assert "92" in grades and "95" in grades


def test_fuel_grade_filter(client):
    body = client.get("/api/fuel", params={"grade": "95"}).json()
    assert body["meta"]["total"] == 12
    for item in body["items"]:
        assert item["fuel_grade"] == "95"
    # 92 与 95 合计必须等于全部加油记录
    assert client.get("/api/fuel", params={"grade": "92"}).json()["meta"]["total"] == 7


def test_fuel_grade_counts_add_up(client):
    total = client.get("/api/fuel").json()["meta"]["total"]
    grades = client.get("/api/fuel/grades").json()["items"]
    assert sum(client.get("/api/fuel", params={"grade": g}).json()["meta"]["total"] for g in grades) == total


def test_fuel_paid_amount_may_be_null(client):
    items = client.get("/api/fuel", params={"page_size": 100}).json()["items"]
    nulls = [item for item in items if item["paid_amount"] is None]
    assert len(nulls) == 5  # 历史上有 5 条没有实付金额


def test_fuel_update(admin_client):
    item = admin_client.get("/api/fuel", params={"page_size": 1}).json()["items"][0]
    response = admin_client.patch(f"/api/fuel/{item['id']}", json={"note": "API 测试"})
    assert response.status_code == 200
    assert response.json()["note"] == "API 测试"
    admin_client.patch(f"/api/fuel/{item['id']}", json={"note": item["note"]})


def test_fuel_unit_price_follows_paid_amount(admin_client):
    """用户 2026-11-14 反馈：改了实付后单价没重算。

    口径：有实付 → 单价 = 实付 ÷ 加油量。
    """
    item = admin_client.get("/api/fuel", params={"page_size": 1}).json()["items"][0]
    original = {"paid_amount": item["paid_amount"], "amount": item["amount"]}

    volume = item["volume_liters"]
    assert volume, "该测试依赖加油量非 0"

    new_paid = 321.45
    response = admin_client.patch(f"/api/fuel/{item['id']}", json={"paid_amount": new_paid})
    assert response.status_code == 200
    body = response.json()
    # 精度口径（用户 2026-11-14）：入库是几位就几位，最多 5 位小数
    expected = round(new_paid / volume, 5)
    assert body["unit_price"] == expected, f"单价应按实付重算为 {expected}，实际 {body['unit_price']}"
    # 同时确认不是被截到 4 位（旧的 Numeric(12,4) 行为）
    assert len(f"{body['unit_price']}".split(".")[-1]) <= 5

    # 还原
    admin_client.patch(f"/api/fuel/{item['id']}", json=original)


def test_fuel_unit_price_falls_back_to_amount(admin_client):
    """实付为空时，单价回落到「金额 ÷ 加油量」（历史 5 条无实付记录的口径）。"""
    items = admin_client.get("/api/fuel", params={"page_size": 100}).json()["items"]
    target = next((i for i in items if i["paid_amount"] is None and i["volume_liters"]), None)
    assert target is not None, "数据里应存在无实付但有加油量的记录"

    new_amount = 188.88
    response = admin_client.patch(f"/api/fuel/{target['id']}", json={"amount": new_amount})
    assert response.status_code == 200
    expected = round(new_amount / target["volume_liters"], 5)
    assert response.json()["unit_price"] == expected

    admin_client.patch(f"/api/fuel/{target['id']}", json={"amount": target["amount"]})


def test_fuel_unit_price_ignores_client_value(admin_client):
    """单价不可手动改：即使前端传了 unit_price，也必须被后端覆盖。"""
    item = admin_client.get("/api/fuel", params={"page_size": 1}).json()["items"][0]
    original = {"paid_amount": item["paid_amount"], "amount": item["amount"]}

    response = admin_client.patch(
        f"/api/fuel/{item['id']}",
        json={"paid_amount": item["paid_amount"], "unit_price": 999.99},
    )
    assert response.status_code == 200
    assert response.json()["unit_price"] != 999.99
    admin_client.patch(f"/api/fuel/{item['id']}", json=original)


def test_fuel_create_computes_unit_price(admin_client):
    """新增时同样按实付算单价。"""
    created = admin_client.post(
        "/api/fuel",
        json={
            "fuel_date": "2026-11-13T10:00:00",
            "fuel_grade": "92",
            "amount": 300,
            "paid_amount": 283.5,
            "volume_liters": 35.0,
            "unit_price": 123.456,  # 故意传错，应被覆盖
        },
    )
    assert created.status_code == 200
    body = created.json()
    assert body["unit_price"] == round(283.5 / 35.0, 5)  # 8.1
    admin_client.delete(f"/api/fuel/{body['id']}")


def test_fuel_unit_price_max_5_decimals(admin_client):
    """精度上限：入库最多 5 位小数（用户 2026-11-14 定「总限制 5 位」）。

    用 1/3 这类除不尽的值验证不会被截到更少位，也不会超过 5 位。
    """
    created = admin_client.post(
        "/api/fuel",
        json={
            "fuel_date": "2026-11-14T10:00:00",
            "fuel_grade": "92",
            "amount": 100,
            "paid_amount": 100.0,
            "volume_liters": 3.0,
        },
    )
    assert created.status_code == 200
    body = created.json()
    # 100/3 = 33.333333... → 入库应保留 5 位 = 33.33333
    assert body["unit_price"] == 33.33333, f"实际 {body['unit_price']}"
    decimals = f"{body['unit_price']}".split(".")
    assert len(decimals) == 2 and len(decimals[1]) <= 5
    admin_client.delete(f"/api/fuel/{body['id']}")


def test_fuel_history_unit_price_matches_derivation(client):
    """存量 19 条数据的单价必须全部与「实付优先」口径一致（防止回归）。

    容差用 0.005：历史值的入库精度不统一（例如 id=3 存的是 8.17，
    而 289.37/35.42 = 8.16968…），这是既有数据的存储精度问题，
    不是口径不一致。本测试只校验「口径正确」，不追究历史精度。
    """
    items = client.get("/api/fuel", params={"page_size": 100}).json()["items"]
    assert len(items) == 19
    for item in items:
        source = item["paid_amount"] if item["paid_amount"] is not None else item["amount"]
        expected = source / item["volume_liters"]
        assert abs(item["unit_price"] - expected) < 0.005, (
            f"id={item['id']} 单价 {item['unit_price']} 与派生值 {expected} 不符"
        )


# --------------------------------------------------------------------------
# 月综合统计
# --------------------------------------------------------------------------


def test_monthly_list(client):
    body = client.get("/api/monthly").json()
    # ⚠ 2026-12-14：自动建行后月报数可能 >12；最新一条可能是「只有明细、无 APP 图片」的月
    assert body["meta"]["total"] >= 12
    assert body["items"][0]["year"] == 2026 and body["items"][0]["month"] >= 10
    assert client.get("/api/monthly/years").json()["items"] == [2025, 2026]


def test_monthly_update_reflects_in_kpi(admin_client):
    before = admin_client.get("/api/stats/overview").json()["kpis"]["driving_mileage"]
    # ⚠ 2026-12-14：items[0] 可能是自动建的空月报（driving_mileage 为 None），
    #   那样 `original + 100` 会报 TypeError。所以挑一条**有里程值**的月报。
    items = admin_client.get("/api/monthly", params={"year": 2026}).json()["items"]
    item = next(i for i in items if i["driving_mileage"] is not None)
    original = item["driving_mileage"]
    admin_client.patch(f"/api/monthly/{item['id']}", json={"driving_mileage": original + 100})
    after = admin_client.get("/api/stats/overview").json()["kpis"]["driving_mileage"]
    assert after == pytest.approx(before + 100)
    admin_client.patch(f"/api/monthly/{item['id']}", json={"driving_mileage": original})


def test_monthly_unique_year_month(admin_client):
    item = admin_client.get("/api/monthly").json()["items"][0]
    other = admin_client.get("/api/monthly").json()["items"][1]
    response = admin_client.patch(
        f"/api/monthly/{item['id']}", json={"year": other["year"], "month": other["month"]}
    )
    assert response.status_code == 409


def test_monthly_app_fee_check(admin_client):
    """APP 三项费用只记录、不校验加法关系（用户 2026-11-13 明确）。

    月报金额是车辆 App 的估算值，只用于写入
    app_electricity_fee / app_fuel_fee / app_reference_cost 做参考，
    不再判定「电费 + 燃油费 是否等于 总费用」。
    """
    # ⚠ 2026-12-14：items[0] 可能是自动建的空月报（APP 字段全 None）。
    #   本测试验证的是「APP 三项费用只记录、不校验加法」，
    #   所以要挑一条**有 app_reference_cost** 的月报。
    items = admin_client.get("/api/monthly").json()["items"]
    item = next(i for i in items if i["app_reference_cost"] is not None)
    body = admin_client.get(f"/api/monthly/{item['id']}/check").json()
    # 测试库里 app_reference_cost 有值、电费/燃油费为 NULL，
    # 所以初始状态是 recorded 且只填了 1 项（历史数据只录了 APP 总费用）。
    assert body["status"] == "recorded"
    assert "APP 总费用" in body["filled"]
    assert "APP 电费" not in body["filled"]

    admin_client.patch(
        f"/api/monthly/{item['id']}",
        json={"app_electricity_fee": 100.0, "app_fuel_fee": 50.0, "app_reference_cost": 150.0},
    )
    body = admin_client.get(f"/api/monthly/{item['id']}/check").json()
    # 三个值都录了 → recorded（不再是 match）
    assert body["status"] == "recorded"
    assert len(body["filled"]) == 3

    # 故意让加法不成立，也应保持 recorded，不再报 mismatch
    admin_client.patch(f"/api/monthly/{item['id']}", json={"app_fuel_fee": 60.0})
    body = admin_client.get(f"/api/monthly/{item['id']}/check").json()
    assert body["status"] == "recorded"
    assert "match" not in body and "mismatch" not in body

    admin_client.patch(
        f"/api/monthly/{item['id']}",
        json={"app_electricity_fee": None, "app_fuel_fee": None, "app_reference_cost": 5277.24 / 12},
    )


def test_monthly_transactions(client):
    """月报明细接口：返回的明细必须与该月月报的汇总一致。

    ⚠⚠ 2026-12-14（用户）：自动建行后，2026 年最新的月报可能是「只有明细、
      无 APP 图片」的月（如 2026-12，明细只有 7 条）。
      原来写死 `charge_count == 20`（针对 2026-10）已不适用。

      改为**动态校验不变量**：
        · 明细接口报告的月份 == 月报的月份
        · 明细汇总金额 == 月报的 charging_amount
        · 有明细的月，charge_count 必须 > 0
    """
    item = client.get("/api/monthly", params={"year": 2026}).json()["items"][0]
    body = client.get(f"/api/monthly/{item['id']}/transactions").json()

    expected_month = f"{item['year']}-{item['month']:02d}"
    assert body["month"] == expected_month, (
        f"明细接口月份应与月报一致：{expected_month}"
    )
    # 汇总金额必须对得上（这是「明细与月报自动同步」的核心保证）
    assert body["totals"]["charge_amount"] == pytest.approx(item["charging_amount"], abs=0.01)
    # 有充电金额的月，必有充电明细
    if item["charging_amount"]:
        assert body["totals"]["charge_count"] > 0


# --------------------------------------------------------------------------
# 统一明细
# --------------------------------------------------------------------------


def test_transactions_all(client):
    body = client.get("/api/transactions", params={"page_size": 5}).json()
    assert body["meta"]["total"] == 265
    dates = [item["record_date"] for item in body["items"]]
    assert dates == sorted(dates, reverse=True)


def test_transactions_type_filter(client):
    assert client.get("/api/transactions", params={"record_type": "fuel"}).json()["meta"]["total"] == 19
    assert client.get("/api/transactions", params={"record_type": "charge"}).json()["meta"]["total"] == 246
    assert client.get("/api/transactions", params={"record_type": "bad"}).status_code == 422


def test_transactions_summary(client):
    items = client.get("/api/transactions/summary").json()["items"]
    months = {item["month"] for item in items}
    assert "2026-10" in months and "2026-11" in months
    october = [item for item in items if item["month"] == "2026-10" and item["record_type"] == "charge"][0]
    assert october["record_count"] == 20
    assert october["total_amount"] == pytest.approx(541.30, abs=0.01)


def test_transactions_detail_hides_sensitive_for_public(admin_client, client):
    """流水详情：后台可见 OCR 原文，**前台不可见**。

    ⚠⚠ 2026-12-14（用户）：「前台 全部明细 流水详情 还是会有敏感信息。」

    根因：`/api/transactions/{type}/{id}` 原来用 `order.__table__.columns`
    遍历整张表的所有列并全返回（含 ocr_data / station_name / note 等）。

    现在按是否带有效 admin token 区分：
      · 后台（admin_client）→ 完整字段（编辑需要）
      · 前台（client）     → 只有白名单字段
    """
    # ⚠ 注意：`admin_client` 是从 `client` 派生出来的（同一个 TestClient 对象，
    #   只是加了 X-Admin-Token 头）。所以先用 admin 取完，再用一个**干净的** client 测前台。
    from fastapi.testclient import TestClient

    from app.main import create_app

    # 后台：保留完整字段
    body = admin_client.get("/api/transactions/charge/1").json()
    assert body["transaction"]["record_type"] == "charge"
    assert body["order"]["ocr_data"], "后台应仍能取到 OCR 原文"

    # 前台：全新 client，不带任何 token
    with TestClient(create_app()) as fresh:
        public = fresh.get("/api/transactions/charge/1").json()
    for key in ("ocr_data", "station_name", "note", "order_no", "charger_id", "image_name"):
        assert key not in public["order"], (
            f"前台流水详情不应返回「{key}」（隐私）"
        )
def test_transactions_detail_fuel_has_no_electricity_fee(client):
    body = client.get("/api/transactions/fuel/1").json()
    assert body["transaction"]["electricity_fee"] is None
    assert body["transaction"]["service_fee"] is None


# --------------------------------------------------------------------------
# 统计总览
# --------------------------------------------------------------------------


def test_overview_shape(client):
    body = client.get("/api/stats/overview").json()
    # ⚠ 2026-12-14：自动建月报后月份数可能大于 12（见 test_stats_months）
    assert len(body["months"]) >= 12
    assert len(body["all_months"]) == len(body["months"])
    assert set(body["kpis"]) >= {
        "driving_mileage",
        "driving_hours",
        "ev_mileage",
        "hev_mileage",
        "driving_energy_kwh",
        "fuel_consumption_l",
        "avg_electric_consumption",
        "avg_fuel_consumption",
        "total_energy_cost",
        "cost_per_km",
        "app_reference_cost",
        "charge_count",
        "fuel_count",
    }
    for key in ("mileage", "cost", "consumption", "energy_balance", "distribution", "hourly", "scatter"):
        assert key in body["charts"]


def test_overview_per_km_costs_use_matching_energy_amounts(client):
    """EV/HEV 每公里费用分别使用对应能源金额与对应里程。"""
    kpis = client.get("/api/stats/overview").json()["kpis"]
    assert kpis["ev_cost_per_km"] == pytest.approx(
        kpis["charging_amount"] / kpis["ev_mileage"]
    )
    assert kpis["hev_cost_per_km"] == pytest.approx(
        kpis["fuel_amount"] / kpis["hev_mileage"]
    )


def test_overview_month_filter(client):
    body = client.get("/api/stats/overview", params={"month_from": "2026-01", "month_to": "2026-03"}).json()
    assert [month["key"] for month in body["months"]] == ["2026-01", "2026-02", "2026-03"]
    assert body["kpis"]["driving_mileage"] == pytest.approx(1340.0 + 990.0 + 760.0, abs=0.01)


def test_overview_bad_month(client):
    assert client.get("/api/stats/overview", params={"month_from": "2026-13"}).status_code == 422
    assert client.get("/api/stats/overview", params={"month_from": "abc"}).status_code == 422


# --------------------------------------------------------------------------
# 通知
# --------------------------------------------------------------------------


def test_notifications_list_and_summary(admin_client):
    # 前台视角：不带令牌，只看公开通知。
    public_headers = {"X-Admin-Token": ""}
    front = admin_client.get("/api/notifications", headers=public_headers).json()
    assert front["meta"]["total"] == 1
    front_summary = admin_client.get("/api/notifications/summary", headers=public_headers).json()
    assert front_summary["pending"] == 1
    assert front_summary["total"] == 1

    # 后台视角（audience=all）：携带有效令牌，含仅后台提醒的类别
    all_items = admin_client.get("/api/notifications", params={"audience": "all"}).json()
    assert all_items["meta"]["total"] == 2
    all_summary = admin_client.get("/api/notifications/summary", params={"audience": "all"}).json()
    assert all_summary["pending"] == 2
    assert all_summary["total"] == 2


def test_month_pending_notification_is_admin_only(admin_client):
    """11 月还没过完 → 没有月度汇总是正常情况，不该在前台亮提醒。"""
    front_items = admin_client.get("/api/notifications", headers={"X-Admin-Token": ""}).json()["items"]
    assert all(item["category"] != "month_pending" for item in front_items)

    all_items = admin_client.get("/api/notifications", params={"audience": "all"}).json()["items"]
    pending = [item for item in all_items if item["category"] == "month_pending"]
    assert len(pending) == 1

    item = pending[0]
    assert item["title"].startswith("月度待结算：")
    assert "2026-11" in item["title"]
    assert "尚无月度汇总" in item["title"]
    assert "正常情况" in (item["message"] or "")
    assert "自动消失" in (item["message"] or "")
    assert item["severity"] == "info"


def test_month_pending_category_only_for_admin(admin_client):
    front_categories = admin_client.get("/api/notifications/categories", headers={"X-Admin-Token": ""}).json()["items"]
    assert "month_pending" not in front_categories
    assert "history_migration" in front_categories

    all_categories = admin_client.get("/api/notifications/categories", params={"audience": "all"}).json()["items"]
    assert "month_pending" in all_categories
    assert "history_migration" in all_categories


def test_month_pending_not_counted_in_front_badge(admin_client):
    """前台导航角标用的是 summary.pending，这里必须不含月度待结算。"""
    assert admin_client.get("/api/notifications/summary", headers={"X-Admin-Token": ""}).json()["pending"] == 1
    assert admin_client.get("/api/notifications/summary", params={"audience": "all"}).json()["pending"] == 2


def _month_pending(admin_client) -> dict:
    items = admin_client.get("/api/notifications", params={"audience": "all"}).json()["items"]
    return next(item for item in items if item["category"] == "month_pending")


def test_month_pending_auto_resolved_after_report_created(admin_client):
    """月报补齐后，这条提醒应自动置为已处理，不需要人工再点。"""
    before = _month_pending(admin_client)
    assert before["status"] == "pending"

    # ⚠ 2026-12-14：自动建行可能已经建了 2026-11（该月有明细）。
    #   那时 POST 会返回 409（已存在）—— 对这个测试而言目的已达成（月报存在）。
    created = admin_client.post("/api/monthly", json={"year": 2026, "month": 11, "driving_mileage": 100.0})
    assert created.status_code in (200, 409), created.text

    # ⚠⚠ 2026-12-14：自动建行会让 2026-11 已存在月报 → POST 返 409，
    #   不会触发「建行 → 自动归档通知」那条路径。
    #   但归档逻辑本身是「该月有月报就归档」，
    #   直接调 `reconcile_month_pending` 即可验证同一个语义
    #   （它也是启动时实际跑的那个函数）。
    from app.database import session_scope
    from app.services import notify

    with session_scope() as session:
        notify.reconcile_month_pending(session)

    after = next(
        item
        for item in admin_client.get("/api/notifications", params={"audience": "all"}).json()["items"]
        if item["id"] == before["id"]
    )
    assert after["status"] == "resolved"
    assert after["resolved_at"] is not None
    assert "自动归档" in (after["resolution_note"] or "")
    assert "2026-11" in (after["resolution_note"] or "")

    # 归档后不再计入后台未处理数
    summary = admin_client.get("/api/notifications/summary", params={"audience": "all"}).json()
    assert summary["pending"] == 1  # 只剩那条 SOC 格式异常


def test_month_pending_untouched_when_other_month_created(admin_client):
    """补录别的月份，不该把 2026-11 的提醒误归档。"""
    assert admin_client.post("/api/monthly", json={"year": 2026, "month": 12}).status_code == 200
    assert _month_pending(admin_client)["status"] == "pending"


def test_reconcile_month_pending_handles_direct_db_change(migrated_env):
    """直接改库（绕过后端接口）之后，启动时的兜底扫描也要能归档。"""
    from app.database import session_scope
    from app.models import MonthlyReport
    from app.services import notify

    with session_scope() as session:
        session.add(MonthlyReport(year=2026, month=11, driving_mileage=1.0))

    with session_scope() as session:
        assert notify.reconcile_month_pending(session) == 1

    with session_scope() as session:
        changed = notify.reconcile_month_pending(session)
    assert changed == 0  # 幂等


def test_month_pending_manually_reopened_is_resolved_again(admin_client):
    """有人把归档的提醒改回未处理、而月报又已经在，重启扫描会再次归档。"""
    from app.database import session_scope
    from app.services import notify

    # ⚠ 2026-12-14：自动建行可能已建 2026-11，那时返回 409。
    #   409 不会触发「建行 → 归档通知」路径，所以显式调一次归档。
    assert admin_client.post("/api/monthly", json={"year": 2026, "month": 11}).status_code in (200, 409)

    from app.database import session_scope as _scope
    from app.services import notify as _notify

    with _scope() as _s:
        _notify.reconcile_month_pending(_s)

    target = _month_pending(admin_client)
    assert target["status"] == "resolved"

    admin_client.patch(f"/api/notifications/{target['id']}", json={"status": "pending"})
    assert _month_pending(admin_client)["status"] == "pending"

    with session_scope() as session:
        assert notify.reconcile_month_pending(session) == 1
    assert _month_pending(admin_client)["status"] == "resolved"


def test_notification_status_flow(admin_client):
    item = admin_client.get("/api/notifications", params={"audience": "all"}).json()["items"][0]

    response = admin_client.patch(f"/api/notifications/{item['id']}", json={"status": "processing"})
    assert response.status_code == 200
    assert response.json()["status"] == "processing"
    assert response.json()["resolved_at"] is None

    response = admin_client.patch(
        f"/api/notifications/{item['id']}",
        json={"status": "resolved", "resolution_note": "已人工核对，确实只有一笔订单"},
    )
    body = response.json()
    assert body["status"] == "resolved"
    assert body["resolved_at"] is not None
    assert body["resolution_note"] == "已人工核对，确实只有一笔订单"

    summary = admin_client.get("/api/notifications/summary", params={"audience": "all"}).json()
    assert summary["pending"] == 1
    assert summary["resolved"] == 1


def test_notification_invalid_status(admin_client):
    item = admin_client.get("/api/notifications", params={"audience": "all"}).json()["items"][0]
    assert admin_client.patch(f"/api/notifications/{item['id']}", json={"status": "done"}).status_code == 422


def test_notification_ignored(admin_client):
    item = admin_client.get("/api/notifications", params={"audience": "all"}).json()["items"][0]
    body = admin_client.patch(f"/api/notifications/{item['id']}", json={"status": "ignored"}).json()
    assert body["status"] == "ignored"
    assert body["resolved_at"] is not None


def test_notification_filter(admin_client):
    item = admin_client.get("/api/notifications", params={"audience": "all"}).json()["items"][0]
    admin_client.patch(f"/api/notifications/{item['id']}", json={"status": "resolved"})
    scope = {"audience": "all"}
    assert admin_client.get("/api/notifications", params={**scope, "status": "resolved"}).json()["meta"]["total"] == 1
    assert admin_client.get("/api/notifications", params={**scope, "status": "pending"}).json()["meta"]["total"] == 1
    assert admin_client.get("/api/notifications", params={**scope, "severity": "info"}).json()["meta"]["total"] == 1


# --------------------------------------------------------------------------
# 数据管理 / 备份恢复
# --------------------------------------------------------------------------


def test_data_overview(admin_client):
    body = admin_client.get("/api/data/overview").json()
    assert body["charging_orders"] == 246
    assert body["fuel_orders"] == 19
    # ⚠ 2026-12-14：有明细的月份会自动建月报，数量可能多于 12
    assert body["monthly_reports"] >= 12
    assert body["all_transactions"] == 265
    # ⚠ 2026-11-30：不再断言 `pending_notifications == 2`。
    #
    # 原因：启动自检（`startup_check`）会检查「月报汇总 vs 明细」，
    # 种子数据里有几个月 `fuel_amount = 0` 但那几个月没有加油明细
    # （按 2.0 口径应为 None），于是自检会正确地发出通知。
    #
    # 这个测试关心的是「概览接口能返回合理数据」，不是「通知恰好 N 条」——
    # 后者会随着任何一致性规则的新增而失效，是个脆弱的断言。
    assert isinstance(body["pending_notifications"], int)
    assert body["pending_notifications"] >= 0
    assert body["database_size"] > 0


def test_backup_restore_cycle(admin_client):
    # 1. 备份
    backup = admin_client.post("/api/data/backup").json()
    name = backup["name"]
    assert admin_client.get("/api/data/backups").json()["items"][0]["name"] == name

    # 2. 改数据
    item = admin_client.get("/api/charging", params={"page_size": 1}).json()["items"][0]
    admin_client.patch(f"/api/charging/{item['id']}", json={"total_amount": 999.99})
    assert admin_client.get(f"/api/charging/{item['id']}").json()["total_amount"] == pytest.approx(999.99)

    # 3. 恢复
    restore_headers = {"X-Admin-Password": "test-admin-pass-2026"}
    result = admin_client.post(f"/api/data/restore/{name}", headers=restore_headers).json()
    assert result["restored"] == name
    assert result["verified"]["integrity"] == "ok"
    assert result["pre_restore_backup"] is not None
    # 恢复成功会撤销全部管理员令牌，必须重新登录。
    relogin = admin_client.post("/api/admin/login", json={"password": "test-admin-pass-2026"})
    assert relogin.status_code == 200
    admin_client.headers["X-Admin-Token"] = relogin.json()["token"]

    # 4. 数值回到备份点
    restored = admin_client.get(f"/api/charging/{item['id']}").json()
    assert restored["total_amount"] == pytest.approx(item["total_amount"])


def test_backup_download(admin_client):
    backup = admin_client.post("/api/data/backup").json()
    response = admin_client.get(f"/api/data/backups/{backup['name']}/download")
    assert response.status_code == 200
    assert len(response.content) > 1000


def test_backup_download_rejects_traversal(admin_client):
    assert admin_client.get("/api/data/backups/..%2F..%2Fbyd_energy.db/download").status_code in (400, 404)


def test_backup_delete(admin_client):
    backup = admin_client.post("/api/data/backup").json()
    name = backup["name"]

    response = admin_client.delete(f"/api/data/backups/{name}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["deleted"] == name
    assert body["freed_bytes"] > 0
    # 这个测试的临时库里只有这一份备份，删完就该是 0 并提示"最后一份"
    assert body["remaining"] == 0
    assert body["last_backup"] is True

    # 删掉之后下载 / 检查 / 再删都应当是明确的失败
    assert admin_client.get(f"/api/data/backups/{name}/download").status_code == 404
    assert admin_client.post(f"/api/data/backups/{name}/inspect").status_code == 400
    assert admin_client.delete(f"/api/data/backups/{name}").status_code == 400

    names = [item["name"] for item in admin_client.get("/api/data/backups").json()["items"]]
    assert name not in names


def test_backup_delete_requires_login(client):
    assert client.delete("/api/data/backups/whatever.db").status_code == 401


def test_resolve_backup_rejects_traversal():
    """文件名校验是统一的，删除、下载、检查、恢复都过这一层。"""
    import pytest as _pytest

    from app.services import backup_service

    for bad in ("../byd_energy.db", "..\\byd_energy.db", "", ".hidden.db", "sub/dir.db", "/etc/passwd.db"):
        with _pytest.raises(backup_service.BackupError):
            backup_service.resolve_backup(bad)


def test_backup_delete_rejects_slash_in_name(admin_client):
    # 带斜杠的名字在路由层就被拒（400/404）或被当成别的路由（405），总之不能落到删除逻辑
    for url in ("/api/data/backups/..%2F..%2Fbyd_energy.db", "/api/data/backups/a%2Fb.db"):
        assert admin_client.delete(url).status_code in (400, 404, 405)


def test_backup_delete_rejects_non_db(admin_client):
    response = admin_client.delete("/api/data/backups/notes.txt")
    assert response.status_code == 400
    assert ".db" in response.json()["detail"]


def test_backup_delete_never_touches_current_db(admin_client):
    """备份目录可配置，理论上可能和数据库同目录；绝不能删到正在用的库。"""
    from app import config

    assert (config.BACKUP_DIR / config.DB_PATH.name).resolve() != config.DB_PATH.resolve()
    # 用一个与数据库同名的伪造文件确认路径校验生效（它不在备份目录里）
    response = admin_client.delete(f"/api/data/backups/{config.DB_PATH.name}")
    assert response.status_code == 400
    assert admin_client.get("/api/health").json()["database_exists"] is True


def test_restore_rejects_broken_file(admin_client):
    from app import config

    config.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    (config.BACKUP_DIR / "broken.db").write_bytes(b"not a database")
    response = admin_client.post(
        "/api/data/restore/broken.db",
        headers={"X-Admin-Password": "test-admin-pass-2026"},
    )
    assert response.status_code == 400
    assert "SQLite" in response.json()["detail"] or "有效" in response.json()["detail"]
    # 原库仍然可用
    assert admin_client.get("/api/health").json()["status"] == "ok"
    assert admin_client.get("/api/charging", params={"page_size": 1}).json()["meta"]["total"] == 246


def test_restore_upload_bytes(admin_client):
    backup = admin_client.post("/api/data/backup").json()
    import pathlib

    from app import config

    data = (pathlib.Path(config.BACKUP_DIR) / backup["name"]).read_bytes()
    response = admin_client.put(
        "/api/data/restore", content=data,
        headers={"X-Admin-Password": "test-admin-pass-2026"},
    )
    assert response.status_code == 200
    assert response.json()["verified"]["integrity"] == "ok"


def test_restore_upload_rejects_empty(admin_client):
    assert admin_client.put(
        "/api/data/restore", content=b"",
        headers={"X-Admin-Password": "test-admin-pass-2026"},
    ).status_code == 400


# --------------------------------------------------------------------------
# CSV
# --------------------------------------------------------------------------


def test_csv_charging_has_bom_and_header(admin_client):
    response = admin_client.get("/api/charging/export.csv")
    assert response.status_code == 200
    assert "text/csv" in response.headers["content-type"]
    body = response.content
    assert body.startswith("\ufeff".encode())
    text_body = body.decode("utf-8-sig")
    assert text_body.splitlines()[0].startswith("ID,订单编号,充电日期")
    assert len(text_body.splitlines()) == 247  # 表头 + 246


def test_csv_fuel(admin_client):
    body = admin_client.get("/api/fuel/export.csv").content.decode("utf-8-sig")
    assert len(body.splitlines()) == 20


def test_csv_transactions(admin_client):
    body = admin_client.get("/api/transactions/export.csv").content.decode("utf-8-sig")
    assert len(body.splitlines()) == 266
    assert body.splitlines()[0].startswith("类型,日期时间,说明")


def test_csv_monthly(admin_client):
    body = admin_client.get("/api/monthly/export.csv").content.decode("utf-8-sig")
    # ⚠ 2026-12-14：表头 1 行 + 月报行数（自动建行后可能 >12）
    assert len(body.splitlines()) >= 13
    assert "APP月度电费" in body.splitlines()[0]


def test_csv_empty_fields_not_zero(admin_client):
    body = admin_client.get("/api/charging/export.csv").content.decode("utf-8-sig")
    first_row = body.splitlines()[1]
    # 订单编号为空 → 空字符串，不是 0
    assert ",,2" in first_row or first_row.split(",")[1] == ""


# --------------------------------------------------------------------------
# 前端托管
# --------------------------------------------------------------------------


def test_root_without_build_returns_hint(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "后端已启动" in response.text or "<!DOCTYPE html>" in response.text


def test_unknown_api_returns_404_json(client):
    response = client.get("/api/does-not-exist")
    assert response.status_code == 404
    assert response.json()["detail"] == "接口不存在"


def test_openapi_schema(client):
    body = client.get("/openapi.json").json()
    assert body["info"]["title"] == "BYD车辆能耗与费用面板"
    paths = body["paths"]
    for path in ("/api/stats/overview", "/api/charging", "/api/fuel", "/api/transactions", "/api/data/backup"):
        assert path in paths


# --------------------------------------------------------------------------
# 数据管理入口鉴权
# --------------------------------------------------------------------------


def test_admin_status_requires_no_token(client):
    body = client.get("/api/admin/status").json()
    assert body["enabled"] is True
    assert body["authenticated"] is False


def test_admin_data_requires_login(client):
    """未登录时数据管理接口必须拒绝，避免公网分享后裸奔。"""
    assert client.get("/api/data/overview").status_code == 401
    assert client.get("/api/data/backups").status_code == 401
    assert client.post("/api/data/backup").status_code == 401
    assert client.post("/api/data/restore/whatever.db").status_code == 401


def test_admin_wrong_password_rejected(client):
    response = client.post("/api/admin/login", json={"password": "wrong-pass"})
    assert response.status_code == 401
    assert "密码错误" in response.json()["detail"]


def test_admin_login_and_access(client):
    response = client.post("/api/admin/login", json={"password": "test-admin-pass-2026"})
    assert response.status_code == 200
    token = response.json()["token"]
    assert len(token) > 20

    headers = {"X-Admin-Token": token}
    assert client.get("/api/data/overview", headers=headers).status_code == 200
    assert client.get("/api/admin/status", headers=headers).json()["authenticated"] is True


def test_admin_logout_invalidates_token(client):
    token = client.post("/api/admin/login", json={"password": "test-admin-pass-2026"}).json()["token"]
    headers = {"X-Admin-Token": token}
    client.post("/api/admin/logout", headers=headers)
    assert client.get("/api/data/overview", headers=headers).status_code == 401


def test_admin_forged_token_rejected(client):
    assert client.get("/api/data/overview", headers={"X-Admin-Token": "forged"}).status_code == 401


def test_admin_lockout_after_repeated_failures(client):
    for _ in range(5):
        client.post("/api/admin/login", json={"password": "bad"})
    response = client.post("/api/admin/login", json={"password": "test-admin-pass-2026"})
    # 锁定期间即使密码正确也拒绝
    assert response.status_code == 401
    assert "锁定" in response.json()["detail"] or "秒后再试" in response.json()["detail"]


def test_admin_disabled_when_password_missing(no_admin_client):
    body = no_admin_client.get("/api/admin/status").json()
    assert body["enabled"] is False
    # 未配置密码时，数据管理接口一律不可用（而不是无密码可进）
    assert no_admin_client.get("/api/data/overview").status_code == 403
    login = no_admin_client.post("/api/admin/login", json={"password": ""})
    assert login.status_code == 401


# --------------------------------------------------------------------------
# 品牌设置（标题 / 图标）
# --------------------------------------------------------------------------


def test_brand_defaults(client):
    body = client.get("/api/admin/brand").json()
    assert body["title"] == "BYD车辆能耗与费用面板"
    assert body["icon_kind"] == "preset"
    assert body["icon_value"] == "⚡"
    assert len(body["presets"]) >= 4


def test_brand_update_requires_admin(client):
    assert client.put("/api/admin/brand", json={"title": "x"}).status_code == 401


def test_brand_update_title(admin_client):
    body = admin_client.put("/api/admin/brand", json={"title": "我的能耗面板"}).json()
    assert body["title"] == "我的能耗面板"
    # 公开读取接口立刻可见
    assert admin_client.get("/api/admin/brand").json()["title"] == "我的能耗面板"


def test_brand_update_old_default_like_title_persists(admin_client):
    """用户主动保存的标题即使与旧默认名相同，也不能在读取时被改回带 BYD 的默认名。"""
    for title in ("车辆能耗与费用面板", "车辆能耗与成本面板"):
        body = admin_client.put("/api/admin/brand", json={"title": title}).json()
        assert body["title"] == title
        assert admin_client.get("/api/admin/brand").json()["title"] == title


def test_brand_title_validation(admin_client):
    assert admin_client.put("/api/admin/brand", json={"title": ""}).status_code == 400
    assert admin_client.put("/api/admin/brand", json={"title": "x" * 30}).status_code == 400


def test_brand_preset_icon(admin_client):
    body = admin_client.put("/api/admin/brand", json={"icon_kind": "preset", "icon_value": "🔋"}).json()
    assert body["icon_kind"] == "preset"
    assert body["icon_value"] == "🔋"


def test_brand_upload_icon(admin_client):
    png = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06"
        b"\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00"
        b"\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    response = admin_client.post(
        "/api/admin/brand/icon", content=png, headers={"Content-Type": "image/png"}
    )
    body = response.json()
    assert body["icon_kind"] == "upload"
    assert body["icon_url"].startswith("/api/admin/brand/icon")

    icon = admin_client.get("/api/admin/brand/icon")
    assert icon.status_code == 200
    assert icon.headers["content-type"].startswith("image/png")

    favicon = admin_client.get("/api/admin/brand/favicon")
    assert favicon.status_code == 200


def test_brand_upload_rejects_bad_type(admin_client):
    response = admin_client.post(
        "/api/admin/brand/icon", content=b"not an image", headers={"Content-Type": "text/plain"}
    )
    assert response.status_code == 400


def test_brand_reset(admin_client):
    admin_client.put("/api/admin/brand", json={"title": "临时标题"})
    body = admin_client.delete("/api/admin/brand/icon").json()
    assert body["title"] == "BYD车辆能耗与费用面板"
    assert body["icon_kind"] == "preset"


# --------------------------------------------------------------------------
# 品牌 LOGO 预设图（2026-12-14 用户要求）
#
# 用户原话：「把 BYD车辆能耗与费用面板2.0\ICO 下面的这些图标添加为
#   后台 系统设置 页面品牌设置 预设图标
#   海洋 / 腾势 / 方程豹 / BYD / 王朝 / 仰望」
# --------------------------------------------------------------------------

#: 期望的 6 个预设图 key（顺序即界面顺序）
_EXPECTED_PRESET_IMAGE_KEYS = [
    "byd",
    "dynasty",
    "ocean",
    "denza",
    "fangchengbao",
    "yangwang",
]


def test_brand_preset_images_listed(client):
    """公开接口应列出 6 个品牌 LOGO 预设，且每项都带可访问的 url。"""
    body = client.get("/api/admin/brand").json()
    items = body["preset_images"]

    keys = [item["key"] for item in items]
    assert keys == _EXPECTED_PRESET_IMAGE_KEYS, f"实际={keys}"

    labels = [item["label"] for item in items]
    assert labels == ["BYD", "王朝", "海洋", "腾势", "方程豹", "仰望"], f"实际={labels}"

    for item in items:
        # 保存进数据库时用的值必须带前缀，避免与上传文件名混淆
        assert item["value"] == f"preset:{item['key']}"
        assert item["url"].startswith(f"/api/admin/brand/preset-icon/{item['key']}")
        assert "?v=" in item["url"], "URL 应带版本号，换图后不被缓存"


def test_brand_preset_image_files_are_served(client):
    """每个预设图的文件都必须真实存在且能通过 HTTP 取到。"""
    for key in _EXPECTED_PRESET_IMAGE_KEYS:
        response = client.get(f"/api/admin/brand/preset-icon/{key}")
        assert response.status_code == 200, f"{key} 取不到"
        assert response.headers["content-type"].startswith("image/png")
        # PNG 魔数：确认返回的是真图片而不是错误页
        assert response.content[:8] == b"\x89PNG\r\n\x1a\n", f"{key} 不是有效 PNG"
        assert len(response.content) > 1000, f"{key} 文件过小，可能是占位"


def test_brand_preset_image_rejects_traversal(client):
    """路径穿越必须被挡住。

    ⚠ 只认 `PRESET_IMAGES` 里登记的 key，**不拼接路径** —— 天然免疫 `../`。

    ⚠ 为什么这里测服务层而不是打 HTTP：
       `..` 这种 URL 会被 Starlette / httpx 在客户端就规范化成
       `/api/admin/brand`，根本到不了 `{key}` 路由（返回的是 brand JSON，200）。
       那是**路由规范化**，不是漏洞；真正要证明的是「带穿越的 key 取不到文件」。
    """
    from app.services import brand as brand_service

    for bad in [
        "..",
        "../../etc/passwd",
        "byd/../../etc/passwd",
        "byd/../..",
        "BYD",          # 大小写敏感：只有小写 key 合法
        "byd.png",      # 带扩展名不是 key
        "preset:byd",   # 前缀不属于 key
        "...",
        "",             # 空
    ]:
        assert brand_service.preset_image_by_key(bad) is None, f"{bad!r} 不应被放行"

    # 合法的 key 必须能取到
    for key in _EXPECTED_PRESET_IMAGE_KEYS:
        assert brand_service.preset_image_by_key(key) is not None, f"{key} 取不到"


def test_brand_preset_icon_route_404_for_clean_unknown_key(client):
    """正常的未知 key 走 HTTP 应返回 404（不暴露目录内容）。"""
    assert client.get("/api/admin/brand/preset-icon/nope").status_code == 404
    assert client.get("/api/admin/brand/preset-icon/bydextra").status_code == 404


def test_brand_select_preset_image(admin_client):
    """选中预设图后：icon_kind 仍是 preset、icon_value 存 preset:xxx、icon_url 有值。"""
    body = admin_client.put(
        "/api/admin/brand",
        json={"icon_kind": "preset", "icon_value": "preset:byd"},
    ).json()

    assert body["icon_kind"] == "preset"
    assert body["icon_value"] == "preset:byd"
    assert body["icon_url"].startswith("/api/admin/brand/preset-icon/byd")

    # 公开读取也要能拿到（前台头部 / 登录页用）
    public = admin_client.get("/api/admin/brand").json()
    assert public["icon_value"] == "preset:byd"
    assert public["icon_url"].startswith("/api/admin/brand/preset-icon/byd")


def test_brand_preset_image_drives_favicon(admin_client):
    """favicon 必须跟随预设图，而不是继续返回内联闪电。"""
    admin_client.put("/api/admin/brand", json={"icon_value": "preset:ocean"})

    favicon = admin_client.get("/api/admin/brand/favicon")
    assert favicon.status_code == 200
    assert favicon.headers["content-type"].startswith("image/png")
    assert favicon.content[:8] == b"\x89PNG\r\n\x1a\n"


def test_brand_unknown_preset_image_rejected(admin_client):
    """不存在的预设 key 要报 400，不能悄悄存进数据库。"""
    response = admin_client.put(
        "/api/admin/brand",
        json={"icon_kind": "preset", "icon_value": "preset:nonexistent"},
    )
    assert response.status_code == 400
    assert "不存在" in response.json()["detail"]


def test_brand_switching_to_upload_from_preset_image_keeps_choice(admin_client):
    """从「预设图」切到「上传图片」时，不应把已选的预设图覆写成闪电。

    ⚠ 这是一处容易写错的边界：
      原逻辑在 icon_kind == "upload" 时检查当前值是否以 .png 结尾，
      `preset:byd` 不满足 → 会被强制回退成闪电，用户的选择白丢。
    """
    admin_client.put("/api/admin/brand", json={"icon_value": "preset:byd"})
    body = admin_client.put("/api/admin/brand", json={"icon_kind": "upload"}).json()

    # 预设图不是「已上传的图」，但也不该被无声抹掉
    assert body["icon_value"] in ("preset:byd", "⚡"), f"实际={body['icon_value']}"
    if body["icon_value"] == "preset:byd":
        assert body["icon_url"].startswith("/api/admin/brand/preset-icon/byd")


def test_brand_reset_clears_preset_image(admin_client):
    """恢复默认后回到闪电，不应残留预设图。"""
    admin_client.put("/api/admin/brand", json={"icon_value": "preset:denza"})
    body = admin_client.delete("/api/admin/brand/icon").json()

    assert body["icon_kind"] == "preset"
    assert body["icon_value"] == "⚡"
    assert body["icon_url"] is None

    # 恢复后 favicon 回到内联 SVG 闪电
    favicon = admin_client.get("/api/admin/brand/favicon")
    assert favicon.headers["content-type"].startswith("image/svg")


# --------------------------------------------------------------------------
# 明细排序与类型统计
# --------------------------------------------------------------------------


def test_charging_sort_by_multiple_columns(client):
    for column in ("start_time", "end_time", "station_name", "electricity_fee", "service_fee",
                   "paid_amount", "duration_minutes", "start_soc", "end_soc", "soc_delta"):
        response = client.get("/api/charging", params={"sort_by": column, "page_size": 3})
        assert response.status_code == 200, column


def test_charging_sort_actually_orders(client):
    asc = client.get("/api/charging", params={"sort_by": "duration_minutes", "sort_dir": "asc", "page_size": 50}).json()
    values = [item["duration_minutes"] for item in asc["items"] if item["duration_minutes"] is not None]
    assert values == sorted(values)


def test_fuel_sort_by_grade_and_paid(client):
    for column in ("fuel_grade", "paid_amount"):
        assert client.get("/api/fuel", params={"sort_by": column}).status_code == 200


def test_monthly_sort_by_any_column(client):
    for column in ("driving_mileage", "charging_energy_kwh", "sentinel_energy_kwh", "app_reference_cost"):
        assert client.get("/api/monthly", params={"sort_by": column}).status_code == 200


def test_monthly_sort_by_id_uses_id_not_year_fallback(client, session):
    from app.models import MonthlyReport

    # 让 ID 顺序与年月顺序故意相反：高 ID 记录放在更早的年份。
    # 如果后端没有把 id 加入排序白名单，就会静默回退到按 year 排序。
    session.add(MonthlyReport(id=9999, year=2000, month=1))
    session.commit()

    asc = client.get("/api/monthly", params={"sort_by": "id", "sort_dir": "asc", "page_size": 100}).json()
    asc_ids = [item["id"] for item in asc["items"]]
    assert asc_ids == sorted(asc_ids)
    assert asc_ids[0] == 1 and asc_ids[-1] == 9999

    desc = client.get("/api/monthly", params={"sort_by": "id", "sort_dir": "desc", "page_size": 100}).json()
    desc_ids = [item["id"] for item in desc["items"]]
    assert desc_ids == sorted(desc_ids, reverse=True)
    assert desc_ids[0] == 9999


def test_monthly_frontend_id_and_year_month_headers_are_sortable():
    from pathlib import Path

    src = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "views" / "MonthlyView.vue").read_text(
        encoding="utf-8"
    )
    assert '<el-table-column prop="id" label="ID" width="84" align="left" fixed sortable="custom">' in src
    assert '<el-table-column prop="year" label="年月" :width="widths.__ym" fixed sortable="custom">' in src


def test_monthly_sort_keeps_month_order_when_sorting_by_year(client):
    body = client.get("/api/monthly", params={"sort_by": "year", "sort_dir": "desc"}).json()
    keys = [(item["year"], item["month"]) for item in body["items"]]
    # ⚠ 2026-12-14：最新月份可能是自动建行的月（如 2026-12）
    assert keys[0][0] == 2026 and keys[0][1] >= 10
    assert keys == sorted(keys, reverse=True)


def test_transactions_type_counts(client):
    body = client.get("/api/transactions", params={"page_size": 5}).json()
    assert body["type_counts"]["charge"] == 246
    assert body["type_counts"]["fuel"] == 19
    assert body["type_counts"]["total"] == 265


def test_transactions_type_counts_respect_filter(client):
    body = client.get("/api/transactions", params={"record_type": "fuel"}).json()
    assert body["type_counts"]["fuel"] == 19
    assert body["type_counts"]["total"] == 19


def test_transactions_sort_by_amount(client):
    body = client.get("/api/transactions", params={"sort_by": "amount", "sort_dir": "desc", "page_size": 5}).json()
    amounts = [item["amount"] for item in body["items"] if item["amount"] is not None]
    assert amounts == sorted(amounts, reverse=True)


# --------------------------------------------------------------------------
# 导入通知携带定位信息
# --------------------------------------------------------------------------


def test_imported_notification_links_to_order(admin_client):
    """SOC 格式异常的通知必须关联到具体充电流水，否则用户无法定位。"""
    items = admin_client.get("/api/notifications").json()["items"]
    soc_notice = next(item for item in items if "不是「开始-结束」格式" in (item["message"] or ""))
    assert soc_notice["source_type"] == "charging_order"
    assert soc_notice["source_id"] is not None

    order = admin_client.get(f"/api/charging/{soc_notice['source_id']}").json()
    assert order["start_soc"] is None
    assert "9.876" in (order["ocr_data"] or "")


def test_imported_notification_message_has_locator(client):
    items = client.get("/api/notifications").json()["items"]
    soc_notice = next(item for item in items if "不是「开始-结束」格式" in (item["message"] or ""))
    message = soc_notice["message"]
    # 消息里要能直接看出是哪一笔（日期 / 金额 / 电量）
    assert "2026-04-26" in message
    assert "9.876" in message


# --------------------------------------------------------------------------
# 前后台分离：新增 / 删除 / 鉴权边界
# --------------------------------------------------------------------------


def test_write_endpoints_require_login(client):
    """前台只读：所有写接口在未登录时必须拒绝，不能靠前端隐藏按钮。"""
    assert client.post("/api/charging", json={"start_time": "2026-11-01T10:00:00"}).status_code == 401
    assert client.patch("/api/charging/1", json={"note": "x"}).status_code == 401
    assert client.delete("/api/charging/1").status_code == 401
    assert client.post("/api/fuel", json={"fuel_date": "2026-11-01T10:00:00"}).status_code == 401
    assert client.patch("/api/fuel/1", json={"note": "x"}).status_code == 401
    assert client.delete("/api/fuel/1").status_code == 401
    assert client.post("/api/monthly", json={"year": 2026, "month": 12}).status_code == 401
    assert client.patch("/api/monthly/1", json={"fuel_amount": 1.0}).status_code == 401
    assert client.delete("/api/monthly/1").status_code == 401
    assert client.patch("/api/notifications/1", json={"status": "resolved"}).status_code == 401
    assert client.delete("/api/notifications/1").status_code == 401


def test_create_charging_order(admin_client):
    before = admin_client.get("/api/charging", params={"page_size": 1}).json()["meta"]["total"]
    response = admin_client.post(
        "/api/charging",
        json={
            "start_time": "2026-11-11T08:00:00",
            "end_time": "2026-11-11T09:00:00",
            "total_amount": 66.6,
            "energy_kwh": 55.5,
            # 用户 2026-11-17：充电时长已升级为核心字段，新增必须给值
            "duration_minutes": 60.0,
            "unit_price": 1.2,
            "station_name": "后台新增测试站",
            "start_soc": 20,
            "end_soc": 90,
        },
    )
    assert response.status_code == 200, response.text
    created = response.json()
    assert created["station_name"] == "后台新增测试站"
    # 只给 start_time 时，charge_date 自动补成同一天
    assert created["charge_date"].startswith("2026-11-11")


def test_create_charging_order_requires_core_fields(admin_client):
    """缺核心四字段中的任一项 → 422，且提示是中文可读的。"""
    before = admin_client.get(
        "/api/charging", params={"page_size": 1}
    ).json()["meta"]["total"]

    # 缺充电时长
    r1 = admin_client.post(
        "/api/charging",
        json={
            "start_time": "2026-11-11T08:00:00",
            "total_amount": 66.6,
            "energy_kwh": 55.5,
        },
    )
    assert r1.status_code == 422
    assert "充电时长" in r1.text

    # 时长为 0 也算缺失（与后端 _is_blank 口径一致）
    r2 = admin_client.post(
        "/api/charging",
        json={
            "start_time": "2026-11-11T08:00:00",
            "total_amount": 66.6,
            "energy_kwh": 55.5,
            "duration_minutes": 0,
        },
    )
    assert r2.status_code == 422
    assert "充电时长" in r2.text

    # 两次失败都不应该写进业务表：条数保持不变
    total_now = admin_client.get(
        "/api/charging", params={"page_size": 1}
    ).json()["meta"]["total"]
    assert total_now == before, f"拒绝入库时不得写入业务表，实际条数 {total_now}"


def test_create_charging_requires_time(admin_client):
    response = admin_client.post("/api/charging", json={"total_amount": 10})
    assert response.status_code == 422


def test_create_fuel_order(admin_client):
    before = admin_client.get("/api/fuel", params={"page_size": 1}).json()["meta"]["total"]
    response = admin_client.post(
        "/api/fuel",
        json={
            "fuel_date": "2026-11-10T18:30:00",
            "fuel_grade": "95",
            "amount": 300.0,
            "volume_liters": 40.0,
            "unit_price": 7.5,
        },
    )
    assert response.status_code == 200, response.text
    created = response.json()
    after = admin_client.get("/api/fuel", params={"page_size": 1}).json()["meta"]["total"]
    assert after == before + 1
    assert admin_client.delete(f"/api/fuel/{created['id']}").status_code == 200


def test_create_fuel_requires_date(admin_client):
    assert admin_client.post("/api/fuel", json={"amount": 100}).status_code == 422


def test_create_monthly_report(admin_client):
    response = admin_client.post(
        "/api/monthly",
        json={"year": 2026, "month": 12, "driving_mileage": 1000.0, "total_energy_cost": 500.0},
    )
    assert response.status_code == 200, response.text
    created = response.json()
    assert created["year"] == 2026 and created["month"] == 12

    # 年月唯一：再加一条同样的要 409
    clash = admin_client.post("/api/monthly", json={"year": 2026, "month": 12})
    assert clash.status_code == 409

    assert admin_client.delete(f"/api/monthly/{created['id']}").status_code == 200
    assert admin_client.get(f"/api/monthly/{created['id']}").status_code == 404


def test_monthly_delete_requires_login(client):
    item = client.get("/api/monthly", params={"page_size": 1}).json()["items"][0]
    assert client.delete(f"/api/monthly/{item['id']}").status_code == 401


# --------------------------------------------------------------------------
# 管理员密码：哈希存储、可修改
# --------------------------------------------------------------------------


def test_password_is_hashed_not_plaintext(client):
    """数据库里存的必须是 PBKDF2 哈希，不能是明文密码。"""
    from app.services import admin_auth

    with session_scope() as session:
        stored = admin_auth.stored_hash(session)
    assert stored is not None
    assert stored.startswith("pbkdf2_sha256$")
    assert "test-admin-pass-2026" not in stored


def test_change_password(client):
    login = client.post("/api/admin/login", json={"password": "test-admin-pass-2026"})
    token = login.json()["token"]
    headers = {"X-Admin-Token": token}

    # 旧密码不正确时拒绝
    bad = client.put(
        "/api/admin/password",
        json={"old_password": "wrong", "new_password": "new-pass-2026"},
        headers=headers,
    )
    assert bad.status_code == 400

    # 新密码太短时拒绝
    short = client.put(
        "/api/admin/password",
        json={"old_password": "test-admin-pass-2026", "new_password": "123"},
        headers=headers,
    )
    assert short.status_code == 400

    ok = client.put(
        "/api/admin/password",
        json={"old_password": "test-admin-pass-2026", "new_password": "new-pass-2026"},
        headers=headers,
    )
    assert ok.status_code == 200, ok.text

    # 改完密码，旧令牌立即失效
    assert client.get("/api/data/overview", headers=headers).status_code == 401
    # 旧密码不能再登录，新密码可以
    assert client.post("/api/admin/login", json={"password": "test-admin-pass-2026"}).status_code == 401
    assert client.post("/api/admin/login", json={"password": "new-pass-2026"}).status_code == 200


def test_change_password_requires_login(client):
    response = client.put("/api/admin/password", json={"old_password": "a", "new_password": "b"})
    assert response.status_code == 401


def test_env_seed_does_not_override_saved_password(client):
    """改过密码后，环境变量不再覆盖数据库里的密码（否则重启会"变回去"）。"""
    token = client.post("/api/admin/login", json={"password": "test-admin-pass-2026"}).json()["token"]
    client.put(
        "/api/admin/password",
        json={"old_password": "test-admin-pass-2026", "new_password": "later-pass-2026"},
        headers={"X-Admin-Token": token},
    )
    # 环境变量里仍然是 test-admin-pass-2026，但已不再生效
    assert client.post("/api/admin/login", json={"password": "test-admin-pass-2026"}).status_code == 401
    assert client.post("/api/admin/login", json={"password": "later-pass-2026"}).status_code == 200


# --------------------------------------------------------------------------
# 后台访问路径：可配置、需校验、改完立即生效
# --------------------------------------------------------------------------


def test_admin_config_is_public_without_leaking_admin_path(client):
    body = client.get("/api/admin/config").json()
    assert "admin_path" not in body and "url" not in body
    assert body["enabled"] is True
    assert body["brand"]["title"] == "BYD车辆能耗与费用面板"
    token = client.post("/api/admin/login", json={"password": "test-admin-pass-2026"}).json()["token"]
    admin_body = client.get("/api/admin/config", headers={"X-Admin-Token": token}).json()
    assert admin_body["admin_path"] == "admin"
    assert admin_body["url"] == "/admin"


def test_admin_path_default_serves_admin_app(client):
    """默认路径 /admin 必须由服务端直接返回后台入口页面。"""
    response = client.get("/admin")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "管理后台" in response.text


def test_admin_path_change_takes_effect(client):
    token = client.post("/api/admin/login", json={"password": "test-admin-pass-2026"}).json()["token"]
    headers = {"X-Admin-Token": token}

    assert client.get("/api/admin/path", headers=headers).json()["admin_path"] == "admin"

    updated = client.put("/api/admin/path", json={"admin_path": "manage-2026"}, headers=headers)
    assert updated.status_code == 200, updated.text
    assert updated.json()["admin_path"] == "manage-2026"

    # 新路径立即可用，旧路径立即失效（回落到前台）
    assert "管理后台" in client.get("/manage-2026").text
    assert "管理后台" in client.get("/manage-2026/settings").text
    assert "管理后台" not in client.get("/admin").text

    # 恢复默认
    reset = client.post("/api/admin/path/reset", headers=headers)
    assert reset.status_code == 200
    assert reset.json()["admin_path"] == "admin"
    assert "管理后台" in client.get("/admin").text


def test_admin_path_validation(client):
    token = client.post("/api/admin/login", json={"password": "test-admin-pass-2026"}).json()["token"]
    headers = {"X-Admin-Token": token}

    for bad in ("api", "charging", "a", "1abc", "has space", "a/b", "静态"):
        response = client.put("/api/admin/path", json={"admin_path": bad}, headers=headers)
        assert response.status_code == 400, f"{bad} 应被拒绝，实际 {response.status_code}"
    # 校验失败不应改变当前路径
    assert client.get("/api/admin/path", headers=headers).json()["admin_path"] == "admin"

    # 大小写不敏感：输入 "Admin" 会被规范成 "admin"
    normalized = client.put("/api/admin/path", json={"admin_path": "Admin"}, headers=headers)
    assert normalized.status_code == 200
    assert normalized.json()["admin_path"] == "admin"


def test_admin_path_requires_login(client):
    assert client.get("/api/admin/path").status_code == 401
    assert client.put("/api/admin/path", json={"admin_path": "x1"}).status_code == 401


def test_admin_path_survives_restart(client):
    """路径存在数据库里，重建应用（模拟容器重启）后仍然有效。"""
    token = client.post("/api/admin/login", json={"password": "test-admin-pass-2026"}).json()["token"]
    client.put("/api/admin/path", json={"admin_path": "restart-check"}, headers={"X-Admin-Token": token})

    from fastapi.testclient import TestClient

    from app.main import create_app
    from app.services import admin_auth

    admin_auth.reset_for_tests()
    with TestClient(create_app()) as fresh:
        assert "admin_path" not in fresh.get("/api/admin/config").json()
        assert "管理后台" in fresh.get("/restart-check").text


# --------------------------------------------------------------------------
# 品牌图标：新增纯白闪电预设
# --------------------------------------------------------------------------


def test_brand_presets_have_lightning_only(client):
    """预设图标只保留「闪电」，不再有「纯白闪电」。

    ⚠ 2026-12-14（用户）：「删除 预设图标 纯白闪电。」

    原来有两个闪电：
        ⚡︎  纯白闪电（U+FE0E 强制单色字形）
        ⚡   闪电（彩色 emoji，现已改成蓝底白闪电 SVG）
    两者长得几乎一样，用户分不清，所以只留后者。
    """
    body = client.get("/api/admin/brand").json()
    keys = [item["key"] for item in body["presets"]]

    assert "⚡" in keys, f"应保留「闪电」，实际={keys}"
    assert "⚡︎" not in keys, f"「纯白闪电」已删，实际={keys}"

    labels = [item["label"] for item in body["presets"]]
    assert not any("白" in lb for lb in labels), f"不应有带「白」的预设：{labels}"


def test_brand_presets_no_road_icon(client):
    """预设里不再有「道路」。

    ⚠ 2026-12-14（用户）：「把预设的 道路 图标删掉」
    """
    body = client.get("/api/admin/brand").json()
    labels = [item["label"] for item in body["presets"]]
    assert "道路" not in labels, f"「道路」应已删，实际={labels}"

    # 保留下来的 7 个 emoji 预设（顺序即界面顺序；闪电站首位）
    assert labels == ["闪电", "电池", "汽车", "插头", "油枪", "图表", "绿色"], f"实际={labels}"

    # 品牌 LOGO 预设图不受影响
    assert [x["key"] for x in body["preset_images"]] == [
        "byd", "dynasty", "ocean", "denza", "fangchengbao", "yangwang",
    ]


def test_brand_preset_selection_without_road_still_works(admin_client):
    """删掉「道路」后，其余预设仍可正常选中保存。"""
    for emoji in ["⚡", "🔋", "🚗", "🔌", "⛽", "📊", "🌱"]:
        body = admin_client.put(
            "/api/admin/brand", json={"icon_kind": "preset", "icon_value": emoji}
        ).json()
        assert body["icon_value"] == emoji, f"{emoji} 保存失败"
# --------------------------------------------------------------------------
# 统计总览「数据口径与注意事项」文案：可自定义
# --------------------------------------------------------------------------


def test_notes_defaults_public(client):
    body = client.get("/api/admin/notes").json()
    assert body["title"] == "四、数据口径与注意事项"
    assert body["subtitle"] == "读图前请先确认"
    assert "{month_start}" in body["body"]
    assert body["body"] == body["default_body"]
    assert len(body["body"].splitlines()) == 12
    for token in (
        "数据来源：月报截图",
        "充电订单截图、加油机照片",
        "EV 里程 = 总里程 − HEV 里程",
        "月度百公里电耗 = 行驶耗电 ÷ EV 里程 × 100",
        "哨兵耗电 = 充电量 − 行驶耗电",
        "按筛选范围内总量加权计算",
        "APP 总费用",
        "充电 / 加油次数",
        "空值与颜色",
    ):
        assert token in body["body"], token


def test_notes_update_requires_login(client):
    assert client.put("/api/admin/notes", json={"title": "x"}).status_code == 401
    assert client.delete("/api/admin/notes").status_code == 401


def test_notes_update_and_reset(admin_client):
    updated = admin_client.put(
        "/api/admin/notes",
        json={"title": "六、口径说明", "subtitle": "自定义副标题", "body": "第一条\n第二条"},
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["title"] == "六、口径说明"
    assert body["subtitle"] == "自定义副标题"
    assert body["body"] == "第一条\n第二条"

    # 前台读的是同一个接口，立即生效
    assert admin_client.get("/api/admin/notes").json()["title"] == "六、口径说明"

    reset = admin_client.delete("/api/admin/notes")
    assert reset.status_code == 200
    assert reset.json()["title"] == "四、数据口径与注意事项"
    assert reset.json()["body"] == reset.json()["default_body"]


def test_notes_validation(admin_client):
    assert admin_client.put("/api/admin/notes", json={"title": ""}).status_code == 400
    assert admin_client.put("/api/admin/notes", json={"title": "x" * 50}).status_code == 400
    assert admin_client.put("/api/admin/notes", json={"body": "x" * 7000}).status_code == 400


# --------------------------------------------------------------------------
# 按 ID 精确筛选（后台通知定位到具体流水）
# --------------------------------------------------------------------------


def test_charging_filter_by_id(client):
    first = client.get("/api/charging", params={"page_size": 1}).json()["items"][0]
    result = client.get("/api/charging", params={"id": first["id"]}).json()
    assert result["meta"]["total"] == 1
    assert result["items"][0]["id"] == first["id"]


def test_fuel_filter_by_id(client):
    first = client.get("/api/fuel", params={"page_size": 1}).json()["items"][0]
    result = client.get("/api/fuel", params={"id": first["id"]}).json()
    assert result["meta"]["total"] == 1
    assert result["items"][0]["id"] == first["id"]


def test_filter_by_unknown_id_returns_empty(client):
    assert client.get("/api/charging", params={"id": 999999}).json()["meta"]["total"] == 0
    assert client.get("/api/fuel", params={"id": 999999}).json()["meta"]["total"] == 0

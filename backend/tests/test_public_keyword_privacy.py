"""公开前台不得通过「搜索条件」反推隐藏字段（2026-12-17 用户反馈）。

用户原文：「前台 m-inp 搜索关键字 石化 7kw 还是能出结果，这些都是前台隐藏的字段，
这算不算BUG？」

字段响应里已经被 `privacy.*_PUBLIC_FIELDS` 剔除了（备注 / OCR 原文 / 订单号 / 站名），
但 `keyword` / `station` / `order_no` / `sort_by` 这些**输入条件**如果仍拿隐藏字段做
SQL 匹配，存在搜索预言机：能拿关键词反推出隐藏内容。

修法：公开请求（没有有效管理员 token）只能命中公开字段；管理员保留完整搜索能力。
"""

from __future__ import annotations


def _total(response):
    assert response.status_code == 200, response.text
    return response.json()["meta"]["total"]


def test_public_charging_keyword_only_matches_public_fields(client, admin_client):
    # 种子数据的 ocr_data 里有 "7kw"、note 里有 "闪充"，这些字段前台不返回。
    admin_7kw = admin_client.get("/api/charging", params={"keyword": "7kw", "page_size": 5})
    assert _total(admin_7kw) >= 1, "夹具应存在 OCR 原文含 7kw 的充电记录"
    assert "ocr_data" in admin_7kw.json()["items"][0], "管理员搜索应保持能看到隐藏字段"

    anon_7kw = client.get("/api/charging", params={"keyword": "7kw", "page_size": 5})
    assert _total(anon_7kw) == 0, "公开请求不能用 OCR 原文 7kw 命中隐藏字段"
    assert all("ocr_data" not in item for item in anon_7kw.json()["items"])

    admin_note = admin_client.get("/api/charging", params={"keyword": "闪充", "page_size": 5})
    assert _total(admin_note) >= 1, "夹具应存在备注含 闪充 的充电记录"
    anon_note = client.get("/api/charging", params={"keyword": "闪充", "page_size": 5})
    assert _total(anon_note) == 0, "公开请求不能用备注关键字命中隐藏字段"

    # 公开字段（日期）上的关键字搜索仍然可用
    anon_date = client.get("/api/charging", params={"keyword": "2026-11-08", "page_size": 5})
    assert _total(anon_date) >= 1, "公开关键字应仍能在公开字段（日期）上匹配"


def test_public_charging_hidden_filters_and_sort_are_ignored(client, admin_client):
    secret_station = "隐藏测试站-XYZ-20261217"
    secret_order = "HIDDEN-ORDER-NO-20261217"
    patched = admin_client.patch(
        "/api/charging/1",
        json={"station_name": secret_station, "order_no": secret_order},
    )
    assert patched.status_code == 200, patched.text

    baseline = _total(client.get("/api/charging", params={"page_size": 5}))
    assert baseline > 1

    anon_station = client.get("/api/charging", params={"station": secret_station, "page_size": 5})
    assert _total(anon_station) == baseline, "公开请求的 station 不能用于筛选隐藏的站名"
    anon_order = client.get("/api/charging", params={"order_no": secret_order, "page_size": 5})
    assert _total(anon_order) == baseline, "公开请求的 order_no 不能用于筛选隐藏的订单号"

    admin_station = admin_client.get(
        "/api/charging", params={"station": secret_station, "page_size": 5}
    )
    assert _total(admin_station) == 1, "管理员仍可按站名筛选"
    admin_order = admin_client.get(
        "/api/charging", params={"order_no": secret_order, "page_size": 5}
    )
    assert _total(admin_order) == 1, "管理员仍可按订单号筛选"

    # 按隐藏字段排序也只限管理员：公开请求应回落到默认排序，结果顺序不变
    default_ids = [
        item["id"]
        for item in client.get("/api/charging", params={"page_size": 10}).json()["items"]
    ]
    by_hidden = [
        item["id"]
        for item in client.get(
            "/api/charging", params={"page_size": 10, "sort_by": "station_name"}
        ).json()["items"]
    ]
    assert by_hidden == default_ids, "公开请求按隐藏字段排序应回落默认排序"
    assert all("station_name" not in item for item in client.get("/api/charging").json()["items"])


def test_public_fuel_keyword_only_matches_public_fields(client, admin_client):
    secret_note = "秘密备注-FUEL-20261217"
    patched = admin_client.patch("/api/fuel/1", json={"note": secret_note})
    assert patched.status_code == 200, patched.text

    admin_hit = admin_client.get("/api/fuel", params={"keyword": secret_note, "page_size": 5})
    assert _total(admin_hit) >= 1, "管理员应还能用备注搜索"
    anon_hit = client.get("/api/fuel", params={"keyword": secret_note, "page_size": 5})
    assert _total(anon_hit) == 0, "公开请求不能用备注命中隐藏字段"

    # 公开的油品标号仍可搜索
    grade = admin_hit.json()["items"][0]["fuel_grade"]
    assert grade
    anon_grade = client.get("/api/fuel", params={"keyword": grade, "page_size": 5})
    assert _total(anon_grade) >= 1, "公开关键字应仍能匹配公开的油品标号"


def test_public_transactions_keyword_and_sort_do_not_use_note(client, admin_client):
    secret_note = "秘密备注-TX-20261217"
    ok = admin_client.patch("/api/charging/1", json={"note": secret_note})
    assert ok.status_code == 200, ok.text
    ok = admin_client.patch("/api/fuel/1", json={"note": secret_note})
    assert ok.status_code == 200, ok.text

    admin_hit = admin_client.get("/api/transactions", params={"keyword": secret_note, "page_size": 5})
    assert _total(admin_hit) >= 2, "管理员应能用备注搜索到充电 + 加油两条"
    anon_hit = client.get("/api/transactions", params={"keyword": secret_note, "page_size": 5})
    assert _total(anon_hit) == 0, "公开明细不能用备注命中隐藏字段"
    assert all("note" not in item for item in client.get("/api/transactions").json()["items"])

    # 公开字段仍可搜索：record_type=charge（仅公开字段）
    anon_type = client.get("/api/transactions", params={"keyword": "charge", "page_size": 5})
    assert _total(anon_type) >= 1, "公开关键字应仍能匹配公开字段"


def test_public_transactions_sort_by_note_falls_back(client, admin_client):
    default_ids = [
        (item["record_type"], item["source_id"])
        for item in client.get("/api/transactions", params={"page_size": 10}).json()["items"]
    ]
    sorted_ids = [
        (item["record_type"], item["source_id"])
        for item in client.get(
            "/api/transactions", params={"page_size": 10, "sort_by": "note"}
        ).json()["items"]
    ]
    assert sorted_ids == default_ids, "公开请求按 note 排序应回落默认排序"

"""充电记录编辑时单价重算的测试（用户 2026-11-14 第 3 项）。

用户原话：
> 「要保证充电数据管理-详情- 编辑充电记录 修改 paid_amount 点确定后
>   同步更新单价（unit_price），paid_amount 除以 energy_kwh。
>   这一点在编辑加油记录已经实现。」

口径（`routers/charging.py::_derived_unit_price`）：
    有 paid_amount → unit_price = paid_amount / energy_kwh
    无 paid_amount → unit_price = total_amount / energy_kwh
    电量为空/0    → unit_price = None
"""

import pytest

from app.models import ChargingOrder


def _make_order(session, **kw):
    base = dict(
        charge_date=__import__("datetime").date(2026, 8, 24),
        total_amount=18.85,
        energy_kwh=28.606,
        paid_amount=None,
        # 用户 2026-11-17：充电时长已升级为核心字段（NOT NULL），
        # 造测试数据时必须给值，否则数据库直接拒绝插入。
        duration_minutes=45.08,
    )
    base.update(kw)
    order = ChargingOrder(**base)
    session.add(order)
    session.flush()
    return order


def test_unit_price_from_paid_amount(session):
    """设置 paid_amount 后，单价 = paid_amount / energy_kwh。"""
    from app.routers.charging import _derived_unit_price

    order = _make_order(session, paid_amount=100.0, energy_kwh=25.0)
    assert _derived_unit_price(order) == pytest.approx(4.0, abs=1e-9)


def test_unit_price_falls_back_to_total(session):
    """paid_amount 为空时回落到 total_amount / energy_kwh。"""
    from app.routers.charging import _derived_unit_price

    order = _make_order(session, paid_amount=None, total_amount=15.54, energy_kwh=24.049)
    assert _derived_unit_price(order) == pytest.approx(0.64618, abs=1e-5)


def test_unit_price_prefers_paid_over_total(session):
    """两个都有值时，paid_amount 优先（人工填的是真实支出）。"""
    from app.routers.charging import _derived_unit_price

    order = _make_order(
        session, paid_amount=90.0, total_amount=100.0, energy_kwh=30.0
    )
    assert _derived_unit_price(order) == pytest.approx(3.0, abs=1e-9)  # 90/30


def test_unit_price_none_when_no_energy(session):
    """电量为空 → 单价返回 None，不产生除零。

    注意：这里不插入数据库，因为 total_amount / energy_kwh / charge_date
    已加 NOT NULL 约束（规则 M-26），直接构造 ORM 对象测试纯函数逻辑。
    """
    from app.routers.charging import _derived_unit_price

    order = ChargingOrder(
        charge_date=__import__("datetime").date(2026, 8, 24),
        total_amount=18.85,
        energy_kwh=None,
        paid_amount=None,
    )
    assert _derived_unit_price(order) is None


def test_unit_price_none_when_energy_zero(session):
    """电量为 0 → 单价返回 None。"""
    from app.routers.charging import _derived_unit_price

    order = ChargingOrder(
        charge_date=__import__("datetime").date(2026, 8, 24),
        total_amount=18.85,
        energy_kwh=0,
        paid_amount=None,
    )
    assert _derived_unit_price(order) is None


def test_unit_price_none_when_no_source(session):
    """paid 和 total 都为空 → 单价 None（纯函数层面，不落库）。"""
    from app.routers.charging import _derived_unit_price

    order = ChargingOrder(
        charge_date=__import__("datetime").date(2026, 8, 24),
        total_amount=None,
        energy_kwh=20.0,
        paid_amount=None,
    )
    assert _derived_unit_price(order) is None


# ---------------------------------------------------------------------------
# API 层：编辑后立即生效
# ---------------------------------------------------------------------------

def test_patch_paid_amount_updates_unit_price(admin_client):
    """通过 API 改 paid_amount，返回的 unit_price 应立即更新。"""
    item = admin_client.get("/api/charging?page_size=1").json()["items"][0]
    rid = item["id"]
    kwh = item["energy_kwh"]
    original_paid = item["paid_amount"]
    original_total = item["total_amount"]

    r = admin_client.patch(f"/api/charging/{rid}", json={"paid_amount": 100.0})
    assert r.status_code == 200
    body = r.json()
    assert body["paid_amount"] == 100.0
    assert body["unit_price"] == pytest.approx(round(100.0 / kwh, 5), abs=1e-6)

    # 清空 paid → 回落到 total
    r2 = admin_client.patch(f"/api/charging/{rid}", json={"paid_amount": None})
    body2 = r2.json()
    assert body2["paid_amount"] is None
    assert body2["unit_price"] == pytest.approx(round(original_total / kwh, 5), abs=1e-6)

    # 还原
    admin_client.patch(f"/api/charging/{rid}", json={"paid_amount": original_paid})


def test_patch_ignores_client_unit_price(admin_client):
    """前端传 unit_price 必须被忽略，由后端重算。"""
    item = admin_client.get("/api/charging?page_size=1").json()["items"][0]
    rid = item["id"]
    original_paid = item["paid_amount"]

    r = admin_client.patch(
        f"/api/charging/{rid}", json={"paid_amount": 60.0, "unit_price": 999.0}
    )
    body = r.json()
    assert body["unit_price"] != 999.0
    assert body["unit_price"] == pytest.approx(round(60.0 / item["energy_kwh"], 5), abs=1e-6)

    admin_client.patch(f"/api/charging/{rid}", json={"paid_amount": original_paid})
